import hashlib
import io
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    import psycopg2
except ImportError:
    psycopg2 = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    import pypdfium2 as pdfium
    from PIL import Image
    import pytesseract
except ImportError:
    pdfium = None
    Image = None
    pytesseract = None

BASE_DIR = Path(__file__).resolve().parent
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
SQLITE_PATH = os.getenv("SQLITE_PATH", str(BASE_DIR / "central.db")).strip()
IS_POSTGRES = bool(DATABASE_URL)

app = FastAPI(title="Central de Cotações API", version="2.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _normalize_pg_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def _get_conn():
    if IS_POSTGRES:
        if psycopg2 is None:
            raise RuntimeError("psycopg2 não instalado para ligação PostgreSQL.")
        return psycopg2.connect(_normalize_pg_url(DATABASE_URL))
    conn = sqlite3.connect(SQLITE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _sql(query: str) -> str:
    if IS_POSTGRES:
        return query.replace("?", "%s")
    return query


def _rows_to_dicts(cursor, rows: List[Any]) -> List[Dict[str, Any]]:
    if not rows:
        return []
    if not IS_POSTGRES:
        return [dict(r) for r in rows]
    cols = [desc[0] for desc in cursor.description]
    return [dict(zip(cols, r)) for r in rows]


def _row_id(row: Any) -> Any:
    if row is None:
        return None
    if IS_POSTGRES:
        return row[0]
    return row["id"]


def _init_db() -> None:
    conn = _get_conn()
    try:
        cur = conn.cursor()
        if IS_POSTGRES:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS materiais (
                    id SERIAL PRIMARY KEY,
                    codigo TEXT,
                    nome TEXT NOT NULL,
                    unidade TEXT DEFAULT 'UN',
                    grupo_tecnico TEXT,
                    especificacao TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id SERIAL PRIMARY KEY,
                    nome TEXT NOT NULL,
                    cnpj TEXT,
                    email TEXT,
                    telefone TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS material_fornecedor_vinculos (
                    id SERIAL PRIMARY KEY,
                    material_id INTEGER NOT NULL,
                    fornecedor_id INTEGER NOT NULL,
                    tipo_relacao TEXT,
                    fabricante_ofertado TEXT,
                    data_interacao TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cotacoes (
                    id SERIAL PRIMARY KEY,
                    numero TEXT,
                    fornecedor_id INTEGER,
                    fornecedor_nome TEXT,
                    data_emissao TEXT,
                    status TEXT DEFAULT 'Importada',
                    observacoes TEXT,
                    valor_total DOUBLE PRECISION DEFAULT 0,
                    hash_arquivo TEXT,
                    nome_arquivo TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cotacao_itens (
                    id SERIAL PRIMARY KEY,
                    cotacao_id INTEGER NOT NULL,
                    material_id INTEGER,
                    descricao TEXT NOT NULL,
                    fabricante TEXT,
                    modelo TEXT,
                    tag TEXT,
                    dn TEXT,
                    de TEXT,
                    pn TEXT,
                    quantidade DOUBLE PRECISION DEFAULT 1,
                    unidade TEXT DEFAULT 'UN',
                    valor_unitario DOUBLE PRECISION DEFAULT 0,
                    valor_total DOUBLE PRECISION DEFAULT 0,
                    grupo_tecnico TEXT
                )
                """
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS materiais (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    codigo TEXT,
                    nome TEXT NOT NULL,
                    unidade TEXT DEFAULT 'UN',
                    grupo_tecnico TEXT,
                    especificacao TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    cnpj TEXT,
                    email TEXT,
                    telefone TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS material_fornecedor_vinculos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    material_id INTEGER NOT NULL,
                    fornecedor_id INTEGER NOT NULL,
                    tipo_relacao TEXT,
                    fabricante_ofertado TEXT,
                    data_interacao TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cotacoes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    numero TEXT,
                    fornecedor_id INTEGER,
                    fornecedor_nome TEXT,
                    data_emissao TEXT,
                    status TEXT DEFAULT 'Importada',
                    observacoes TEXT,
                    valor_total REAL DEFAULT 0,
                    hash_arquivo TEXT,
                    nome_arquivo TEXT,
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cotacao_itens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cotacao_id INTEGER NOT NULL,
                    material_id INTEGER,
                    descricao TEXT NOT NULL,
                    fabricante TEXT,
                    modelo TEXT,
                    tag TEXT,
                    dn TEXT,
                    de TEXT,
                    pn TEXT,
                    quantidade REAL DEFAULT 1,
                    unidade TEXT DEFAULT 'UN',
                    valor_unitario REAL DEFAULT 0,
                    valor_total REAL DEFAULT 0,
                    grupo_tecnico TEXT
                )
                """
            )

        migrations = [
            "ALTER TABLE materiais ADD COLUMN grupo_tecnico TEXT",
            "ALTER TABLE materiais ADD COLUMN especificacao TEXT",
            "ALTER TABLE cotacoes ADD COLUMN hash_arquivo TEXT",
            "ALTER TABLE cotacoes ADD COLUMN nome_arquivo TEXT",
            "ALTER TABLE cotacao_itens ADD COLUMN de TEXT",
            "ALTER TABLE cotacao_itens ADD COLUMN grupo_tecnico TEXT",
        ]
        for stmt in migrations:
            try:
                cur.execute(stmt)
            except Exception:
                if IS_POSTGRES:
                    conn.rollback()

        conn.commit()
    finally:
        conn.close()


_init_db()


class MaterialIn(BaseModel):
    codigo: Optional[str] = None
    nome: str
    unidade: str = "UN"
    grupo_tecnico: Optional[str] = None
    especificacao: Optional[str] = None


class FornecedorIn(BaseModel):
    nome: str
    cnpj: Optional[str] = None
    email: Optional[str] = None
    telefone: Optional[str] = None


class VinculoIn(BaseModel):
    material_id: int
    fornecedor_id: int
    tipo_relacao: Optional[str] = None
    fabricante_ofertado: Optional[str] = None
    data_interacao: Optional[str] = None


class CabecalhoCotacao(BaseModel):
    fornecedor: Optional[str] = ""
    numero: Optional[str] = ""
    data_emissao: Optional[str] = ""
    observacoes: Optional[str] = ""


class ItemImportacao(BaseModel):
    material_id: Optional[int] = None
    criar_novo_material: bool = False
    aprovado_revisado: bool = False
    descricao: str
    fabricante: Optional[str] = None
    modelo: Optional[str] = None
    tag: Optional[str] = None
    dn: Optional[str] = None
    de: Optional[str] = None
    pn: Optional[str] = None
    quantidade: float = 1.0
    unidade: str = "UN"
    valor_unitario: float = 0.0
    valor_total: float = 0.0
    grupo_tecnico: Optional[str] = None


class ImportarCotacaoJsonIn(BaseModel):
    cabecalho: CabecalhoCotacao = Field(default_factory=CabecalhoCotacao)
    hash_arquivo: Optional[str] = None
    nome_arquivo: Optional[str] = None
    permitir_duplicado: bool = False
    itens: List[ItemImportacao] = Field(default_factory=list)


def classificar_grupo_tecnico(texto: str) -> Optional[str]:
    t = (texto or "").lower()
    if any(
        k in t
        for k in [
            "vazao",
            "vazão",
            "hidrometro",
            "hidrômetro",
            "eletromagnetico",
            "eletromagnético",
            "ultrassonico",
            "ultrassônico",
            "pressao",
            "pressão",
            "transmissor",
            "manometro",
            "manômetro",
            "sensor",
            "piezometro",
            "piezômetro",
            "inclinometro",
            "inclinômetro",
            "instrumentacao",
            "instrumentação",
            "nivel",
            "nível",
        ]
    ):
        return "medicao_vazao_instrumentacao"

    if any(
        k in t
        for k in [
            "tubo",
            "conexao",
            "conexão",
            "flange",
            "valvula",
            "válvula",
            "curva",
            "joelho",
            "luva",
            "registro",
            "pvc",
            "pead",
            "aco carbono",
            "aço carbono",
            "ferro fundido",
            "dn ",
            "pn ",
            "hidraulica",
            "hidráulica",
        ]
    ):
        return "tubos_conexoes_hidraulica"

    if any(
        k in t
        for k in [
            "cabo",
            "disjuntor",
            "contator",
            "painel",
            "clp",
            "ihm",
            "rele",
            "relé",
            "transformador",
            "inversor",
            "comando",
            "automacao",
            "automação",
            "eletrica",
            "elétrica",
            "borne",
        ]
    ):
        return "eletrica_automacao"

    return None


def extrair_especificacoes_tecnicas(desc: str) -> Dict[str, Optional[str]]:
    texto = desc or ""
    dn_match = re.search(r"\bDN\s*[-:]?\s*(\d{2,4})\b", texto, re.IGNORECASE)
    de_match = re.search(r"\bDE\s*[-:]?\s*(\d{2,4}(?:[.,]\d+)?)\b", texto, re.IGNORECASE)
    pn_match = re.search(r"\bPN\s*[-:]?\s*(\d{1,3})\b", texto, re.IGNORECASE)
    tag_match = re.search(r"\bTAG\s*[-:]?\s*([A-Z0-9_-]{2,20})\b", texto, re.IGNORECASE)
    fab_match = re.search(
        r"\b(?:FAB(?:RICANTE)?|MARCA)\s*[:\-]\s*([A-Za-z0-9À-ÿ &.-]{2,35})",
        texto,
        re.IGNORECASE,
    )
    mod_match = re.search(
        r"\b(?:MOD(?:ELO)?|REF(?:ERENCIA|ERÊNCIA)?)\s*[:\-]\s*([A-Za-z0-9À-ÿ/._-]{2,35})",
        texto,
        re.IGNORECASE,
    )

    return {
        "fabricante": fab_match.group(1).strip() if fab_match else None,
        "modelo": mod_match.group(1).strip() if mod_match else None,
        "tag": tag_match.group(1).strip().upper() if tag_match else None,
        "dn": dn_match.group(1).strip() if dn_match else None,
        "de": de_match.group(1).replace(",", ".").strip() if de_match else None,
        "pn": pn_match.group(1).strip() if pn_match else None,
    }


def _parse_float_br(raw: str) -> float:
    s = (raw or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def extrair_texto_pdf(pdf_bytes: bytes) -> Tuple[str, str]:
    textos: List[str] = []
    metodo = "pypdf"

    if PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            for page in reader.pages:
                t = page.extract_text() or ""
                if t.strip():
                    textos.append(t)
        except Exception:
            pass

    texto_nativo = "\n".join(textos).strip()

    if len(texto_nativo) < 40 and pdfium is not None and Image is not None and pytesseract is not None:
        try:
            ocr_paginas: List[str] = []
            doc = pdfium.PdfDocument(pdf_bytes)
            for i in range(len(doc)):
                page = doc[i]
                bitmap = page.render(scale=2.0)
                pil_img = bitmap.to_pil()
                ocr_txt = pytesseract.image_to_string(pil_img, lang="por+eng") or ""
                if ocr_txt.strip():
                    ocr_paginas.append(ocr_txt)
            if ocr_paginas:
                texto_nativo = "\n".join(ocr_paginas).strip()
                metodo = "ocr"
        except Exception:
            pass

    if pdfplumber is not None:
        try:
            linhas_tab: List[str] = []
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                for page in pdf.pages:
                    for tabela in page.extract_tables() or []:
                        for row in tabela:
                            limpos = [re.sub(r"\s+", " ", (c or "")).strip() for c in row if (c or "").strip()]
                            if limpos:
                                linhas_tab.append(" | ".join(limpos))
            if linhas_tab:
                texto_nativo = f"{texto_nativo}\n\n[TABELAS]\n" + "\n".join(linhas_tab)
                metodo = f"{metodo}+pdfplumber"
        except Exception:
            pass

    return texto_nativo.strip(), metodo


_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,4})|\d+(?:[.,]\d{1,4})?)(?![A-Za-z0-9])"
)
_UNID_RE = re.compile(
    r"\b(UN|UND|PC|PÇ|KG|G|M|M2|M3|CJ|JG|CX|LT|L|BAR|VB|BR|RL|ROLO|TON|T)\b",
    re.IGNORECASE,
)


def parsear_cotacao_texto(texto: str) -> Dict[str, Any]:
    linhas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto or "").splitlines() if ln.strip()]

    fornecedor = ""
    numero = ""
    data_emissao = ""

    for ln in linhas[:25]:
        if not numero:
            m_num = re.search(
                r"(?:COT(?:A[ÇC][AÃ]O)?|PROPOSTA|OR[ÇC]AMENTO|PEDIDO)\s*(?:N[º°o.]?|#|:)?\s*([A-Z0-9./_-]{2,25})",
                ln,
                re.IGNORECASE,
            )
            if m_num:
                numero = m_num.group(1).strip()

        if not data_emissao:
            m_dt = re.search(r"\b(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b", ln)
            if m_dt:
                data_emissao = m_dt.group(1).strip()

        if not fornecedor:
            m_forn = re.search(
                r"(?:FORNECEDOR|EMPRESA|RAZ[AÃ]O\s+SOCIAL|PROPONENTE)\s*[:\-]\s*(.+)",
                ln,
                re.IGNORECASE,
            )
            if m_forn:
                fornecedor = m_forn.group(1).strip()[:120]

    itens: List[Dict[str, Any]] = []
    ignorar_palavras = (
        "subtotal",
        "total geral",
        "valor total",
        "condicoes de pagamento",
        "condições de pagamento",
        "prazo de entrega",
        "validade da proposta",
        "observacoes",
        "observações",
        "frete",
        "impostos",
        "icms",
        "ipi",
        "[tabelas]",
    )

    for ln in linhas:
        low = ln.lower()
        if any(p in low for p in ignorar_palavras):
            continue

        nums = [_parse_float_br(m.group(1)) for m in _NUM_RE.finditer(ln)]
        if len(nums) < 2:
            continue

        unidade = "UN"
        m_un = _UNID_RE.search(ln)
        if m_un:
            unidade = m_un.group(1).upper()
            if unidade == "PÇ":
                unidade = "PC"
            elif unidade == "UND":
                unidade = "UN"

        qtd = nums[0] if nums[0] > 0 else 1.0
        v_unit = max(0.0, nums[-2])
        v_total = max(0.0, nums[-1])

        if qtd > 0 and v_unit > 0 and v_total > 0 and abs((qtd * v_unit) - v_total) > max(0.05, 0.02 * v_total):
            if len(nums) >= 3 and nums[-3] > 0 and abs((nums[-3] * nums[-2]) - v_total) <= max(0.05, 0.02 * v_total):
                qtd = nums[-3]
                v_unit = max(0.0, nums[-2])
        elif v_total == 0 and v_unit > 0:
            v_total = round(qtd * v_unit, 4)
        elif v_unit == 0 and v_total > 0 and qtd > 0:
            v_unit = round(v_total / qtd, 4)

        desc_limpa = _NUM_RE.sub(" ", ln)
        desc_limpa = re.sub(r"\bR\$\s*", " ", desc_limpa, flags=re.IGNORECASE)
        desc_limpa = re.sub(r"\s*\|\s*", " ", desc_limpa)
        desc_limpa = re.sub(r"\s+", " ", desc_limpa).strip(" -|;:")

        if len(desc_limpa) < 4:
            continue

        specs = extrair_especificacoes_tecnicas(desc_limpa)
        grupo = classificar_grupo_tecnico(desc_limpa)

        itens.append(
            {
                "descricao": desc_limpa,
                "fabricante": specs["fabricante"],
                "modelo": specs["modelo"],
                "tag": specs["tag"],
                "dn": specs["dn"],
                "de": specs["de"],
                "pn": specs["pn"],
                "quantidade": qtd,
                "unidade": unidade,
                "valor_unitario": v_unit,
                "valor_total": v_total,
                "grupo_tecnico": grupo,
                "material_id": None,
                "criar_novo_material": False,
                "aprovado_revisado": False,
                "bloqueio_tecnico": False,
                "alerta": v_total <= 0 and v_unit <= 0,
            }
        )

    return {
        "cabecalho": {
            "fornecedor": fornecedor,
            "numero": numero,
            "data_emissao": data_emissao,
            "observacoes": "",
        },
        "itens": itens,
    }


