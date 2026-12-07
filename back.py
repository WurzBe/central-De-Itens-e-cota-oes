from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# Dependências opcionais de extração e OCR
try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover
    PdfReader = None  # type: ignore

try:
    import pdfplumber
except Exception:  # pragma: no cover
    pdfplumber = None  # type: ignore

try:
    import pypdfium2 as pdfium
except Exception:  # pragma: no cover
    pdfium = None  # type: ignore

try:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
except Exception:  # pragma: no cover
    Image = None  # type: ignore
    ImageEnhance = None  # type: ignore
    ImageFilter = None  # type: ignore
    ImageOps = None  # type: ignore

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None  # type: ignore

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
    from psycopg2.pool import ThreadedConnectionPool
except Exception:  # pragma: no cover
    psycopg2 = None  # type: ignore
    RealDictCursor = None  # type: ignore
    ThreadedConnectionPool = None  # type: ignore


APP_TITLE = "Central de Cotações API"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
SQLITE_PATH = os.getenv("SQLITE_PATH", "central.db").strip() or "central.db"
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()
OCR_LANG = os.getenv("OCR_LANG", "por+eng").strip() or "por+eng"

if TESSERACT_CMD and pytesseract is not None:
    try:
        pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    except Exception:
        pass

USE_POSTGRES = bool(DATABASE_URL and psycopg2 is not None)

