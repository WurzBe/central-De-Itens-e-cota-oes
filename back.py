import base64
import io
import json
import os
import re
import sqlite3
import traceback
import unicodedata
import zlib
from datetime import datetime
from pathlib import Path
from typing import List, Optional
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    import psycopg2
    from psycopg2.pool import ThreadedConnectionPool
except ImportError:
    psycopg2 = None
    ThreadedConnectionPool = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

BASE_DIR = Path(__file__).resolve().parent
ANEXOS_DIR = BASE_DIR / "anexos_arquivos"
ANEXOS_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Central de Suprimentos API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_LOCAL = BASE_DIR / "central.db"
DATABASE_URL = os.environ.get("DATABASE_URL", "")
USAR_POSTGRES = bool(DATABASE_URL)

_pool = None
if USAR_POSTGRES and ThreadedConnectionPool:
    _pool = ThreadedConnectionPool(1, 8, dsn=DATABASE_URL, connect_timeout=10)


def db():
    if USAR_POSTGRES and _pool:
        return _pool.getconn()
    c = sqlite3.connect(DB_LOCAL, timeout=30)
    c.execute("PRAGMA foreign_keys=ON")
    return c


def _close_db(conn):
    if USAR_POSTGRES and _pool:
        try:
            conn.rollback()
        finally:
            _pool.putconn(conn)
    else:
        conn.close()


def _prep_sql(sql: str) -> str:
    return sql.replace("?", "%s") if USAR_POSTGRES else sql


def read(sql: str, params=()) -> pd.DataFrame:
    conn = db()
    try:
        sql_exec = _prep_sql(sql)
        if USAR_POSTGRES:
            with conn.cursor() as cur:
                cur.execute(sql_exec, tuple(params) if params else None)
                cols = [d[0] for d in cur.description] if cur.description else []
                return pd.DataFrame(cur.fetchall(), columns=cols)
        return pd.read_sql_query(sql_exec, conn, params=params)
    finally:
        _close_db(conn)


def write(sql: str, params=()):
    conn = db()
    try:
        sql_exec = _prep_sql(sql).strip()
        if USAR_POSTGRES:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(sql_exec, tuple(params) if params else None)
        else:
            with conn:
                conn.execute(sql_exec, params)
    finally:
        _close_db(conn)


