import hashlib
import io
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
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

app = FastAPI(title="Central de Cotações API", version="3.1.0")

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


def _get_table_columns(conn, table_name: str) -> Set[str]:
    cur = conn.cursor()
    if IS_POSTGRES:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table_name,),
        )
        return {r[0] for r in cur.fetchall()}
    cur.execute(f"PRAGMA table_info({table_name})")
    return {r["name"] for r in cur.fetchall()}


def _insert_dynamic(conn, table: str, values: Dict[str, Any], return_id: bool = True) -> Any:
    cols_existentes = _get_table_columns(conn, table)
    filtrados = {k: v for k, v in values.items() if k in cols_existentes}
    if not filtrados:
        raise RuntimeError(f"Nenhuma coluna válida encontrada para inserir em '{table}'.")

    col_names = list(filtrados.keys())
    placeholders = ", ".join(["?"] * len(col_names))
    sql = f"INSERT INTO {table} ({', '.join(col_names)}) VALUES ({placeholders})"
    if IS_POSTGRES and return_id and "id" in cols_existentes:
        sql += " RETURNING id"

    cur = conn.cursor()
    cur.execute(_sql(sql), tuple(filtrados[c] for c in col_names))
    if not return_id:
        return None
    if IS_POSTGRES and "id" in cols_existentes:
        row = cur.fetchone()
        return row[0] if row else None
    return cur.lastrowid