def _enriquecer_sugestoes_materiais(itens: List[Dict[str, Any]], materiais: List[Dict[str, Any]]) -> None:
    for item in itens:
        desc_low = (item.get("descricao") or "").lower()
        grupo_item = item.get("grupo_tecnico") or classificar_grupo_tecnico(desc_low)
        item["grupo_tecnico"] = grupo_item

        palavras_item = set(re.findall(r"[a-z0-9]{3,}", desc_low))
        if not palavras_item:
            item["material_id"] = None
            item["bloqueio_tecnico"] = False
            continue

        melhor_id = None
        melhor_score = 0.0
        grupo_incompativel = False

        for m in materiais:
            nome_m = (m.get("nome") or "").lower()
            spec_m = (m.get("especificacao") or "").lower()
            alvo = f"{nome_m} {spec_m}".strip()
            grupo_m = m.get("grupo_tecnico") or classificar_grupo_tecnico(alvo)

            matches = sum(1 for p in palavras_item if p in alvo)
            score = matches / len(palavras_item)

            if grupo_item and grupo_m and grupo_item != grupo_m and score >= 0.35:
                grupo_incompativel = True
                continue

            if score > melhor_score and score >= 0.45:
                melhor_score = score
                melhor_id = m.get("id")

        item["material_id"] = melhor_id
        item["bloqueio_tecnico"] = grupo_incompativel and melhor_id is None
        item["alerta"] = bool(
            item.get("alerta")
            or (float(item.get("valor_total") or 0.0) <= 0 and float(item.get("valor_unitario") or 0.0) <= 0)
            or item["bloqueio_tecnico"]
        )