def init_db():
    if USAR_POSTGRES:
        try:
            write("ALTER TABLE materiais ADD COLUMN IF NOT EXISTS de TEXT")
        except Exception:
            pass
        try:
            write("ALTER TABLE materiais ADD COLUMN IF NOT EXISTS aplicacao TEXT")
        except Exception:
            pass
        return
    conn = db()
    try:
        with conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS materiais (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    codigo TEXT UNIQUE,
                    descricao TEXT NOT NULL,
                    categoria TEXT,
                    subcategoria TEXT,
                    fabricante TEXT,
                    modelo TEXT,
                    codigo_fabricante TEXT,
                    dn TEXT,
                    de TEXT,
                    pn TEXT,
                    material_fabricacao TEXT,
                    tipo_conexao TEXT,
                    acionamento TEXT,
                    aplicacao TEXT,
                    palavras_chave TEXT,
                    descricao_tecnica TEXT,
                    status TEXT DEFAULT 'Em revisão'
                );
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    razao_social TEXT NOT NULL,
                    nome_fantasia TEXT,
                    cnpj TEXT,
                    contato TEXT,
                    email TEXT,
                    telefone TEXT,
                    site TEXT,
                    observacoes TEXT
                );
                CREATE TABLE IF NOT EXISTS fornecimentos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    material_id INTEGER NOT NULL,
                    fornecedor_id INTEGER NOT NULL,
                    tipo_relacao TEXT,
                    fabricante_ofertado TEXT,
                    modelo_ofertado TEXT,
                    data_interacao TEXT,
                    observacoes TEXT
                );
                CREATE TABLE IF NOT EXISTS cotacoes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    processo TEXT NOT NULL,
                    data_cotacao TEXT,
                    observacoes TEXT
                );
                CREATE TABLE IF NOT EXISTS cotacao_itens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cotacao_id INTEGER NOT NULL,
                    material_id INTEGER NOT NULL,
                    fornecedor_id INTEGER NOT NULL,
                    quantidade REAL DEFAULT 1,
                    unidade TEXT DEFAULT 'un',
                    preco_unitario REAL NOT NULL,
                    prazo_entrega TEXT,
                    observacoes TEXT
                );
                CREATE TABLE IF NOT EXISTS anexos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entidade_tipo TEXT,
                    entidade_id INTEGER,
                    tipo_documento TEXT,
                    nome_original TEXT,
                    caminho_arquivo TEXT,
                    data_upload TEXT,
                    observacoes TEXT
                );
            """)
            cols_existentes = {row[1] for row in conn.execute("PRAGMA table_info(materiais)").fetchall()}
            if "de" not in cols_existentes:
                conn.execute("ALTER TABLE materiais ADD COLUMN de TEXT")
            if "aplicacao" not in cols_existentes:
                conn.execute("ALTER TABLE materiais ADD COLUMN aplicacao TEXT")
    finally:
        _close_db(conn)


init_db()


def norm(texto) -> str:
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    return " ".join(str(texto).strip().lower().split())


def _norm_sem_acento(texto) -> str:
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    s = unicodedata.normalize("NFKD", str(texto))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.strip().lower().split())


def apenas_digitos(texto) -> str:
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    return "".join(ch for ch in str(texto) if ch.isdigit())


def _limpar_codigo_numerico(raw_val) -> str:
    if raw_val is None or (isinstance(texto := raw_val, float) and pd.isna(texto)):
        return ""
    s = str(raw_val).strip()
    if not s:
        return ""
    try:
        f_num = float(s.replace(",", "."))
        if f_num.is_integer() and f_num >= 0:
            return str(int(f_num))
    except ValueError:
        pass
    dig = apenas_digitos(s)
    return dig if dig else s


def _sanitize_filename(name: str) -> str:
    base = Path(name or "arquivo").name
    limpo = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return limpo or "arquivo.bin"


def _decode_base64_file(b64_str: str) -> bytes:
    if not b64_str:
        return b""
    if "," in b64_str and b64_str.startswith("data:"):
        b64_str = b64_str.split(",", 1)[1]
    return base64.b64decode(b64_str)


def _abrir_excel_flexivel(conteudo: bytes, nome_arq: str) -> pd.ExcelFile:
    buf = io.BytesIO(conteudo)
    if nome_arq.lower().endswith(".xlsb"):
        try:
            return pd.ExcelFile(buf, engine="pyxlsb")
        except ImportError:
            raise HTTPException(
                status_code=400,
                detail="Suporte a .xlsb requer a biblioteca 'pyxlsb' instalada no Python (pip install pyxlsb).",
            )
    return pd.ExcelFile(buf)


def _parse_preco(val) -> Optional[float]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return num if num > 0 else None
    s = str(val).strip()
    if not s or s.lower() in ("-", "—", "n/a", "na", "s/c", "sem cotacao", "sem cotação", "r$"):
        return None
    s = re.sub(r"[R$\s]", "", s)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        partes = s.split(",")
        if len(partes) > 2:
            s = "".join(partes[:-1]) + "." + partes[-1]
        else:
            s = s.replace(",", ".")
    elif "." in s:
        partes = s.split(".")
        if len(partes) > 2:
            s = "".join(partes[:-1]) + "." + partes[-1]
        elif len(partes[1]) == 3 and float(partes[0]) >= 1:
            s = partes[0] + partes[1]
    try:
        num = float(s)
        return num if num > 0 else None
    except ValueError:
        return None


def _is_unique_violation(err) -> bool:
    if isinstance(err, sqlite3.IntegrityError):
        return True
    if psycopg2 is not None and isinstance(err, psycopg2.IntegrityError):
        return True
    return "unique" in str(err).lower() or "duplicate key" in str(err).lower()


CATEGORIAS = [
    "", "Tubos", "Conexões", "Válvulas", "Atuadores", "Medidores", "Bombas",
    "Instrumentação", "Vedação e Fixação", "Materiais elétricos", "Materiais Civis",
    "Segurança / Acesso", "Serviços / Engenharia", "Outros",
]
MATERIAIS_FAB = [
    "", "Ferro fundido dúctil", "Ferro fundido cinzento", "Ferro galvanizado",
    "Aço carbono", "Aço inoxidável", "Latão", "Bronze", "Cobre", "Alumínio",
    "PVC", "CPVC", "PEAD", "PPR", "Polipropileno (PP)", "PTFE / Teflon",
    "Elastômero / Borracha", "PRFV / Fibra de vidro", "Concreto / Argamassa",
    "Madeira", "Outro",
]
CONEXOES = ["", "Flangeada", "Ponta e bolsa", "Roscada", "Soldável", "Wafer", "Lug", "Outro"]
ACIONAMENTOS = ["", "Manual", "Elétrico", "Pneumático", "Hidráulico", "Sem acionamento"]
APLICACOES = ["", "Água potável", "Esgoto", "Drenagem", "Industrial", "Outra"]
STATUS_MAT = ["Em revisão", "Validado", "Inativo"]


def _eh_ruido_ou_cabecalho_generico(texto: str) -> bool:
    t = re.sub(r"\s+", " ", (texto or "")).strip()
    if not t:
        return True
    low = _norm_sem_acento(t)

    if re.search(r"https?://|www\.|@\w+\.\w+", low):
        return True
    if re.search(r"\b(cnpj|ie|fone|telefone|celular|e-?mail|representante|gerente|obra|att\.?|sua ref|nossa ref|assunto|data)\b\s*[:\-–]?", low):
        return True
    if re.fullmatch(r"(valvula de controle|valvula gaveta|valvula borboleta|valvula|item|tag|descricao|qtde|qtd|rs unitario|r\$ unitario|rs total|r\$ total|prazo)", low):
        return True
    if low.startswith((
        "condicoes de fornecimento",
        "validade de proposta",
        "cond. pagto",
        "condicao de pagamento",
        "frete:",
        "impostos:",
        "icms:",
        "pis/cofins",
        "substituicao tributaria",
        "diferencial de aliquota",
        "atencao:",
        "politica de cobranca",
        "multas por cancelamento",
        "observacoes:",
        "para:",
    )):
        return True
    return False


def _validar_item_minimo(
    descricao: str,
    dn: str = "",
    de: str = "",
    preco_unitario: Optional[float] = None,
    exigir_preco: bool = False,
):
    desc = re.sub(r"\s+", " ", (descricao or "")).strip(" -–|;:")
    if not desc or len(desc) < 8 or _eh_ruido_ou_cabecalho_generico(desc):
        return False, "Descrição ausente, muito curta ou corresponde a cabeçalho/condição comercial."

    low = _norm_sem_acento(desc)
    tem_substantivo_item = bool(re.search(
        r"\b(valvula|tubo|curva|te|luva|flange|registro|ventosa|hidrometro|macromedidor|bomba|motobomba|atuador|junta|anel|parafuso|chumbador|cabo|disjuntor|quadro|painel|concreto|argamassa|cimento|bloco|tampa|grade|grelha|manometro|sensor|transmissor|servico|ensaio|laudo|projeto|instalacao|locacao)\b",
        low,
    ))
    if not tem_substantivo_item and len(desc.split()) < 4:
        return False, "Item sem identificação clara de equipamento/material."

    if re.fullmatch(r"(?:dn|de|ø)\s*\d+.*", low) and not dn and not de:
        return False, "Contém apenas dimensão (DN/DE) sem identificação completa do item."

    if exigir_preco and (preco_unitario is None or preco_unitario <= 0):
        return False, "Item sem preço unitário válido."

    return True, ""


def extrair_specs_descricao(descricao: str):
    desc_s = str(descricao).strip()
    m_dn = re.search(r"\bDN\s*(\d+(?:\s*x\s*\d+)?)", desc_s, re.IGNORECASE)
    dn_val = m_dn.group(1) if m_dn else ""

    m_de = re.search(r"(?:\bDE|Ø\s*E?)\s*(\d+(?:\s*x\s*\d+)?)", desc_s, re.IGNORECASE)
    de_val = m_de.group(1) if m_de else ""

    m_pn = re.search(r"\bPN\s*(\d+)", desc_s, re.IGNORECASE)
    pn_val = f"PN{m_pn.group(1)}" if m_pn else ""

    u = _norm_sem_acento(desc_s).upper()

    if re.search(r"\b(ART|RRT|SERVICO|SERVICOS|MAO DE OBRA|LOCACAO|ENSAIO|LAUDO|PROJETO|INSTALACAO|MANUTENCAO|TOPOGRAFIA|SONDAGEM)\b", u):
        cat_val = "Serviços / Engenharia"
    elif re.search(r"\b(TUBO|ELETRODUTO|MANGUEIRA|MANGOTE)\b", u):
        cat_val = "Tubos"
    elif re.search(r"\b(CURVA|TE|LUVA|TOCO|EXTREMIDADE|REDUCAO|UNIAO|FLANGE|NIPLE|BUCHA|CAP|TAMPAO|ADAPTADOR|COLAR|CRUZETA|JUNTA DE DESMONTAGEM|JUNTA TRAVADA|JUNTA GIBAUT|JUNTA GIBAULT)\b", u):
        cat_val = "Conexões"
    elif re.search(r"\b(VALVULA|REGISTRO|VENTOSA|RETENCAO)\b", u):
        cat_val = "Válvulas"
    elif re.search(r"\b(MEDIDOR|HIDROMETRO|MACROMEDIDOR|ROTAMETRO|CALHA PARSHALL)\b", u):
        cat_val = "Medidores"
    elif re.search(r"\b(MANOMETRO|SENSOR|TRANSMISSOR|PRESSOSTATO|CHAVE DE NIVEL|TERMOMETRO)\b", u):
        cat_val = "Instrumentação"
    elif re.search(r"\b(BOMBA|MOTOBOMBA)\b", u):
        cat_val = "Bombas"
    elif re.search(r"\bATUADOR\b", u):
        cat_val = "Atuadores"
    elif re.search(r"\b(JUNTA DE VEDACAO|ANEL|GAXETA|PARAFUSO|PORCA|ARRUELA|CHUMBADOR|ESTOJO|ABRACADEIRA|VEDA ROSCA)\b", u):
        cat_val = "Vedação e Fixação"
    elif re.search(r"\b(CABO|FIO|DISJUNTOR|QUADRO ELETRICO|PAINEL ELETRICO|INVERSOR|SOFT STARTER|CONTATOR|RELE|LUMINARIA|POSTE)\b", u):
        cat_val = "Materiais elétricos"
    elif re.search(r"\b(LINHA DE VIDA|TRAVA[- ]QUEDAS|GUARDA[- ]CORPO|ESCADA MARINHEIRO|EPI)\b", u):
        cat_val = "Segurança / Acesso"
    elif re.search(r"\b(CONCRETO|ARGAMASSA|CIMENTO|BRITA|AREIA|BLOCO|TIJOLO|VERGALHAO|CA-50|CA-60|MADEIRA|COMPENSADO|IMPERMEABILIZANTE|TINTA)\b", u):
        cat_val = "Materiais Civis"
    else:
        cat_val = ""

    primeira_parte = re.split(r"\s+—\s+|\n", desc_s, maxsplit=1)[0]
    u_head = _norm_sem_acento(primeira_parte).upper()

    if "FERRO FUNDIDO NODULAR" in u_head or "GS400-15" in u_head or "ASTM A 536" in u_head or "ASTM A536" in u_head or "FERRO FUNDIDO DUCTIL" in u_head or re.search(r"\b(FFD|FD|FF)\b", u_head):
        mat_val = "Ferro fundido dúctil"
    elif "FERRO FUNDIDO CINZENTO" in u_head or "FUNDIDO CINZENTO" in u_head or re.search(r"\bFC\b", u_head):
        mat_val = "Ferro fundido cinzento"
    elif "GALVANIZADO" in u_head or "FERRO GALV" in u_head or "ACO GALV" in u_head or re.search(r"\bFG\b", u_head):
        mat_val = "Ferro galvanizado"
    elif "ACO CARBONO" in u_head or re.search(r"\b(ASTM\s*A36|ASTM\s*A53|CA-50|CA-60)\b", u_head):
        mat_val = "Aço carbono"
    elif "INOX" in u_head or re.search(r"\bAISI\s*3(04|16)L?\b", u_head):
        mat_val = "Aço inoxidável"
    elif "PEAD" in u_head or "POLIETILENO" in u_head or re.search(r"\bPE\s*(80|100)\b", u_head):
        mat_val = "PEAD"
    elif "CPVC" in u_head:
        mat_val = "CPVC"
    elif "PPR" in u_head:
        mat_val = "PPR"
    elif "POLIPROPILENO" in u_head or re.search(r"\bPP\b", u_head):
        mat_val = "Polipropileno (PP)"
    elif "DEFOFO" in u_head or re.search(r"\b(PVC|MPVC|PVC[- ]?O)\b", u_head):
        mat_val = "PVC"
    elif "BRONZE" in u_head:
        mat_val = "Bronze"
    elif "LATAO" in u_head:
        mat_val = "Latão"
    elif "COBRE" in u_head:
        mat_val = "Cobre"
    elif "ALUMINIO" in u_head:
        mat_val = "Alumínio"
    elif "PRFV" in u_head or "FIBRA DE VIDRO" in u_head:
        mat_val = "PRFV / Fibra de vidro"
    elif re.search(r"\b(CONCRETO|ARGAMASSA|CIMENTO)\b", u_head):
        mat_val = "Concreto / Argamassa"
    elif re.search(r"\b(MADEIRA|COMPENSADO|PINUS|EUCALIPTO)\b", u_head):
        mat_val = "Madeira"
    else:
        if "FERRO FUNDIDO NODULAR" in u or "GS400-15" in u or "ASTM A 536" in u or "ASTM A536" in u or "FERRO FUNDIDO DUCTIL" in u:
            mat_val = "Ferro fundido dúctil"
        elif "DEFOFO" in u or re.search(r"\b(PVC|MPVC|PVC[- ]?O)\b", u):
            mat_val = "PVC"
        elif "PEAD" in u or "POLIETILENO" in u or re.search(r"\bPE\s*(80|100)\b", u):
            mat_val = "PEAD"
        elif "CPVC" in u:
            mat_val = "CPVC"
        elif "PPR" in u:
            mat_val = "PPR"
        elif "ACO CARBONO" in u:
            mat_val = "Aço carbono"
        elif "INOX" in u and cat_val not in ("Válvulas", "Bombas", "Conexões"):
            mat_val = "Aço inoxidável"
        else:
            mat_val = ""

    aplic_val = ""
    pn_num = int(m_pn.group(1)) if m_pn else 0
    if re.search(r"\b(ESGOTO|COLETOR|INTERCEPTOR|EMISSARIO|FOSSA|CAIXA DE GORDURA|CAIXA SIFONADA|RALO SIFONADO|POCO DE VISITA|PV\b|TIL\b|OCRE|SN\s*[248]|SERIE NORMAL|NBR\s*7362|NBR\s*5688|TRITURADORA)\b", u):
        aplic_val = "Esgoto"
    elif re.search(r"\b(DRENAGEM|AGUAS PLUVIAIS|PLUVIAL|GALERIA|BOCA DE LOBO|GRELHA|PA-?[123]|NBR\s*8890)\b", u):
        aplic_val = "Drenagem"
    elif re.search(r"\b(AGUA POTAVEL|AGUA FRIA|ADUTORA|RAMAL PREDIAL|CAVALETE|HIDROMETRO|MACROMEDIDOR|VENTOSA|HIDRANTE|DEFOFO|MPVC|PVC[- ]?O|PVC AZUL|PEAD AZUL|SOLDAVEL|NBR\s*5647|NBR\s*5648|NBR\s*7665|NBR\s*15561|NBR\s*15750|CLASSE\s*(12|15|20))\b", u) or mat_val in ("PPR", "CPVC") or pn_num >= 10:
        aplic_val = "Água potável"

    return dn_val, de_val, pn_val, mat_val, cat_val, aplic_val


def _mapear_sigla_material(sigla_raw) -> str:
    s = str(sigla_raw).strip().upper() if pd.notna(sigla_raw) else ""
    mapa = {
        "FD": "Ferro fundido dúctil", "FFD": "Ferro fundido dúctil", "FF": "Ferro fundido dúctil",
        "FC": "Ferro fundido cinzento", "FG": "Ferro galvanizado", "AC": "Aço carbono",
        "INOX": "Aço inoxidável", "PVC": "PVC", "PEAD": "PEAD", "CPVC": "CPVC",
        "PPR": "PPR", "PP": "Polipropileno (PP)", "PRFV": "PRFV / Fibra de vidro",
        "CON": "Concreto / Argamassa", "SER": "Serviços / Engenharia",
    }
    return mapa.get(s, "")


def _mesclar_texto_sem_perder(existente_val: str, novo_val: str) -> str:
    base = (existente_val or "").strip()
    add = (novo_val or "").strip()
    if not add:
        return base
    if not base:
        return add
    if norm(add) in norm(base):
        return base
    return f"{base} | {add}"


def _extrair_frete_texto(texto: str) -> str:
    if not texto:
        return ""
    u = texto.upper()
    m_exp = re.search(r"\bFRETE\s*[:\-–]?\s*(CIF|FOB|EXW|DDP|FCA)\b", u)
    if m_exp:
        return m_exp.group(1)
    m_inc = re.search(r"\b(CIF|FOB|EXW|DDP)\b", u)
    if m_inc:
        return m_inc.group(1)
    if "FRETE INCLUSO" in u or "FRETE CIF" in u:
        return "CIF"
    if "FRETE POR CONTA DO CLIENTE" in u or "FRETE POR CONTA DO COMPRADOR" in u or "RETIRA" in u:
        return "FOB"
    return ""


def _extrair_data_texto(texto: str) -> str:
    if not texto:
        return ""
    m_br = re.search(r"\b(\d{2})[/-](\d{2})[/-](\d{4})\b", texto)
    if m_br:
        d, m, a = m_br.group(1), m_br.group(2), m_br.group(3)
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
            return f"{a}-{m}-{d}"
    m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", texto)
    if m_iso:
        return m_iso.group(0)
    return ""


def _extrair_fornecedor_texto(texto: str) -> str:
    if not texto:
        return ""
    for linha in texto.splitlines()[:25]:
        ls = re.sub(r"\s+", " ", linha).strip()
        if not ls or len(ls) < 4:
            continue
        if re.search(r"\b(OR[ÇC]AMENTO|COTA[ÇC][ÃA]O|PROPOSTA|ITEM|DESCRI[ÇC][ÃA]O|QTD|QUANTIDADE|PRE[ÇC]O|VALOR|TOTAL|DATA|CNPJ|ENDERE[ÇC]O|TELEFONE|FONE|E-?MAIL)\b", ls, re.IGNORECASE):
            continue
        if re.search(r"\b(LTDA|S/?A|EIRELI|ME|EPP|COMERCIO|COMÉRCIO|INDUSTRIA|INDÚSTRIA|ENGENHARIA|VALVULAS|VÁLVULAS|TUBOS|CONEXOES|CONEXÕES|METALS|SUPRIMENTOS)\b", ls, re.IGNORECASE):
            return ls[:100]
    return ""


def _linha_parece_lixo_binario(texto: str) -> bool:
    limpo = (texto or "").strip()
    if not limpo:
        return True
    invalidos = sum(
        1 for ch in limpo
        if (ord(ch) < 32 and ch not in "\t\n\r")
        or ch in "\x7f\ufffd"
        or (128 <= ord(ch) <= 159)
    )
    if invalidos > 0 and (invalidos / len(limpo)) > 0.08:
        return True
    validos = sum(
        1 for ch in limpo
        if ch.isalnum()
        or ch in " .,;:!?/-_()[]{}%$€°ºª\"'&+@#=*+~^<>áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÜÇ"
    )
    if len(limpo) >= 6 and (validos / len(limpo)) < 0.72:
        return True
    return False


def _tentar_ocr_pdf(conteudo_bytes: bytes) -> str:
    try:
        import pypdfium2 as pdfium  # type: ignore
        import pytesseract  # type: ignore

        pdf = pdfium.PdfDocument(conteudo_bytes)
        partes = []
        for i in range(len(pdf)):
            pagina = pdf[i]
            bitmap = pagina.render(scale=2.0)
            pil_img = bitmap.to_pil()
            txt = pytesseract.image_to_string(pil_img, lang="por") or ""
            linhas = [
                re.sub(r"\s+", " ", ln).strip()
                for ln in txt.splitlines()
                if re.sub(r"\s+", " ", ln).strip() and not _linha_parece_lixo_binario(ln)
            ]
            if linhas:
                partes.append("\n".join(linhas))
        return "\n".join(partes).strip()
    except Exception:
        return ""


def _extrair_texto_pdf(conteudo_bytes: bytes) -> str:
    paginas_limpas = []
    if PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(conteudo_bytes))
            for pg in reader.pages:
                bruto = pg.extract_text() or ""
                linhas_validas = []
                for ln in bruto.splitlines():
                    ln_norm = re.sub(r"\s+", " ", ln).strip()
                    if not ln_norm or _linha_parece_lixo_binario(ln_norm):
                        continue
                    linhas_validas.append(ln_norm)
                texto_pag = "\n".join(linhas_validas).strip()
                if len(re.sub(r"[^A-Za-zÀ-ÿ0-9]", "", texto_pag)) >= 25:
                    paginas_limpas.append(texto_pag)
            if paginas_limpas:
                return "\n".join(paginas_limpas).strip()
        except Exception:
            pass

    texto_ocr = _tentar_ocr_pdf(conteudo_bytes)
    if texto_ocr:
        return texto_ocr

    textos = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", conteudo_bytes, re.DOTALL):
        raw_s = m.group(1)
        dec = None
        for wbits in (15, -15):
            try:
                dec = zlib.decompress(raw_s, wbits)
                break
            except Exception:
                pass
        alvo = dec if dec is not None else raw_s
        for tm in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", alvo):
            try:
                s = re.sub(r"\s+", " ", tm.group(1).decode("latin-1", errors="ignore")).strip()
                if len(s) >= 2 and re.search(r"[A-Za-z0-9]", s) and not _linha_parece_lixo_binario(s):
                    textos.append(s)
            except Exception:
                pass
    if textos:
        return "\n".join(textos)

    limpo = re.sub(rb"[^\x20-\x7E\r\n]+", b" ", conteudo_bytes).decode("latin-1", errors="ignore")
    linhas = [
        ln.strip() for ln in limpo.splitlines()
        if len(ln.strip()) >= 4 and re.search(r"[A-Za-z]{2,}", ln) and not _linha_parece_lixo_binario(ln)
    ]
    return "\n".join(linhas)


def _parse_itens_de_texto_cotacao(texto: str):
    itens_extraidos = []
    num_re = re.compile(r"(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})|\d+(?:[.,]\d{2}))")
    bloco_desc: List[str] = []
    especificacao_base = ""

    secoes_ignorar = (
        "condicoes gerais de fornecimento",
        "condicoes gerais de venda",
        "multas por cancelamento",
        "politica de cobranca",
        "dados bancarios",
        "propriedade intelectual",
        "termo de garantia",
        "classificacao fiscal",
        "substituicao tributaria",
    )

    for linha in texto.splitlines():
        ln = re.sub(r"\s+", " ", linha).strip()
        if not ln or _linha_parece_lixo_binario(ln):
            continue
        low = _norm_sem_acento(ln)

        if any(sec in low for sec in secoes_ignorar):
            bloco_desc = []
            continue

        if low.startswith("especificacao:"):
            especificacao_base = re.sub(r"^especifica[çc][aã]o\s*:\s*", "", ln, flags=re.IGNORECASE).strip()
            continue

        if any(k in low for k in ("subtotal", "valor total", "total geral", "total da cotacao", "condicao de pagamento", "prazo de entrega", "validade da proposta")):
            continue
        if re.fullmatch(r"(item|tag|cod|codigo|descricao|qtd|qtde|quantidade|unid|unidade|preco|valor|total|prazo|\s)+", low):
            continue

        matches = list(num_re.finditer(ln))
        if not matches:
            if len(ln) >= 2 and not re.fullmatch(r"R\$\s*", ln, re.IGNORECASE) and not _eh_ruido_ou_cabecalho_generico(ln):
                if re.search(r"\b(valvula|tubo|curva|te|luva|flange|registro|ventosa|hidrometro|bomba|junta|serie)\b", low) and not re.search(r"\bDN\s*\d+", ln, re.IGNORECASE):
                    especificacao_base = ln
                bloco_desc.append(ln)
                if len(bloco_desc) > 10:
                    bloco_desc.pop(0)
            continue

        valores = []
        for mt in matches:
            p = _parse_preco(mt.group(1))
            if p is not None:
                valores.append((p, mt.start()))

        if not valores:
            continue

        qtd_val = 1.0
        unid_val = "un"

        m_qtd_unid = re.search(
            r"\b(\d+(?:[.,]\d+)?)\s*(un|und|unid|pc|pç|pça|m|mt|mts|metro|metros|kg|cx|cj|barra|br|jg|vb|l|lt)\b",
            ln,
            re.IGNORECASE,
        )
        if m_qtd_unid:
            q_p = _parse_preco(m_qtd_unid.group(1))
            if q_p and q_p > 0:
                qtd_val = q_p
            unid_val = m_qtd_unid.group(2).lower()

        if len(valores) >= 2:
            v_penult = valores[-2][0]
            v_ult = valores[-1][0]
            if qtd_val > 1 and abs((qtd_val * v_penult) - v_ult) <= max(0.05, 0.02 * v_ult):
                preco_unit = v_penult
            else:
                preco_unit = v_ult
            corte_idx = valores[-2][1]
        else:
            preco_unit = valores[-1][0]
            corte_idx = valores[-1][1]

        prazo_match = re.search(
            r"((?:ATÉ|ATE)\s+\d+\s+DIAS(?:\s*\([^)]+\))?|\d+\s+DIAS(?:\s+ÚTEIS)?|IMEDIATO)",
            ln,
            re.IGNORECASE,
        )
        prazo_val = prazo_match.group(1).strip() if prazo_match else ""

        prefixo = ln[:corte_idx].strip(" -–|;:\t")
        m_cod = re.match(r"^(?:item\s*)?(\d{1,6})[\s.\-–:]+(.+)$", prefixo, re.IGNORECASE)
        if m_cod:
            cod_limpo = _limpar_codigo_numerico(m_cod.group(1))
            desc_inline = m_cod.group(2).strip()
        else:
            cod_limpo = ""
            desc_inline = prefixo

        desc_inline = re.sub(
            r"\s+\b\d+(?:[.,]\d+)?\s*(?:un|und|unid|pc|pç|pça|m|mt|mts|metro|metros|kg|cx|cj|barra|br|jg|vb|l|lt)\b.*$",
            "",
            desc_inline,
            flags=re.IGNORECASE,
        ).strip(" -–|;:")

        if re.fullmatch(r"(?:DN|DE|Ø)\s*\d+.*", desc_inline, re.IGNORECASE) and especificacao_base:
            desc_inline = f"{especificacao_base} - {desc_inline}"

        partes_desc = [p for p in bloco_desc if not re.fullmatch(r"\d{1,3}", p)]
        if desc_inline and not re.fullmatch(r"\d+(?:[.,]\d+)?", desc_inline):
            partes_desc.append(desc_inline)

        desc_limpa = " — ".join(partes_desc).strip()
        if not desc_limpa and especificacao_base:
            desc_limpa = especificacao_base

        bloco_desc = []

        if not desc_limpa or len(desc_limpa) < 3 or not re.search(r"[A-Za-zÀ-ÿ]", desc_limpa):
            continue

        itens_extraidos.append({
            "codigo": cod_limpo,
            "descricao": desc_limpa[:250],
            "quantidade": qtd_val,
            "unidade": unid_val,
            "preco_unitario": preco_unit,
            "prazo_entrega": prazo_val,
        })

    return itens_extraidos


def _obter_ou_enriquecer_material(
    codigo: str = "",
    descricao: str = "",
    categoria: str = "",
    material_fabricacao: str = "",
    dn: str = "",
    de: str = "",
    pn: str = "",
    aplicacao: str = "",
    descricao_tecnica: str = "",
    criar_se_nao_existir: bool = True,
    sobrescrever_existentes: bool = False,
):
    cod_limpo = _limpar_codigo_numerico(codigo)
    desc_limpa = (descricao or "").strip()
    dn_a, de_a, pn_a, mat_a, cat_a, aplic_a = extrair_specs_descricao(desc_limpa) if desc_limpa else ("", "", "", "", "", "")

    cat_final = (categoria or "").strip() or cat_a
    mat_final = (material_fabricacao or "").strip() or mat_a
    dn_final = (dn or "").strip() or dn_a
    de_final = (de or "").strip() or de_a
    pn_final = (pn or "").strip() or pn_a
    aplic_final = (aplicacao or "").strip() or aplic_a
    tec_final = (descricao_tecnica or "").strip()

    mats_db = read("SELECT * FROM materiais").fillna("")
    encontrado = None

    if cod_limpo:
        for _, rm in mats_db.iterrows():
            cod_db = _limpar_codigo_numerico(rm["codigo"])
            if cod_db and cod_db == cod_limpo:
                encontrado = rm
                break

    if encontrado is None and desc_limpa:
        for _, rm in mats_db.iterrows():
            if norm(rm["descricao"]) == norm(desc_limpa):
                encontrado = rm
                break

    if encontrado is not None:
        mid = int(encontrado["id"])
        cur_cod = str(encontrado.get("codigo", "") or "").strip()
        cur_desc = str(encontrado.get("descricao", "") or "").strip()
        cur_cat = str(encontrado.get("categoria", "") or "").strip()
        cur_mat = str(encontrado.get("material_fabricacao", "") or "").strip()
        cur_dn = str(encontrado.get("dn", "") or "").strip()
        cur_de = str(encontrado.get("de", "") or "").strip()
        cur_pn = str(encontrado.get("pn", "") or "").strip()
        cur_aplic = str(encontrado.get("aplicacao", "") or "").strip()
        cur_tec = str(encontrado.get("descricao_tecnica", "") or "").strip()

        novo_cod = cur_cod or cod_limpo or None
        if not cur_desc:
            novo_desc = desc_limpa or cur_desc
        elif sobrescrever_existentes and desc_limpa:
            novo_desc = desc_limpa
        else:
            novo_desc = cur_desc

        novo_cat = cur_cat or cat_final
        novo_mat = cur_mat or mat_final
        novo_dn = cur_dn or dn_final
        novo_de = cur_de or de_final
        novo_pn = cur_pn or pn_final
        novo_aplic = cur_aplic or aplic_final
        novo_tec = _mesclar_texto_sem_perder(cur_tec, tec_final)

        if (novo_cod, novo_desc, novo_cat, novo_mat, novo_dn, novo_de, novo_pn, novo_aplic, novo_tec) != (
            cur_cod or None, cur_desc, cur_cat, cur_mat, cur_dn, cur_de, cur_pn, cur_aplic, cur_tec
        ):
            write(
                """UPDATE materiais
                   SET codigo=?, descricao=?, categoria=?, material_fabricacao=?, dn=?, de=?, pn=?, aplicacao=?, descricao_tecnica=?
                   WHERE id=?""",
                (novo_cod, novo_desc, novo_cat, novo_mat, novo_dn, novo_de, novo_pn, novo_aplic, novo_tec, mid),
            )
            return mid, "atualizado"
        return mid, "mantido"

    if not criar_se_nao_existir or not desc_limpa:
        return None, None

    cod_inserir = cod_limpo or None
    if cod_inserir:
        for _, rm in mats_db.iterrows():
            if _limpar_codigo_numerico(rm["codigo"]) == cod_inserir:
                cod_inserir = None
                break

    write(
        """INSERT INTO materiais(codigo, descricao, categoria, dn, de, pn, material_fabricacao, aplicacao, descricao_tecnica, status)
           VALUES(?,?,?,?,?,?,?,?,?,'Em revisão')""",
        (cod_inserir, desc_limpa, cat_final, dn_final, de_final, pn_final, mat_final, aplic_final, tec_final),
    )
    df_new = read("SELECT id FROM materiais WHERE LOWER(TRIM(descricao))=LOWER(TRIM(?)) ORDER BY id DESC LIMIT 1", (desc_limpa,))
    if df_new.empty:
        return None, None
    return int(df_new.iloc[0]["id"]), "criado"


def _obter_ou_criar_fornecedor(razao_social: str) -> int:
    nome_limpo = (razao_social or "").strip()
    if not nome_limpo:
        raise HTTPException(status_code=400, detail="Informe ou selecione um fornecedor.")
    df_f = read("SELECT id, razao_social FROM fornecedores")
    for _, rf in df_f.iterrows():
        if norm(rf["razao_social"]) == norm(nome_limpo):
            return int(rf["id"])
    write("INSERT INTO fornecedores(razao_social) VALUES(?)", (nome_limpo,))
    df_new = read("SELECT id FROM fornecedores WHERE LOWER(TRIM(razao_social))=LOWER(TRIM(?)) ORDER BY id DESC LIMIT 1", (nome_limpo,))
    return int(df_new.iloc[0]["id"])


def _registrar_vinculo_cotacao(material_id: int, fornecedor_id: int, data_cot: str):
    existe = read(
        "SELECT id FROM fornecimentos WHERE material_id=? AND fornecedor_id=?",
        (material_id, fornecedor_id),
    )
    if existe.empty:
        write(
            "INSERT INTO fornecimentos(material_id,fornecedor_id,tipo_relacao,fabricante_ofertado,modelo_ofertado,data_interacao,observacoes) VALUES(?,?,?,?,?,?,?)",
            (material_id, fornecedor_id, "Cotou", "", "", data_cot, "Registrado automaticamente via cotação"),
        )


class StatusUpdate(BaseModel):
    status: str


class MaterialIn(BaseModel):
    codigo: Optional[str] = None
    descricao: str
    categoria: str = ""
    subcategoria: str = ""
    fabricante: str = ""
    modelo: str = ""
    codigo_fabricante: str = ""
    dn: str = ""
    de: str = ""
    pn: str = ""
    material_fabricacao: str = ""
    tipo_conexao: str = ""
    acionamento: str = ""
    aplicacao: str = ""
    palavras_chave: str = ""
    descricao_tecnica: str = ""
    status: str = "Em revisão"
    forcar_similar: bool = False


class ImportBaseJsonIn(BaseModel):
    filename: str
    file_base64: str
    nome_aba: str = "Base de itens"
    sobrescrever_existentes: bool = False


class ImportCotacaoJsonIn(BaseModel):
    filename: str
    file_base64: str
    processo: str = ""
    data_cotacao: str = ""
    nome_aba: str = ""
    fornecedor_padrao: str = ""
    frete_padrao: str = ""
    criar_materiais_faltantes: bool = True


class FornecedorIn(BaseModel):
    razao_social: str
    nome_fantasia: str = ""
    cnpj: str = ""
    contato: str = ""
    email: str = ""
    telefone: str = ""
    site: str = ""
    observacoes: str = ""


class VinculoIn(BaseModel):
    material_id: int
    fornecedor_id: int
    tipo_relacao: str = "Forneceu"
    fabricante_ofertado: str = ""
    modelo_ofertado: str = ""
    data_interacao: str = ""
    observacoes: str = ""


class CotacaoItemIn(BaseModel):
    material_id: int
    quantidade: float = 1.0
    unidade: str = "un"
    preco_unitario: float
    prazo_entrega: str = ""
    observacoes: str = ""


class CotacaoManualIn(BaseModel):
    processo: str
    data_cotacao: str
    fornecedor_id: Optional[int] = None
    fornecedor_nome: str = ""
    frete: str = ""
    observacoes: str = ""
    itens: List[CotacaoItemIn]


class AnexoUploadJsonIn(BaseModel):
    filename: str
    file_base64: str
    entidade_tipo: str = "geral"
    entidade_id: Optional[int] = None
    tipo_documento: str = "Documento técnico"
    observacoes: str = ""


class BackupRestaurarJsonIn(BaseModel):
    filename: str
    file_base64: str


@app.get("/api/resumo")
def get_resumo():
    df = read("""
        SELECT (SELECT COUNT(*) FROM materiais) AS materiais,
               (SELECT COUNT(*) FROM fornecedores) AS fornecedores,
               (SELECT COUNT(*) FROM cotacoes) AS cotacoes,
               (SELECT COUNT(*) FROM anexos) AS anexos
    """)
    row = df.iloc[0].to_dict()
    return {k: int(v or 0) for k, v in row.items()}


@app.get("/api/filtros")
def get_filtros():
    cats = read("SELECT DISTINCT categoria FROM materiais WHERE categoria IS NOT NULL AND TRIM(categoria)<>'' ORDER BY categoria")["categoria"].tolist()
    mats = read("SELECT DISTINCT material_fabricacao FROM materiais WHERE material_fabricacao IS NOT NULL AND TRIM(material_fabricacao)<>'' ORDER BY material_fabricacao")["material_fabricacao"].tolist()
    aplics = read("SELECT DISTINCT aplicacao FROM materiais WHERE aplicacao IS NOT NULL AND TRIM(aplicacao)<>'' ORDER BY aplicacao")["aplicacao"].tolist()
    return {"categorias": cats, "materiais_fabricacao": mats, "aplicacoes": aplics}


@app.get("/api/materiais")
def listar_materiais(
    q: str = "",
    categoria: str = "",
    material_fab: str = "",
    aplicacao: str = "",
    status: str = "",
    ordem: str = "codigo",
    page: int = 1,
    page_size: int = 50,
):
    df_all = read("SELECT * FROM materiais")
    if df_all.empty:
        return {"total": 0, "page": page, "page_size": page_size, "items": []}

    if "de" not in df_all.columns:
        df_all["de"] = ""
    if "aplicacao" not in df_all.columns:
        df_all["aplicacao"] = ""

    q_limpo = q.strip()
    q_norm = norm(q_limpo)
    q_dig = apenas_digitos(q_limpo)

    if q_limpo:
        def _match_row(r):
            cod_str = str(r["codigo"] or "")
            cod_dig = apenas_digitos(cod_str)
            if q_dig and re.fullmatch(r"[\d\s\-_.]+", q_limpo):
                if q_dig == cod_dig or q_dig in cod_dig:
                    return True
            elif q_dig and cod_dig == q_dig:
                return True

            campos = " ".join([
                str(r["codigo"] or ""),
                str(r["descricao"] or ""),
                str(r["dn"] or ""),
                str(r["de"] or ""),
                str(r["pn"] or ""),
                str(r["aplicacao"] or ""),
                str(r["fabricante"] or ""),
                str(r["modelo"] or ""),
                str(r["palavras_chave"] or ""),
                str(r["descricao_tecnica"] or ""),
            ])
            return q_norm in norm(campos)

        df_all = df_all[df_all.apply(_match_row, axis=1)]

    if categoria:
        df_all = df_all[df_all["categoria"] == categoria]
    if material_fab:
        df_all = df_all[df_all["material_fabricacao"] == material_fab]
    if aplicacao:
        df_all = df_all[df_all["aplicacao"] == aplicacao]
    if status:
        df_all = df_all[df_all["status"] == status]

    total = int(len(df_all))
    if total == 0:
        return {"total": 0, "page": page, "page_size": page_size, "items": []}

    def _cod_num_key(v):
        d = apenas_digitos(v)
        return (0, int(d)) if d.isdigit() else (1, 999999999)

    if ordem == "codigo":
        df_all = df_all.assign(
            _has_cod=df_all["codigo"].apply(lambda x: 1 if str(x or "").strip() else 0),
            _num_k=df_all["codigo"].apply(lambda x: _cod_num_key(x)[1]),
        ).sort_values(by=["_has_cod", "_num_k", "descricao"], ascending=[False, True, True]).drop(columns=["_has_cod", "_num_k"])
    elif ordem == "descricao_asc":
        df_all = df_all.sort_values(by=["descricao", "id"], ascending=[True, True])
    elif ordem == "descricao_desc":
        df_all = df_all.sort_values(by=["descricao", "id"], ascending=[False, True])
    elif ordem == "categoria":
        df_all = df_all.sort_values(by=["categoria", "descricao"], ascending=[True, True])
    elif ordem == "dn":
        df_all = df_all.sort_values(by=["dn", "descricao"], ascending=[True, True])
    elif ordem == "de":
        df_all = df_all.sort_values(by=["de", "descricao"], ascending=[True, True])
    elif ordem == "recentes":
        df_all = df_all.sort_values(by=["id"], ascending=[False])

    offset = (max(1, page) - 1) * page_size
    rows = df_all.iloc[offset:offset + page_size]

    ids = [int(x) for x in rows["id"].tolist()]
    ph = ",".join(["?"] * len(ids))

    hist = read(f"""
        SELECT ci.material_id, f.razao_social AS fornecedor, ci.preco_unitario, c.observacoes AS cot_obs, ci.observacoes AS item_obs
        FROM cotacao_itens ci
        JOIN fornecedores f ON f.id = ci.fornecedor_id
        JOIN cotacoes c ON c.id = ci.cotacao_id
        WHERE ci.material_id IN ({ph})
        ORDER BY ci.preco_unitario ASC
    """, ids).fillna("")

    resumo_preco = {}
    if not hist.empty:
        for mid, grp in hist.groupby("material_id"):
            melhor_row = grp.iloc[0]
            frete_melhor = _extrair_frete_texto(f"{melhor_row.get('cot_obs', '')} {melhor_row.get('item_obs', '')}")
            if not frete_melhor:
                for _, gr in grp.iterrows():
                    f_try = _extrair_frete_texto(f"{gr.get('cot_obs', '')} {gr.get('item_obs', '')}")
                    if f_try:
                        frete_melhor = f_try
                        break
            resumo_preco[int(mid)] = {
                "menor_preco": float(grp["preco_unitario"].min()),
                "melhor_fornecedor": str(melhor_row["fornecedor"]),
                "qtd_cotacoes": int(len(grp)),
                "frete": frete_melhor,
            }

    items = []
    for _, r in rows.iterrows():
        mid = int(r["id"])
        info_p = resumo_preco.get(mid, {"menor_preco": None, "melhor_fornecedor": None, "qtd_cotacoes": 0, "frete": ""})
        item = {k: (None if pd.isna(v) else v) for k, v in r.to_dict().items()}
        item.update(info_p)
        items.append(item)

    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.get("/api/materiais/por-material-fabricacao")
def listar_por_material_fabricacao(q: str = "", material_fab: str = ""):
    df_m = read("SELECT * FROM materiais").fillna("")
    if df_m.empty:
        return {"grupos": []}

    if "aplicacao" not in df_m.columns:
        df_m["aplicacao"] = ""

    if q.strip():
        qn = norm(q)
        df_m = df_m[df_m.apply(
            lambda r: qn in norm(f"{r['codigo']} {r['descricao']} {r['material_fabricacao']} {r['aplicacao']} {r['dn']} {r['de']} {r['categoria']}"),
            axis=1,
        )]

    if material_fab.strip():
        mfn = norm(material_fab)
        df_m = df_m[df_m.apply(lambda r: norm(r["material_fabricacao"]) == mfn, axis=1)]

    df_f = read("SELECT id, razao_social, nome_fantasia, telefone, email, contato FROM fornecedores").fillna("")
    forn_map = {
        int(r["id"]): {
            "id": int(r["id"]),
            "nome": str(r["razao_social"]).strip(),
            "nome_fantasia": str(r["nome_fantasia"]).strip(),
            "telefone": str(r["telefone"]).strip(),
            "email": str(r["email"]).strip(),
            "contato": str(r["contato"]).strip(),
        }
        for _, r in df_f.iterrows()
    }

    df_v = read("SELECT material_id, fornecedor_id, tipo_relacao, fabricante_ofertado FROM fornecimentos").fillna("")
    df_ci = read("SELECT material_id, fornecedor_id, preco_unitario FROM cotacao_itens").fillna("")

    mat_forns = {}
    for _, r in df_v.iterrows():
        mid = int(r["material_id"])
        fid = int(r["fornecedor_id"])
        if fid not in forn_map:
            continue
        mat_forns.setdefault(mid, {})
        if fid not in mat_forns[mid]:
            mat_forns[mid][fid] = {
                **forn_map[fid],
                "origem": str(r["tipo_relacao"] or "Fornece"),
                "fabricante": str(r["fabricante_ofertado"] or ""),
            }

    for _, r in df_ci.iterrows():
        mid = int(r["material_id"])
        fid = int(r["fornecedor_id"])
        if fid not in forn_map:
            continue
        mat_forns.setdefault(mid, {})
        if fid not in mat_forns[mid]:
            mat_forns[mid][fid] = {
                **forn_map[fid],
                "origem": "Cotou",
                "fabricante": "",
            }

    grupos_dict = {}
    for _, rm in df_m.iterrows():
        mid = int(rm["id"])
        mat_nome = str(rm["material_fabricacao"] or "").strip() or "Não especificado"
        grupos_dict.setdefault(mat_nome, {
            "material_fabricacao": mat_nome,
            "qtd_itens": 0,
            "itens": [],
            "fornecedores_map": {},
        })
        grp = grupos_dict[mat_nome]
        grp["qtd_itens"] += 1
        grp["itens"].append({
            "id": mid,
            "codigo": str(rm["codigo"] or ""),
            "descricao": str(rm["descricao"] or ""),
            "aplicacao": str(rm.get("aplicacao", "") or ""),
            "dn": str(rm["dn"] or ""),
            "de": str(rm["de"] or ""),
            "status": str(rm["status"] or ""),
        })
        for fid, fdata in mat_forns.get(mid, {}).items():
            grp["fornecedores_map"][fid] = fdata

    grupos_lista = []
    for nome_mat in sorted(grupos_dict.keys(), key=lambda s: (s == "Não especificado", s.lower())):
        g = grupos_dict[nome_mat]
        forns_ord = sorted(g["fornecedores_map"].values(), key=lambda x: x["nome"].lower())
        grupos_lista.append({
            "material_fabricacao": nome_mat,
            "qtd_itens": g["qtd_itens"],
            "qtd_fornecedores": len(forns_ord),
            "fornecedores": forns_ord,
            "itens": g["itens"],
        })

    return {"grupos": grupos_lista}


@app.get("/api/materiais/{material_id}")
def detalhe_material(material_id: int):
    df_m = read("SELECT * FROM materiais WHERE id=?", (material_id,))
    if df_m.empty:
        raise HTTPException(status_code=404, detail="Material não encontrado")

    mat = {k: (None if pd.isna(v) else v) for k, v in df_m.iloc[0].to_dict().items()}

    precos = read("""
        SELECT c.id AS cot_id, c.data_cotacao AS data, c.processo, c.observacoes AS cot_obs,
               f.razao_social AS fornecedor, ci.quantidade AS qtd, ci.unidade AS unid,
               ci.preco_unitario, (ci.quantidade * ci.preco_unitario) AS subtotal,
               ci.prazo_entrega AS prazo, ci.observacoes AS obs
        FROM cotacao_itens ci
        JOIN cotacoes c ON c.id = ci.cotacao_id
        JOIN fornecedores f ON f.id = ci.fornecedor_id
        WHERE ci.material_id=?
        ORDER BY ci.preco_unitario ASC, c.data_cotacao DESC
    """, (material_id,)).fillna("")

    lista_precos = []
    frete_resumo = ""
    for _, p in precos.iterrows():
        f_item = _extrair_frete_texto(f"{p.get('cot_obs', '')} {p.get('obs', '')}")
        if f_item and not frete_resumo:
            frete_resumo = f_item
        lista_precos.append({
            "cot_id": int(p["cot_id"]),
            "data": str(p["data"]),
            "processo": str(p["processo"]),
            "fornecedor": str(p["fornecedor"]),
            "qtd": float(p["qtd"] or 0),
            "unid": str(p["unid"] or "un"),
            "preco_unitario": float(p["preco_unitario"] or 0),
            "subtotal": float(p["subtotal"] or 0),
            "prazo": str(p["prazo"]),
            "frete": f_item,
            "obs": str(p["obs"]),
        })

    mat["frete"] = frete_resumo

    fornecedores = read("""
        SELECT f.razao_social AS fornecedor, r.tipo_relacao AS relacao,
               r.fabricante_ofertado AS fabricante, r.modelo_ofertado AS modelo, r.data_interacao AS data
        FROM fornecimentos r
        JOIN fornecedores f ON f.id = r.fornecedor_id
        WHERE r.material_id=?
        ORDER BY r.data_interacao DESC
    """, (material_id,))

    docs = read("""
        SELECT id, tipo_documento, nome_original, data_upload, observacoes
        FROM anexos
        WHERE entidade_tipo='material' AND entidade_id=?
        ORDER BY id DESC
    """, (material_id,))

    return {
        "material": mat,
        "precos": lista_precos,
        "fornecedores": fornecedores.fillna("").to_dict(orient="records"),
        "documentos": docs.fillna("").to_dict(orient="records"),
    }


@app.patch("/api/materiais/{material_id}/status")
def atualizar_status(material_id: int, body: StatusUpdate):
    write("UPDATE materiais SET status=? WHERE id=?", (body.status, material_id))
    return {"ok": True, "status": body.status}


@app.get("/api/meta-cadastros")
def get_meta_cadastros():
    kpis = read("""
        SELECT (SELECT COUNT(*) FROM materiais) AS tot_m,
               (SELECT COUNT(*) FROM materiais WHERE status='Validado') AS val_m,
               (SELECT COUNT(*) FROM materiais WHERE status='Em revisão') AS rev_m,
               (SELECT COUNT(*) FROM fornecedores) AS tot_f,
               (SELECT COUNT(*) FROM fornecimentos) AS tot_v
    """).iloc[0].to_dict()
    mats = read("SELECT id, codigo, descricao, dn, de FROM materiais ORDER BY descricao").fillna("").to_dict(orient="records")
    forns = read("SELECT id, razao_social FROM fornecedores ORDER BY razao_social").fillna("").to_dict(orient="records")
    cots = read("SELECT id, processo, data_cotacao FROM cotacoes ORDER BY id DESC").fillna("").to_dict(orient="records")
    return {
        "kpis": {k: int(v or 0) for k, v in kpis.items()},
        "opcoes": {
            "categorias": CATEGORIAS,
            "materiais_fabricacao": MATERIAIS_FAB,
            "conexoes": CONEXOES,
            "acionamentos": ACIONAMENTOS,
            "aplicacoes": APLICACOES,
            "status": STATUS_MAT,
            "tipos_relacao": ["Forneceu", "Cotou", "Forneceu similar"],
            "fretes": ["", "CIF", "FOB", "EXW", "DDP", "FCA"],
        },
        "materiais_resumo": mats,
        "fornecedores_resumo": forns,
        "cotacoes_resumo": cots,
    }


@app.get("/api/gestao/materiais")
def listar_gestao_materiais(q: str = "", status: str = ""):
    df = read("SELECT * FROM materiais ORDER BY id DESC").fillna("")
    if "de" not in df.columns:
        df["de"] = ""
    if "aplicacao" not in df.columns:
        df["aplicacao"] = ""
    if q.strip():
        t = norm(q)
        td = apenas_digitos(q)
        df = df[df.apply(
            lambda r: (td and td in apenas_digitos(r["codigo"])) or (t in norm(f"{r['codigo']} {r['descricao']} {r['dn']} {r['de']} {r['material_fabricacao']} {r['aplicacao']} {r['categoria']}")),
            axis=1,
        )]
    if status:
        df = df[df["status"] == status]
    return df.to_dict(orient="records")


@app.post("/api/gestao/materiais")
def criar_material(body: MaterialIn):
    if not body.descricao.strip():
        raise HTTPException(status_code=400, detail="Descrição é obrigatória.")

    cod_limpo = _limpar_codigo_numerico(body.codigo)
    existentes = read("SELECT id, codigo, descricao, fabricante, modelo, dn, de, pn, status FROM materiais").fillna("")
    desc_n, fab_n, mod_n, dn_n, de_n = norm(body.descricao), norm(body.fabricante), norm(body.modelo), norm(body.dn), norm(body.de)

    if not existentes.empty:
        dup_exatos = existentes[existentes.apply(
            lambda r: bool(
                norm(r["descricao"]) == desc_n
                and norm(r["fabricante"]) == fab_n
                and norm(r["modelo"]) == mod_n
                and norm(r["dn"]) == dn_n
                and norm(r.get("de", "")) == de_n
            ),
            axis=1,
        )]
        if not dup_exatos.empty:
            raise HTTPException(status_code=409, detail="Este material já está cadastrado com os mesmos dados.")

        mesma_desc = existentes[existentes.apply(lambda r: bool(norm(r["descricao"]) == desc_n), axis=1)]
        if not mesma_desc.empty and not body.forcar_similar:
            raise HTTPException(status_code=409, detail="Já existe material com essa descrição. Marque 'forçar cadastro' para confirmar.")

    dn_auto, de_auto, pn_auto, mat_auto, cat_auto, aplic_auto = extrair_specs_descricao(body.descricao.strip())
    try:
        write(
            """INSERT INTO materiais(codigo,descricao,categoria,subcategoria,fabricante,modelo,
               codigo_fabricante,dn,de,pn,material_fabricacao,tipo_conexao,
               acionamento,aplicacao,palavras_chave,descricao_tecnica,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cod_limpo or None, body.descricao.strip(),
                body.categoria or cat_auto, body.subcategoria.strip(), body.fabricante.strip(),
                body.modelo.strip(), body.codigo_fabricante.strip(),
                body.dn.strip() or dn_auto, body.de.strip() or de_auto,
                body.pn.strip() or pn_auto, body.material_fabricacao or mat_auto, body.tipo_conexao,
                body.acionamento, body.aplicacao or aplic_auto, body.palavras_chave.strip(), body.descricao_tecnica.strip(),
                body.status or "Em revisão",
            ),
        )
    except Exception as err:
        if _is_unique_violation(err):
            raise HTTPException(status_code=409, detail="Código já cadastrado.")
        raise HTTPException(status_code=500, detail=str(err))
    return {"ok": True}