def _update_dynamic(conn, table: str, record_id: Any, values: Dict[str, Any]) -> None:
    cols_existentes = _get_table_columns(conn, table)
    filtrados = {k: v for k, v in values.items() if k in cols_existentes and k != "id"}
    if not filtrados:
        return

    assignments = ", ".join([f"{k} = ?" for k in filtrados.keys()])
    sql = f"UPDATE {table} SET {assignments} WHERE id = ?"
    cur = conn.cursor()
    cur.execute(_sql(sql), tuple(filtrados.values()) + (record_id,))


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
                    nome TEXT,
                    descricao TEXT NOT NULL DEFAULT '',
                    unidade TEXT DEFAULT 'UN',
                    categoria TEXT,
                    grupo_tecnico TEXT,
                    especificacao TEXT,
                    dn TEXT,
                    pn TEXT,
                    de TEXT,
                    fabricante TEXT,
                    modelo TEXT,
                    material_fabricacao TEXT,
                    tipo_conexao TEXT,
                    acionamento TEXT,
                    aplicacao TEXT,
                    descricao_tecnica TEXT,
                    status TEXT DEFAULT 'Em revisão',
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id SERIAL PRIMARY KEY,
                    nome TEXT,
                    razao_social TEXT NOT NULL DEFAULT '',
                    nome_fantasia TEXT,
                    cnpj TEXT,
                    contato TEXT,
                    email TEXT,
                    telefone TEXT,
                    site TEXT,
                    observacoes TEXT,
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
                    processo TEXT,
                    fornecedor_id INTEGER,
                    fornecedor_nome TEXT,
                    data_emissao TEXT,
                    data_cotacao TEXT,
                    frete TEXT,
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
                    fornecedor_id INTEGER,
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
                    preco_unitario DOUBLE PRECISION DEFAULT 0,
                    valor_total DOUBLE PRECISION DEFAULT 0,
                    prazo_entrega TEXT,
                    observacoes TEXT,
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
                    nome TEXT,
                    descricao TEXT NOT NULL DEFAULT '',
                    unidade TEXT DEFAULT 'UN',
                    categoria TEXT,
                    grupo_tecnico TEXT,
                    especificacao TEXT,
                    dn TEXT,
                    pn TEXT,
                    de TEXT,
                    fabricante TEXT,
                    modelo TEXT,
                    material_fabricacao TEXT,
                    tipo_conexao TEXT,
                    acionamento TEXT,
                    aplicacao TEXT,
                    descricao_tecnica TEXT,
                    status TEXT DEFAULT 'Em revisão',
                    criado_em TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT,
                    razao_social TEXT NOT NULL DEFAULT '',
                    nome_fantasia TEXT,
                    cnpj TEXT,
                    contato TEXT,
                    email TEXT,
                    telefone TEXT,
                    site TEXT,
                    observacoes TEXT,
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
                    processo TEXT,
                    fornecedor_id INTEGER,
                    fornecedor_nome TEXT,
                    data_emissao TEXT,
                    data_cotacao TEXT,
                    frete TEXT,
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
                    fornecedor_id INTEGER,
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
                    preco_unitario REAL DEFAULT 0,
                    valor_total REAL DEFAULT 0,
                    prazo_entrega TEXT,
                    observacoes TEXT,
                    grupo_tecnico TEXT
                )
                """
            )

        migrations = [
            "ALTER TABLE materiais ADD COLUMN nome TEXT",
            "ALTER TABLE materiais ADD COLUMN descricao TEXT DEFAULT ''",
            "ALTER TABLE materiais ADD COLUMN unidade TEXT DEFAULT 'UN'",
            "ALTER TABLE materiais ADD COLUMN categoria TEXT",
            "ALTER TABLE materiais ADD COLUMN grupo_tecnico TEXT",
            "ALTER TABLE materiais ADD COLUMN especificacao TEXT",
            "ALTER TABLE materiais ADD COLUMN dn TEXT",
            "ALTER TABLE materiais ADD COLUMN pn TEXT",
            "ALTER TABLE materiais ADD COLUMN de TEXT",
            "ALTER TABLE materiais ADD COLUMN fabricante TEXT",
            "ALTER TABLE materiais ADD COLUMN modelo TEXT",
            "ALTER TABLE materiais ADD COLUMN material_fabricacao TEXT",
            "ALTER TABLE materiais ADD COLUMN tipo_conexao TEXT",
            "ALTER TABLE materiais ADD COLUMN acionamento TEXT",
            "ALTER TABLE materiais ADD COLUMN aplicacao TEXT",
            "ALTER TABLE materiais ADD COLUMN descricao_tecnica TEXT",
            "ALTER TABLE materiais ADD COLUMN status TEXT DEFAULT 'Em revisão'",
            "ALTER TABLE materiais ADD COLUMN criado_em TEXT",
            "ALTER TABLE fornecedores ADD COLUMN nome TEXT",
            "ALTER TABLE fornecedores ADD COLUMN razao_social TEXT DEFAULT ''",
            "ALTER TABLE fornecedores ADD COLUMN nome_fantasia TEXT",
            "ALTER TABLE fornecedores ADD COLUMN cnpj TEXT",
            "ALTER TABLE fornecedores ADD COLUMN contato TEXT",
            "ALTER TABLE fornecedores ADD COLUMN email TEXT",
            "ALTER TABLE fornecedores ADD COLUMN telefone TEXT",
            "ALTER TABLE fornecedores ADD COLUMN site TEXT",
            "ALTER TABLE fornecedores ADD COLUMN observacoes TEXT",
            "ALTER TABLE fornecedores ADD COLUMN criado_em TEXT",
            "ALTER TABLE cotacoes ADD COLUMN numero TEXT",
            "ALTER TABLE cotacoes ADD COLUMN processo TEXT",
            "ALTER TABLE cotacoes ADD COLUMN fornecedor_id INTEGER",
            "ALTER TABLE cotacoes ADD COLUMN fornecedor_nome TEXT",
            "ALTER TABLE cotacoes ADD COLUMN data_emissao TEXT",
            "ALTER TABLE cotacoes ADD COLUMN data_cotacao TEXT",
            "ALTER TABLE cotacoes ADD COLUMN frete TEXT",
            "ALTER TABLE cotacoes ADD COLUMN status TEXT DEFAULT 'Importada'",
            "ALTER TABLE cotacoes ADD COLUMN observacoes TEXT",
            "ALTER TABLE cotacoes ADD COLUMN valor_total REAL DEFAULT 0",
            "ALTER TABLE cotacoes ADD COLUMN hash_arquivo TEXT",
            "ALTER TABLE cotacoes ADD COLUMN nome_arquivo TEXT",
            "ALTER TABLE cotacoes ADD COLUMN criado_em TEXT",
            "ALTER TABLE cotacao_itens ADD COLUMN fornecedor_id INTEGER",
            "ALTER TABLE cotacao_itens ADD COLUMN descricao TEXT",
            "ALTER TABLE cotacao_itens ADD COLUMN valor_unitario REAL DEFAULT 0",
            "ALTER TABLE cotacao_itens ADD COLUMN preco_unitario REAL DEFAULT 0",
            "ALTER TABLE cotacao_itens ADD COLUMN valor_total REAL DEFAULT 0",
            "ALTER TABLE cotacao_itens ADD COLUMN prazo_entrega TEXT",
            "ALTER TABLE cotacao_itens ADD COLUMN observacoes TEXT",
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


def _detectar_aplicacao_texto(texto: str) -> Optional[str]:
    t = (texto or "").lower()
    encontrados: List[str] = []
    if re.search(r"\besgoto\b|rede coletora|\bjei\b|série normal|serie normal", t):
        encontrados.append("Esgoto")
    if re.search(r"\bdrenagem\b|água pluvial|agua pluvial|águas pluviais|aguas pluviais|galeria", t):
        encontrados.append("Drenagem")
    if re.search(r"\bágua\b|\bagua\b|adutora|potável|potavel|reservatório|reservatorio", t):
        encontrados.append("Água")
    if re.search(r"\bincêndio\b|\bincendio\b|hidrante", t):
        encontrados.append("Incêndio")
    return ", ".join(encontrados) if encontrados else None


def _normalizar_material(row: Dict[str, Any]) -> Dict[str, Any]:
    nome_val = (row.get("nome") or row.get("descricao") or "").strip()
    desc_val = (row.get("descricao") or row.get("nome") or "").strip()
    cat_val = (row.get("categoria") or row.get("grupo_tecnico") or "").strip() or None
    grupo_val = (row.get("grupo_tecnico") or row.get("categoria") or "").strip() or None

    unidade_raw = (row.get("unidade") or "").strip()
    if not unidade_raw and row.get("descricao_tecnica"):
        m_un = re.search(r"Unidade base:\s*([A-Za-z0-9%]+)", str(row["descricao_tecnica"]), re.IGNORECASE)
        if m_un:
            unidade_raw = m_un.group(1).strip()

    status_raw = (row.get("status") or "").strip()
    if not status_raw or ("revis" in status_raw.lower() and "√" in status_raw):
        status_final = "Em revisão"
    else:
        status_final = status_raw

    aplicacao_val = (row.get("aplicacao") or "").strip() or _detectar_aplicacao_texto(
        f"{nome_val} {desc_val} {row.get('especificacao') or ''} {row.get('descricao_tecnica') or ''} {cat_val or ''}"
    )

    out = dict(row)
    out["nome"] = nome_val
    out["descricao"] = desc_val
    out["unidade"] = unidade_raw or "UN"
    out["categoria"] = cat_val
    out["grupo_tecnico"] = grupo_val
    out["aplicacao"] = aplicacao_val
    out["status"] = status_final
    return out


def _normalizar_fornecedor(row: Dict[str, Any]) -> Dict[str, Any]:
    razao = (row.get("razao_social") or row.get("nome") or row.get("nome_fantasia") or "").strip()
    nome_exibicao = (row.get("nome") or row.get("razao_social") or row.get("nome_fantasia") or "").strip()
    out = dict(row)
    out["nome"] = nome_exibicao
    out["razao_social"] = razao
    return out


def _normalizar_cotacao(row: Dict[str, Any], itens_cotacao: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    numero = (row.get("numero") or row.get("processo") or "").strip()
    processo = (row.get("processo") or row.get("numero") or "").strip()
    data_emissao = (row.get("data_emissao") or row.get("data_cotacao") or "").strip()
    data_cotacao = (row.get("data_cotacao") or row.get("data_emissao") or "").strip()

    fornecedor_nome = (row.get("fornecedor_nome") or "").strip()
    if not fornecedor_nome and itens_cotacao:
        for it in itens_cotacao:
            if it.get("fornecedor_nome"):
                fornecedor_nome = str(it["fornecedor_nome"]).strip()
                break

    valor_total_col = float(row.get("valor_total") or 0.0)
    if valor_total_col <= 0 and itens_cotacao:
        valor_total_col = round(
            sum(
                float(
                    i.get("valor_total")
                    or (float(i.get("quantidade") or 1) * float(i.get("valor_unitario") or i.get("preco_unitario") or 0))
                )
                for i in itens_cotacao
            ),
            2,
        )

    out = dict(row)
    out["numero"] = numero or f"COT-{row.get('id')}"
    out["processo"] = processo or out["numero"]
    out["data_emissao"] = data_emissao
    out["data_cotacao"] = data_cotacao
    out["frete"] = (row.get("frete") or "").strip() or "A confirmar"
    out["fornecedor_nome"] = fornecedor_nome or "Fornecedor não informado"
    out["valor_total"] = round(valor_total_col, 2)
    out["status"] = (row.get("status") or "Importada").strip()
    return out


def _normalizar_item_cotacao(
    row: Dict[str, Any],
    mat_map: Dict[int, Dict[str, Any]],
    forn_map: Dict[int, Dict[str, Any]],
    cot_map: Dict[int, Dict[str, Any]],
) -> Dict[str, Any]:
    mat_id = row.get("material_id")
    forn_id = row.get("fornecedor_id")
    cot_id = row.get("cotacao_id")

    mat_obj = mat_map.get(int(mat_id)) if mat_id is not None else None
    cot_obj = cot_map.get(int(cot_id)) if cot_id is not None else None
    forn_obj = forn_map.get(int(forn_id)) if forn_id is not None else None

    forn_nome = (
        row.get("fornecedor_nome")
        or (forn_obj.get("nome") if forn_obj else None)
        or (cot_obj.get("fornecedor_nome") if cot_obj else None)
        or "Fornecedor não informado"
    )

    qtd = float(row.get("quantidade") or 1.0)
    if qtd <= 0:
        qtd = 1.0

    v_unit = float(row.get("valor_unitario") or row.get("preco_unitario") or 0.0)
    v_total = float(row.get("valor_total") or 0.0)
    if v_total <= 0 and v_unit > 0:
        v_total = round(qtd * v_unit, 4)
    elif v_unit <= 0 and v_total > 0 and qtd > 0:
        v_unit = round(v_total / qtd, 4)

    desc = (
        (row.get("descricao") or "").strip()
        or (mat_obj.get("nome") if mat_obj else "")
        or (mat_obj.get("descricao") if mat_obj else "")
        or f"Item #{row.get('id')}"
    )

    out = dict(row)
    out["descricao"] = desc
    out["quantidade"] = qtd
    out["unidade"] = (row.get("unidade") or (mat_obj.get("unidade") if mat_obj else "UN") or "UN").strip()
    out["valor_unitario"] = round(v_unit, 4)
    out["preco_unitario"] = round(v_unit, 4)
    out["valor_total"] = round(v_total, 2)
    out["fornecedor_nome"] = forn_nome
    out["cotacao_numero"] = row.get("cotacao_numero") or (cot_obj.get("numero") if cot_obj else f"#{cot_id}")
    out["data_emissao"] = row.get("data_emissao") or (cot_obj.get("data_emissao") if cot_obj else "")
    return out


class MaterialIn(BaseModel):
    codigo: Optional[str] = None
    nome: Optional[str] = None
    descricao: Optional[str] = None
    unidade: str = "UN"
    categoria: Optional[str] = None
    grupo_tecnico: Optional[str] = None
    especificacao: Optional[str] = None
    dn: Optional[str] = None
    pn: Optional[str] = None
    de: Optional[str] = None
    fabricante: Optional[str] = None
    modelo: Optional[str] = None
    material_fabricacao: Optional[str] = None
    tipo_conexao: Optional[str] = None
    acionamento: Optional[str] = None
    aplicacao: Optional[str] = None
    descricao_tecnica: Optional[str] = None
    status: Optional[str] = "Em revisão"


class FornecedorIn(BaseModel):
    nome: Optional[str] = None
    razao_social: Optional[str] = None
    nome_fantasia: Optional[str] = None
    cnpj: Optional[str] = None
    contato: Optional[str] = None
    email: Optional[str] = None
    telefone: Optional[str] = None
    site: Optional[str] = None
    observacoes: Optional[str] = None


class VinculoIn(BaseModel):
    material_id: int
    fornecedor_id: int
    tipo_relacao: Optional[str] = None
    fabricante_ofertado: Optional[str] = None
    data_interacao: Optional[str] = None


class CabecalhoCotacao(BaseModel):
    fornecedor: Optional[str] = ""
    numero: Optional[str] = ""
    processo: Optional[str] = ""
    data_emissao: Optional[str] = ""
    data_cotacao: Optional[str] = ""
    frete: Optional[str] = ""
    observacoes: Optional[str] = ""


class ItemImportacao(BaseModel):
    material_id: Optional[int] = None
    fornecedor_id: Optional[int] = None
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
    valor_unitario: Optional[float] = None
    preco_unitario: Optional[float] = None
    valor_total: float = 0.0
    prazo_entrega: Optional[str] = None
    observacoes: Optional[str] = None
    grupo_tecnico: Optional[str] = None


class ImportarCotacaoJsonIn(BaseModel):
    cabecalho: CabecalhoCotacao = Field(default_factory=CabecalhoCotacao)
    hash_arquivo: Optional[str] = None
    nome_arquivo: Optional[str] = None
    permitir_duplicado: bool = False
    itens: List[ItemImportacao] = Field(default_factory=list)


class BackupPayloadIn(BaseModel):
    materiais: List[Dict[str, Any]] = Field(default_factory=list)
    fornecedores: List[Dict[str, Any]] = Field(default_factory=list)
    vinculos: List[Dict[str, Any]] = Field(default_factory=list)
    cotacoes: List[Dict[str, Any]] = Field(default_factory=list)
    cotacao_itens: List[Dict[str, Any]] = Field(default_factory=list)
    substituir_existentes: bool = False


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


_MARCAS_CONHECIDAS = [
    "KROHNE",
    "SAINT-GOBAIN",
    "SAINT GOBAIN",
    "AMANCO",
    "TIGRE",
    "ENDRESS+HAUSER",
    "ENDRESS",
    "SIEMENS",
    "ABB",
    "SCHNEIDER",
    "WEG",
    "FLSMIDTH",
    "KSB",
    "GRUNDFOS",
    "XYLEM",
    "BERMAD",
    "DOROT",
]


def extrair_especificacoes_tecnicas(desc: str, texto_contexto: str = "") -> Dict[str, Optional[str]]:
    texto = desc or ""
    ctx = f"{texto} {texto_contexto or ''}"

    dn_match = re.search(r"\bDN\s*[-:]?\s*(\d{2,4})\b", texto, re.IGNORECASE)
    de_match = re.search(r"\bDE\s*[-:]?\s*(\d{2,4}(?:[.,]\d+)?)\b", texto, re.IGNORECASE)
    pn_match = re.search(r"\bPN\s*[-:]?\s*(\d{1,3})\b", texto, re.IGNORECASE)
    tag_match = re.search(r"\bTAG\s*[-:]?\s*([A-Z0-9_-]{2,20})\b", texto, re.IGNORECASE)
    fab_match = re.search(
        r"\b(?:FAB(?:RICANTE)?|MARCA)\s*[:\-]\s*([A-Za-z0-9À-ÿ &.-]{2,35})",
        ctx,
        re.IGNORECASE,
    )
    mod_match = re.search(
        r"\b(OPTIFLUX\s+[A-Z0-9]+|OPTISONIC\s+[A-Z0-9]+|OPTIMASS\s+[A-Z0-9]+|WATERFLUX\s+[A-Z0-9]+)\b",
        texto,
        re.IGNORECASE,
    )

    fabricante_val = fab_match.group(1).strip() if fab_match else None
    if not fabricante_val:
        ctx_up = ctx.upper()
        if mod_match:
            fabricante_val = "KROHNE"
        else:
            for marca in _MARCAS_CONHECIDAS:
                if re.search(r"\b" + re.escape(marca) + r"\b", ctx_up):
                    fabricante_val = marca
                    break

    modelo_val = mod_match.group(1).strip().upper() if mod_match else None

    return {
        "fabricante": fabricante_val,
        "modelo": modelo_val,
        "tag": tag_match.group(1).strip().upper() if tag_match else None,
        "dn": dn_match.group(1).strip() if dn_match else None,
        "de": de_match.group(1).replace(",", ".").strip() if de_match else None,
        "pn": pn_match.group(1).strip() if pn_match else None,
    }


def _parse_numero_br(raw: str) -> float:
    s = (raw or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return 0.0
    if s.count(".") >= 2 and "," not in s:
        partes = s.split(".")
        s = "".join(partes[:-1]) + "." + partes[-1]
    elif "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


_NUM_DECIMAL_RE = re.compile(r"(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2}|\d+[.,]\d{2})")


def extrair_texto_pdf(pdf_bytes: bytes) -> Tuple[str, List[List[str]], str]:
    textos: List[str] = []
    tabelas_extraidas: List[List[str]] = []
    metodo = "pypdf"

    if pdfplumber is not None:
        try:
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    try:
                        t_layout = page.extract_text(layout=True) or ""
                    except TypeError:
                        t_layout = page.extract_text() or ""
                    if t_layout.strip():
                        textos.append(f"--- PÁG {idx} ---\n{t_layout}")

                    for tabela in page.extract_tables() or []:
                        for row in tabela:
                            limpos = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
                            if any(limpos):
                                tabelas_extraidas.append(limpos)
            if textos:
                metodo = "pdfplumber_layout"
        except Exception:
            pass

    if not textos and PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            for idx, page in enumerate(reader.pages, start=1):
                t = page.extract_text() or ""
                if t.strip():
                    textos.append(f"--- PÁG {idx} ---\n{t}")
            metodo = "pypdf"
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
                    ocr_paginas.append(f"--- PÁG {i + 1} ---\n{ocr_txt}")
            if ocr_paginas:
                texto_nativo = "\n".join(ocr_paginas).strip()
                metodo = "ocr"
        except Exception:
            pass

    return texto_nativo.strip(), tabelas_extraidas, metodo


def _extrair_frete(linhas: List[str]) -> str:
    for idx, ln in enumerate(linhas):
        low = ln.lower()
        if "frete" in low or "tipo de entrega" in low or "condição de entrega" in low or "condicao de entrega" in low:
            janela = " ".join(linhas[idx : min(idx + 3, len(linhas))])
            m_cif = re.search(r"\b(CIF|FOB)\b", janela, re.IGNORECASE)
            m_val = _NUM_DECIMAL_RE.search(janela)
            if m_cif and m_val:
                return f"{m_cif.group(1).upper()} (R$ {_parse_numero_br(m_val.group(1)):.2f})"
            if m_cif:
                return m_cif.group(1).upper()
            if "incluso" in janela.lower() or "cortesia" in janela.lower() or "grátis" in janela.lower() or "gratis" in janela.lower():
                return "Incluso / Cortesia"
            if "frete" in low:
                m_trecho = re.search(r"frete\s*[:\-]?\s*(.+)", ln, re.IGNORECASE)
                trecho = (m_trecho.group(1) if m_trecho else ln).strip(" .;-+|")
                if trecho and trecho.lower() not in ("+", "e", "tipo de entrega"):
                    return trecho[:70]
    return "Não informado"


def _limpar_descricao_item(desc: str) -> str:
    s = re.sub(r"\s+", " ", (desc or "")).strip(" |")
    # Remove índices de linha no início (ex.: "01 -", "1.", "2,00", "1,00", "dias")
    s = re.sub(r"^(?:ITEM\s*)?0?\d+(?:\s*[-–.)|:]|\s+)", "", s, flags=re.IGNORECASE).strip(" |")
    s = re.sub(r"^\d+,\d{2}\s+", "", s).strip(" |")
    s = re.sub(r"^\bdias?\b\s*", "", s, flags=re.IGNORECASE).strip(" |")
    return s


def _emparelhar_valores(valores: List[float], qtd_esperada: float = 1.0) -> Tuple[float, float]:
    vals = [round(v, 2) for v in valores if v > 0]
    if not vals:
        return 0.0, 0.0
    if len(vals) == 1:
        v = vals[0]
        return v, round(v * max(qtd_esperada, 1.0), 2)

    # Procura par (unitário, total) na sequência
    for i in range(len(vals) - 1):
        a, b = vals[i], vals[i + 1]
        if qtd_esperada > 1.0 and abs((b / max(a, 0.01)) - qtd_esperada) < 0.08:
            return a, b
        if abs(b - a) < 0.05 or (a > 0 and b >= a and abs((b / a) - round(b / a)) < 0.05):
            return a, b

    return vals[0], vals[-1]


def _parsear_tabelas_genericas(tabelas: List[List[str]]) -> List[Dict[str, Any]]:
    itens: List[Dict[str, Any]] = []
    if not tabelas:
        return itens

    col_desc: Optional[int] = None
    col_qtd: Optional[int] = None
    col_un: Optional[int] = None
    col_unit: Optional[int] = None
    col_total: Optional[int] = None
    col_prazo: Optional[int] = None

    for row in tabelas:
        row_low = [c.lower() for c in row]
        if any(any(k in c for k in ("descri", "produto", "material", "especifica", "item")) for c in row_low) and any(
            any(k in c for k in ("preço", "preco", "valor", "vl.", "unit", "total", "qtd", "qtde")) for c in row_low
        ):
            for idx, c in enumerate(row_low):
                if any(k in c for k in ("descri", "produto", "material", "especifica")) and col_desc is None:
                    col_desc = idx
                elif any(k in c for k in ("qtd", "qtde", "quant")) and col_qtd is None:
                    col_qtd = idx
                elif re.search(r"\b(un|und|unid)\b", c) and col_un is None:
                    col_un = idx
                elif ("unit" in c or "vl. unit" in c or "v. unit" in c) and col_unit is None:
                    col_unit = idx
                elif "total" in c and col_total is None:
                    col_total = idx
                elif ("prazo" in c or "entr" in c or "prz" in c) and col_prazo is None:
                    col_prazo = idx
            continue

        if col_desc is not None or col_unit is not None or col_total is not None:
            desc_val = ""
            if col_desc is not None and col_desc < len(row):
                desc_val = _limpar_descricao_item(row[col_desc])
            else:
                candidatos_texto = [c for c in row if c and not _NUM_DECIMAL_RE.fullmatch(c.strip())]
                desc_val = _limpar_descricao_item(max(candidatos_texto, key=len)) if candidatos_texto else ""

            if not desc_val or len(desc_val) < 3:
                continue
            if any(desc_val.lower().startswith(p) for p in ("total", "subtotal", "ncm", "icms", "pis", "cofins", "ipi")):
                continue

            qtd_val = 1.0
            if col_qtd is not None and col_qtd < len(row) and row[col_qtd]:
                q_parsed = _parse_numero_br(row[col_qtd])
                if 0 < q_parsed <= 100000:
                    qtd_val = q_parsed

            un_val = "UN"
            if col_un is not None and col_un < len(row) and row[col_un]:
                un_cand = re.sub(r"[^A-Za-z0-9%]", "", row[col_un]).upper()
                if un_cand:
                    un_val = un_cand[:8]

            v_unit = 0.0
            v_total = 0.0
            if col_unit is not None and col_unit < len(row) and row[col_unit]:
                v_unit = round(_parse_numero_br(row[col_unit]), 2)
            if col_total is not None and col_total < len(row) and row[col_total]:
                v_total = round(_parse_numero_br(row[col_total]), 2)

            if v_unit <= 0 or v_total <= 0:
                nums_linha = [_parse_numero_br(m.group(1)) for c in row for m in _NUM_DECIMAL_RE.finditer(c)]
                nums_grandes = [n for n in nums_linha if n > 0 and n != qtd_val]
                u_p, t_p = _emparelhar_valores(nums_grandes, qtd_val)
                if v_unit <= 0:
                    v_unit = u_p
                if v_total <= 0:
                    v_total = t_p

            if v_total <= 0 and v_unit > 0:
                v_total = round(qtd_val * v_unit, 2)
            elif v_unit <= 0 and v_total > 0 and qtd_val > 0:
                v_unit = round(v_total / qtd_val, 2)

            prazo_val = None
            if col_prazo is not None and col_prazo < len(row) and row[col_prazo]:
                prazo_val = row[col_prazo].strip() or None

            specs = extrair_especificacoes_tecnicas(desc_val)
            itens.append(
                {
                    "descricao": desc_val,
                    "fabricante": specs["fabricante"],
                    "modelo": specs["modelo"],
                    "tag": specs["tag"],
                    "dn": specs["dn"],
                    "de": specs["de"],
                    "pn": specs["pn"],
                    "quantidade": qtd_val,
                    "unidade": un_val,
                    "valor_unitario": v_unit,
                    "valor_total": v_total,
                    "prazo_entrega": prazo_val,
                    "grupo_tecnico": classificar_grupo_tecnico(desc_val),
                    "material_id": None,
                    "criar_novo_material": False,
                    "aprovado_revisado": False,
                    "bloqueio_tecnico": False,
                    "alerta": v_unit <= 0 and v_total <= 0,
                }
            )

    return itens


def parsear_cotacao_texto(texto: str, tabelas: Optional[List[List[str]]] = None) -> Dict[str, Any]:
    linhas_brutas = [ln.rstrip() for ln in (texto or "").splitlines() if ln.strip()]
    linhas = [re.sub(r"\s+", " ", ln).strip() for ln in linhas_brutas]

    fornecedor = ""
    numero = ""
    data_emissao = ""
    frete = _extrair_frete(linhas)

    for ln in linhas[:45]:
        up = ln.upper()
        if not fornecedor and re.search(r"\b(LTDA|S/A|S\.A\.|EIRELI|ME|EPP)\b", up):
            if not any(k in up for k in ("MPB SANEAMENTO", "COMPANHIA AGUAS", "COMPANHIA ÁGUAS", "PREFEITURA")):
                fornecedor = re.sub(r"^\s*\[P\d+\]\s*", "", ln).strip(" |")[:120]

        if not numero:
            m_num = re.search(
                r"\b(?:PROPOSTA|ORÇAMENTO|ORCAMENTO|COTAÇÃO|COTACAO|PEDIDO|PROCESSO)\s*(?:N[º°o.]?|NR\.?|NUM\.?)?\s*[:\-]?\s*([A-Z0-9./-]{2,20})\b",
                ln,
                re.IGNORECASE,
            )
            if m_num:
                cand = m_num.group(1).strip(" .:-")
                if cand.lower() not in ("de", "do", "da", "em", "com", "para", "nº", "no"):
                    numero = cand

        if not data_emissao:
            m_dt = re.search(
                r"\b(?:DATA|EMISSÃO|EMISSAO)\s*[:\-]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b",
                ln,
                re.IGNORECASE,
            )
            if m_dt:
                data_emissao = m_dt.group(1).strip()

    if not data_emissao:
        for ln in linhas[:45]:
            m_dt = re.search(r"\b(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b", ln)
            if m_dt:
                data_emissao = m_dt.group(1).strip()
                break

    prazo_geral: Optional[str] = None
    for ln in linhas:
        m_pr = re.search(r"\b(?:PRAZO\s*(?:DE\s*ENTREGA)?|ENTREGA)\s*[:\-]?\s*(\d{1,3}\s*DIAS?)\b", ln, re.IGNORECASE)
        if m_pr:
            prazo_geral = re.sub(r"\s+", " ", m_pr.group(1).lower()).strip()
            break
    if not prazo_geral:
        for ln in linhas:
            m_pr2 = re.search(r"\b(\d{1,3})\s*dias?\b", ln, re.IGNORECASE)
            if m_pr2 and len(ln) <= 45:
                prazo_geral = f"{m_pr2.group(1)} dias"
                break

    itens_finais = _parsear_tabelas_genericas(tabelas or [])

    if not itens_finais:
        # Agrupa blocos de itens por linha de início (índice numérico ou início claro de produto/equipamento)
        blocos: List[Dict[str, Any]] = []
        bloco_atual: Optional[Dict[str, Any]] = None

        for ln in linhas:
            if ln.startswith("--- PÁG"):
                continue
            low = ln.lower()

            if any(
                low.startswith(p)
                for p in (
                    "total geral",
                    "valor total",
                    "total com impostos",
                    "condições gerais",
                    "condicoes gerais",
                    "observações",
                    "observacoes",
                    "aceite da proposta",
                )
            ):
                break

            if re.search(r"\b(ncm|icms|pis|cofins|ipi|difal)\b", low):
                if bloco_atual is not None:
                    bloco_atual["linhas_pos"].append(ln)
                continue

            # Detecta início de item numerado (ex.: "01 - ...", "1. ...", "2,00 MEDIDOR...")
            m_num_item = re.match(r"^(?:ITEM\s*)?0?([1-9]\d?)(?:\s*[-–.)|:]|\s+)(.+)$", ln, re.IGNORECASE)
            m_qtd_desc = re.match(r"^(\d+,\d{2})\s+([A-Za-zÀ-ÿ]{3,}.*)$", ln)

            novo_item_inicio = False
            qtd_inicial: Optional[float] = None
            texto_inicial = ln

            if m_num_item and len(m_num_item.group(2).strip()) > 3:
                num_i = int(m_num_item.group(1))
                if bloco_atual is None or num_i == bloco_atual.get("idx_num", 0) + 1 or len(blocos) == 0:
                    novo_item_inicio = True
                    texto_inicial = m_num_item.group(2).strip()
                    if bloco_atual:
                        bloco_atual["idx_num"] = num_i
            elif m_qtd_desc and not re.search(r"\b(mm|cm|m|pol|kg|bar|psi|r\$)\b", m_qtd_desc.group(2).lower()):
                q_cand = _parse_numero_br(m_qtd_desc.group(1))
                if 0 < q_cand <= 500:
                    novo_item_inicio = True
                    qtd_inicial = q_cand
                    texto_inicial = m_qtd_desc.group(2).strip()

            if novo_item_inicio:
                bloco_atual = {
                    "idx_num": len(blocos) + 1,
                    "qtd": qtd_inicial,
                    "desc": [_limpar_descricao_item(texto_inicial)],
                    "linhas_pos": [],
                    "valores": [],
                    "prazo": prazo_geral,
                }
                blocos.append(bloco_atual)
                continue

            if bloco_atual is not None:
                m_pr = re.search(r"\b(\d{1,3})\s*dias?\b", ln, re.IGNORECASE)
                if m_pr and len(ln) <= 35:
                    bloco_atual["prazo"] = f"{m_pr.group(1)} dias"

                ln_sem_med = re.sub(
                    r"\b\d+(?:[.,]\d+)?\s*(?:mm|cm|m|pol|w|hz|v|bar|psi|kg|un|und|pc|pç|cx)\b",
                    " ",
                    ln,
                    flags=re.IGNORECASE,
                )

                # Verifica se a linha tem valores monetários/decimais relevantes
                nums_linha = [_parse_numero_br(m.group(1)) for m in _NUM_DECIMAL_RE.finditer(ln_sem_med)]
                vals_relevantes = [n for n in nums_linha if n >= 10.0]

                if vals_relevantes and len(re.sub(r"[\d.,R$\s|/-]", "", ln)) < 12:
                    bloco_atual["valores"].extend(vals_relevantes)
                else:
                    if vals_relevantes:
                        bloco_atual["valores"].extend(vals_relevantes)
                    texto_limpo = _NUM_DECIMAL_RE.sub(" ", ln)
                    texto_limpo = re.sub(r"\bR\$\s*", " ", texto_limpo, flags=re.IGNORECASE)
                    texto_limpo = re.sub(r"\s+", " ", texto_limpo).strip(" |")
                    if texto_limpo and not re.fullmatch(r"[\d.,\s]+", texto_limpo) and len(texto_limpo) > 2:
                        bloco_atual["desc"].append(texto_limpo)

        for b in blocos:
            desc = _limpar_descricao_item(" ".join(b["desc"]))
            if not desc:
                continue
            qtd = float(b["qtd"] or 1.0)
            v_unit, v_total = _emparelhar_valores(b["valores"], qtd)
            specs = extrair_especificacoes_tecnicas(desc, texto_contexto=texto[:1500])

            itens_finais.append(
                {
                    "descricao": desc,
                    "fabricante": specs["fabricante"],
                    "modelo": specs["modelo"],
                    "tag": specs["tag"],
                    "dn": specs["dn"],
                    "de": specs["de"],
                    "pn": specs["pn"],
                    "quantidade": qtd,
                    "unidade": "UN",
                    "valor_unitario": v_unit,
                    "valor_total": v_total,
                    "prazo_entrega": b["prazo"],
                    "grupo_tecnico": classificar_grupo_tecnico(desc),
                    "material_id": None,
                    "criar_novo_material": False,
                    "aprovado_revisado": False,
                    "bloqueio_tecnico": False,
                    "alerta": v_unit <= 0 and v_total <= 0,
                }
            )

    return {
        "cabecalho": {
            "fornecedor": fornecedor,
            "numero": numero,
            "data_emissao": data_emissao,
            "frete": frete,
            "observacoes": "",
        },
        "itens": itens_finais,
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
            nome_m = (m.get("nome") or m.get("descricao") or "").lower()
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
    cols = _get_table_columns(conn, "cotacoes")

    if hash_arquivo:
        if "hash_arquivo" in cols and "arquivo_hash" in cols:
            cur.execute(
                _sql("SELECT id, numero, processo, fornecedor_nome FROM cotacoes WHERE hash_arquivo = ? OR arquivo_hash = ? LIMIT 1"),
                (hash_arquivo, hash_arquivo),
            )
        elif "hash_arquivo" in cols:
            cur.execute(
                _sql("SELECT id, numero, processo, fornecedor_nome FROM cotacoes WHERE hash_arquivo = ? LIMIT 1"),
                (hash_arquivo,),
            )
        elif "arquivo_hash" in cols:
            cur.execute(
                _sql("SELECT id, processo, fornecedor_nome FROM cotacoes WHERE arquivo_hash = ? LIMIT 1"),
                (hash_arquivo,),
            )
        rows = _rows_to_dicts(cur, cur.fetchall()) if ("hash_arquivo" in cols or "arquivo_hash" in cols) else []
        if rows:
            r = rows[0]
            num_ex = r.get("numero") or r.get("processo") or "sem número"
            return True, f"Ficheiro já importado na cotação #{r['id']} ({num_ex})."

    if numero and fornecedor and "fornecedor_nome" in cols:
        num_col = "numero" if "numero" in cols else ("processo" if "processo" in cols else None)
        if num_col:
            cur.execute(
                _sql(
                    f"""
                    SELECT id, {num_col} AS num_ref, fornecedor_nome
                    FROM cotacoes
                    WHERE LOWER(TRIM({num_col})) = LOWER(TRIM(?))
                      AND LOWER(TRIM(fornecedor_nome)) = LOWER(TRIM(?))
                    LIMIT 1
                    """
                ),
                (numero, fornecedor),
            )
            rows = _rows_to_dicts(cur, cur.fetchall())
            if rows:
                r = rows[0]
                return True, f"Já existe cotação de '{r.get('fornecedor_nome')}' com número '{r.get('num_ref')}' (ID #{r['id']})."

    return False, None


@app.get("/api/backup/exportar")
def exportar_backup():
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais ORDER BY id ASC")
        materiais = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]

        cur.execute("SELECT * FROM fornecedores ORDER BY id ASC")
        fornecedores = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]

        cur.execute("SELECT * FROM material_fornecedor_vinculos ORDER BY id ASC")
        vinculos = _rows_to_dicts(cur, cur.fetchall())

        cur.execute("SELECT * FROM cotacoes ORDER BY id ASC")
        cotacoes = _rows_to_dicts(cur, cur.fetchall())

        cur.execute("SELECT * FROM cotacao_itens ORDER BY id ASC")
        cotacao_itens = _rows_to_dicts(cur, cur.fetchall())

        payload = {
            "versao": "3.1.0",
            "exportado_em": _now_iso(),
            "materiais": materiais,
            "fornecedores": fornecedores,
            "vinculos": vinculos,
            "cotacoes": cotacoes,
            "cotacao_itens": cotacao_itens,
        }
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": f'attachment; filename="backup_central_{_today_str()}.json"'},
        )
    finally:
        conn.close()


@app.post("/api/backup/restaurar")
def restaurar_backup(payload: BackupPayloadIn):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        if payload.substituir_existentes:
            cur.execute("DELETE FROM cotacao_itens")
            cur.execute("DELETE FROM cotacoes")
            cur.execute("DELETE FROM material_fornecedor_vinculos")
            cur.execute("DELETE FROM fornecedores")
            cur.execute("DELETE FROM materiais")

        mat_id_map: Dict[int, int] = {}
        forn_id_map: Dict[int, int] = {}
        cot_id_map: Dict[int, int] = {}

        for m in payload.materiais:
            old_id = m.get("id")
            novo_id = _insert_dynamic(conn, "materiais", m, return_id=True)
            if old_id is not None and novo_id is not None:
                mat_id_map[int(old_id)] = int(novo_id)

        for f in payload.fornecedores:
            old_id = f.get("id")
            novo_id = _insert_dynamic(conn, "fornecedores", f, return_id=True)
            if old_id is not None and novo_id is not None:
                forn_id_map[int(old_id)] = int(novo_id)

        for v in payload.vinculos:
            v_copy = dict(v)
            if v_copy.get("material_id") is not None:
                v_copy["material_id"] = mat_id_map.get(int(v_copy["material_id"]), v_copy["material_id"])
            if v_copy.get("fornecedor_id") is not None:
                v_copy["fornecedor_id"] = forn_id_map.get(int(v_copy["fornecedor_id"]), v_copy["fornecedor_id"])
            _insert_dynamic(conn, "material_fornecedor_vinculos", v_copy, return_id=False)

        for c in payload.cotacoes:
            old_id = c.get("id")
            c_copy = dict(c)
            if c_copy.get("fornecedor_id") is not None:
                c_copy["fornecedor_id"] = forn_id_map.get(int(c_copy["fornecedor_id"]), c_copy["fornecedor_id"])
            novo_id = _insert_dynamic(conn, "cotacoes", c_copy, return_id=True)
            if old_id is not None and novo_id is not None:
                cot_id_map[int(old_id)] = int(novo_id)

        for it in payload.cotacao_itens:
            it_copy = dict(it)
            if it_copy.get("cotacao_id") is not None:
                it_copy["cotacao_id"] = cot_id_map.get(int(it_copy["cotacao_id"]), it_copy["cotacao_id"])
            if it_copy.get("material_id") is not None:
                it_copy["material_id"] = mat_id_map.get(int(it_copy["material_id"]), it_copy["material_id"])
            if it_copy.get("fornecedor_id") is not None:
                it_copy["fornecedor_id"] = forn_id_map.get(int(it_copy["fornecedor_id"]), it_copy["fornecedor_id"])
            _insert_dynamic(conn, "cotacao_itens", it_copy, return_id=False)

        conn.commit()
        return {
            "ok": True,
            "materiais": len(payload.materiais),
            "fornecedores": len(payload.fornecedores),
            "vinculos": len(payload.vinculos),
            "cotacoes": len(payload.cotacoes),
            "cotacao_itens": len(payload.cotacao_itens),
        }
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao restaurar backup: {exc}") from exc
    finally:
        conn.close()


@app.get("/api/materiais")
def listar_materiais(q: Optional[str] = None):
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cols = _get_table_columns(conn, "materiais")
        if q and q.strip():
            like = f"%{q.strip()}%"
            op = "ILIKE" if IS_POSTGRES else "LIKE"
            campos = [
                c
                for c in ["codigo", "nome", "descricao", "especificacao", "categoria", "grupo_tecnico", "aplicacao", "dn", "fabricante"]
                if c in cols
            ]
            where_sql = " OR ".join([f"{c} {op} ?" for c in campos])
            cur.execute(_sql(f"SELECT * FROM materiais WHERE {where_sql} ORDER BY id DESC"), tuple([like] * len(campos)))
        else:
            cur.execute("SELECT * FROM materiais ORDER BY id DESC")
        rows = _rows_to_dicts(cur, cur.fetchall())
        return [_normalizar_material(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/materiais")
def criar_material(payload: MaterialIn):
    texto_nome = (payload.nome or payload.descricao or "").strip()
    if not texto_nome:
        raise HTTPException(status_code=400, detail="Informe o nome ou descrição do material.")

    conn = _get_conn()
    try:
        grupo = payload.grupo_tecnico or payload.categoria or classificar_grupo_tecnico(
            f"{texto_nome} {payload.especificacao or ''} {payload.descricao_tecnica or ''}"
        )
        cat = payload.categoria or payload.grupo_tecnico or grupo
        aplic = (payload.aplicacao or "").strip() or _detectar_aplicacao_texto(
            f"{texto_nome} {payload.especificacao or ''} {payload.descricao_tecnica or ''} {cat or ''}"
        )
        agora = _now_iso()

        novo_id = _insert_dynamic(
            conn,
            "materiais",
            {
                "codigo": (payload.codigo or "").strip() or None,
                "nome": texto_nome,
                "descricao": (payload.descricao or texto_nome).strip(),
                "unidade": (payload.unidade or "UN").strip() or "UN",
                "categoria": cat,
                "grupo_tecnico": grupo,
                "especificacao": (payload.especificacao or "").strip() or None,
                "dn": (payload.dn or "").strip() or None,
                "pn": (payload.pn or "").strip() or None,
                "de": (payload.de or "").strip() or None,
                "fabricante": (payload.fabricante or "").strip() or None,
                "modelo": (payload.modelo or "").strip() or None,
                "material_fabricacao": (payload.material_fabricacao or "").strip() or None,
                "tipo_conexao": (payload.tipo_conexao or "").strip() or None,
                "acionamento": (payload.acionamento or "").strip() or None,
                "aplicacao": aplic,
                "descricao_tecnica": (payload.descricao_tecnica or "").strip() or None,
                "status": (payload.status or "Em revisão").strip() or "Em revisão",
                "criado_em": agora,
            },
            return_id=True,
        )
        conn.commit()
        cur = conn.cursor()
        cur.execute(_sql("SELECT * FROM materiais WHERE id = ?"), (novo_id,))
        rows = _rows_to_dicts(cur, cur.fetchall())
        return _normalizar_material(rows[0]) if rows else {"id": novo_id, "nome": texto_nome, "descricao": texto_nome}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao criar material: {exc}") from exc
    finally:
        conn.close()


@app.put("/api/materiais/{material_id}")
def atualizar_material(material_id: int, payload: MaterialIn):
    texto_nome = (payload.nome or payload.descricao or "").strip()
    if not texto_nome:
        raise HTTPException(status_code=400, detail="Informe o nome ou descrição do material.")

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("SELECT * FROM materiais WHERE id = ?"), (material_id,))
        atual_rows = _rows_to_dicts(cur, cur.fetchall())
        if not atual_rows:
            raise HTTPException(status_code=404, detail="Material não encontrado.")
        atual = atual_rows[0]

        grupo = payload.grupo_tecnico or payload.categoria or atual.get("grupo_tecnico") or classificar_grupo_tecnico(
            f"{texto_nome} {payload.especificacao or atual.get('especificacao') or ''}"
        )
        cat = payload.categoria or payload.grupo_tecnico or atual.get("categoria") or grupo
        aplic = (
            payload.aplicacao
            if payload.aplicacao is not None
            else (
                atual.get("aplicacao")
                or _detectar_aplicacao_texto(
                    f"{texto_nome} {payload.especificacao or atual.get('especificacao') or ''} {atual.get('descricao_tecnica') or ''}"
                )
            )
        )

        _update_dynamic(
            conn,
            "materiais",
            material_id,
            {
                "codigo": (payload.codigo or "").strip() or atual.get("codigo"),
                "nome": texto_nome,
                "descricao": (payload.descricao or texto_nome).strip(),
                "unidade": (payload.unidade or "").strip() or atual.get("unidade") or "UN",
                "categoria": cat,
                "grupo_tecnico": grupo,
                "especificacao": payload.especificacao if payload.especificacao is not None else atual.get("especificacao"),
                "dn": payload.dn if payload.dn is not None else atual.get("dn"),
                "pn": payload.pn if payload.pn is not None else atual.get("pn"),
                "de": payload.de if payload.de is not None else atual.get("de"),
                "fabricante": payload.fabricante if payload.fabricante is not None else atual.get("fabricante"),
                "modelo": payload.modelo if payload.modelo is not None else atual.get("modelo"),
                "material_fabricacao": (
                    payload.material_fabricacao if payload.material_fabricacao is not None else atual.get("material_fabricacao")
                ),
                "tipo_conexao": payload.tipo_conexao if payload.tipo_conexao is not None else atual.get("tipo_conexao"),
                "acionamento": payload.acionamento if payload.acionamento is not None else atual.get("acionamento"),
                "aplicacao": aplic,
                "descricao_tecnica": (
                    payload.descricao_tecnica if payload.descricao_tecnica is not None else atual.get("descricao_tecnica")
                ),
                "status": (payload.status or "").strip() or atual.get("status") or "Em revisão",
            },
        )
        conn.commit()
        cur.execute(_sql("SELECT * FROM materiais WHERE id = ?"), (material_id,))
        rows = _rows_to_dicts(cur, cur.fetchall())
        return _normalizar_material(rows[0]) if rows else {"id": material_id, "nome": texto_nome}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar material: {exc}") from exc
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
            cat_final = str(item.get("categoria") or grupo_final or "").strip() or None
            aplic_final = str(item.get("aplicacao") or "").strip() or _detectar_aplicacao_texto(
                f"{nome_final} {spec_final or ''} {cat_final or ''}"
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
                    _sql("SELECT id FROM materiais WHERE LOWER(TRIM(COALESCE(nome, descricao))) = LOWER(TRIM(?)) LIMIT 1"),
                    (nome_final,),
                )
                row = cur.fetchone()
                if row:
                    existente = _row_id(row)

            if existente:
                if atualizar_existentes:
                    _update_dynamic(
                        conn,
                        "materiais",
                        existente,
                        {
                            "nome": nome_final,
                            "descricao": nome_final,
                            "unidade": unidade_final,
                            "categoria": cat_final,
                            "grupo_tecnico": grupo_final,
                            "aplicacao": aplic_final,
                            "especificacao": spec_final,
                        },
                    )
                    atualizados += 1
            else:
                _insert_dynamic(
                    conn,
                    "materiais",
                    {
                        "codigo": codigo_final,
                        "nome": nome_final,
                        "descricao": nome_final,
                        "unidade": unidade_final,
                        "categoria": cat_final,
                        "grupo_tecnico": grupo_final,
                        "aplicacao": aplic_final,
                        "especificacao": spec_final,
                        "status": "Em revisão",
                        "criado_em": agora,
                    },
                    return_id=False,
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
        cols = _get_table_columns(conn, "fornecedores")
        if q and q.strip():
            like = f"%{q.strip()}%"
            op = "ILIKE" if IS_POSTGRES else "LIKE"
            campos = [c for c in ["nome", "razao_social", "nome_fantasia", "cnpj", "email", "telefone"] if c in cols]
            where_sql = " OR ".join([f"{c} {op} ?" for c in campos])
            cur.execute(_sql(f"SELECT * FROM fornecedores WHERE {where_sql} ORDER BY id DESC"), tuple([like] * len(campos)))
        else:
            cur.execute("SELECT * FROM fornecedores ORDER BY id DESC")
        rows = _rows_to_dicts(cur, cur.fetchall())
        return [_normalizar_fornecedor(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/fornecedores")
def criar_fornecedor(payload: FornecedorIn):
    razao_val = (payload.razao_social or payload.nome or payload.nome_fantasia or "").strip()
    if not razao_val:
        raise HTTPException(status_code=400, detail="Informe a razão social ou nome do fornecedor.")

    nome_val = (payload.nome or razao_val).strip()
    conn = _get_conn()
    try:
        agora = _now_iso()
        novo_id = _insert_dynamic(
            conn,
            "fornecedores",
            {
                "nome": nome_val,
                "razao_social": razao_val,
                "nome_fantasia": (payload.nome_fantasia or "").strip() or None,
                "cnpj": (payload.cnpj or "").strip() or None,
                "contato": (payload.contato or "").strip() or None,
                "email": (payload.email or "").strip() or None,
                "telefone": (payload.telefone or "").strip() or None,
                "site": (payload.site or "").strip() or None,
                "observacoes": (payload.observacoes or "").strip() or None,
                "criado_em": agora,
            },
            return_id=True,
        )
        conn.commit()
        cur = conn.cursor()
        cur.execute(_sql("SELECT * FROM fornecedores WHERE id = ?"), (novo_id,))
        rows = _rows_to_dicts(cur, cur.fetchall())
        return _normalizar_fornecedor(rows[0]) if rows else {"id": novo_id, "nome": nome_val, "razao_social": razao_val}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao criar fornecedor: {exc}") from exc
    finally:
        conn.close()


@app.put("/api/fornecedores/{fornecedor_id}")
def atualizar_fornecedor(fornecedor_id: int, payload: FornecedorIn):
    razao_val = (payload.razao_social or payload.nome or payload.nome_fantasia or "").strip()
    if not razao_val:
        raise HTTPException(status_code=400, detail="Informe o nome ou razão social do fornecedor.")

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("SELECT * FROM fornecedores WHERE id = ?"), (fornecedor_id,))
        atual_rows = _rows_to_dicts(cur, cur.fetchall())
        if not atual_rows:
            raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")
        atual = atual_rows[0]

        nome_val = (payload.nome or razao_val).strip()
        _update_dynamic(
            conn,
            "fornecedores",
            fornecedor_id,
            {
                "nome": nome_val,
                "razao_social": razao_val,
                "nome_fantasia": payload.nome_fantasia if payload.nome_fantasia is not None else atual.get("nome_fantasia"),
                "cnpj": payload.cnpj if payload.cnpj is not None else atual.get("cnpj"),
                "contato": payload.contato if payload.contato is not None else atual.get("contato"),
                "email": payload.email if payload.email is not None else atual.get("email"),
                "telefone": payload.telefone if payload.telefone is not None else atual.get("telefone"),
                "site": payload.site if payload.site is not None else atual.get("site"),
                "observacoes": payload.observacoes if payload.observacoes is not None else atual.get("observacoes"),
            },
        )
        conn.commit()
        cur.execute(_sql("SELECT * FROM fornecedores WHERE id = ?"), (fornecedor_id,))
        rows = _rows_to_dicts(cur, cur.fetchall())
        return _normalizar_fornecedor(rows[0]) if rows else {"id": fornecedor_id, "nome": nome_val}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar fornecedor: {exc}") from exc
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
                COALESCE(NULLIF(m.nome, ''), m.descricao) AS material_nome,
                COALESCE(NULLIF(f.razao_social, ''), f.nome) AS fornecedor_nome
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
        agora = _now_iso()
        data_int = (payload.data_interacao or "").strip() or _today_str()
        novo_id = _insert_dynamic(
            conn,
            "material_fornecedor_vinculos",
            {
                "material_id": payload.material_id,
                "fornecedor_id": payload.fornecedor_id,
                "tipo_relacao": (payload.tipo_relacao or "").strip() or None,
                "fabricante_ofertado": (payload.fabricante_ofertado or "").strip() or None,
                "data_interacao": data_int,
                "criado_em": agora,
            },
            return_id=True,
        )
        conn.commit()
        cur = conn.cursor()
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
                    COALESCE(NULLIF(m.nome, ''), m.descricao) AS material_nome,
                    COALESCE(NULLIF(f.razao_social, ''), f.nome) AS fornecedor_nome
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
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao criar vínculo: {exc}") from exc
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


def _carregar_contexto_cotacoes(
    conn,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, Dict[str, Any]], Dict[int, Dict[str, Any]]]:
    cur = conn.cursor()
    cur.execute("SELECT * FROM materiais")
    mats = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    mat_map = {int(m["id"]): m for m in mats if m.get("id") is not None}

    cur.execute("SELECT * FROM fornecedores")
    forns = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    forn_map = {int(f["id"]): f for f in forns if f.get("id") is not None}

    cur.execute("SELECT * FROM cotacoes ORDER BY id DESC")
    cots_raw = _rows_to_dicts(cur, cur.fetchall())

    cur.execute("SELECT * FROM cotacao_itens ORDER BY id ASC")
    itens_raw = _rows_to_dicts(cur, cur.fetchall())

    cot_base_map = {int(c["id"]): dict(c) for c in cots_raw if c.get("id") is not None}
    itens_norm = [_normalizar_item_cotacao(it, mat_map, forn_map, cot_base_map) for it in itens_raw]

    itens_por_cot: Dict[int, List[Dict[str, Any]]] = {}
    for it in itens_norm:
        cid = it.get("cotacao_id")
        if cid is not None:
            itens_por_cot.setdefault(int(cid), []).append(it)

    cots_norm: List[Dict[str, Any]] = []
    cot_norm_map: Dict[int, Dict[str, Any]] = {}
    for c in cots_raw:
        cid = int(c["id"])
        cn = _normalizar_cotacao(c, itens_por_cot.get(cid, []))
        cots_norm.append(cn)
        cot_norm_map[cid] = cn

    itens_finais = [_normalizar_item_cotacao(it, mat_map, forn_map, cot_norm_map) for it in itens_raw]
    return cots_norm, itens_finais, mat_map, forn_map


@app.get("/api/cotacoes")
def listar_cotacoes():
    conn = _get_conn()
    try:
        cots_norm, _, _, _ = _carregar_contexto_cotacoes(conn)
        return cots_norm
    finally:
        conn.close()


@app.get("/api/cotacoes/{cotacao_id}")
def obter_cotacao_detalhe(cotacao_id: int):
    conn = _get_conn()
    try:
        cots_norm, itens_finais, _, _ = _carregar_contexto_cotacoes(conn)
        cot = next((c for c in cots_norm if int(c["id"]) == int(cotacao_id)), None)
        if not cot:
            raise HTTPException(status_code=404, detail="Cotação não encontrada.")
        itens = [it for it in itens_finais if int(it["cotacao_id"]) == int(cotacao_id)]
        return {
            "cotacao": cot,
            "itens": itens,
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
        _, itens_finais, _, _ = _carregar_contexto_cotacoes(conn)
        resultado = itens_finais

        if material_id is not None:
            resultado = [it for it in resultado if it.get("material_id") is not None and int(it["material_id"]) == int(material_id)]

        if q and q.strip():
            termo = q.strip().lower()
            resultado = [
                it
                for it in resultado
                if termo in str(it.get("descricao") or "").lower()
                or termo in str(it.get("fabricante") or "").lower()
                or termo in str(it.get("fornecedor_nome") or "").lower()
                or termo in str(it.get("cotacao_numero") or "").lower()
            ]

        resultado.sort(key=lambda x: (float(x.get("valor_unitario") or 0.0), -int(x.get("id") or 0)))
        return resultado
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
    texto_extraido, tabelas_extraidas, metodo = extrair_texto_pdf(pdf_bytes)
    parsed = parsear_cotacao_texto(texto_extraido, tabelas=tabelas_extraidas)
    cab = parsed["cabecalho"]
    itens = parsed["itens"]

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        materiais = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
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
    numero = (cab.numero or cab.processo or "").strip()
    data_emissao = (cab.data_emissao or cab.data_cotacao or "").strip() or _today_str()
    frete_val = (cab.frete or "").strip() or None

    conn = _get_conn()
    try:
        dup, msg_dup = _verificar_duplicidade(conn, payload.hash_arquivo, numero, fornecedor_nome)
        if dup and not payload.permitir_duplicado:
            raise HTTPException(status_code=409, detail=msg_dup or "Cotação possivelmente duplicada.")

        cur = conn.cursor()
        fornecedor_id: Optional[int] = None
        if fornecedor_nome:
            cur.execute(
                _sql("SELECT id FROM fornecedores WHERE LOWER(TRIM(COALESCE(razao_social, nome))) = LOWER(TRIM(?)) LIMIT 1"),
                (fornecedor_nome,),
            )
            f_row = cur.fetchone()
            if f_row:
                fornecedor_id = int(_row_id(f_row))

        agora = _now_iso()
        total_cotacao = 0.0
        itens_resolvidos: List[Dict[str, Any]] = []

        for item in payload.itens:
            qtd = float(item.quantidade or 0.0)
            v_unit_raw = item.valor_unitario if item.valor_unitario is not None else item.preco_unitario
            v_unit = float(v_unit_raw or 0.0)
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

            item_forn_id = item.fornecedor_id or fornecedor_id
            if not item_forn_id:
                item_forn_id = int(
                    _insert_dynamic(
                        conn,
                        "fornecedores",
                        {
                            "nome": fornecedor_nome,
                            "razao_social": fornecedor_nome,
                            "criado_em": agora,
                        },
                        return_id=True,
                    )
                )
                fornecedor_id = item_forn_id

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
                aplic = _detectar_aplicacao_texto(f"{item.descricao} {spec_str or ''}")

                mat_id = _insert_dynamic(
                    conn,
                    "materiais",
                    {
                        "codigo": item.tag,
                        "nome": item.descricao,
                        "descricao": item.descricao,
                        "unidade": item.unidade or "UN",
                        "categoria": grupo,
                        "grupo_tecnico": grupo,
                        "aplicacao": aplic,
                        "especificacao": spec_str,
                        "dn": item.dn,
                        "de": item.de,
                        "pn": item.pn,
                        "fabricante": item.fabricante,
                        "modelo": item.modelo,
                        "status": "Em revisão",
                        "criado_em": agora,
                    },
                    return_id=True,
                )
            else:
                mat_id = item.material_id
                grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)

            if not mat_id:
                aplic = _detectar_aplicacao_texto(item.descricao)
                mat_id = _insert_dynamic(
                    conn,
                    "materiais",
                    {
                        "codigo": item.tag,
                        "nome": item.descricao,
                        "descricao": item.descricao,
                        "unidade": item.unidade or "UN",
                        "categoria": grupo,
                        "grupo_tecnico": grupo,
                        "aplicacao": aplic,
                        "dn": item.dn,
                        "de": item.de,
                        "pn": item.pn,
                        "fabricante": item.fabricante,
                        "modelo": item.modelo,
                        "status": "Em revisão",
                        "criado_em": agora,
                    },
                    return_id=True,
                )

            total_cotacao += v_total
            itens_resolvidos.append(
                {
                    "material_id": int(mat_id),
                    "fornecedor_id": int(item_forn_id),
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
                    "preco_unitario": v_unit,
                    "valor_total": v_total,
                    "prazo_entrega": item.prazo_entrega,
                    "observacoes": item.observacoes,
                    "grupo_tecnico": grupo,
                }
            )

        total_cotacao = round(total_cotacao, 2)
        numero_final = numero or f"COT-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"

        cotacao_id = _insert_dynamic(
            conn,
            "cotacoes",
            {
                "numero": numero_final,
                "processo": numero_final,
                "fornecedor_id": fornecedor_id,
                "fornecedor_nome": fornecedor_nome,
                "data_emissao": data_emissao,
                "data_cotacao": data_emissao,
                "frete": frete_val,
                "status": "Importada",
                "observacoes": cab.observacoes or "",
                "valor_total": total_cotacao,
                "hash_arquivo": payload.hash_arquivo,
                "arquivo_hash": payload.hash_arquivo,
                "nome_arquivo": payload.nome_arquivo,
                "arquivo_nome": payload.nome_arquivo,
                "criado_em": agora,
            },
            return_id=True,
        )

        for ir in itens_resolvidos:
            _insert_dynamic(
                conn,
                "cotacao_itens",
                {
                    "cotacao_id": cotacao_id,
                    "material_id": ir["material_id"],
                    "fornecedor_id": ir["fornecedor_id"],
                    "descricao": ir["descricao"],
                    "fabricante": ir["fabricante"],
                    "modelo": ir["modelo"],
                    "tag": ir["tag"],
                    "dn": ir["dn"],
                    "de": ir["de"],
                    "pn": ir["pn"],
                    "quantidade": ir["quantidade"],
                    "unidade": ir["unidade"],
                    "valor_unitario": ir["valor_unitario"],
                    "preco_unitario": ir["preco_unitario"],
                    "valor_total": ir["valor_total"],
                    "prazo_entrega": ir["prazo_entrega"],
                    "observacoes": ir["observacoes"],
                    "grupo_tecnico": ir["grupo_tecnico"],
                },
                return_id=False,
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