def _verificar_duplicidade(
    conn,
    hash_arquivo: Optional[str],
    numero: Optional[str],
    fornecedor: Optional[str],
) -> Tuple[bool, Optional[str]]:
    cur = conn.cursor()
    if hash_arquivo:
        cur.execute(
            _sql("SELECT id, numero, fornecedor_nome FROM cotacoes WHERE hash_arquivo = ? LIMIT 1"),
            (hash_arquivo,),
        )
        rows = _rows_to_dicts(cur, cur.fetchall())
        if rows:
            r = rows[0]
            return True, f"Ficheiro já importado na cotação #{r['id']} ({r.get('numero') or 'sem número'})."

    if numero and fornecedor:
        cur.execute(
            _sql(
                """
                SELECT id, numero, fornecedor_nome
                FROM cotacoes
                WHERE LOWER(TRIM(numero)) = LOWER(TRIM(?))
                  AND LOWER(TRIM(fornecedor_nome)) = LOWER(TRIM(?))
                LIMIT 1
                """
            ),
            (numero, fornecedor),
        )
        rows = _rows_to_dicts(cur, cur.fetchall())
        if rows:
            r = rows[0]
            return True, f"Já existe cotação de '{r.get('fornecedor_nome')}' com número '{r.get('numero')}' (ID #{r['id']})."

    return False, None