@app.put("/api/gestao/materiais/{material_id}")
def atualizar_material(material_id: int, body: MaterialIn):
    if not body.descricao.strip():
        raise HTTPException(status_code=400, detail="Descrição é obrigatória.")
    cod_limpo = _limpar_codigo_numerico(body.codigo)
    try:
        write(
            """UPDATE materiais SET codigo=?, descricao=?, categoria=?, subcategoria=?, fabricante=?, modelo=?,
               codigo_fabricante=?, dn=?, de=?, pn=?, material_fabricacao=?, tipo_conexao=?,
               acionamento=?, aplicacao=?, palavras_chave=?, descricao_tecnica=?, status=? WHERE id=?""",
            (
                cod_limpo or None, body.descricao.strip(), body.categoria,
                body.subcategoria.strip(), body.fabricante.strip(), body.modelo.strip(),
                body.codigo_fabricante.strip(), body.dn.strip(), body.de.strip(), body.pn.strip(),
                body.material_fabricacao, body.tipo_conexao, body.acionamento, body.aplicacao,
                body.palavras_chave.strip(), body.descricao_tecnica.strip(), body.status, material_id,
            ),
        )
    except Exception as err:
        if _is_unique_violation(err):
            raise HTTPException(status_code=409, detail="Código já pertence a outro material.")
        raise HTTPException(status_code=500, detail=str(err))
    return {"ok": True}