app = FastAPI(title=APP_TITLE, version="2.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_PG_POOL: Optional[Any] = None


def _get_pg_pool() -> Any:
    global _PG_POOL
    if not USE_POSTGRES:
        raise RuntimeError("PostgreSQL não configurado")
    if _PG_POOL is None:
        _PG_POOL = ThreadedConnectionPool(minconn=1, maxconn=10, dsn=DATABASE_URL)
    return _PG_POOL


class _DBConnectionWrapper:
    def __init__(self, raw_conn: Any, is_pg: bool):
        self.raw_conn = raw_conn
        self.is_pg = is_pg

    def _adapt_sql(self, sql: str) -> str:
        if not self.is_pg:
            return sql
        adapted = sql.replace("?", "%s")
        adapted = re.sub(
            r"\bINSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            adapted,
            flags=re.IGNORECASE,
        )
        return adapted

    def execute(self, sql: str, params: Tuple[Any, ...] | List[Any] = ()) -> Any:
        query = self._adapt_sql(sql)
        if self.is_pg:
            cur = self.raw_conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(query, tuple(params))
            return cur
        cur = self.raw_conn.cursor()
        cur.execute(query, tuple(params))
        return cur

    def commit(self) -> None:
        self.raw_conn.commit()

    def rollback(self) -> None:
        self.raw_conn.rollback()

    def close(self) -> None:
        if self.is_pg:
            if _PG_POOL is not None:
                _PG_POOL.putconn(self.raw_conn)
            else:
                self.raw_conn.close()
        else:
            self.raw_conn.close()


def _get_db() -> _DBConnectionWrapper:
    if USE_POSTGRES:
        pool = _get_pg_pool()
        conn = pool.getconn()
        return _DBConnectionWrapper(conn, True)
    conn = sqlite3.connect(SQLITE_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return _DBConnectionWrapper(conn, False)


def _row_to_dict(row: Any) -> Dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()}


def _rows_to_list(rows: List[Any]) -> List[Dict[str, Any]]:
    return [_row_to_dict(r) for r in rows]


def _normalizar_texto(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def _parse_numero_br(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    s = re.sub(r"[R$\s]", "", s)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        partes = s.split(",")
        if len(partes[-1]) <= 3:
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _init_db() -> None:
    conn = _get_db()
    try:
        id_pk = "SERIAL PRIMARY KEY" if USE_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS materiais (
                id {id_pk},
                codigo TEXT UNIQUE,
                descricao TEXT NOT NULL,
                unidade TEXT DEFAULT 'UN',
                categoria TEXT DEFAULT '',
                fabricante TEXT DEFAULT '',
                modelo TEXT DEFAULT '',
                dn TEXT DEFAULT '',
                de TEXT DEFAULT '',
                pn TEXT DEFAULT '',
                norma TEXT DEFAULT '',
                ativo INTEGER DEFAULT 1,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS fornecedores (
                id {id_pk},
                nome TEXT NOT NULL,
                cnpj TEXT DEFAULT '',
                contato TEXT DEFAULT '',
                email TEXT DEFAULT '',
                telefone TEXT DEFAULT '',
                cidade_uf TEXT DEFAULT '',
                observacoes TEXT DEFAULT '',
                ativo INTEGER DEFAULT 1,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS cotacoes (
                id {id_pk},
                numero_proposta TEXT DEFAULT '',
                fornecedor_id INTEGER,
                fornecedor_nome TEXT DEFAULT '',
                data_cotacao TEXT DEFAULT '',
                validade TEXT DEFAULT '',
                condicao_pagamento TEXT DEFAULT '',
                prazo_entrega TEXT DEFAULT '',
                frete TEXT DEFAULT '',
                impostos TEXT DEFAULT '',
                observacoes TEXT DEFAULT '',
                valor_total REAL DEFAULT 0,
                arquivo_hash TEXT DEFAULT '',
                arquivo_nome TEXT DEFAULT '',
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS cotacao_itens (
                id {id_pk},
                cotacao_id INTEGER NOT NULL,
                material_id INTEGER,
                item_seq INTEGER DEFAULT 1,
                codigo_fornecedor TEXT DEFAULT '',
                tag TEXT DEFAULT '',
                descricao TEXT NOT NULL,
                fabricante TEXT DEFAULT '',
                modelo TEXT DEFAULT '',
                dn TEXT DEFAULT '',
                de TEXT DEFAULT '',
                pn TEXT DEFAULT '',
                unidade TEXT DEFAULT 'UN',
                quantidade REAL DEFAULT 1,
                valor_unitario REAL DEFAULT 0,
                valor_total REAL DEFAULT 0,
                impostos TEXT DEFAULT '',
                frete TEXT DEFAULT '',
                prazo_entrega TEXT DEFAULT '',
                observacoes TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS anexos (
                id {id_pk},
                cotacao_id INTEGER,
                nome_arquivo TEXT NOT NULL,
                mime_type TEXT DEFAULT 'application/pdf',
                tamanho_bytes INTEGER DEFAULT 0,
                sha256 TEXT DEFAULT '',
                conteudo_base64 TEXT NOT NULL,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # Garante colunas novas em bases antigas sem quebrar registros existentes
        novas_col_materiais = [
            ("categoria", "TEXT DEFAULT ''"),
            ("fabricante", "TEXT DEFAULT ''"),
            ("modelo", "TEXT DEFAULT ''"),
            ("dn", "TEXT DEFAULT ''"),
            ("de", "TEXT DEFAULT ''"),
            ("pn", "TEXT DEFAULT ''"),
            ("norma", "TEXT DEFAULT ''"),
        ]
        for col, tipo in novas_col_materiais:
            try:
                conn.execute(f"ALTER TABLE materiais ADD COLUMN {col} {tipo}")
            except Exception:
                pass

        novas_col_cotacoes = [
            ("impostos", "TEXT DEFAULT ''"),
            ("arquivo_hash", "TEXT DEFAULT ''"),
            ("arquivo_nome", "TEXT DEFAULT ''"),
        ]
        for col, tipo in novas_col_cotacoes:
            try:
                conn.execute(f"ALTER TABLE cotacoes ADD COLUMN {col} {tipo}")
            except Exception:
                pass

        novas_col_itens = [
            ("tag", "TEXT DEFAULT ''"),
            ("fabricante", "TEXT DEFAULT ''"),
            ("modelo", "TEXT DEFAULT ''"),
            ("dn", "TEXT DEFAULT ''"),
            ("de", "TEXT DEFAULT ''"),
            ("pn", "TEXT DEFAULT ''"),
            ("impostos", "TEXT DEFAULT ''"),
            ("frete", "TEXT DEFAULT ''"),
            ("prazo_entrega", "TEXT DEFAULT ''"),
        ]
        for col, tipo in novas_col_itens:
            try:
                conn.execute(f"ALTER TABLE cotacao_itens ADD COLUMN {col} {tipo}")
            except Exception:
                pass

        conn.commit()
    finally:
        conn.close()


@app.on_event("startup")
def on_startup() -> None:
    _init_db()


# ==============================================================================
# EXTRAÇÃO DE TEXTO + OCR LOCAL GRATUITO
# ==============================================================================

def _pre_processar_imagem_ocr(img: Any) -> Any:
    if Image is None:
        return img
    gray = ImageOps.grayscale(img)
    if ImageEnhance is not None:
        gray = ImageEnhance.Contrast(gray).enhance(1.6)
        gray = ImageEnhance.Sharpness(gray).enhance(1.4)
    if ImageFilter is not None:
        gray = gray.filter(ImageFilter.MedianFilter(size=3))
    return gray


def _ocr_pagina_pdf(pdf_bytes: bytes, page_index: int) -> str:
    if pdfium is None or pytesseract is None or Image is None:
        return ""
    doc = None
    page = None
    bitmap = None
    try:
        doc = pdfium.PdfDocument(pdf_bytes)
        if page_index < 0 or page_index >= len(doc):
            return ""
        page = doc[page_index]
        # Escala ~200 DPI (72 * 2.78) para boa nitidez sem estourar memória
        bitmap = page.render(scale=2.78)
        pil_img = bitmap.to_pil()
        processada = _pre_processar_imagem_ocr(pil_img)
        config = "--psm 6"
        try:
            return pytesseract.image_to_string(processada, lang=OCR_LANG, config=config) or ""
        except Exception:
            try:
                return pytesseract.image_to_string(processada, lang="eng", config=config) or ""
            except Exception:
                return pytesseract.image_to_string(processada, config=config) or ""
    except Exception:
        return ""
    finally:
        for obj in (bitmap, page, doc):
            if obj is not None and hasattr(obj, "close"):
                try:
                    obj.close()
                except Exception:
                    pass


def _extrair_tabelas_pdfplumber(pdf_bytes: bytes) -> List[str]:
    if pdfplumber is None:
        return []
    linhas_tabela: List[str] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for p_idx, page in enumerate(pdf.pages, start=1):
                tabelas = page.extract_tables() or []
                for t_idx, tabela in enumerate(tabelas, start=1):
                    linhas_tabela.append(f"[TABELA PÁG {p_idx}.{t_idx}]")
                    for row in tabela:
                        celulas = [re.sub(r"\s+", " ", (c or "").strip()) for c in row]
                        if any(celulas):
                            linhas_tabela.append(" | ".join(celulas))
    except Exception:
        return []
    return linhas_tabela


def extrair_texto_pdf_completo(pdf_bytes: bytes) -> Dict[str, Any]:
    if not pdf_bytes:
        return {"texto": "", "paginas": [], "metodo": "vazio", "ocr_usado": False}

    paginas_texto: List[Dict[str, Any]] = []
    metodos_usados: List[str] = []
    ocr_usado = False
    num_paginas = 0

    reader = None
    if PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            num_paginas = len(reader.pages)
        except Exception:
            reader = None

    if num_paginas == 0 and pdfium is not None:
        doc = None
        try:
            doc = pdfium.PdfDocument(pdf_bytes)
            num_paginas = len(doc)
        except Exception:
            num_paginas = 0
        finally:
            if doc is not None and hasattr(doc, "close"):
                try:
                    doc.close()
                except Exception:
                    pass

    for idx in range(num_paginas):
        texto_nat = ""
        if reader is not None:
            try:
                page_obj = reader.pages[idx]
                try:
                    texto_nat = page_obj.extract_text(extraction_mode="layout") or ""
                except TypeError:
                    texto_nat = page_obj.extract_text() or ""
            except Exception:
                texto_nat = ""

        limpo_nat = re.sub(r"\s+", " ", texto_nat).strip()
        if len(limpo_nat) >= 35:
            paginas_texto.append({"pagina": idx + 1, "origem": "texto", "texto": texto_nat})
            if "pypdf" not in metodos_usados:
                metodos_usados.append("pypdf")
        else:
            texto_ocr = _ocr_pagina_pdf(pdf_bytes, idx)
            if texto_ocr.strip():
                ocr_usado = True
                paginas_texto.append({"pagina": idx + 1, "origem": "ocr", "texto": texto_ocr})
                if "ocr_tesseract" not in metodos_usados:
                    metodos_usados.append("ocr_tesseract")
            else:
                paginas_texto.append({"pagina": idx + 1, "origem": "texto_fraco", "texto": texto_nat})

    partes_finais: List[str] = []
    for p in paginas_texto:
        partes_finais.append(f"--- PÁGINA {p['pagina']} ({p['origem'].upper()}) ---\n{p['texto']}")

    extras_tabela = _extrair_tabelas_pdfplumber(pdf_bytes)
    if extras_tabela:
        metodos_usados.append("pdfplumber")
        partes_finais.append("--- TABELAS ESTRUTURADAS ---\n" + "\n".join(extras_tabela))

    texto_completo = "\n\n".join(partes_finais).strip()
    return {
        "texto": texto_completo,
        "paginas": paginas_texto,
        "metodo": "+".join(metodos_usados) if metodos_usados else "indisponivel",
        "ocr_usado": ocr_usado,
    }


# ==============================================================================
# CLASSIFICAÇÃO TÉCNICA E PROTEÇÃO CONTRA MATCH ERRADO
# ==============================================================================

GRUPOS_TECNICOS: Dict[str, List[str]] = {
    "medicao_vazao_instrumentacao": [
        "medidor", "vazao", "eletromagnetico", "waterflux", "krohne", "promag",
        "endress", "transmissor", "sensor", "instrumentacao", "tag", "vazao",
        "ultrassonico", "rotametro", "pressao", "manometro", "hidrometro",
    ],
    "tubos_conexoes_hidraulica": [
        "tubo", "conexao", "conexoes", "luva", "joelho", "curva", "te ", "tee",
        "flange", "valvula", "registro", "gaveta", "retencao", "borboleta",
        "pvc", "pead", "hdpe", "ferro fundido", "ductil", "aco carbono", "jei",
        "esgoto", "rede de agua", "dn ", "de ", "pn10", "pn16", "pn25",
    ],
    "eletrica_automacao": [
        "cabo", "disjuntor", "contator", "painel", "quadro", "rele", "transformador",
        "inversor", "clp", "plc", "comando", "tensao", "220v", "380v", "440v", "24v",
        "ip65", "ip67", "ip68",
    ],
}


def _detectar_grupo_tecnico(texto: str) -> Optional[str]:
    norm = f" {_normalizar_texto(texto)} "
    pontuacoes: Dict[str, int] = {}
    for grupo, palavras in GRUPOS_TECNICOS.items():
        pts = sum(1 for p in palavras if p in norm)
        if pts > 0:
            pontuacoes[grupo] = pts
    if not pontuacoes:
        return None
    melhor = max(pontuacoes.items(), key=lambda x: x[1])
    return melhor[0]


def _sao_compativeis_tecnicamente(desc_cotacao: str, desc_material: str, cat_material: str = "") -> Tuple[bool, str]:
    g_cot = _detectar_grupo_tecnico(desc_cotacao)
    g_mat = _detectar_grupo_tecnico(f"{desc_material} {cat_material}")

    if g_cot and g_mat and g_cot != g_mat:
        return False, f"Incompatibilidade técnica: item parece '{g_cot}' e material cadastrado é '{g_mat}'."

    # Bloqueio específico: medidor/instrumentação não pode virar tubo PVC / esgoto
    if g_cot == "medicao_vazao_instrumentacao" and any(
        k in _normalizar_texto(desc_material) for k in ("pvc", "esgoto", "jei", "serie normal")
    ):
        return False, "Instrumento/medidor não corresponde a tubulação PVC/esgoto."

    return True, "Compatível"


def _extrair_especificacoes_tecnicas(texto: str) -> Dict[str, str]:
    specs = {
        "fabricante": "",
        "modelo": "",
        "tag": "",
        "dn": "",
        "de": "",
        "pn": "",
    }
    if not texto:
        return specs

    # Fabricantes conhecidos no setor de saneamento / indústria / automação
    fabricantes = [
        "KROHNE", "ENDRESS+HAUSER", "ENDRESS", "AVK", "SAINT-GOBAIN", "TIGRE",
        "AMANCO", "SIEMENS", "SCHNEIDER", "ABB", "WEG", "DANFOSS", "FOXBORO",
        "HONEYWELL", "CONAUT", "JV TUBOS", "APOLO", "MECA", "BERMAD", "DOROT",
    ]
    upper_t = texto.upper()
    for fab in fabricantes:
        if re.search(rf"\b{re.escape(fab)}\b", upper_t):
            specs["fabricante"] = fab
            break

    # Modelo conhecido (ex.: WATERFLUX 3050W)
    m_mod = re.search(r"\b(WATERFLUX\s*\d+[A-Z0-9-]*|PROMAG\s*[A-Z0-9-]+)\b", upper_t)
    if m_mod:
        specs["modelo"] = re.sub(r"\s+", " ", m_mod.group(1)).strip()
    else:
        m_mod2 = re.search(r"\b(?:MOD(?:ELO)?\.?\s*[:\-]?\s*)([A-Z0-9][A-Z0-9._/-]{2,25})\b", upper_t)
        if m_mod2:
            specs["modelo"] = m_mod2.group(1).strip()

    # TAG (ex.: FIT-101, FT-01, PT-202)
    m_tag = re.search(r"\bTAG\s*[:\-]?\s*([A-Z]{1,4}[-_ ]?\d{1,5}[A-Z0-9-]*)\b", upper_t)
    if m_tag:
        specs["tag"] = m_tag.group(1).strip()

    # DN
    m_dn = re.search(r"\bDN\s*[:\-]?\s*(\d{2,4})\s*(?:MM)?\b", upper_t)
    if m_dn:
        specs["dn"] = f"DN {m_dn.group(1)}"

    # DE / Ø externo
    m_de = re.search(r"\b(?:DE|Ø\s*EXT\.?|DIAMETRO\s*EXTERNO)\s*[:\-]?\s*(\d{2,4}(?:[.,]\d+)?)\s*(?:MM)?\b", upper_t)
    if m_de:
        specs["de"] = f"DE {m_de.group(1).replace(',', '.')} mm"

    # PN
    m_pn = re.search(r"\bPN\s*[:\-]?\s*(\d{1,3})\b", upper_t)
    if m_pn:
        specs["pn"] = f"PN {m_pn.group(1)}"

    return specs


# ==============================================================================
# PARSER ESTRUTURADO DE COTAÇÕES (INCLUINDO PADRÕES COMO CONAUT)
# ==============================================================================

def _extrair_cabecalho_cotacao(texto: str) -> Dict[str, str]:
    cab = {
        "numero_proposta": "",
        "fornecedor_nome": "",
        "data_cotacao": "",
        "validade": "",
        "condicao_pagamento": "",
        "prazo_entrega": "",
        "frete": "",
        "impostos": "",
        "observacoes": "",
    }
    if not texto:
        return cab

    upper_t = texto.upper()

    # Número de proposta (ex.: CONAUT proposta 104189 / Proposta Nº 104189)
    m_prop = re.search(
        r"(?:PROPOSTA|ORCAMENTO|COTACAO|N[º°o.]*)\s*(?:N[º°o.]*\s*)?[:\-]?\s*([A-Z0-9/-]{4,20})",
        upper_t,
    )
    if m_prop:
        cand = m_prop.group(1).strip(" .:-")
        if cand not in {"DE", "DO", "DA", "COMERCIAL", "TECNICA"}:
            cab["numero_proposta"] = cand

    # Fornecedor
    for nome_padrao in ["CONAUT", "AVK", "JV TUBOS", "SAINT-GOBAIN", "TIGRE", "KROHNE"]:
        if re.search(rf"\b{re.escape(nome_padrao)}\b", upper_t):
            cab["fornecedor_nome"] = nome_padrao
            break

    # Data
    m_data = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", texto)
    if m_data:
        cab["data_cotacao"] = m_data.group(1)

    # Frete CIF / FOB
    if re.search(r"\bCIF\b", upper_t):
        cab["frete"] = "CIF"
    elif re.search(r"\bFOB\b", upper_t):
        cab["frete"] = "FOB"

    # Impostos
    if "ICMS" in upper_t or "IPI" in upper_t or "IMPOSTO" in upper_t:
        m_imp = re.search(r"([^\n]*(?:ICMS|IPI|IMPOSTO[S]?|TRIBUTO[S]?)[^\n]*)", texto, flags=re.IGNORECASE)
        if m_imp:
            cab["impostos"] = re.sub(r"\s+", " ", m_imp.group(1)).strip()[:140]

    # Prazo de entrega
    m_prazo = re.search(
        r"(?:PRAZO\s*(?:DE\s*)?(?:ENTREGA|FORNECIMENTO)|ENTREGA)\s*[:\-]?\s*([^\n\r]{3,70})",
        texto,
        flags=re.IGNORECASE,
    )
    if m_prazo:
        cab["prazo_entrega"] = re.sub(r"\s+", " ", m_prazo.group(1)).strip(" .;")

    # Condição de pagamento
    m_pag = re.search(
        r"(?:COND(?:ICAO|ICOES)?\s*(?:DE\s*)?PAGAMENTO|PAGAMENTO)\s*[:\-]?\s*([^\n\r]{3,80})",
        texto,
        flags=re.IGNORECASE,
    )
    if m_pag:
        cab["condicao_pagamento"] = re.sub(r"\s+", " ", m_pag.group(1)).strip(" .;")

    # Validade
    m_val = re.search(
        r"(?:VALIDADE\s*(?:DA\s*PROPOSTA)?)\s*[:\-]?\s*([^\n\r]{3,60})",
        texto,
        flags=re.IGNORECASE,
    )
    if m_val:
        cab["validade"] = re.sub(r"\s+", " ", m_val.group(1)).strip(" .;")

    return cab


def _montar_item_estruturado(
    seq: int,
    descricao: str,
    quantidade: float,
    unidade: str,
    valor_unitario: float,
    valor_total: Optional[float],
    cabecalho: Dict[str, str],
    codigo_fornecedor: str = "",
) -> Dict[str, Any]:
    desc_limpa = re.sub(r"\s+", " ", descricao).strip(" -|;")
    specs = _extrair_especificacoes_tecnicas(desc_limpa)

    qtd = quantidade if quantidade > 0 else 1.0
    v_unit = valor_unitario if valor_unitario >= 0 else 0.0
    calc_total = round(qtd * v_unit, 2)

    alertas: List[str] = []
    if valor_total is not None and valor_total > 0:
        v_tot = round(valor_total, 2)
        if calc_total > 0 and abs(calc_total - v_tot) > max(0.05, 0.02 * v_tot):
            alertas.append(
                f"Divergência matemática: Qtd ({qtd:g}) x Unit (R$ {v_unit:,.2f}) = R$ {calc_total:,.2f}, mas Total informado é R$ {v_tot:,.2f}."
            )
    else:
        v_tot = calc_total

    if v_unit == 0 and v_tot == 0:
        alertas.append("Valor unitário e valor total não identificados com clareza.")

    if len(desc_limpa) < 8:
        alertas.append("Descrição técnica curta; conferir texto original do PDF.")

    confianca = "ALTA"
    if alertas:
        confianca = "BAIXA" if (v_unit == 0 and v_tot == 0) else "MEDIA"

    return {
        "item_seq": seq,
        "codigo_fornecedor": codigo_fornecedor,
        "tag": specs["tag"],
        "descricao": desc_limpa,
        "fabricante": specs["fabricante"],
        "modelo": specs["modelo"],
        "dn": specs["dn"],
        "de": specs["de"],
        "pn": specs["pn"],
        "unidade": (unidade or "UN").upper(),
        "quantidade": qtd,
        "valor_unitario": v_unit,
        "valor_total": v_tot,
        "impostos": cabecalho.get("impostos", ""),
        "frete": cabecalho.get("frete", ""),
        "prazo_entrega": cabecalho.get("prazo_entrega", ""),
        "confianca": confianca,
        "alertas": alertas,
        "match_material_id": None,
        "match_material_nome": "",
        "match_bloqueado_motivo": "",
        "acao_sugerida": "REVISAR_OU_CRIAR_MATERIAL",
    }


def parsear_cotacao_texto(texto: str) -> Dict[str, Any]:
    cabecalho = _extrair_cabecalho_cotacao(texto)
    itens: List[Dict[str, Any]] = []

    linhas_raw = [re.sub(r"[ \t]+", " ", l).strip() for l in (texto or "").splitlines()]
    linhas = [
        l for l in linhas_raw
        if l and not re.match(r"^---\s*(PÁGINA|TABELAS ESTRUTURADAS)", l, flags=re.IGNORECASE)
    ]

    # Padrão de linhas tabulares ou pipe/espaço com valores monetários e quantidade
    padrao_moeda = re.compile(
        r"(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*,\d{2}|\d+(?:[.,]\d{2}))"
    )
    padrao_unid = re.compile(
        r"\b(UN|UND|PC|PÇ|M|MT|M2|M²|M3|M³|KG|JG|CJ|CX|RL|BR|VB|GL|L)\b",
        re.IGNORECASE,
    )

    buffer_desc: List[str] = []
    seq = 0

    for linha in linhas:
        # Ignora cabeçalhos comuns de tabela
        if re.fullmatch(
            r"(?:ITEM|SEQ|COD(?:IGO)?|DESCRICAO|DESCRIÇÃO|QTD|QTDE|QUANTIDADE|UN|UND|VL\.?\s*UNIT\.?|VALOR\s*UNIT(?:ARIO)?|TOTAL|VALOR\s*TOTAL|\|?\s*)+",
            linha.upper(),
        ):
            continue

        valores_num = [_parse_numero_br(m.group(1)) for m in padrao_moeda.finditer(linha)]
        valores_num = [v for v in valores_num if v is not None]

        m_un = padrao_unid.search(linha)
        has_valores_financeiros = len(valores_num) >= 2 or (len(valores_num) == 1 and m_un is not None)

        if has_valores_financeiros:
            seq += 1
            # Tenta extrair quantidade antes da unidade ou antes dos preços
            qtd = 1.0
            unid = m_un.group(1).upper() if m_un else "UN"

            if m_un:
                antes_un = linha[: m_un.start()]
                nums_antes = re.findall(r"\b(\d+(?:[.,]\d+)?)\b", antes_un)
                if nums_antes:
                    q_cand = _parse_numero_br(nums_antes[-1])
                    if q_cand and 0 < q_cand < 1_000_000:
                        qtd = q_cand

            # Valores monetários: normalmente o penúltimo é unitário e o último é total (ou vice-versa)
            v_unit = 0.0
            v_tot: Optional[float] = None
            if len(valores_num) >= 2:
                v_unit = float(valores_num[-2])
                v_tot = float(valores_num[-1])
                if qtd > 1 and abs(v_unit - qtd) < 0.001 and len(valores_num) >= 3:
                    v_unit = float(valores_num[-3])
            elif len(valores_num) == 1:
                v_tot = float(valores_num[0])
                v_unit = round(v_tot / qtd, 2) if qtd > 0 else v_tot

            # Remove trechos monetários finais e unidade da descrição
            desc_linha = padrao_moeda.sub("", linha)
            if m_un:
                desc_linha = re.sub(
                    rf"\b\d+(?:[.,]\d+)?\s*{re.escape(m_un.group(0))}\b",
                    "",
                    desc_linha,
                    flags=re.IGNORECASE,
                )
            desc_linha = desc_linha.replace("|", " ").strip(" -;:")

            desc_completa = " ".join(buffer_desc + [desc_linha]).strip()
            buffer_desc = []

            if len(desc_completa) >= 4:
                itens.append(
                    _montar_item_estruturado(
                        seq=seq,
                        descricao=desc_completa,
                        quantidade=qtd,
                        unidade=unid,
                        valor_unitario=v_unit,
                        valor_total=v_tot,
                        cabecalho=cabecalho,
                    )
                )
        else:
            # Acumula linha descritiva se parecer continuação técnica ou de item
            if len(linha) >= 3 and not re.match(r"^(PAGINA|PÁG\.?|CNPJ|TELEFONE|FONE|E-?MAIL|ENDERECO|ENDEREÇO|CEP)\b", linha.upper()):
                buffer_desc.append(linha)
                if len(buffer_desc) > 4:
                    buffer_desc.pop(0)

    valor_total_proposta = round(sum(float(i.get("valor_total") or 0.0) for i in itens), 2)
    if valor_total_proposta == 0.0:
        # Tenta localizar total geral explícito no rodapé
        m_tot_geral = re.search(
            r"(?:VALOR\s*TOTAL\s*(?:GERAL|DA\s*PROPOSTA)?|TOTAL\s*GERAL|TOTAL\s*LIQUIDO)\s*[:\-]?\s*R?\$?\s*([\d.,]+)",
            texto or "",
            flags=re.IGNORECASE,
        )
        if m_tot_geral:
            v_g = _parse_numero_br(m_tot_geral.group(1))
            if v_g:
                valor_total_proposta = round(v_g, 2)

    return {
        "cabecalho": cabecalho,
        "itens": itens,
        "valor_total_estimado": valor_total_proposta,
    }


def _enriquecer_itens_com_catalogo(conn: _DBConnectionWrapper, itens: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, codigo, descricao, unidade, categoria, fabricante, modelo, dn, de, pn FROM materiais WHERE ativo = 1"
    ).fetchall()
    materiais = _rows_to_list(rows)

    enriquecidos: List[Dict[str, Any]] = []
    for item in itens:
        it = dict(item)
        desc_norm = _normalizar_texto(it.get("descricao", ""))
        tokens_item = {t for t in re.findall(r"[a-z0-9]{3,}", desc_norm) if t not in {"para", "com", "tipo", "classe", "item"}}

        melhor_mat: Optional[Dict[str, Any]] = None
        melhor_score = 0.0
        motivo_bloqueio = ""

        for mat in materiais:
            mat_desc = mat.get("descricao") or ""
            mat_cat = mat.get("categoria") or ""
            compativel, motivo = _sao_compativeis_tecnicamente(it.get("descricao", ""), mat_desc, mat_cat)
            if not compativel:
                if not motivo_bloqueio:
                    motivo_bloqueio = motivo
                continue

            mat_norm = _normalizar_texto(mat_desc)
            if desc_norm and desc_norm == mat_norm:
                melhor_mat = mat
                melhor_score = 1.0
                break

            tokens_mat = {t for t in re.findall(r"[a-z0-9]{3,}", mat_norm) if t not in {"para", "com", "tipo", "classe", "item"}}
            if tokens_item and tokens_mat:
                inter = len(tokens_item.intersection(tokens_mat))
                union = len(tokens_item.union(tokens_mat))
                score = inter / max(1, union)
                if score > melhor_score:
                    melhor_score = score
                    melhor_mat = mat

        if melhor_mat is not None and melhor_score >= 0.45:
            it["match_material_id"] = melhor_mat["id"]
            it["match_material_nome"] = melhor_mat["descricao"]
            it["acao_sugerida"] = "VINCULAR_EXISTENTE"
        else:
            it["match_material_id"] = None
            it["match_material_nome"] = ""
            it["acao_sugerida"] = "CRIAR_NOVO_MATERIAL"
            if motivo_bloqueio:
                it["match_bloqueado_motivo"] = motivo_bloqueio
                alertas = list(it.get("alertas") or [])
                alertas.append(f"Proteção de catálogo ativada: {motivo_bloqueio}")
                it["alertas"] = alertas
                it["confianca"] = "BAIXA"

        enriquecidos.append(it)
    return enriquecidos


# ==============================================================================
# MODELOS PYDANTIC
# ==============================================================================

class MaterialIn(BaseModel):
    codigo: Optional[str] = None
    descricao: str
    unidade: str = "UN"
    categoria: str = ""
    fabricante: str = ""
    modelo: str = ""
    dn: str = ""
    de: str = ""
    pn: str = ""
    norma: str = ""
    ativo: int = 1


class FornecedorIn(BaseModel):
    nome: str
    cnpj: str = ""
    contato: str = ""
    email: str = ""
    telefone: str = ""
    cidade_uf: str = ""
    observacoes: str = ""
    ativo: int = 1


class ItemImportacaoIn(BaseModel):
    item_seq: Optional[int] = None
    material_id: Optional[int] = None
    criar_material: bool = False
    codigo_fornecedor: str = ""
    tag: str = ""
    descricao: str
    fabricante: str = ""
    modelo: str = ""
    dn: str = ""
    de: str = ""
    pn: str = ""
    unidade: str = "UN"
    quantidade: float = 1.0
    valor_unitario: float = 0.0
    valor_total: Optional[float] = None
    impostos: str = ""
    frete: str = ""
    prazo_entrega: str = ""
    observacoes: str = ""
    confirmado_revisao: bool = False


class ImportarCotacaoIn(BaseModel):
    numero_proposta: str = ""
    fornecedor_id: Optional[int] = None
    fornecedor_nome: str = ""
    data_cotacao: str = ""
    validade: str = ""
    condicao_pagamento: str = ""
    prazo_entrega: str = ""
    frete: str = ""
    impostos: str = ""
    observacoes: str = ""
    arquivo_nome: str = ""
    arquivo_base64: str = ""
    permitir_duplicado: bool = False
    itens: List[ItemImportacaoIn] = Field(default_factory=list)


class TextoDebugIn(BaseModel):
    texto: str
    nome_arquivo: str = "texto_colado.pdf"


# ==============================================================================
# ROTAS DE SAÚDE, MATERIAIS, FORNECEDORES E COTAÇÕES
# ==============================================================================

@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "banco": "postgres" if USE_POSTGRES else "sqlite",
        "ocr_disponivel": bool(pdfium is not None and pytesseract is not None and Image is not None),
        "pdfplumber_disponivel": bool(pdfplumber is not None),
    }


@app.get("/api/materiais")
def listar_materiais(q: str = Query(default="")) -> List[Dict[str, Any]]:
    conn = _get_db()
    try:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                """
                SELECT * FROM materiais
                WHERE ativo = 1 AND (descricao LIKE ? OR codigo LIKE ? OR categoria LIKE ? OR fabricante LIKE ? OR modelo LIKE ?)
                ORDER BY id DESC
                """,
                (like, like, like, like, like),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM materiais WHERE ativo = 1 ORDER BY id DESC").fetchall()
        return _rows_to_list(rows)
    finally:
        conn.close()


@app.post("/api/materiais")
def criar_material(payload: MaterialIn) -> Dict[str, Any]:
    desc = (payload.descricao or "").strip()
    if not desc:
        raise HTTPException(status_code=400, detail="Descrição do material é obrigatória.")
    cod = (payload.codigo or "").strip() or None

    conn = _get_db()
    try:
        if cod:
            existente = conn.execute("SELECT * FROM materiais WHERE codigo = ?", (cod,)).fetchone()
            if existente:
                return _row_to_dict(existente)

        if USE_POSTGRES:
            row = conn.execute(
                """
                INSERT INTO materiais (codigo, descricao, unidade, categoria, fabricante, modelo, dn, de, pn, norma, ativo)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING *
                """,
                (
                    cod, desc, (payload.unidade or "UN").upper(), payload.categoria,
                    payload.fabricante, payload.modelo, payload.dn, payload.de,
                    payload.pn, payload.norma, payload.ativo,
                ),
            ).fetchone()
            conn.commit()
            return _row_to_dict(row)

        cur = conn.execute(
            """
            INSERT INTO materiais (codigo, descricao, unidade, categoria, fabricante, modelo, dn, de, pn, norma, ativo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cod, desc, (payload.unidade or "UN").upper(), payload.categoria,
                payload.fabricante, payload.modelo, payload.dn, payload.de,
                payload.pn, payload.norma, payload.ativo,
            ),
        )
        conn.commit()
        novo = conn.execute("SELECT * FROM materiais WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_dict(novo)
    finally:
        conn.close()


@app.get("/api/fornecedores")
def listar_fornecedores(q: str = Query(default="")) -> List[Dict[str, Any]]:
    conn = _get_db()
    try:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                "SELECT * FROM fornecedores WHERE ativo = 1 AND (nome LIKE ? OR cnpj LIKE ? OR cidade_uf LIKE ?) ORDER BY nome ASC",
                (like, like, like),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM fornecedores WHERE ativo = 1 ORDER BY nome ASC").fetchall()
        return _rows_to_list(rows)
    finally:
        conn.close()


@app.post("/api/fornecedores")
def criar_fornecedor(payload: FornecedorIn) -> Dict[str, Any]:
    nome = (payload.nome or "").strip()
    if not nome:
        raise HTTPException(status_code=400, detail="Nome do fornecedor é obrigatório.")
    conn = _get_db()
    try:
        if USE_POSTGRES:
            row = conn.execute(
                """
                INSERT INTO fornecedores (nome, cnpj, contato, email, telefone, cidade_uf, observacoes, ativo)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING *
                """,
                (nome, payload.cnpj, payload.contato, payload.email, payload.telefone, payload.cidade_uf, payload.observacoes, payload.ativo),
            ).fetchone()
            conn.commit()
            return _row_to_dict(row)

        cur = conn.execute(
            """
            INSERT INTO fornecedores (nome, cnpj, contato, email, telefone, cidade_uf, observacoes, ativo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (nome, payload.cnpj, payload.contato, payload.email, payload.telefone, payload.cidade_uf, payload.observacoes, payload.ativo),
        )
        conn.commit()
        novo = conn.execute("SELECT * FROM fornecedores WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_dict(novo)
    finally:
        conn.close()


@app.post("/api/cotacoes/pdf/preview")
async def preview_cotacao_pdf(file: UploadFile = File(...)) -> Dict[str, Any]:
    nome = file.filename or "cotacao.pdf"
    conteudo = await file.read()
    if not conteudo:
        raise HTTPException(status_code=400, detail="Arquivo PDF vazio.")

    sha256 = hashlib.sha256(conteudo).hexdigest()
    extracao = extrair_texto_pdf_completo(conteudo)
    parseado = parsear_cotacao_texto(extracao.get("texto", ""))

    conn = _get_db()
    try:
        duplicada = conn.execute(
            "SELECT id, numero_proposta, fornecedor_nome, criado_em FROM cotacoes WHERE arquivo_hash = ?",
            (sha256,),
        ).fetchone()
        itens_enriquecidos = _enriquecer_itens_com_catalogo(conn, parseado.get("itens", []))
    finally:
        conn.close()

    return {
        "arquivo_nome": nome,
        "sha256": sha256,
        "duplicada_existente": _row_to_dict(duplicada) if duplicada else None,
        "metodo_extracao": extracao.get("metodo"),
        "ocr_usado": extracao.get("ocr_usado"),
        "cabecalho": parseado.get("cabecalho"),
        "itens": itens_enriquecidos,
        "valor_total_estimado": parseado.get("valor_total_estimado", 0.0),
        "texto_extraido": extracao.get("texto", ""),
    }


@app.post("/api/cotacoes/pdf/debug-texto")
def debug_texto_cotacao(payload: TextoDebugIn) -> Dict[str, Any]:
    if not (payload.texto or "").strip():
        raise HTTPException(status_code=400, detail="Informe o texto para simulação.")
    parseado = parsear_cotacao_texto(payload.texto)
    conn = _get_db()
    try:
        itens_enriquecidos = _enriquecer_itens_com_catalogo(conn, parseado.get("itens", []))
    finally:
        conn.close()
    return {
        "arquivo_nome": payload.nome_arquivo,
        "cabecalho": parseado.get("cabecalho"),
        "itens": itens_enriquecidos,
        "valor_total_estimado": parseado.get("valor_total_estimado", 0.0),
    }


def _resolver_material_na_importacao(conn: _DBConnectionWrapper, item: ItemImportacaoIn) -> Optional[int]:
    if item.material_id:
        row = conn.execute("SELECT id, descricao, categoria FROM materiais WHERE id = ?", (item.material_id,)).fetchone()
        if row:
            mat = _row_to_dict(row)
            ok, motivo = _sao_compativeis_tecnicamente(item.descricao, mat.get("descricao", ""), mat.get("categoria", ""))
            if not ok and not item.confirmado_revisao:
                raise HTTPException(
                    status_code=409,
                    detail=f"Item '{item.descricao}' bloqueado por incompatibilidade com material #{mat['id']} ({mat['descricao']}): {motivo}. Marque a confirmação de revisão para forçar.",
                )
            return int(mat["id"])

    if item.criar_material:
        desc = (item.descricao or "").strip()
        if not desc:
            return None
        grupo = _detectar_grupo_tecnico(desc) or ""
        if USE_POSTGRES:
            row = conn.execute(
                """
                INSERT INTO materiais (descricao, unidade, categoria, fabricante, modelo, dn, de, pn, ativo)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                RETURNING id
                """,
                (
                    desc, (item.unidade or "UN").upper(), grupo,
                    item.fabricante, item.modelo, item.dn, item.de, item.pn,
                ),
            ).fetchone()
            return int(_row_to_dict(row)["id"])
        cur = conn.execute(
            """
            INSERT INTO materiais (descricao, unidade, categoria, fabricante, modelo, dn, de, pn, ativo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                desc, (item.unidade or "UN").upper(), grupo,
                item.fabricante, item.modelo, item.dn, item.de, item.pn,
            ),
        )
        return int(cur.lastrowid)

    return None


@app.post("/api/cotacoes/importar-json")
def importar_cotacao_json(payload: ImportarCotacaoIn) -> Dict[str, Any]:
    if not payload.itens:
        raise HTTPException(status_code=400, detail="Nenhum item enviado para importação.")

    arquivo_hash = ""
    if payload.arquivo_base64:
        try:
            raw_bytes = base64.b64decode(payload.arquivo_base64, validate=False)
            arquivo_hash = hashlib.sha256(raw_bytes).hexdigest()
        except Exception:
            arquivo_hash = ""

    conn = _get_db()
    try:
        if arquivo_hash and not payload.permitir_duplicado:
            dup = conn.execute(
                "SELECT id, numero_proposta, fornecedor_nome FROM cotacoes WHERE arquivo_hash = ?",
                (arquivo_hash,),
            ).fetchone()
            if dup:
                d = _row_to_dict(dup)
                raise HTTPException(
                    status_code=409,
                    detail=f"Este arquivo já foi importado na cotação #{d['id']} ({d.get('fornecedor_nome') or 'Sem fornecedor'}). Envie permitir_duplicado=true se desejar importar novamente.",
                )

        # Resolve ou cria fornecedor se informado
        fornecedor_id = payload.fornecedor_id
        fornecedor_nome = (payload.fornecedor_nome or "").strip()
        if not fornecedor_id and fornecedor_nome:
            row_f = conn.execute(
                "SELECT id, nome FROM fornecedores WHERE LOWER(nome) = LOWER(?)",
                (fornecedor_nome,),
            ).fetchone()
            if row_f:
                f_dict = _row_to_dict(row_f)
                fornecedor_id = int(f_dict["id"])
                fornecedor_nome = f_dict["nome"]
            else:
                if USE_POSTGRES:
                    r_new = conn.execute(
                        "INSERT INTO fornecedores (nome, ativo) VALUES (?, 1) RETURNING id",
                        (fornecedor_nome,),
                    ).fetchone()
                    fornecedor_id = int(_row_to_dict(r_new)["id"])
                else:
                    c_new = conn.execute(
                        "INSERT INTO fornecedores (nome, ativo) VALUES (?, 1)",
                        (fornecedor_nome,),
                    )
                    fornecedor_id = int(c_new.lastrowid)

        itens_calculados: List[Tuple[ItemImportacaoIn, Optional[int], float, float]] = []
        total_cotacao = 0.0

        for idx, item in enumerate(payload.itens, start=1):
            desc = (item.descricao or "").strip()
            if not desc:
                raise HTTPException(status_code=400, detail=f"Item #{idx} está sem descrição.")

            qtd = float(item.quantidade or 0.0)
            if qtd <= 0:
                raise HTTPException(status_code=400, detail=f"Item '{desc}' possui quantidade inválida ({qtd}).")

            v_unit = float(item.valor_unitario or 0.0)
            v_tot = float(item.valor_total) if item.valor_total is not None else round(qtd * v_unit, 2)

            if v_unit <= 0 and v_tot > 0:
                v_unit = round(v_tot / qtd, 4)

            if v_tot <= 0 and v_unit > 0:
                v_tot = round(qtd * v_unit, 2)

            if v_tot <= 0 and not item.confirmado_revisao:
                raise HTTPException(
                    status_code=400,
                    detail=f"Item '{desc}' está sem valor financeiro válido. Marque confirmado_revisao=true se for bonificação/amostra.",
                )

            mat_id = _resolver_material_na_importacao(conn, item)
            itens_calculados.append((item, mat_id, round(v_unit, 4), round(v_tot, 2)))
            total_cotacao = round(total_cotacao + round(v_tot, 2), 2)

        data_cot = (payload.data_cotacao or "").strip() or datetime.now().strftime("%Y-%m-%d")

        if USE_POSTGRES:
            row_c = conn.execute(
                """
                INSERT INTO cotacoes (
                    numero_proposta, fornecedor_id, fornecedor_nome, data_cotacao,
                    validade, condicao_pagamento, prazo_entrega, frete, impostos,
                    observacoes, valor_total, arquivo_hash, arquivo_nome
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    payload.numero_proposta, fornecedor_id, fornecedor_nome, data_cot,
                    payload.validade, payload.condicao_pagamento, payload.prazo_entrega,
                    payload.frete, payload.impostos, payload.observacoes, total_cotacao,
                    arquivo_hash, payload.arquivo_nome,
                ),
            ).fetchone()
            cotacao_id = int(_row_to_dict(row_c)["id"])
        else:
            cur_c = conn.execute(
                """
                INSERT INTO cotacoes (
                    numero_proposta, fornecedor_id, fornecedor_nome, data_cotacao,
                    validade, condicao_pagamento, prazo_entrega, frete, impostos,
                    observacoes, valor_total, arquivo_hash, arquivo_nome
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.numero_proposta, fornecedor_id, fornecedor_nome, data_cot,
                    payload.validade, payload.condicao_pagamento, payload.prazo_entrega,
                    payload.frete, payload.impostos, payload.observacoes, total_cotacao,
                    arquivo_hash, payload.arquivo_nome,
                ),
            )
            cotacao_id = int(cur_c.lastrowid)

        for idx, (item, mat_id, v_unit, v_tot) in enumerate(itens_calculados, start=1):
            seq = item.item_seq or idx
            conn.execute(
                """
                INSERT INTO cotacao_itens (
                    cotacao_id, material_id, item_seq, codigo_fornecedor, tag,
                    descricao, fabricante, modelo, dn, de, pn, unidade,
                    quantidade, valor_unitario, valor_total, impostos, frete,
                    prazo_entrega, observacoes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cotacao_id, mat_id, seq, item.codigo_fornecedor, item.tag,
                    item.descricao.strip(), item.fabricante, item.modelo, item.dn,
                    item.de, item.pn, (item.unidade or "UN").upper(),
                    float(item.quantidade), v_unit, v_tot,
                    item.impostos or payload.impostos,
                    item.frete or payload.frete,
                    item.prazo_entrega or payload.prazo_entrega,
                    item.observacoes,
                ),
            )

        if payload.arquivo_base64 and payload.arquivo_nome:
            raw_b = base64.b64decode(payload.arquivo_base64, validate=False)
            conn.execute(
                """
                INSERT INTO anexos (cotacao_id, nome_arquivo, mime_type, tamanho_bytes, sha256, conteudo_base64)
                VALUES (?, ?, 'application/pdf', ?, ?, ?)
                """,
                (cotacao_id, payload.arquivo_nome, len(raw_b), arquivo_hash, payload.arquivo_base64),
            )

        conn.commit()
        return {
            "status": "ok",
            "cotacao_id": cotacao_id,
            "valor_total": total_cotacao,
            "itens_importados": len(itens_calculados),
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao importar cotação: {exc}")
    finally:
        conn.close()


@app.get("/api/cotacoes")
def listar_cotacoes() -> List[Dict[str, Any]]:
    conn = _get_db()
    try:
        rows = conn.execute("SELECT * FROM cotacoes ORDER BY id DESC").fetchall()
        cotacoes = _rows_to_list(rows)
        for c in cotacoes:
            itens_rows = conn.execute(
                "SELECT * FROM cotacao_itens WHERE cotacao_id = ? ORDER BY item_seq ASC, id ASC",
                (c["id"],),
            ).fetchall()
            c["itens"] = _rows_to_list(itens_rows)
        return cotacoes
    finally:
        conn.close()


@app.get("/api/cotacoes/{cotacao_id}")
def obter_cotacao(cotacao_id: int) -> Dict[str, Any]:
    conn = _get_db()
    try:
        row = conn.execute("SELECT * FROM cotacoes WHERE id = ?", (cotacao_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cotação não encontrada.")
        cot = _row_to_dict(row)
        itens = conn.execute(
            "SELECT * FROM cotacao_itens WHERE cotacao_id = ? ORDER BY item_seq ASC, id ASC",
            (cotacao_id,),
        ).fetchall()
        cot["itens"] = _rows_to_list(itens)
        return cot
    finally:
        conn.close()


@app.get("/api/cotacoes/{cotacao_id}/anexos")
def listar_anexos_cotacao(cotacao_id: int) -> List[Dict[str, Any]]:
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT id, cotacao_id, nome_arquivo, mime_type, tamanho_bytes, sha256, criado_em FROM anexos WHERE cotacao_id = ? ORDER BY id DESC",
            (cotacao_id,),
        ).fetchall()
        return _rows_to_list(rows)
    finally:
        conn.close()


@app.get("/api/anexos/{anexo_id}/download")
def baixar_anexo(anexo_id: int) -> Dict[str, Any]:
    conn = _get_db()
    try:
        row = conn.execute("SELECT * FROM anexos WHERE id = ?", (anexo_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Anexo não encontrado.")
        return _row_to_dict(row)
    finally:
        conn.close()