@app.get("/api/materiais")
def listar_materiais(q: Optional[str] = None):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        if q and q.strip():
            like = f"%{q.strip()}%"
            op = "ILIKE" if IS_POSTGRES else "LIKE"
            cur.execute(
                _sql(
                    f"""
                    SELECT * FROM materiais
                    WHERE codigo {op} ? OR nome {op} ? OR especificacao {op} ?
                    ORDER BY id DESC
                    """
                ),
                (like, like, like),
            )
        else:
            cur.execute("SELECT * FROM materiais ORDER BY id DESC")
        return _rows_to_dicts(cur, cur.fetchall())
    finally:
        conn.close()


@app.post("/api/materiais")
def criar_material(payload: MaterialIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        grupo = payload.grupo_tecnico or classificar_grupo_tecnico(f"{payload.nome} {payload.especificacao or ''}")
        agora = _now_iso()
        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    INSERT INTO materiais (codigo, nome, unidade, grupo_tecnico, especificacao, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?)
                    RETURNING *
                    """
                ),
                (payload.codigo, payload.nome, payload.unidade or "UN", grupo, payload.especificacao, agora),
            )
            row = cur.fetchone()
            conn.commit()
            return _rows_to_dicts(cur, [row])[0]

        cur.execute(
            _sql(
                """
                INSERT INTO materiais (codigo, nome, unidade, grupo_tecnico, especificacao, criado_em)
                VALUES (?, ?, ?, ?, ?, ?)
                """
            ),
            (payload.codigo, payload.nome, payload.unidade or "UN", grupo, payload.especificacao, agora),
        )
        novo_id = cur.lastrowid
        conn.commit()
        cur.execute("SELECT * FROM materiais WHERE id = ?", (novo_id,))
        return dict(cur.fetchone())
    finally:
        conn.close()


@app.put("/api/materiais/{material_id}")
def atualizar_material(material_id: int, payload: MaterialIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("SELECT id FROM materiais WHERE id = ?"), (material_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Material não encontrado.")

        grupo = payload.grupo_tecnico or classificar_grupo_tecnico(f"{payload.nome} {payload.especificacao or ''}")
        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    UPDATE materiais
                    SET codigo = ?, nome = ?, unidade = ?, grupo_tecnico = ?, especificacao = ?
                    WHERE id = ?
                    RETURNING *
                    """
                ),
                (payload.codigo, payload.nome, payload.unidade or "UN", grupo, payload.especificacao, material_id),
            )
            row = cur.fetchone()
            conn.commit()
            return _rows_to_dicts(cur, [row])[0]

        cur.execute(
            _sql(
                """
                UPDATE materiais
                SET codigo = ?, nome = ?, unidade = ?, grupo_tecnico = ?, especificacao = ?
                WHERE id = ?
                """
            ),
            (payload.codigo, payload.nome, payload.unidade or "UN", grupo, payload.especificacao, material_id),
        )
        conn.commit()
        cur.execute("SELECT * FROM materiais WHERE id = ?", (material_id,))
        return dict(cur.fetchone())
    finally:
        conn.close()