@app.delete("/api/gestao/materiais/{material_id}")
def excluir_material(material_id: int):
    write("DELETE FROM anexos WHERE entidade_tipo='material' AND entidade_id=?", (material_id,))
    write("DELETE FROM cotacao_itens WHERE material_id=?", (material_id,))
    write("DELETE FROM fornecimentos WHERE material_id=?", (material_id,))
    write("DELETE FROM materiais WHERE id=?", (material_id,))
    return {"ok": True}


@app.post("/api/gestao/materiais/preencher-specs")
def preencher_specs_pendentes():
    df_pend = read(
        """SELECT id, descricao, material_fabricacao, categoria, dn, de, pn, aplicacao
           FROM materiais
           WHERE material_fabricacao IS NULL OR TRIM(material_fabricacao)=''
              OR categoria IS NULL OR TRIM(categoria)=''
              OR dn IS NULL OR TRIM(dn)=''
              OR de IS NULL OR TRIM(de)=''
              OR pn IS NULL OR TRIM(pn)=''
              OR aplicacao IS NULL OR TRIM(aplicacao)=''"""
    ).fillna("")
    atualizados = 0
    for _, rm in df_pend.iterrows():
        dn_d, de_d, pn_d, mat_d, cat_d, aplic_d = extrair_specs_descricao(rm["descricao"] or "")
        cur_mat = (rm["material_fabricacao"] or "").strip()
        cur_cat = (rm["categoria"] or "").strip()
        cur_dn = (rm["dn"] or "").strip()
        cur_de = (rm["de"] or "").strip()
        cur_pn = (rm["pn"] or "").strip()
        cur_aplic = (rm.get("aplicacao", "") or "").strip()
        novo_mat = cur_mat or mat_d
        novo_cat = cur_cat or cat_d
        novo_dn = cur_dn or dn_d
        novo_de = cur_de or de_d
        novo_pn = cur_pn or pn_d
        novo_aplic = cur_aplic or aplic_d
        if (novo_mat, novo_cat, novo_dn, novo_de, novo_pn, novo_aplic) != (cur_mat, cur_cat, cur_dn, cur_de, cur_pn, cur_aplic):
            write(
                "UPDATE materiais SET material_fabricacao=?, categoria=?, dn=?, de=?, pn=?, aplicacao=? WHERE id=?",
                (novo_mat, novo_cat, novo_dn, novo_de, novo_pn, novo_aplic, int(rm["id"])),
            )
            atualizados += 1
    return {"atualizados": atualizados}


@app.post("/api/gestao/materiais/importar-base-json")
def importar_base_itens_json(body: ImportBaseJsonIn):
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo:
            raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

        nome_arq = (body.filename or "").lower()
        registros = []
        avisos_nao_adicionados = []

        if nome_arq.endswith(".json"):
            parsed = json.loads(conteudo.decode("utf-8", errors="ignore"))
            lista_obj = parsed if isinstance(parsed, list) else parsed.get("itens") or parsed.get("materiais") or []
            for obj in lista_obj:
                if not isinstance(obj, dict):
                    continue
                desc_val = str(obj.get("descricao") or obj.get("discriminacao") or obj.get("material") or "").strip()
                cod_limpo = _limpar_codigo_numerico(obj.get("codigo") or obj.get("item") or "")
                dn_a, de_a, pn_a, mat_a, cat_a, aplic_a = extrair_specs_descricao(desc_val) if desc_val else ("", "", "", "", "", "")
                dn_v = str(obj.get("dn") or "").strip() or dn_a
                de_v = str(obj.get("de") or "").strip() or de_a
                ok_item, motivo = _validar_item_minimo(desc_val, dn_v, de_v, exigir_preco=False)
                if not ok_item:
                    avisos_nao_adicionados.append({"item": desc_val or cod_limpo or "Sem descrição", "motivo": motivo})
                    continue
                registros.append({
                    "codigo": cod_limpo,
                    "descricao": desc_val,
                    "categoria": str(obj.get("categoria") or "").strip() or cat_a,
                    "material_fabricacao": _mapear_sigla_material(obj.get("material_fabricacao") or obj.get("material")) or str(obj.get("material_fabricacao") or "").strip() or mat_a,
                    "dn": dn_v,
                    "de": de_v,
                    "pn": str(obj.get("pn") or "").strip() or pn_a,
                    "aplicacao": str(obj.get("aplicacao") or "").strip() or aplic_a,
                    "descricao_tecnica": str(obj.get("descricao_tecnica") or obj.get("unidade") or "").strip(),
                })
        elif nome_arq.endswith(".txt"):
            for it in _parse_itens_de_texto_cotacao(conteudo.decode("utf-8", errors="ignore")):
                dn_a, de_a, pn_a, mat_a, cat_a, aplic_a = extrair_specs_descricao(it["descricao"])
                ok_item, motivo = _validar_item_minimo(it["descricao"], dn_a, de_a, exigir_preco=False)
                if not ok_item:
                    avisos_nao_adicionados.append({"item": it["descricao"], "motivo": motivo})
                    continue
                registros.append({
                    "codigo": it["codigo"],
                    "descricao": it["descricao"],
                    "categoria": cat_a,
                    "material_fabricacao": mat_a,
                    "dn": dn_a,
                    "de": de_a,
                    "pn": pn_a,
                    "aplicacao": aplic_a,
                    "descricao_tecnica": f"Unidade base: {it['unidade']}" if it.get("unidade") else "",
                })
        elif nome_arq.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(conteudo), sep=None, engine="python")
            col_desc = next((c for c in df.columns if _norm_sem_acento(c) in {"descricao", "discriminacao", "material"}), None)
            col_cod = next((c for c in df.columns if _norm_sem_acento(c) in {"item", "codigo", "cod"}), None)
            col_dn = next((c for c in df.columns if _norm_sem_acento(c) in {"dn", "diametro nominal"}), None)
            col_de = next((c for c in df.columns if _norm_sem_acento(c) in {"de", "diametro externo"}), None)
            col_aplic = next((c for c in df.columns if _norm_sem_acento(c) in {"aplicacao", "sistema", "uso"}), None)
            if not col_desc:
                raise HTTPException(status_code=400, detail="Coluna 'Descrição' não encontrada no CSV.")
            for _, r in df.iterrows():
                desc_val = str(r[col_desc]).strip() if pd.notna(r[col_desc]) else ""
                cod_v = _limpar_codigo_numerico(r[col_cod]) if col_cod and pd.notna(r[col_cod]) else ""
                if not desc_val and not cod_v:
                    continue
                dn_a, de_a, pn_a, mat_a, cat_a, aplic_a = extrair_specs_descricao(desc_val) if desc_val else ("", "", "", "", "", "")
                dn_v = (str(r[col_dn]).strip() if col_dn and pd.notna(r[col_dn]) else "") or dn_a
                de_v = (str(r[col_de]).strip() if col_de and pd.notna(r[col_de]) else "") or de_a
                ok_item, motivo = _validar_item_minimo(desc_val, dn_v, de_v, exigir_preco=False)
                if not ok_item:
                    avisos_nao_adicionados.append({"item": desc_val or cod_v or "Sem descrição", "motivo": motivo})
                    continue
                registros.append({
                    "codigo": cod_v,
                    "descricao": desc_val,
                    "categoria": cat_a,
                    "material_fabricacao": mat_a,
                    "dn": dn_v,
                    "de": de_v,
                    "pn": pn_a,
                    "aplicacao": (str(r[col_aplic]).strip() if col_aplic and pd.notna(r[col_aplic]) else "") or aplic_a,
                    "descricao_tecnica": "",
                })
        else:
            xl = _abrir_excel_flexivel(conteudo, nome_arq)
            aba_alvo = (body.nome_aba or "").strip() or "Base de itens"
            if aba_alvo not in xl.sheet_names:
                aba_match = next((s for s in xl.sheet_names if _norm_sem_acento(s) == _norm_sem_acento(aba_alvo)), None)
                if aba_match:
                    aba_alvo = aba_match
                elif len(xl.sheet_names) == 1:
                    aba_alvo = xl.sheet_names[0]
                else:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Aba '{aba_alvo}' não encontrada. Abas disponíveis: {', '.join(xl.sheet_names)}",
                    )
            df_raw = xl.parse(sheet_name=aba_alvo, header=None)
            if df_raw.empty:
                return {"inseridos": 0, "atualizados": 0, "ignorados": 0, "linhas_lidas": 0, "avisos_nao_adicionados": []}

            header_idx = None
            for idx, row in df_raw.iterrows():
                vals = {_norm_sem_acento(v) for v in row.tolist() if pd.notna(v)}
                if (vals & {"descricao", "discriminacao"}) and (vals & {"item", "codigo", "cod"}):
                    header_idx = idx
                    break
            if header_idx is None:
                header_idx = 0

            df = df_raw.iloc[header_idx + 1:].copy()
            raw_cols = df_raw.iloc[header_idx].tolist()
            cols_unicas, cont = [], {}
            for i, c in enumerate(raw_cols):
                nc = str(c).strip() if pd.notna(c) else f"col_{i}"
                cont[nc] = cont.get(nc, -1) + 1
                cols_unicas.append(f"{nc}_{cont[nc]}" if cont[nc] > 0 else nc)
            df.columns = cols_unicas

            def _achar(candidatos):
                cands = [_norm_sem_acento(x) for x in candidatos]
                for c in df.columns:
                    if _norm_sem_acento(c) in cands:
                        return c
                return None

            col_desc = _achar(["Descrição", "Descricao", "Discriminação", "Discriminacao"])
            col_mat = _achar(["Material"])
            col_unid = _achar(["Unidade de medida", "Unidade", "Unid"])
            col_cod = _achar(["Item", "Código", "Codigo", "Cod"])
            col_dn = _achar(["DN", "Diametro Nominal", "Diâmetro Nominal"])
            col_de = _achar(["DE", "Diametro Externo", "Diâmetro Externo"])
            col_aplic = _achar(["Aplicação", "Aplicacao", "Sistema", "Uso"])
            if not col_desc:
                raise HTTPException(status_code=400, detail="Coluna 'Descrição' não encontrada.")

            for _, r in df.iterrows():
                desc_val = str(r[col_desc]).strip() if pd.notna(r[col_desc]) else ""
                cod_limpo = _limpar_codigo_numerico(r[col_cod] if col_cod and col_cod in df.columns else None)
                if not desc_val and not cod_limpo:
                    continue
                if _norm_sem_acento(desc_val) in ("descricao", "discriminacao", "lista base de itens"):
                    continue
                sigla_mat = str(r[col_mat]).strip() if (col_mat and pd.notna(r[col_mat])) else ""
                unid_limpa = str(r[col_unid]).strip() if (col_unid and pd.notna(r[col_unid])) else ""
                dn_col_v = str(r[col_dn]).strip() if (col_dn and pd.notna(r[col_dn])) else ""
                de_col_v = str(r[col_de]).strip() if (col_de and pd.notna(r[col_de])) else ""
                aplic_col_v = str(r[col_aplic]).strip() if (col_aplic and pd.notna(r[col_aplic])) else ""

                dn_a, de_a, pn_a, mat_a, cat_a, aplic_a = extrair_specs_descricao(desc_val) if desc_val else ("", "", "", "", "", "")
                dn_v = dn_col_v or dn_a
                de_v = de_col_v or de_a

                ok_item, motivo = _validar_item_minimo(desc_val, dn_v, de_v, exigir_preco=False)
                if not ok_item:
                    avisos_nao_adicionados.append({"item": desc_val or cod_limpo or "Sem descrição", "motivo": motivo})
                    continue

                mat_map = _mapear_sigla_material(sigla_mat) or mat_a
                if sigla_mat.upper() == "SER" and not cat_a:
                    cat_a = "Serviços / Engenharia"
                registros.append({
                    "codigo": cod_limpo,
                    "descricao": desc_val,
                    "categoria": cat_a,
                    "material_fabricacao": mat_map,
                    "dn": dn_v,
                    "de": de_v,
                    "pn": pn_a,
                    "aplicacao": aplic_col_v or aplic_a,
                    "descricao_tecnica": f"Unidade base: {unid_limpa}" if unid_limpa else "",
                })

        cods_exist = {
            _limpar_codigo_numerico(x)
            for x in read("SELECT codigo FROM materiais WHERE codigo IS NOT NULL AND TRIM(codigo)<>''")["codigo"].tolist()
            if _limpar_codigo_numerico(x)
        }
        for reg in registros:
            if reg["codigo"]:
                cods_exist.add(reg["codigo"])
        max_num = max([int(x) for x in cods_exist if x.isdigit()], default=0)

        inseridos = atualizados = ignorados = 0
        for reg in registros:
            if not reg["codigo"]:
                while True:
                    max_num += 1
                    if str(max_num) not in cods_exist:
                        reg["codigo"] = str(max_num)
                        cods_exist.add(reg["codigo"])
                        break

            _, acao = _obter_ou_enriquecer_material(
                codigo=reg["codigo"],
                descricao=reg["descricao"],
                categoria=reg["categoria"],
                material_fabricacao=reg["material_fabricacao"],
                dn=reg["dn"],
                de=reg["de"],
                pn=reg["pn"],
                aplicacao=reg.get("aplicacao", ""),
                descricao_tecnica=reg["descricao_tecnica"],
                criar_se_nao_existir=True,
                sobrescrever_existentes=body.sobrescrever_existentes,
            )
            if acao == "criado":
                inseridos += 1
            elif acao == "atualizado":
                atualizados += 1
            else:
                ignorados += 1

        return {
            "inseridos": inseridos,
            "atualizados": atualizados,
            "ignorados": ignorados + len(avisos_nao_adicionados),
            "linhas_lidas": len(registros) + len(avisos_nao_adicionados),
            "avisos_nao_adicionados": avisos_nao_adicionados,
        }
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro interno ao importar Base de itens: {type(exc).__name__}: {exc}")


@app.get("/api/gestao/fornecedores")
def listar_fornecedores(q: str = ""):
    df = read("""
        SELECT f.*,
               (SELECT COUNT(*) FROM cotacao_itens ci WHERE ci.fornecedor_id = f.id) AS qtd_cots,
               (SELECT COUNT(DISTINCT r.material_id) FROM fornecimentos r WHERE r.fornecedor_id = f.id) AS qtd_mats
        FROM fornecedores f ORDER BY f.razao_social ASC
    """).fillna("")
    if q.strip():
        t = norm(q)
        df = df[df.apply(lambda r: t in norm(f"{r['razao_social']} {r['nome_fantasia']} {r['cnpj']} {r['contato']} {r['email']}"), axis=1)]
    return df.to_dict(orient="records")


@app.post("/api/gestao/fornecedores")
def criar_fornecedor(body: FornecedorIn):
    if not body.razao_social.strip():
        raise HTTPException(status_code=400, detail="Razão social é obrigatória.")
    f_exist = read("SELECT id, razao_social, cnpj FROM fornecedores")
    razao_n, cnpj_d = norm(body.razao_social), apenas_digitos(body.cnpj)
    if not f_exist.empty and not f_exist[f_exist.apply(
        lambda r: bool(norm(r["razao_social"]) == razao_n or (cnpj_d != "" and apenas_digitos(r["cnpj"]) == cnpj_d)),
        axis=1,
    )].empty:
        raise HTTPException(status_code=409, detail="Já existe fornecedor com esta Razão Social ou CNPJ.")
    write(
        "INSERT INTO fornecedores(razao_social,nome_fantasia,cnpj,contato,email,telefone,site,observacoes) VALUES(?,?,?,?,?,?,?,?)",
        (body.razao_social.strip(), body.nome_fantasia.strip(), body.cnpj.strip(), body.contato.strip(), body.email.strip(), body.telefone.strip(), body.site.strip(), body.observacoes.strip()),
    )
    return {"ok": True}


@app.put("/api/gestao/fornecedores/{fornecedor_id}")
def atualizar_fornecedor(fornecedor_id: int, body: FornecedorIn):
    if not body.razao_social.strip():
        raise HTTPException(status_code=400, detail="Razão social é obrigatória.")
    outros = read("SELECT id, razao_social, cnpj FROM fornecedores WHERE id<>?", (fornecedor_id,))
    razao_n, cnpj_d = norm(body.razao_social), apenas_digitos(body.cnpj)
    if not outros.empty and not outros[outros.apply(
        lambda r: bool(norm(r["razao_social"]) == razao_n or (cnpj_d != "" and apenas_digitos(r["cnpj"]) == cnpj_d)),
        axis=1,
    )].empty:
        raise HTTPException(status_code=409, detail="Já existe outro fornecedor com esta Razão Social ou CNPJ.")
    write(
        "UPDATE fornecedores SET razao_social=?, nome_fantasia=?, cnpj=?, contato=?, email=?, telefone=?, site=?, observacoes=? WHERE id=?",
        (body.razao_social.strip(), body.nome_fantasia.strip(), body.cnpj.strip(), body.contato.strip(), body.email.strip(), body.telefone.strip(), body.site.strip(), body.observacoes.strip(), fornecedor_id),
    )
    return {"ok": True}


@app.delete("/api/gestao/fornecedores/{fornecedor_id}")
def excluir_fornecedor(fornecedor_id: int):
    write("DELETE FROM anexos WHERE entidade_tipo='fornecedor' AND entidade_id=?", (fornecedor_id,))
    write("DELETE FROM cotacao_itens WHERE fornecedor_id=?", (fornecedor_id,))
    write("DELETE FROM fornecimentos WHERE fornecedor_id=?", (fornecedor_id,))
    write("DELETE FROM fornecedores WHERE id=?", (fornecedor_id,))
    return {"ok": True}