@app.post("/api/gestao/materiais/importar-base-json")
async def importar_base_json(request: Request, payload: Optional[Dict[str, Any]] = Body(default=None)):
    body = payload
    if body is None:
        try:
            body = await request.json()
        except Exception:
            body = {}

    if isinstance(body, list):
        itens_raw = body
        atualizar_existentes = False
    elif isinstance(body, dict):
        itens_raw = (
            body.get("itens")
            or body.get("items")
            or body.get("dados")
            or body.get("registros")
            or body.get("linhas")
            or body.get("materiais")
            or []
        )
        atualizar_existentes = bool(
            body.get("atualizar_existentes")
            or body.get("atualizar")
            or body.get("overwrite")
            or False
        )
    else:
        itens_raw = []
        atualizar_existentes = False

    if not itens_raw or not isinstance(itens_raw, list):
        raise HTTPException(
            status_code=400,
            detail=f"Payload inválido para importar base. Chaves recebidas: {list(body.keys()) if isinstance(body, dict) else type(body).__name__}",
        )

    conn = _get_conn()
    try:
        cur = conn.cursor()
        agora = _now_iso()
        inseridos = 0
        atualizados = 0

        for item in itens_raw:
            if not isinstance(item, dict):
                continue

            nome_final = str(
                item.get("nome")
                or item.get("descricao")
                or item.get("descrição")
                or item.get("material")
                or item.get("item")
                or ""
            ).strip()
            if not nome_final:
                continue

            codigo_final = (
                str(
                    item.get("codigo")
                    or item.get("código")
                    or item.get("cod")
                    or item.get("id")
                    or ""
                ).strip()
                or None
            )
            unidade_final = str(item.get("unidade") or item.get("unid") or item.get("un") or "UN").strip() or "UN"
            spec_final = (
                str(
                    item.get("especificacao")
                    or item.get("especificação")
                    or item.get("specs")
                    or item.get("detalhes")
                    or ""
                ).strip()
                or None
            )
            grupo_final = (
                str(item.get("grupo_tecnico") or item.get("grupo") or item.get("categoria") or "").strip()
                or classificar_grupo_tecnico(f"{nome_final} {spec_final or ''}")
            )

            existente = None
            if codigo_final:
                cur.execute(
                    _sql("SELECT id FROM materiais WHERE UPPER(TRIM(codigo)) = UPPER(TRIM(?)) LIMIT 1"),
                    (codigo_final,),
                )
                row = cur.fetchone()
                if row:
                    existente = _row_id(row)

            if not existente:
                cur.execute(
                    _sql("SELECT id FROM materiais WHERE LOWER(TRIM(nome)) = LOWER(TRIM(?)) LIMIT 1"),
                    (nome_final,),
                )
                row = cur.fetchone()
                if row:
                    existente = _row_id(row)

            if existente:
                if atualizar_existentes:
                    cur.execute(
                        _sql(
                            """
                            UPDATE materiais
                            SET nome = ?, unidade = ?, grupo_tecnico = ?, especificacao = ?
                            WHERE id = ?
                            """
                        ),
                        (nome_final, unidade_final, grupo_final, spec_final, existente),
                    )
                    atualizados += 1
            else:
                cur.execute(
                    _sql(
                        """
                        INSERT INTO materiais (codigo, nome, unidade, grupo_tecnico, especificacao, criado_em)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """
                    ),
                    (codigo_final, nome_final, unidade_final, grupo_final, spec_final, agora),
                )
                inseridos += 1

        conn.commit()
        return {
            "ok": True,
            "inseridos": inseridos,
            "atualizados": atualizados,
            "total_processados": inseridos + atualizados,
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao importar base de itens: {exc}") from exc
    finally:
        conn.close()


@app.delete("/api/materiais/{material_id}")
def excluir_material(material_id: int):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM material_fornecedor_vinculos WHERE material_id = ?"), (material_id,))
        cur.execute(_sql("DELETE FROM materiais WHERE id = ?"), (material_id,))
        conn.commit()
        return {"ok": True, "id": material_id}
    finally:
        conn.close()


@app.get("/api/fornecedores")
def listar_fornecedores(q: Optional[str] = None):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        if q and q.strip():
            like = f"%{q.strip()}%"
            op = "ILIKE" if IS_POSTGRES else "LIKE"
            cur.execute(
                _sql(
                    f"""
                    SELECT * FROM fornecedores
                    WHERE nome {op} ? OR cnpj {op} ? OR email {op} ?
                    ORDER BY id DESC
                    """
                ),
                (like, like, like),
            )
        else:
            cur.execute("SELECT * FROM fornecedores ORDER BY id DESC")
        return _rows_to_dicts(cur, cur.fetchall())
    finally:
        conn.close()


@app.post("/api/fornecedores")
def criar_fornecedor(payload: FornecedorIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        agora = _now_iso()
        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    INSERT INTO fornecedores (nome, cnpj, email, telefone, criado_em)
                    VALUES (?, ?, ?, ?, ?)
                    RETURNING *
                    """
                ),
                (payload.nome, payload.cnpj, payload.email, payload.telefone, agora),
            )
            row = cur.fetchone()
            conn.commit()
            return _rows_to_dicts(cur, [row])[0]

        cur.execute(
            _sql(
                """
                INSERT INTO fornecedores (nome, cnpj, email, telefone, criado_em)
                VALUES (?, ?, ?, ?, ?)
                """
            ),
            (payload.nome, payload.cnpj, payload.email, payload.telefone, agora),
        )
        novo_id = cur.lastrowid
        conn.commit()
        cur.execute("SELECT * FROM fornecedores WHERE id = ?", (novo_id,))
        return dict(cur.fetchone())
    finally:
        conn.close()


@app.put("/api/fornecedores/{fornecedor_id}")
def atualizar_fornecedor(fornecedor_id: int, payload: FornecedorIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("SELECT id FROM fornecedores WHERE id = ?"), (fornecedor_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")

        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    UPDATE fornecedores
                    SET nome = ?, cnpj = ?, email = ?, telefone = ?
                    WHERE id = ?
                    RETURNING *
                    """
                ),
                (payload.nome, payload.cnpj, payload.email, payload.telefone, fornecedor_id),
            )
            row = cur.fetchone()
            conn.commit()
            return _rows_to_dicts(cur, [row])[0]

        cur.execute(
            _sql(
                """
                UPDATE fornecedores
                SET nome = ?, cnpj = ?, email = ?, telefone = ?
                WHERE id = ?
                """
            ),
            (payload.nome, payload.cnpj, payload.email, payload.telefone, fornecedor_id),
        )
        conn.commit()
        cur.execute("SELECT * FROM fornecedores WHERE id = ?", (fornecedor_id,))
        return dict(cur.fetchone())
    finally:
        conn.close()