@app.get("/api/gestao/vinculos")
def listar_vinculos():
    return read("""
        SELECT m.descricao AS material, f.razao_social AS fornecedor,
               r.tipo_relacao AS relacao, r.fabricante_ofertado AS fabricante,
               r.data_interacao AS data
        FROM fornecimentos r
        JOIN materiais m ON m.id=r.material_id
        JOIN fornecedores f ON f.id=r.fornecedor_id
        ORDER BY r.id DESC
    """).fillna("").to_dict(orient="records")


@app.post("/api/gestao/vinculos")
def criar_vinculo(body: VinculoIn):
    write(
        "INSERT INTO fornecimentos(material_id,fornecedor_id,tipo_relacao,fabricante_ofertado,modelo_ofertado,data_interacao,observacoes) VALUES(?,?,?,?,?,?,?)",
        (body.material_id, body.fornecedor_id, body.tipo_relacao, body.fabricante_ofertado.strip(), body.modelo_ofertado.strip(), body.data_interacao, body.observacoes.strip()),
    )
    return {"ok": True}


@app.post("/api/gestao/vinculos/sincronizar")
def sincronizar_vinculos():
    pares = read("""
        SELECT DISTINCT ci.material_id, ci.fornecedor_id, MAX(c.data_cotacao) AS dt
        FROM cotacao_itens ci
        JOIN cotacoes c ON c.id = ci.cotacao_id
        WHERE NOT EXISTS (
            SELECT 1 FROM fornecimentos f
            WHERE f.material_id = ci.material_id AND f.fornecedor_id = ci.fornecedor_id
        )
        GROUP BY ci.material_id, ci.fornecedor_id
    """)
    for _, r in pares.iterrows():
        write(
            "INSERT INTO fornecimentos(material_id,fornecedor_id,tipo_relacao,fabricante_ofertado,modelo_ofertado,data_interacao,observacoes) VALUES(?,?,?,?,?,?,?)",
            (int(r["material_id"]), int(r["fornecedor_id"]), "Cotou", "", "", str(r["dt"] or ""), "Vinculado automaticamente a partir do histórico de cotações"),
        )
    return {"criados": len(pares)}


@app.get("/api/cotacoes")
def listar_cotacoes(q: str = ""):
    df = read("""
        SELECT c.id, c.processo, c.data_cotacao, c.observacoes,
               COUNT(ci.id) AS qtd_itens,
               COUNT(DISTINCT ci.fornecedor_id) AS qtd_fornecedores,
               COALESCE(SUM(ci.quantidade * ci.preco_unitario), 0) AS valor_total
        FROM cotacoes c
        LEFT JOIN cotacao_itens ci ON ci.cotacao_id = c.id
        GROUP BY c.id, c.processo, c.data_cotacao, c.observacoes
        ORDER BY c.id DESC
    """).fillna("")
    if q.strip():
        t = norm(q)
        df = df[df.apply(lambda r: t in norm(f"{r['processo']} {r['data_cotacao']} {r['observacoes']}"), axis=1)]
    rows = []
    for _, r in df.iterrows():
        obs_str = str(r["observacoes"])
        rows.append({
            "id": int(r["id"]),
            "processo": str(r["processo"]),
            "data_cotacao": str(r["data_cotacao"]),
            "frete": _extrair_frete_texto(obs_str),
            "observacoes": obs_str,
            "qtd_itens": int(r["qtd_itens"] or 0),
            "qtd_fornecedores": int(r["qtd_fornecedores"] or 0),
            "valor_total": float(r["valor_total"] or 0.0),
        })
    return rows


@app.get("/api/cotacoes/{cotacao_id}")
def detalhe_cotacao(cotacao_id: int):
    df_c = read("SELECT * FROM cotacoes WHERE id=?", (cotacao_id,))
    if df_c.empty:
        raise HTTPException(status_code=404, detail="Cotação não encontrada.")
    cot = df_c.iloc[0].fillna("").to_dict()
    cot["id"] = int(cot["id"])
    cot["frete"] = _extrair_frete_texto(str(cot.get("observacoes", "")))

    itens = read("""
        SELECT ci.id, ci.material_id, m.codigo, m.descricao AS material,
               f.razao_social AS fornecedor, ci.quantidade, ci.unidade,
               ci.preco_unitario, (ci.quantidade * ci.preco_unitario) AS subtotal,
               ci.prazo_entrega, ci.observacoes
        FROM cotacao_itens ci
        JOIN materiais m ON m.id = ci.material_id
        JOIN fornecedores f ON f.id = ci.fornecedor_id
        WHERE ci.cotacao_id=?
        ORDER BY ci.id ASC
    """, (cotacao_id,)).fillna("")

    lista_itens = []
    for _, r in itens.iterrows():
        lista_itens.append({
            "id": int(r["id"]),
            "material_id": int(r["material_id"]),
            "codigo": str(r["codigo"]),
            "material": str(r["material"]),
            "fornecedor": str(r["fornecedor"]),
            "quantidade": float(r["quantidade"] or 0),
            "unidade": str(r["unidade"] or "un"),
            "preco_unitario": float(r["preco_unitario"] or 0),
            "subtotal": float(r["subtotal"] or 0),
            "prazo_entrega": str(r["prazo_entrega"]),
            "frete": _extrair_frete_texto(str(r["observacoes"])) or cot["frete"],
            "observacoes": str(r["observacoes"]),
        })

    return {"cotacao": cot, "itens": lista_itens}


@app.delete("/api/cotacoes/{cotacao_id}")
def excluir_cotacao(cotacao_id: int):
    write("DELETE FROM cotacao_itens WHERE cotacao_id=?", (cotacao_id,))
    write("DELETE FROM cotacoes WHERE id=?", (cotacao_id,))
    return {"ok": True}