@app.delete("/api/fornecedores/{fornecedor_id}")
def excluir_fornecedor(fornecedor_id: int):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM material_fornecedor_vinculos WHERE fornecedor_id = ?"), (fornecedor_id,))
        cur.execute(_sql("DELETE FROM fornecedores WHERE id = ?"), (fornecedor_id,))
        conn.commit()
        return {"ok": True, "id": fornecedor_id}
    finally:
        conn.close()


@app.get("/api/vinculos")
def listar_vinculos():
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT
                v.id,
                v.material_id,
                v.fornecedor_id,
                v.tipo_relacao,
                v.fabricante_ofertado,
                v.data_interacao,
                v.criado_em,
                m.codigo AS material_codigo,
                m.nome AS material_nome,
                f.nome AS fornecedor_nome
            FROM material_fornecedor_vinculos v
            LEFT JOIN materiais m ON m.id = v.material_id
            LEFT JOIN fornecedores f ON f.id = v.fornecedor_id
            ORDER BY v.id DESC
            """
        )
        return _rows_to_dicts(cur, cur.fetchall())
    finally:
        conn.close()


@app.post("/api/vinculos")
def criar_vinculo(payload: VinculoIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        agora = _now_iso()
        data_int = (payload.data_interacao or "").strip() or _today_str()
        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    INSERT INTO material_fornecedor_vinculos
                        (material_id, fornecedor_id, tipo_relacao, fabricante_ofertado, data_interacao, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """
                ),
                (
                    payload.material_id,
                    payload.fornecedor_id,
                    payload.tipo_relacao,
                    payload.fabricante_ofertado,
                    data_int,
                    agora,
                ),
            )
            novo_id = cur.fetchone()[0]
        else:
            cur.execute(
                _sql(
                    """
                    INSERT INTO material_fornecedor_vinculos
                        (material_id, fornecedor_id, tipo_relacao, fabricante_ofertado, data_interacao, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """
                ),
                (
                    payload.material_id,
                    payload.fornecedor_id,
                    payload.tipo_relacao,
                    payload.fabricante_ofertado,
                    data_int,
                    agora,
                ),
            )
            novo_id = cur.lastrowid

        conn.commit()
        cur.execute(
            _sql(
                """
                SELECT
                    v.id,
                    v.material_id,
                    v.fornecedor_id,
                    v.tipo_relacao,
                    v.fabricante_ofertado,
                    v.data_interacao,
                    v.criado_em,
                    m.codigo AS material_codigo,
                    m.nome AS material_nome,
                    f.nome AS fornecedor_nome
                FROM material_fornecedor_vinculos v
                LEFT JOIN materiais m ON m.id = v.material_id
                LEFT JOIN fornecedores f ON f.id = v.fornecedor_id
                WHERE v.id = ?
                """
            ),
            (novo_id,),
        )
        rows = _rows_to_dicts(cur, cur.fetchall())
        return rows[0] if rows else {"ok": True, "id": novo_id}
    finally:
        conn.close()