@app.post("/api/cotacoes/manual")
def criar_cotacao_manual(body: CotacaoManualIn):
    if not body.processo.strip():
        raise HTTPException(status_code=400, detail="Informe o nome/código do processo.")
    if not body.itens:
        raise HTTPException(status_code=400, detail="Adicione ao menos um item à cotação.")

    if body.fornecedor_id:
        df_f = read("SELECT id, razao_social FROM fornecedores WHERE id=?", (body.fornecedor_id,))
        if df_f.empty:
            raise HTTPException(status_code=404, detail="Fornecedor selecionado não encontrado.")
        forn_id = int(df_f.iloc[0]["id"])
    else:
        forn_id = _obter_ou_criar_fornecedor(body.fornecedor_nome)

    data_cot = (body.data_cotacao or "").strip() or pd.Timestamp.today().strftime("%Y-%m-%d")
    frete_limpo = (body.frete or "").strip().upper()
    obs_cot = body.observacoes.strip()
    if frete_limpo and f"frete {frete_limpo.lower()}" not in obs_cot.lower():
        obs_cot = f"Frete: {frete_limpo}" + (f" | {obs_cot}" if obs_cot else "")

    write(
        "INSERT INTO cotacoes(processo, data_cotacao, observacoes) VALUES(?,?,?)",
        (body.processo.strip(), data_cot, obs_cot),
    )
    df_cot = read(
        "SELECT id FROM cotacoes WHERE processo=? AND data_cotacao=? ORDER BY id DESC LIMIT 1",
        (body.processo.strip(), data_cot),
    )
    if df_cot.empty:
        raise HTTPException(status_code=500, detail="Falha ao recuperar cotação criada.")
    cot_id = int(df_cot.iloc[0]["id"])

    inseridos = 0
    for it in body.itens:
        if it.preco_unitario <= 0:
            continue
        df_m = read("SELECT * FROM materiais WHERE id=?", (int(it.material_id),))
        if df_m.empty:
            continue
        rm = df_m.iloc[0].fillna("")
        mat_id, _ = _obter_ou_enriquecer_material(
            codigo=str(rm.get("codigo", "")),
            descricao=str(rm.get("descricao", "")),
            categoria=str(rm.get("categoria", "")),
            material_fabricacao=str(rm.get("material_fabricacao", "")),
            dn=str(rm.get("dn", "")),
            de=str(rm.get("de", "")),
            pn=str(rm.get("pn", "")),
            aplicacao=str(rm.get("aplicacao", "")),
            descricao_tecnica=_mesclar_texto_sem_perder(str(rm.get("descricao_tecnica", "")), it.observacoes.strip()),
            criar_se_nao_existir=False,
            sobrescrever_existentes=False,
        )
        if not mat_id:
            mat_id = int(it.material_id)

        qtd = it.quantidade if it.quantidade > 0 else 1.0
        obs_item = it.observacoes.strip()
        if frete_limpo and f"frete {frete_limpo.lower()}" not in obs_item.lower():
            obs_item = f"Frete: {frete_limpo}" + (f" | {obs_item}" if obs_item else "")

        write(
            """INSERT INTO cotacao_itens(cotacao_id, material_id, fornecedor_id, quantidade, unidade, preco_unitario, prazo_entrega, observacoes)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                cot_id, mat_id, forn_id, qtd,
                (it.unidade or "un").strip(), float(it.preco_unitario),
                it.prazo_entrega.strip(), obs_item,
            ),
        )
        _registrar_vinculo_cotacao(mat_id, forn_id, data_cot)
        inseridos += 1

    if inseridos == 0:
        write("DELETE FROM cotacoes WHERE id=?", (cot_id,))
        raise HTTPException(status_code=400, detail="Nenhum item com preço unitário maior que zero foi informado.")

    return {"ok": True, "cotacao_id": cot_id, "itens_inseridos": inseridos, "frete": frete_limpo}


def _extrair_paginas_pdf(conteudo_bytes: bytes):
    """Extrai texto por página; OCR é aplicado somente nas páginas sem texto útil."""
    paginas = []
    erros_ocr = []
    if PdfReader is None:
        raise HTTPException(status_code=500, detail="Biblioteca pypdf não instalada. Execute: pip install pypdf")
    try:
        reader = PdfReader(io.BytesIO(conteudo_bytes))
        for indice, pg in enumerate(reader.pages, start=1):
            texto = (pg.extract_text() or "").strip()
            origem = "texto_pdf"
            if len(re.sub(r"[^A-Za-zÀ-ÿ0-9]", "", texto)) < 35:
                texto = ""
                try:
                    import pypdfium2 as pdfium
                    import pytesseract
                    pdfium_doc = pdfium.PdfDocument(conteudo_bytes)
                    bitmap = pdfium_doc[indice - 1].render(scale=2.7)
                    imagem = bitmap.to_pil()
                    try:
                        texto = pytesseract.image_to_string(imagem, lang="por+eng") or ""
                    except Exception:
                        texto = pytesseract.image_to_string(imagem, lang="por") or ""
                    origem = "ocr" if texto.strip() else "sem_texto"
                except Exception as exc:
                    erros_ocr.append(f"Página {indice}: {type(exc).__name__}: {exc}")
                    origem = "ocr_indisponivel"
            linhas = []
            for linha in texto.splitlines():
                linha = re.sub(r"\s+", " ", linha).strip()
                if linha and not _linha_parece_lixo_binario(linha):
                    linhas.append(linha)
            paginas.append({"pagina": indice, "texto": "\n".join(linhas), "origem": origem})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Não foi possível abrir o PDF: {type(exc).__name__}: {exc}")
    return paginas, erros_ocr


def _parse_itens_pdf_layout(texto: str, fornecedor: str = ""):
    """Leitores conservadores para layouts tabulares conhecidos; não usa números de specs como preços."""
    linhas = [re.sub(r"\s+", " ", x).strip() for x in texto.splitlines() if x.strip()]
    low = _norm_sem_acento(texto)
    saida = []
    money_re = re.compile(r"(?<![A-Za-z0-9])(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})(?!\d)")

    if "avk valvulas" in low and "r$ unitario" in low:
        # Estrutura AVK: número do item, TAG(s), descrição multilinha, quantidade,
        # preço unitário e total. Apenas linhas monetárias próximas da quantidade são preços.
        starts = [i for i, ln in enumerate(linhas) if re.match(r"^(?:[1-9]|[1-9]\d)(?:\s+CAJ-RES-[A-Z0-9-]+)?$", ln)]
        for pos, ini in enumerate(starts):
            fim = starts[pos + 1] if pos + 1 < len(starts) else len(linhas)
            bloco = linhas[ini + 1:fim]
            qidx = next((j for j, ln in enumerate(bloco) if re.search(r"\b\d+(?:,\d{2})\s*R\$", ln)), None)
            if qidx is None:
                continue
            linha_valores = bloco[qidx]
            qtd_match = re.search(r"(\d+(?:,\d{2}))\s*R\$", linha_valores)
            qtd = _parse_preco(qtd_match.group(1)) if qtd_match else None
            if not qtd or qtd <= 0:
                continue
            antes = bloco[:qidx]
            prefixo_linha = linha_valores[:qtd_match.start()].strip() if qtd_match else ""
            if prefixo_linha:
                antes.append(prefixo_linha)
            tags = [x for x in antes if re.fullmatch(r"[A-Z0-9][A-Z0-9-]{4,}", x)]
            desc = [x for x in antes if x not in tags and not _eh_ruido_ou_cabecalho_generico(x)]
            depois = bloco[qidx:]
            valores = []
            prazo = ""
            for ln in depois:
                if re.search(r"\b(?:ate|até)\s+\d+\s+dias?", ln, re.I):
                    prazo = ln
                if "r$" in _norm_sem_acento(ln):
                    vals = money_re.findall(ln)
                    # Na tabela AVK, quantidade, unitário e total podem estar na mesma linha.
                    vals = [v for v in vals if _parse_preco(v) is not None]
                    if ln == linha_valores and vals:
                        vals = [v for v in vals if _parse_preco(v) != qtd]
                    valores.extend([_parse_preco(v) for v in vals if _parse_preco(v) is not None])
            if not desc or not valores:
                continue
            # Linhas AVK mostram unitário e total; se o total estiver ausente, não assumir.
            unit = valores[0]
            if len(valores) >= 2 and abs(qtd * unit - valores[1]) <= max(0.10, valores[1] * 0.015):
                total_ok = True
            else:
                total_ok = False
            if not total_ok:
                continue
            descricao = " — ".join(desc)
            saida.append({"codigo": re.match(r"\d+", linhas[ini]).group(0), "descricao": descricao[:1200], "quantidade": qtd,
                          "unidade": "un", "preco_unitario": unit, "prazo_entrega": prazo,
                          "tags": tags, "total_calculado": round(qtd * unit, 2), "total_documento": valores[1]})
        return saida

    if "conaut controles automaticos" in low and "descricao resumida dos produtos ofertados" in low:
        # Layout CONAUT: só considerar o quadro de produtos, nunca dados de CNPJ/impostos/condições.
        try:
            ini = next(i for i, ln in enumerate(linhas) if "descricao resumida dos produtos ofertados" in _norm_sem_acento(ln))
        except StopIteration:
            return []
        fim = next((i for i in range(ini + 1, len(linhas)) if "total com impostos indicados" in _norm_sem_acento(linhas[i])), len(linhas))
        bloco = linhas[ini + 1:fim]
        # O texto do CONAUT costuma manter quantidade, descrição e preços em linhas separadas,
        # mas algumas versões juntam a quantidade à primeira linha da descrição.
        i = 0
        while i < len(bloco):
            m_item = re.match(r"^(0?\d{1,2})\s+(\d+,\d{2})\s*(.*)$", bloco[i])
            if not m_item:
                i += 1
                continue
            item_no, qtd_txt, primeira_desc = m_item.groups()
            qtd = _parse_preco(qtd_txt)
            desc = [primeira_desc] if primeira_desc else []
            j = i + 1
            while j < len(bloco) and not re.search(r"\b\d+\s*dias?\b", bloco[j], re.I):
                if not re.search(r"(?:NCM:|ICMS Incluso|PIS Incluso|COFINS Incluso|IPI Incluso)", bloco[j], re.I):
                    desc.append(bloco[j])
                j += 1
            if j >= len(bloco):
                break
            prazo_linha = bloco[j]
            prazo_match = re.search(r"\b\d+\s*dias?\b", prazo_linha, re.I)
            prazo = prazo_match.group(0) if prazo_match else prazo_linha
            nums = []
            if prazo_match:
                linha_apos_prazo = re.split(r"\b\d+\s*dias?\b", prazo_linha, maxsplit=1, flags=re.I)[-1]
                linha_apos_prazo = re.split(r"\bNCM:", linha_apos_prazo, flags=re.I)[0]
                nums.extend([_parse_preco(v) for v in money_re.findall(linha_apos_prazo) if _parse_preco(v) is not None])
            j += 1
            while j < len(bloco) and len(nums) < 2:
                # Parar ao entrar no bloco de impostos; esses valores não são preços dos itens.
                if re.search(r"(?:ICMS Incluso|PIS Incluso|COFINS Incluso|IPI Incluso|Total com impostos)", bloco[j], re.I):
                    break
                linha_preco = re.split(r"\bNCM:", bloco[j], flags=re.I)[0]
                vals = money_re.findall(linha_preco)
                nums.extend([_parse_preco(v) for v in vals if _parse_preco(v) is not None])
                j += 1
            if qtd and len(nums) >= 2 and desc:
                unit, total = nums[0], nums[1]
                if abs(qtd * unit - total) <= max(.10, total * .015):
                    # A página seguinte da CONAUT contém os campos técnicos do mesmo item.
                    # Eles são preservados como especificação, nunca tratados como itens separados.
                    especificacoes = []
                    tag = item_no
                    marcador_specs = next(
                        (k for k, ln in enumerate(linhas)
                         if re.search(r"\bCODIGO\s*:", ln, re.I)
                         and k > ini),
                        None,
                    )
                    if marcador_specs is not None:
                        fim_specs = next(
                            (k for k in range(marcador_specs + 1, len(linhas))
                             if _norm_sem_acento(linhas[k]).startswith("dados de processo")
                             or _norm_sem_acento(linhas[k]).startswith("observacoes do item")),
                            min(len(linhas), marcador_specs + 80),
                        )
                        especificacoes = linhas[marcador_specs:fim_specs]
                    saida.append({
                        "codigo": "",
                        "tag": tag,
                        "descricao": " ".join(desc).strip()[:1200],
                        "descricao_tecnica": " | ".join(especificacoes)[:5000],
                        "quantidade": qtd,
                        "unidade": "un",
                        "preco_unitario": unit,
                        "prazo_entrega": prazo,
                        "total_calculado": round(qtd*unit,2),
                        "total_documento": total,
                    })
            i = max(j, i + 1)
        return saida
    return []


@app.post("/api/cotacoes/pdf/preview")
def preview_pdf_cotacao(body: ImportCotacaoJsonIn):
    """Pré-visualiza os dados extraídos sem criar cotação, material ou fornecedor."""
    conteudo = _decode_base64_file(body.file_base64)
    if not conteudo:
        raise HTTPException(status_code=400, detail="O PDF enviado está vazio.")
    if not (body.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Envie um arquivo PDF.")
    paginas, erros_ocr = _extrair_paginas_pdf(conteudo)
    itens = []
    texto_documento = "\n".join(pg["texto"] for pg in paginas)
    itens_layout = _parse_itens_pdf_layout(texto_documento)
    layout_conhecido = any(marca in _norm_sem_acento(texto_documento) for marca in ("avk valvulas", "conaut controles automaticos"))
    if itens_layout:
        # O leitor especializado encontrou uma tabela e validou a relação quantidade x total.
        # Mapear os itens para a página de origem pelo trecho da descrição.
        for item in itens_layout:
            pagina_origem = next((pg["pagina"] for pg in paginas if any(t in pg["texto"] for t in item.get("tags", [])) and item.get("tags")), None)
            if pagina_origem is None:
                pagina_origem = next((pg["pagina"] for pg in paginas if item["descricao"].split(" — ")[0][:35] in pg["texto"]), 1)
            pg_origem = next((pg for pg in paginas if pg["pagina"] == pagina_origem), paginas[0])
            itens.append({**item, "pagina": pagina_origem, "origem_leitura": pg_origem["origem"], "confianca": "alto", "revisar": False})
    elif not layout_conhecido:
      for pg in paginas:
        if not pg["texto"]:
            continue
        for item in _parse_itens_de_texto_cotacao(pg["texto"]):
              descricao = (item.get("descricao") or "").strip()
              preco = item.get("preco_unitario")
              qtd = item.get("quantidade")
              ok, motivo = _validar_item_minimo(descricao, preco_unitario=preco, exigir_preco=True)
              if not ok:
                  continue
              # Nível é uma triagem explicável, não uma probabilidade estatística.
              campos = sum([bool(descricao), preco is not None, bool(qtd), bool(item.get("codigo"))])
              nivel = "alto" if campos >= 4 and pg["origem"] == "texto_pdf" else ("medio" if campos >= 3 else "baixo")
              itens.append({
                  "codigo": item.get("codigo", ""),
                  "descricao": descricao,
                  "quantidade": qtd,
                  "unidade": item.get("unidade", "un"),
                  "preco_unitario": preco,
                  "prazo_entrega": item.get("prazo_entrega", ""),
                  "pagina": pg["pagina"],
                  "origem_leitura": pg["origem"],
                  "confianca": nivel,
                  "revisar": nivel != "alto",
              })
    texto_completo = "\n".join(pg["texto"] for pg in paginas)
    cnpj_match = re.search(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", texto_completo)
    proposta_match = re.search(r"(?:proposta|or[cç]amento|cot[aã]?[cç][aã]o)\s*(?:n[º°.]?\s*)?[:#-]?\s*([A-Z0-9./-]{3,})", texto_completo, re.I)
    frete = (body.frete_padrao or "").strip().upper() or _extrair_frete_texto(texto_completo)
    data = (body.data_cotacao or "").strip() or _extrair_data_texto(texto_completo)
    fornecedor = (body.fornecedor_padrao or "").strip() or _extrair_fornecedor_texto(texto_completo) or ""
    if not itens:
        detalhe = "Não foram identificados itens com descrição e preço com segurança. Nenhum dado foi gravado."
        if erros_ocr:
            detalhe += " Verifique a instalação/configuração do Tesseract e o idioma português."
        raise HTTPException(status_code=422, detail=detalhe)
    return {
        "ok": True,
        "arquivo": body.filename,
        "paginas": len(paginas),
        "paginas_com_texto": sum(bool(pg["texto"]) for pg in paginas),
        "paginas_ocr": sum(pg["origem"] == "ocr" for pg in paginas),
        "fornecedor_sugerido": fornecedor,
        "cnpj": cnpj_match.group(0) if cnpj_match else "",
        "numero_proposta": proposta_match.group(1) if proposta_match else "",
        "data_cotacao_sugerida": data,
        "frete_sugerido": frete,
        "itens": itens,
        "avisos": erros_ocr,
        "mensagem": "Pré-leitura concluída. Confira e edite os campos antes de importar.",
    }


@app.post("/api/cotacoes/importar-json")
def importar_cotacoes_planilha_json(body: ImportCotacaoJsonIn):
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo:
            raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

        nome_arq = (body.filename or "").lower()
        proc_nome = (body.processo or "").strip() or Path(body.filename or "Importacao").stem
        data_cot_informada = (body.data_cotacao or "").strip()
        frete_informado = (body.frete_padrao or "").strip().upper()
        forn_informado = (body.fornecedor_padrao or "").strip()

        data_cot = data_cot_informada
        frete_detectado = frete_informado
        forn_detectado = forn_informado
        registros_cot = []
        avisos_nao_adicionados = []

        if nome_arq.endswith(".pdf"):
            texto_pdf = _extrair_texto_pdf(conteudo)
            if not frete_detectado:
                frete_detectado = _extrair_frete_texto(texto_pdf)
            if not data_cot:
                data_cot = _extrair_data_texto(texto_pdf)
            if not forn_detectado:
                forn_detectado = _extrair_fornecedor_texto(texto_pdf) or Path(body.filename or "Fornecedor PDF").stem

            for it in _parse_itens_de_texto_cotacao(texto_pdf):
                ok_item, motivo = _validar_item_minimo(
                    it["descricao"],
                    preco_unitario=it["preco_unitario"],
                    exigir_preco=True,
                )
                if not ok_item:
                    avisos_nao_adicionados.append({"item": it["descricao"], "motivo": motivo})
                    continue
                registros_cot.append({
                    "codigo": it["codigo"],
                    "descricao": it["descricao"],
                    "dn": "",
                    "de": "",
                    "quantidade": it["quantidade"],
                    "unidade": it["unidade"],
                    "fornecedor": forn_detectado,
                    "preco_unitario": it["preco_unitario"],
                    "prazo_entrega": it.get("prazo_entrega", ""),
                    "frete": frete_detectado,
                })

            if not registros_cot:
                raise HTTPException(
                    status_code=400,
                    detail="Não foi possível identificar itens válidos com preço no PDF (pode ser escaneado/imagem sem OCR instalado ou sem texto selecionável). Use importação manual ou planilha.",
                )

        elif nome_arq.endswith(".txt"):
            texto_txt = conteudo.decode("utf-8", errors="ignore")
            if not frete_detectado:
                frete_detectado = _extrair_frete_texto(texto_txt)
            if not data_cot:
                data_cot = _extrair_data_texto(texto_txt)
            if not forn_detectado:
                forn_detectado = _extrair_fornecedor_texto(texto_txt) or Path(body.filename or "Fornecedor TXT").stem

            for it in _parse_itens_de_texto_cotacao(texto_txt):
                ok_item, motivo = _validar_item_minimo(
                    it["descricao"],
                    preco_unitario=it["preco_unitario"],
                    exigir_preco=True,
                )
                if not ok_item:
                    avisos_nao_adicionados.append({"item": it["descricao"], "motivo": motivo})
                    continue
                registros_cot.append({
                    "codigo": it["codigo"],
                    "descricao": it["descricao"],
                    "dn": "",
                    "de": "",
                    "quantidade": it["quantidade"],
                    "unidade": it["unidade"],
                    "fornecedor": forn_detectado,
                    "preco_unitario": it["preco_unitario"],
                    "prazo_entrega": it.get("prazo_entrega", ""),
                    "frete": frete_detectado,
                })

        elif nome_arq.endswith(".json"):
            parsed = json.loads(conteudo.decode("utf-8", errors="ignore"))
            if isinstance(parsed, dict):
                if not data_cot and parsed.get("data_cotacao"):
                    data_cot = str(parsed["data_cotacao"]).strip()
                if not frete_detectado and parsed.get("frete"):
                    frete_detectado = str(parsed["frete"]).strip().upper()
                if not forn_detectado and parsed.get("fornecedor"):
                    forn_detectado = str(parsed["fornecedor"]).strip()
                lista_itens = parsed.get("itens") or parsed.get("cotacoes") or []
            elif isinstance(parsed, list):
                lista_itens = parsed
            else:
                lista_itens = []

            for obj in lista_itens:
                if not isinstance(obj, dict):
                    continue
                desc_v = str(obj.get("descricao") or obj.get("material") or "").strip()
                preco_u = _parse_preco(obj.get("preco_unitario") or obj.get("preco") or obj.get("valor_unitario") or obj.get("valor"))
                qtd_v = _parse_preco(obj.get("quantidade") or obj.get("qtd")) or 1.0
                f_item = str(obj.get("frete") or frete_detectado or "").strip().upper()
                forn_item = str(obj.get("fornecedor") or forn_detectado or "").strip()
                dn_v = str(obj.get("dn") or "").strip()
                de_v = str(obj.get("de") or "").strip()

                ok_item, motivo = _validar_item_minimo(desc_v, dn_v, de_v, preco_unitario=preco_u, exigir_preco=True)
                if not ok_item:
                    avisos_nao_adicionados.append({"item": desc_v or "Item sem descrição", "motivo": motivo})
                    continue
                if not forn_item:
                    avisos_nao_adicionados.append({"item": desc_v, "motivo": "Fornecedor não informado para o item."})
                    continue

                registros_cot.append({
                    "codigo": _limpar_codigo_numerico(obj.get("codigo") or obj.get("item") or ""),
                    "descricao": desc_v,
                    "dn": dn_v,
                    "de": de_v,
                    "descricao_tecnica": str(obj.get("descricao_tecnica") or "").strip(),
                    "tag": str(obj.get("tag") or "").strip(),
                    "quantidade": qtd_v,
                    "unidade": str(obj.get("unidade") or obj.get("unid") or "un").strip() or "un",
                    "fornecedor": forn_item,
                    "preco_unitario": preco_u,
                    "prazo_entrega": str(obj.get("prazo_entrega") or obj.get("prazo") or "").strip(),
                    "frete": f_item,
                })

        else:
            if nome_arq.endswith(".csv"):
                df_raw = pd.read_csv(io.BytesIO(conteudo), header=None, sep=None, engine="python")
            else:
                xl = _abrir_excel_flexivel(conteudo, nome_arq)
                aba_alvo = (body.nome_aba or "").strip()
                if not aba_alvo:
                    aba_alvo = xl.sheet_names[0]
                elif aba_alvo not in xl.sheet_names:
                    aba_match = next((s for s in xl.sheet_names if _norm_sem_acento(s) == _norm_sem_acento(aba_alvo)), None)
                    if aba_match:
                        aba_alvo = aba_match
                    else:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Aba '{aba_alvo}' não encontrada. Abas disponíveis: {', '.join(xl.sheet_names)}",
                        )
                df_raw = xl.parse(sheet_name=aba_alvo, header=None)

            if df_raw.empty:
                raise HTTPException(status_code=400, detail="A planilha ou aba selecionada está vazia.")

            texto_cab = "\n".join(
                " ".join(str(v) for v in row.tolist() if pd.notna(v))
                for _, row in df_raw.head(12).iterrows()
            )
            if not frete_detectado:
                frete_detectado = _extrair_frete_texto(texto_cab)
            if not data_cot:
                data_cot = _extrair_data_texto(texto_cab)

            header_idx = 0
            for idx, row in df_raw.iterrows():
                vals = {_norm_sem_acento(v) for v in row.tolist() if pd.notna(v)}
                if vals & {"descricao", "discriminacao", "material", "item", "preco", "valor", "preco unitario", "valor unitario"}:
                    header_idx = idx
                    break

            df = df_raw.iloc[header_idx + 1:].copy()
            raw_cols = df_raw.iloc[header_idx].tolist()
            cols_unicas, cont = [], {}
            for i, c in enumerate(raw_cols):
                nc = str(c).strip() if (pd.notna(c) and str(c).strip() != "") else f"col_{i}"
                cont[nc] = cont.get(nc, -1) + 1
                cols_unicas.append(f"{nc}_{cont[nc]}" if cont[nc] > 0 else nc)
            df.columns = cols_unicas

            def _achar_col(candidatos):
                for c in df.columns:
                    cn = _norm_sem_acento(re.sub(r"_\d+$", "", c))
                    if cn in candidatos:
                        return c
                return None

            col_cod = _achar_col({"codigo", "cod", "item"})
            col_desc = _achar_col({"descricao", "discriminacao", "material", "item descricao", "especificacao"})
            col_dn = _achar_col({"dn", "diametro nominal"})
            col_de = _achar_col({"de", "diametro externo"})
            col_qtd = _achar_col({"qtd", "qtde", "quantidade", "quant"})
            col_unid = _achar_col({"unid", "unidade", "und", "unidade de medida"})
            col_forn = _achar_col({"fornecedor", "empresa", "proponente", "razao social"})
            col_preco = _achar_col({"preco", "preco unit", "preco unitario", "valor", "valor unit", "valor unitario", "vl unit", "unit"})
            col_prazo = _achar_col({"prazo", "prazo entrega", "prazo de entrega", "entrega"})
            col_frete = _achar_col({"frete", "modalidade frete", "tipo frete", "incoterm"})

            if not col_desc and not col_cod:
                raise HTTPException(status_code=400, detail="Não foi encontrada coluna de 'Descrição' ou 'Código/Item' na planilha.")

            cols_preco_forn = []
            for c in df.columns:
                if c in {col_cod, col_desc, col_dn, col_de, col_qtd, col_unid, col_forn, col_preco, col_prazo, col_frete}:
                    continue
                base_nome = re.sub(r"_\d+$", "", c).strip()
                bn = _norm_sem_acento(base_nome)
                if not base_nome or bn.startswith("col_") or bn in {"prazo", "obs", "observacao", "observacoes", "total", "subtotal", "marca", "fabricante"}:
                    continue
                amostra = df[c].dropna().head(15)
                precos_validos = [_parse_preco(v) for v in amostra]
                if sum(1 for x in precos_validos if x is not None) >= 1:
                    cols_preco_forn.append((c, base_nome))

            for _, r in df.iterrows():
                desc_val = str(r[col_desc]).strip() if (col_desc and pd.notna(r[col_desc])) else ""
                cod_limpo = _limpar_codigo_numerico(r[col_cod] if (col_cod and pd.notna(r[col_cod])) else "")
                if not desc_val and not cod_limpo:
                    continue
                if _norm_sem_acento(desc_val) in ("descricao", "discriminacao", "material", "total", "subtotal"):
                    continue

                dn_col_v = str(r[col_dn]).strip() if (col_dn and pd.notna(r[col_dn])) else ""
                de_col_v = str(r[col_de]).strip() if (col_de and pd.notna(r[col_de])) else ""
                unid_val = str(r[col_unid]).strip() if (col_unid and pd.notna(r[col_unid]) and str(r[col_unid]).strip()) else "un"
                prazo_row = str(r[col_prazo]).strip() if (col_prazo and pd.notna(r[col_prazo])) else ""
                frete_row = _extrair_frete_texto(str(r[col_frete])) if (col_frete and pd.notna(r[col_frete])) else frete_detectado

                qtd_val = 1.0
                if col_qtd and pd.notna(r[col_qtd]):
                    q_num = _parse_preco(r[col_qtd])
                    if q_num and q_num > 0:
                        qtd_val = q_num

                if cols_preco_forn:
                    algum_preco = False
                    for c_nome, nome_forn in cols_preco_forn:
                        pr = _parse_preco(r[c_nome])
                        if pr is not None:
                            algum_preco = True
                            ok_item, motivo = _validar_item_minimo(desc_val, dn_col_v, de_col_v, preco_unitario=pr, exigir_preco=True)
                            if not ok_item:
                                avisos_nao_adicionados.append({"item": desc_val or cod_limpo, "motivo": motivo})
                                continue
                            registros_cot.append({
                                "codigo": cod_limpo,
                                "descricao": desc_val,
                                "dn": dn_col_v,
                                "de": de_col_v,
                                "quantidade": qtd_val,
                                "unidade": unid_val,
                                "fornecedor": nome_forn,
                                "preco_unitario": pr,
                                "prazo_entrega": prazo_row,
                                "frete": frete_row,
                            })
                    if not algum_preco:
                        avisos_nao_adicionados.append({"item": desc_val or cod_limpo, "motivo": "Sem preço válido na linha."})
                else:
                    pr_dir = _parse_preco(r[col_preco]) if (col_preco and pd.notna(r[col_preco])) else None
                    nome_f_dir = str(r[col_forn]).strip() if (col_forn and pd.notna(r[col_forn])) else ""
                    if not nome_f_dir:
                        nome_f_dir = forn_detectado
                    ok_item, motivo = _validar_item_minimo(desc_val, dn_col_v, de_col_v, preco_unitario=pr_dir, exigir_preco=True)
                    if not ok_item:
                        avisos_nao_adicionados.append({"item": desc_val or cod_limpo, "motivo": motivo})
                        continue
                    if not nome_f_dir:
                        avisos_nao_adicionados.append({"item": desc_val or cod_limpo, "motivo": "Fornecedor não informado."})
                        continue
                    registros_cot.append({
                        "codigo": cod_limpo,
                        "descricao": desc_val,
                        "dn": dn_col_v,
                        "de": de_col_v,
                        "quantidade": qtd_val,
                        "unidade": unid_val,
                        "fornecedor": nome_f_dir,
                        "preco_unitario": pr_dir,
                        "prazo_entrega": prazo_row,
                        "frete": frete_row,
                    })

        if not data_cot:
            data_cot = pd.Timestamp.today().strftime("%Y-%m-%d")

        if not frete_detectado:
            for reg in registros_cot:
                if reg.get("frete"):
                    frete_detectado = reg["frete"]
                    break

        obs_cot = f"Importado de {body.filename or 'arquivo'}"
        if frete_detectado:
            obs_cot = f"Frete: {frete_detectado} | {obs_cot}"

        write(
            "INSERT INTO cotacoes(processo, data_cotacao, observacoes) VALUES(?,?,?)",
            (proc_nome, data_cot, obs_cot),
        )
        df_cot = read(
            "SELECT id FROM cotacoes WHERE processo=? AND data_cotacao=? ORDER BY id DESC LIMIT 1",
            (proc_nome, data_cot),
        )
        cot_id = int(df_cot.iloc[0]["id"])

        itens_criados = 0
        materiais_criados = 0
        materiais_atualizados = 0
        linhas_ignoradas = len(avisos_nao_adicionados)

        for reg in registros_cot:
            obs_item = f"Unidade: {reg['unidade']} | Processo: {proc_nome}"
            if reg.get("frete"):
                obs_item = f"Frete: {reg['frete']} | {obs_item}"

            mat_id, acao_mat = _obter_ou_enriquecer_material(
                codigo=reg.get("codigo", ""),
                descricao=reg.get("descricao", ""),
                dn=reg.get("dn", ""),
                de=reg.get("de", ""),
                descricao_tecnica=" | ".join(
                    x for x in [reg.get("descricao_tecnica", ""), obs_item] if x
                ),
                criar_se_nao_existir=body.criar_materiais_faltantes,
                sobrescrever_existentes=False,
            )

            if not mat_id:
                linhas_ignoradas += 1
                avisos_nao_adicionados.append({
                    "item": reg.get("descricao", "Item"),
                    "motivo": "Material não encontrado no cadastro e criação automática desativada.",
                })
                continue

            if acao_mat == "criado":
                materiais_criados += 1
            elif acao_mat == "atualizado":
                materiais_atualizados += 1

            fid = _obter_ou_criar_fornecedor(reg["fornecedor"])
            obs_linha = f"Importado: {body.filename or 'arquivo'}"
            if reg.get("tag"):
                obs_linha = f"TAG: {reg['tag']} | {obs_linha}"
            if reg.get("descricao_tecnica"):
                obs_linha = f"{obs_linha} | Especificações: {reg['descricao_tecnica']}"
            if reg.get("frete"):
                obs_linha = f"Frete: {reg['frete']} | {obs_linha}"

            write(
                """INSERT INTO cotacao_itens(cotacao_id, material_id, fornecedor_id, quantidade, unidade, preco_unitario, prazo_entrega, observacoes)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    cot_id, mat_id, fid, reg["quantidade"], reg["unidade"],
                    reg["preco_unitario"], reg.get("prazo_entrega", ""), obs_linha,
                ),
            )
            _registrar_vinculo_cotacao(mat_id, fid, data_cot)
            itens_criados += 1

        if itens_criados == 0:
            write("DELETE FROM cotacoes WHERE id=?", (cot_id,))
            raise HTTPException(
                status_code=400,
                detail="Nenhum preço válido foi encontrado no arquivo (verifique colunas de preço, fornecedor ou formatação).",
            )

        return {
            "ok": True,
            "cotacao_id": cot_id,
            "processo": proc_nome,
            "data_cotacao": data_cot,
            "frete": frete_detectado,
            "itens_inseridos": itens_criados,
            "materiais_criados": materiais_criados,
            "materiais_atualizados": materiais_atualizados,
            "linhas_ignoradas": linhas_ignoradas,
            "avisos_nao_adicionados": avisos_nao_adicionados,
        }
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro interno ao importar cotação: {type(exc).__name__}: {exc}")