@app.delete("/api/vinculos/{vinculo_id}")
def excluir_vinculo(vinculo_id: int):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM material_fornecedor_vinculos WHERE id = ?"), (vinculo_id,))
        conn.commit()
        return {"ok": True, "id": vinculo_id}
    finally:
        conn.close()


@app.get("/api/cotacoes")
def listar_cotacoes():
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM cotacoes ORDER BY id DESC")
        return _rows_to_dicts(cur, cur.fetchall())
    finally:
        conn.close()


@app.get("/api/cotacoes/{cotacao_id}")
def obter_cotacao_detalhe(cotacao_id: int):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("SELECT * FROM cotacoes WHERE id = ?"), (cotacao_id,))
        cot_rows = _rows_to_dicts(cur, cur.fetchall())
        if not cot_rows:
            raise HTTPException(status_code=404, detail="Cotação não encontrada.")

        cur.execute(
            _sql("SELECT * FROM cotacao_itens WHERE cotacao_id = ? ORDER BY id ASC"),
            (cotacao_id,),
        )
        itens_rows = _rows_to_dicts(cur, cur.fetchall())
        return {
            "cotacao": cot_rows[0],
            "itens": itens_rows,
        }
    finally:
        conn.close()


@app.delete("/api/cotacoes/{cotacao_id}")
def excluir_cotacao(cotacao_id: int):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM cotacao_itens WHERE cotacao_id = ?"), (cotacao_id,))
        cur.execute(_sql("DELETE FROM cotacoes WHERE id = ?"), (cotacao_id,))
        conn.commit()
        return {"ok": True, "id": cotacao_id}
    finally:
        conn.close()


@app.get("/api/comparativo")
def comparar_cotacoes(material_id: Optional[int] = None, q: Optional[str] = None):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        if material_id is not None:
            cur.execute(
                _sql(
                    """
                    SELECT
                        ci.*,
                        c.numero AS cotacao_numero,
                        c.fornecedor_nome,
                        c.data_emissao,
                        c.status AS cotacao_status
                    FROM cotacao_itens ci
                    JOIN cotacoes c ON c.id = ci.cotacao_id
                    WHERE ci.material_id = ?
                    ORDER BY ci.valor_unitario ASC, c.id DESC
                    """
                ),
                (material_id,),
            )
        elif q and q.strip():
            like = f"%{q.strip()}%"
            op = "ILIKE" if IS_POSTGRES else "LIKE"
            cur.execute(
                _sql(
                    f"""
                    SELECT
                        ci.*,
                        c.numero AS cotacao_numero,
                        c.fornecedor_nome,
                        c.data_emissao,
                        c.status AS cotacao_status
                    FROM cotacao_itens ci
                    JOIN cotacoes c ON c.id = ci.cotacao_id
                    WHERE ci.descricao {op} ? OR ci.fabricante {op} ? OR c.fornecedor_nome {op} ?
                    ORDER BY ci.valor_unitario ASC, c.id DESC
                    """
                ),
                (like, like, like),
            )
        else:
            cur.execute(
                """
                SELECT
                    ci.*,
                    c.numero AS cotacao_numero,
                    c.fornecedor_nome,
                    c.data_emissao,
                    c.status AS cotacao_status
                FROM cotacao_itens ci
                JOIN cotacoes c ON c.id = ci.cotacao_id
                ORDER BY ci.descricao ASC, ci.valor_unitario ASC
                """
            )
        return _rows_to_dicts(cur, cur.fetchall())
    finally:
        conn.close()


@app.post("/api/cotacoes/pdf/preview")
async def preview_cotacao_pdf(file: UploadFile = File(...)):
    if not file:
        raise HTTPException(status_code=400, detail="Ficheiro PDF não enviado.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Ficheiro PDF vazio.")

    hash_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    texto_extraido, metodo = extrair_texto_pdf(pdf_bytes)
    parsed = parsear_cotacao_texto(texto_extraido)
    cab = parsed["cabecalho"]
    itens = parsed["itens"]

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        materiais = _rows_to_dicts(cur, cur.fetchall())
        _enriquecer_sugestoes_materiais(itens, materiais)
        dup, msg_dup = _verificar_duplicidade(conn, hash_sha256, cab.get("numero"), cab.get("fornecedor"))
    finally:
        conn.close()

    total_estimado = round(sum(float(i.get("valor_total") or 0.0) for i in itens), 2)

    return {
        "nome_arquivo": file.filename,
        "hash_arquivo": hash_sha256,
        "metodo_extracao": metodo,
        "cabecalho": cab,
        "itens": itens,
        "valor_total_estimado": total_estimado,
        "duplicada_existente": dup,
        "duplicada_mensagem": msg_dup,
        "texto_preview": texto_extraido[:3000],
    }


@app.post("/api/cotacoes/importar-json")
def importar_cotacao_json(payload: ImportarCotacaoJsonIn):
    if not payload.itens:
        raise HTTPException(status_code=400, detail="A cotação precisa de ter pelo menos um item.")

    cab = payload.cabecalho
    fornecedor_nome = (cab.fornecedor or "Fornecedor não informado").strip()
    numero = (cab.numero or "").strip()

    conn = _get_conn()
    try:
        cur = conn.cursor()
        dup, msg_dup = _verificar_duplicidade(conn, payload.hash_arquivo, numero, fornecedor_nome)
        if dup and not payload.permitir_duplicado:
            raise HTTPException(status_code=409, detail=msg_dup or "Cotação possivelmente duplicada.")

        fornecedor_id = None
        if fornecedor_nome:
            cur.execute(
                _sql("SELECT id FROM fornecedores WHERE LOWER(TRIM(nome)) = LOWER(TRIM(?)) LIMIT 1"),
                (fornecedor_nome,),
            )
            f_row = cur.fetchone()
            if f_row:
                fornecedor_id = _row_id(f_row)

        agora = _now_iso()
        total_cotacao = 0.0
        itens_resolvidos: List[Dict[str, Any]] = []

        for item in payload.itens:
            qtd = float(item.quantidade or 0.0)
            v_unit = float(item.valor_unitario or 0.0)
            v_total = float(item.valor_total or 0.0)
            if v_total <= 0 and qtd > 0 and v_unit > 0:
                v_total = round(qtd * v_unit, 4)
            elif v_unit <= 0 and qtd > 0 and v_total > 0:
                v_unit = round(v_total / qtd, 4)

            if v_total <= 0 and v_unit <= 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Item '{item.descricao}' sem valor unitário ou total.",
                )

            if item.criar_novo_material and not item.material_id:
                spec_partes = [
                    f"Fab: {item.fabricante}" if item.fabricante else "",
                    f"Mod: {item.modelo}" if item.modelo else "",
                    f"DN {item.dn}" if item.dn else "",
                    f"DE {item.de}" if item.de else "",
                    f"PN {item.pn}" if item.pn else "",
                ]
                spec_str = " | ".join([p for p in spec_partes if p]) or None
                grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)

                if IS_POSTGRES:
                    cur.execute(
                        _sql(
                            """
                            INSERT INTO materiais (codigo, nome, unidade, grupo_tecnico, especificacao, criado_em)
                            VALUES (?, ?, ?, ?, ?, ?)
                            RETURNING id
                            """
                        ),
                        (item.tag, item.descricao, item.unidade or "UN", grupo, spec_str, agora),
                    )
                    mat_id = cur.fetchone()[0]
                else:
                    cur.execute(
                        _sql(
                            """
                            INSERT INTO materiais (codigo, nome, unidade, grupo_tecnico, especificacao, criado_em)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """
                        ),
                        (item.tag, item.descricao, item.unidade or "UN", grupo, spec_str, agora),
                    )
                    mat_id = cur.lastrowid
            else:
                mat_id = item.material_id
                grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)

            total_cotacao += v_total
            itens_resolvidos.append(
                {
                    "material_id": mat_id,
                    "descricao": item.descricao,
                    "fabricante": item.fabricante,
                    "modelo": item.modelo,
                    "tag": item.tag,
                    "dn": item.dn,
                    "de": item.de,
                    "pn": item.pn,
                    "quantidade": qtd if qtd > 0 else 1.0,
                    "unidade": item.unidade or "UN",
                    "valor_unitario": v_unit,
                    "valor_total": v_total,
                    "grupo_tecnico": grupo,
                }
            )

        total_cotacao = round(total_cotacao, 2)

        if IS_POSTGRES:
            cur.execute(
                _sql(
                    """
                    INSERT INTO cotacoes (
                        numero, fornecedor_id, fornecedor_nome, data_emissao,
                        status, observacoes, valor_total, hash_arquivo, nome_arquivo, criado_em
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """
                ),
                (
                    numero or None,
                    fornecedor_id,
                    fornecedor_nome,
                    cab.data_emissao or _today_str(),
                    "Importada",
                    cab.observacoes or "",
                    total_cotacao,
                    payload.hash_arquivo,
                    payload.nome_arquivo,
                    agora,
                ),
            )
            cotacao_id = cur.fetchone()[0]
        else:
            cur.execute(
                _sql(
                    """
                    INSERT INTO cotacoes (
                        numero, fornecedor_id, fornecedor_nome, data_emissao,
                        status, observacoes, valor_total, hash_arquivo, nome_arquivo, criado_em
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                (
                    numero or None,
                    fornecedor_id,
                    fornecedor_nome,
                    cab.data_emissao or _today_str(),
                    "Importada",
                    cab.observacoes or "",
                    total_cotacao,
                    payload.hash_arquivo,
                    payload.nome_arquivo,
                    agora,
                ),
            )
            cotacao_id = cur.lastrowid

        for ir in itens_resolvidos:
            cur.execute(
                _sql(
                    """
                    INSERT INTO cotacao_itens (
                        cotacao_id, material_id, descricao, fabricante, modelo,
                        tag, dn, de, pn, quantidade, unidade,
                        valor_unitario, valor_total, grupo_tecnico
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                (
                    cotacao_id,
                    ir["material_id"],
                    ir["descricao"],
                    ir["fabricante"],
                    ir["modelo"],
                    ir["tag"],
                    ir["dn"],
                    ir["de"],
                    ir["pn"],
                    ir["quantidade"],
                    ir["unidade"],
                    ir["valor_unitario"],
                    ir["valor_total"],
                    ir["grupo_tecnico"],
                ),
            )

        conn.commit()
        return {
            "ok": True,
            "cotacao_id": cotacao_id,
            "valor_total": total_cotacao,
            "itens_importados": len(itens_resolvidos),
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao importar cotação: {exc}") from exc
    finally:
        conn.close()


if (BASE_DIR / "index.html").exists():
    @app.get("/")
    def servir_index():
        return FileResponse(BASE_DIR / "index.html")

app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="static")