@app.get("/api/anexos")
def listar_anexos(q: str = "", entidade_tipo: str = ""):
    df = read("SELECT * FROM anexos ORDER BY id DESC").fillna("")
    if entidade_tipo:
        df = df[df["entidade_tipo"] == entidade_tipo]
    if q.strip():
        t = norm(q)
        df = df[df.apply(
            lambda r: t in norm(f"{r['nome_original']} {r['tipo_documento']} {r['entidade_tipo']} {r['entidade_id']} {r['observacoes']}"),
            axis=1,
        )]

    mats_map = {
        int(r["id"]): (f"[#{r['codigo']}] " if str(r["codigo"]).strip() else "") + str(r["descricao"])
        for _, r in read("SELECT id, codigo, descricao FROM materiais").fillna("").iterrows()
    }
    forns_map = {
        int(r["id"]): str(r["razao_social"])
        for _, r in read("SELECT id, razao_social FROM fornecedores").fillna("").iterrows()
    }
    cots_map = {
        int(r["id"]): str(r["processo"])
        for _, r in read("SELECT id, processo FROM cotacoes").fillna("").iterrows()
    }

    rows = []
    for _, r in df.iterrows():
        et = str(r["entidade_tipo"] or "geral")
        eid = int(r["entidade_id"]) if str(r["entidade_id"]).strip().isdigit() else None
        ref_nome = "Geral"
        if et == "material" and eid in mats_map:
            ref_nome = f"Material: {mats_map[eid]}"
        elif et == "fornecedor" and eid in forns_map:
            ref_nome = f"Fornecedor: {forns_map[eid]}"
        elif et == "cotacao" and eid in cots_map:
            ref_nome = f"Cotação: {cots_map[eid]}"
        elif eid:
            ref_nome = f"{et.capitalize()} #{eid}"

        arq_path = ANEXOS_DIR / str(r["caminho_arquivo"] or "")
        tamanho_kb = round(arq_path.stat().st_size / 1024, 1) if arq_path.exists() else 0.0

        rows.append({
            "id": int(r["id"]),
            "entidade_tipo": et,
            "entidade_id": eid,
            "referencia": ref_nome,
            "tipo_documento": str(r["tipo_documento"] or "Documento"),
            "nome_original": str(r["nome_original"] or ""),
            "data_upload": str(r["data_upload"] or ""),
            "observacoes": str(r["observacoes"] or ""),
            "tamanho_kb": tamanho_kb,
            "arquivo_disponivel": arq_path.exists(),
        })
    return rows


@app.post("/api/anexos/upload-json")
def upload_anexo_json(body: AnexoUploadJsonIn):
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo:
            raise HTTPException(status_code=400, detail="O arquivo anexado está vazio.")

        nome_orig = Path(body.filename or "anexo").name
        nome_seguro = _sanitize_filename(nome_orig)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        nome_disco = f"{stamp}_{nome_seguro}"
        destino = ANEXOS_DIR / nome_disco
        destino.write_bytes(conteudo)

        et = (body.entidade_tipo or "geral").strip().lower()
        eid = int(body.entidade_id) if body.entidade_id else None
        tipo_doc = (body.tipo_documento or "Documento técnico").strip()
        data_up = datetime.now().strftime("%Y-%m-%d %H:%M")

        write(
            """INSERT INTO anexos(entidade_tipo, entidade_id, tipo_documento, nome_original, caminho_arquivo, data_upload, observacoes)
               VALUES(?,?,?,?,?,?,?)""",
            (et, eid, tipo_doc, nome_orig, nome_disco, data_up, (body.observacoes or "").strip()),
        )
        row_new = read("SELECT id FROM anexos WHERE caminho_arquivo=? ORDER BY id DESC LIMIT 1", (nome_disco,))
        anexo_id = int(row_new.iloc[0]["id"]) if not row_new.empty else None

        return {
            "ok": True,
            "id": anexo_id,
            "nome_original": nome_orig,
            "tamanho_kb": round(len(conteudo) / 1024, 1),
        }
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao salvar anexo: {type(exc).__name__}: {exc}")


@app.get("/api/anexos/{anexo_id}/download-json")
def baixar_anexo_json(anexo_id: int):
    df = read("SELECT * FROM anexos WHERE id=?", (anexo_id,))
    if df.empty:
        raise HTTPException(status_code=404, detail="Anexo não encontrado.")
    row = df.iloc[0].fillna("")
    arq_path = ANEXOS_DIR / str(row["caminho_arquivo"])
    if not arq_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo físico não encontrado no disco.")
    dados = arq_path.read_bytes()
    return {
        "id": int(row["id"]),
        "filename": str(row["nome_original"] or arq_path.name),
        "file_base64": base64.b64encode(dados).decode("ascii"),
    }


@app.delete("/api/anexos/{anexo_id}")
def excluir_anexo(anexo_id: int):
    df = read("SELECT caminho_arquivo FROM anexos WHERE id=?", (anexo_id,))
    if not df.empty:
        nome_disco = str(df.iloc[0]["caminho_arquivo"] or "").strip()
        if nome_disco:
            arq_path = ANEXOS_DIR / nome_disco
            if arq_path.exists():
                try:
                    arq_path.unlink()
                except OSError:
                    pass
    write("DELETE FROM anexos WHERE id=?", (anexo_id,))
    return {"ok": True}


@app.get("/api/backup/exportar-json")
def exportar_backup_json():
    if USAR_POSTGRES:
        raise HTTPException(status_code=400, detail="Backup em arquivo .db disponível no modo local SQLite.")
    if not DB_LOCAL.exists():
        init_db()
    dados_db = DB_LOCAL.read_bytes()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"backup_central_{stamp}.db",
        "tamanho_kb": round(len(dados_db) / 1024, 1),
        "file_base64": base64.b64encode(dados_db).decode("ascii"),
    }


@app.post("/api/backup/restaurar-json")
def restaurar_backup_json(body: BackupRestaurarJsonIn):
    if USAR_POSTGRES:
        raise HTTPException(status_code=400, detail="Restauração de .db disponível no modo local SQLite.")
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo or len(conteudo) < 100:
            raise HTTPException(status_code=400, detail="Arquivo de backup inválido ou vazio.")
        if not conteudo.startswith(b"SQLite format 3"):
            raise HTTPException(status_code=400, detail="O arquivo enviado não é um banco SQLite (.db) válido.")

        if DB_LOCAL.exists():
            seguranca_path = BASE_DIR / f"pre_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
            seguranca_path.write_bytes(DB_LOCAL.read_bytes())

        DB_LOCAL.write_bytes(conteudo)
        init_db()
        return {"ok": True, "filename": body.filename, "tamanho_kb": round(len(conteudo) / 1024, 1)}
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao restaurar backup: {type(exc).__name__}: {exc}")


if (BASE_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="static")