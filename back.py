import base64
import hashlib
import io
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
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

try:
    import openpyxl
except ImportError:
    openpyxl = None

BASE_DIR = Path(__file__).resolve().parent
APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL", "").strip()
APPS_SCRIPT_SECRET = os.getenv("APPS_SCRIPT_SECRET", "").strip()
APP_USER = os.getenv("APP_USER", "").strip()
APP_PASS = os.getenv("APP_PASS", "").strip()

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
SQLITE_PATH = os.getenv("SQLITE_PATH", str(BASE_DIR / "central.db")).strip()

IS_SHEETS = bool(APPS_SCRIPT_URL)
IS_POSTGRES = bool(DATABASE_URL) and not IS_SHEETS

app = FastAPI(title="Central de Cotações API", version="3.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================================
# PROTEÇÃO DE ACESSO (HTTP BASIC AUTH - LGPD)
# ============================================================================
@app.middleware("http")
async def verificar_autenticacao(request: Request, call_next):
    # Permite healthcheck sem autenticação para monitores como UptimeRobot
    if request.url.path == "/api/health":
        return await call_next(request)

    if APP_USER and APP_PASS:
        auth_header = request.headers.get("Authorization", "")
        autenticado = False
        if auth_header.startswith("Basic "):
            try:
                credenciais = base64.b64decode(auth_header[6:]).decode("utf-8")
                usuario, senha = credenciais.split(":", 1)
                if secrets.compare_digest(usuario, APP_USER) and secrets.compare_digest(senha, APP_PASS):
                    autenticado = True
            except Exception:
                autenticado = False

        if not autenticado:
            return Response(
                content="Acesso restrito - Central de Cotações",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Central de Cotacoes"'},
            )

    return await call_next(request)


# ============================================================================
# CAMADA DE PERSISTÊNCIA GOOGLE SHEETS (VIA APPS SCRIPT) COM CACHE EM MEMÓRIA
# ============================================================================
_SHEETS_LOCK = threading.Lock()
_SHEETS_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_TTL_SECONDS = 12.0


def _sheets_call(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not APPS_SCRIPT_URL:
        raise RuntimeError("Variável APPS_SCRIPT_URL não configurada.")
    body = dict(payload)
    body["secret"] = APPS_SCRIPT_SECRET
    resp = requests.post(APPS_SCRIPT_URL, json=body, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("erro") or "Erro desconhecido no Google Apps Script.")
    return data


def _sheets_get_all(sheet: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
    agora = time.time()
    if not force_refresh and sheet in _SHEETS_CACHE:
        ts, cached_rows = _SHEETS_CACHE[sheet]
        if (agora - ts) < _CACHE_TTL_SECONDS:
            return [dict(r) for r in cached_rows]

    res = _sheets_call({"action": "get_all", "sheet": sheet})
    rows = res.get("data") or []
    normalizados: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if item.get("id") not in (None, ""):
            try:
                item["id"] = int(float(item["id"]))
            except (ValueError, TypeError):
                pass
        for fk in ("material_id", "fornecedor_id", "cotacao_id"):
            if item.get(fk) not in (None, ""):
                try:
                    item[fk] = int(float(item[fk]))
                except (ValueError, TypeError):
                    pass
        for num_k in ("quantidade", "valor_unitario", "preco_unitario", "valor_total"):
            if item.get(num_k) not in (None, ""):
                try:
                    item[num_k] = float(item[num_k])
                except (ValueError, TypeError):
                    item[num_k] = 0.0
        normalizados.append(item)

    _SHEETS_CACHE[sheet] = (time.time(), [dict(r) for r in normalizados])
    return normalizados


def _sheets_invalidate(sheet: Optional[str] = None) -> None:
    if sheet:
        _SHEETS_CACHE.pop(sheet, None)
    else:
        _SHEETS_CACHE.clear()


def _sheets_next_id(sheet: str) -> int:
    rows = _sheets_get_all(sheet, force_refresh=True)
    max_id = 0
    for r in rows:
        try:
            val = int(float(r.get("id") or 0))
            if val > max_id:
                max_id = val
        except (ValueError, TypeError):
            continue
    return max_id + 1


def _sheets_insert(sheet: str, data: Dict[str, Any], assign_id: bool = True) -> Any:
    with _SHEETS_LOCK:
        registro = dict(data)
        if assign_id and not registro.get("id"):
            registro["id"] = _sheets_next_id(sheet)
        _sheets_call({"action": "insert", "sheet": sheet, "data": registro})
        _sheets_invalidate(sheet)
        return registro.get("id")


def _sheets_update(sheet: str, id_val: Any, data: Dict[str, Any]) -> None:
    with _SHEETS_LOCK:
        _sheets_call({
            "action": "update",
            "sheet": sheet,
            "id_col": "id",
            "id_val": id_val,
            "data": data,
        })
        _sheets_invalidate(sheet)


def _sheets_delete(sheet: str, id_col: str, id_val: Any) -> None:
    with _SHEETS_LOCK:
        _sheets_call({
            "action": "delete",
            "sheet": sheet,
            "id_col": id_col,
            "id_val": id_val,
        })
        _sheets_invalidate(sheet)


def _sheets_replace_all(sheet: str, rows: List[Dict[str, Any]]) -> None:
    with _SHEETS_LOCK:
        _sheets_call({
            "action": "replace_all",
            "sheet": sheet,
            "rows": rows,
        })
        _sheets_invalidate(sheet)


# ============================================================================
# UTILITÁRIOS DE DATA E BANCO SQL (FALLBACK LOCAL)
# ============================================================================
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _normalize_pg_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def _get_conn():
    if IS_SHEETS:
        return None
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
    if IS_SHEETS:
        return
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

        conn.commit()
    finally:
        conn.close()


_init_db()


# ============================================================================
# NORMALIZADORES E PARSERS AVANÇADOS DE PDF
# ============================================================================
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
    nome_val = str(row.get("nome") or row.get("descricao") or "").strip()
    desc_val = str(row.get("descricao") or row.get("nome") or "").strip()
    cat_val = str(row.get("categoria") or row.get("grupo_tecnico") or "").strip() or None
    grupo_val = str(row.get("grupo_tecnico") or row.get("categoria") or "").strip() or None

    unidade_raw = str(row.get("unidade") or "").strip()
    if not unidade_raw and row.get("descricao_tecnica"):
        m_un = re.search(r"Unidade base:\s*([A-Za-z0-9%]+)", str(row["descricao_tecnica"]), re.IGNORECASE)
        if m_un:
            unidade_raw = m_un.group(1).strip()

    status_raw = str(row.get("status") or "").strip()
    if not status_raw or ("revis" in status_raw.lower() and "√" in status_raw):
        status_final = "Em revisão"
    else:
        status_final = status_raw

    aplicacao_val = str(row.get("aplicacao") or "").strip() or _detectar_aplicacao_texto(
        f"{nome_val} {desc_val} {row.get('especificacao') or ''} {row.get('descricao_tecnica') or ''} {cat_val or ''}"
    )

    out = dict(row)
    out["codigo"] = str(row.get("codigo") or "").strip() or None
    out["nome"] = nome_val
    out["descricao"] = desc_val
    out["unidade"] = unidade_raw or "UN"
    out["categoria"] = cat_val
    out["grupo_tecnico"] = grupo_val
    out["aplicacao"] = aplicacao_val
    out["status"] = status_final
    return out


def _normalizar_fornecedor(row: Dict[str, Any]) -> Dict[str, Any]:
    razao = str(row.get("razao_social") or row.get("nome") or row.get("nome_fantasia") or "").strip()
    nome_exibicao = str(row.get("nome") or row.get("razao_social") or row.get("nome_fantasia") or "").strip()
    out = dict(row)
    out["nome"] = nome_exibicao
    out["razao_social"] = razao
    return out


def _normalizar_cotacao(row: Dict[str, Any], itens_cotacao: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    numero = str(row.get("numero") or row.get("processo") or "").strip()
    processo = str(row.get("processo") or row.get("numero") or "").strip()
    data_emissao = str(row.get("data_emissao") or row.get("data_cotacao") or "").strip()
    data_cotacao = str(row.get("data_cotacao") or row.get("data_emissao") or "").strip()

    fornecedor_nome = str(row.get("fornecedor_nome") or "").strip()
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
    out["frete"] = str(row.get("frete") or "").strip() or "A confirmar"
    out["fornecedor_nome"] = fornecedor_nome or "Fornecedor não informado"
    out["valor_total"] = round(valor_total_col, 2)
    out["status"] = str(row.get("status") or "Importada").strip()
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

    mat_obj = mat_map.get(int(mat_id)) if mat_id not in (None, "") else None
    cot_obj = cot_map.get(int(cot_id)) if cot_id not in (None, "") else None
    forn_obj = forn_map.get(int(forn_id)) if forn_id not in (None, "") else None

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
        str(row.get("descricao") or "").strip()
        or (mat_obj.get("nome") if mat_obj else "")
        or (mat_obj.get("descricao") if mat_obj else "")
        or f"Item #{row.get('id')}"
    )

    out = dict(row)
    out["descricao"] = desc
    out["quantidade"] = qtd
    out["unidade"] = str(row.get("unidade") or (mat_obj.get("unidade") if mat_obj else "UN") or "UN").strip()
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
            "vazao", "vazão", "hidrometro", "hidrômetro", "eletromagnetico", "eletromagnético",
            "ultrassonico", "ultrassônico", "pressao", "pressão", "transmissor", "manometro",
            "manômetro", "sensor", "piezometro", "piezômetro", "inclinometro", "inclinômetro",
            "instrumentacao", "instrumentação", "nivel", "nível",
        ]
    ):
        return "medicao_vazao_instrumentacao"

    if any(
        k in t
        for k in [
            "tubo", "conexao", "conexão", "flange", "valvula", "válvula", "curva", "joelho",
            "luva", "registro", "pvc", "pead", "aco carbono", "aço carbono", "ferro fundido",
            "dn ", "pn ", "hidraulica", "hidráulica",
        ]
    ):
        return "tubos_conexoes_hidraulica"

    if any(
        k in t
        for k in [
            "cabo", "disjuntor", "contator", "painel", "clp", "ihm", "rele", "relé",
            "transformador", "inversor", "comando", "automacao", "automação", "eletrica",
            "elétrica", "borne",
        ]
    ):
        return "eletrica_automacao"

    return None


_MARCAS_CONHECIDAS = [
    "KROHNE", "SAINT-GOBAIN", "SAINT GOBAIN", "AMANCO", "TIGRE", "ENDRESS+HAUSER",
    "ENDRESS", "SIEMENS", "ABB", "SCHNEIDER", "WEG", "FLSMIDTH", "KSB", "GRUNDFOS",
    "XYLEM", "BERMAD", "DOROT", "AVK", "CONAUT", "HITER", "VALMICRO",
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
    s = re.sub(r"[^\d.,-]", "", s)
    if not s:
        return 0.0
    if s.count(".") >= 2 and "," not in s:
        partes = s.split(".")
        s = "".join(partes[:-1]) + "." + partes[-1]
    elif "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


_NUM_DECIMAL_RE = re.compile(r"(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2,4}|\d+[.,]\d{2,4})")
_UNIDADES_RE = re.compile(r"^(UN|UND|UNID|PC|PÇ|M|MT|MTS|KG|L|LT|CX|CJ|JG|RL|TB|BR|PAR|JG)$", re.IGNORECASE)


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

                    tabelas_pag = page.extract_tables() or []
                    if not tabelas_pag:
                        tabelas_pag = page.extract_tables(
                            table_settings={
                                "vertical_strategy": "text",
                                "horizontal_strategy": "text",
                                "snap_tolerance": 4,
                                "join_tolerance": 4,
                            }
                        ) or []

                    for tabela in tabelas_pag:
                        for row in tabela:
                            limpos = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
                            if any(limpos):
                                tabelas_extraidas.append(limpos)
            if textos:
                metodo = "pdfplumber_avancado"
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

    if not textos and pdfium is not None and pytesseract is not None:
        try:
            pdf_doc = pdfium.PdfDocument(pdf_bytes)
            for idx in range(len(pdf_doc)):
                page = pdf_doc[idx]
                bitmap = page.render(scale=2.2)
                pil_img = bitmap.to_pil()
                t_ocr = pytesseract.image_to_string(pil_img, lang="por+eng") or ""
                if t_ocr.strip():
                    textos.append(f"--- PÁG {idx + 1} ---\n{t_ocr}")
            if textos:
                metodo = "ocr_tesseract"
        except Exception:
            pass

    return "\n".join(textos), tabelas_extraidas, metodo


def _limpar_descricao_item(texto: str) -> str:
    s = re.sub(r"\s+", " ", (texto or "")).strip(" -–|:;.")
    s = re.sub(r"^(?:ITEM\s*)?0?\d{1,3}\s*[-–.)|:]\s*", "", s, flags=re.IGNORECASE)
    return s.strip()


def _emparelhar_valores(valores: List[float], qtd: float) -> Tuple[float, float]:
    nums = [round(float(v), 4) for v in valores if float(v) > 0]
    if not nums:
        return 0.0, 0.0
    if len(nums) == 1:
        v = nums[0]
        if qtd > 1:
            return round(v / qtd, 4), round(v, 2)
        return round(v, 4), round(v, 2)

    q = qtd if qtd > 0 else 1.0
    for i, u in enumerate(nums):
        for j, t in enumerate(nums):
            if i != j and abs((u * q) - t) <= max(0.05, t * 0.015):
                return round(u, 4), round(t, 2)

    nums_ord = sorted(nums)
    v_unit = nums_ord[0]
    v_tot = nums_ord[-1]
    if q == 1 and v_unit != v_tot:
        return round(v_tot, 4), round(v_tot, 2)
    return round(v_unit, 4), round(v_tot, 2)


def _extrair_frete(linhas: List[str]) -> str:
    for ln in linhas:
        m = re.search(r"\bFRETE\s*[:\-]?\s*([^\n|]+)", ln, re.IGNORECASE)
        if m:
            val = re.sub(r"\s+", " ", m.group(1)).strip(" -•|")
            if val:
                return val[:80]
        if re.search(r"\b(CIF|FOB)\b", ln) and len(ln) <= 60:
            return ln.strip(" -•|")[:80]
    return ""


def _parsear_tabelas_genericas(tabelas: List[List[str]], texto_completo: str = "") -> List[Dict[str, Any]]:
    itens: List[Dict[str, Any]] = []
    if not tabelas:
        return itens

    espec_geral = ""
    m_esp = re.search(
        r"ESPECIFICA[ÇC][ÃA]O\s*[:\-]?\s*\n+([^\n]+)",
        texto_completo or "",
        re.IGNORECASE,
    )
    if m_esp:
        cand_esp = re.sub(r"\s+", " ", m_esp.group(1)).strip(" -•|")
        if 4 <= len(cand_esp) <= 120:
            espec_geral = cand_esp

    col_desc: Optional[int] = None
    col_dn_ref: Optional[int] = None
    col_qtd: Optional[int] = None
    col_un: Optional[int] = None
    col_unit: Optional[int] = None
    col_total: Optional[int] = None
    col_prazo: Optional[int] = None
    tabela_ativa = False

    for row in tabelas:
        row_clean = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
        row_low = [c.lower() for c in row_clean]
        linha_unida = " ".join(row_low)

        if any(
            k in linha_unida
            for k in ("ncm", "cofins", "referência avk", "referencia avk", "peso teórico", "lista de componentes")
        ):
            tabela_ativa = False
            continue

        tem_preco = any(
            any(k in c for k in ("preço", "preco", "valor", "vl.", "vlr", "unit", "total", "qtd", "qtde"))
            for c in row_low
        )
        tem_id_item = any(
            any(
                k in c
                for k in (
                    "descri",
                    "produto",
                    "material",
                    "especifica",
                    "discrimina",
                    "item",
                    "dn",
                    "bitola",
                    "medida",
                    "código",
                    "codigo",
                    "ref",
                )
            )
            for c in row_low
        )

        if tem_preco and tem_id_item:
            col_desc = None
            col_dn_ref = None
            col_qtd = None
            col_un = None
            col_unit = None
            col_total = None
            col_prazo = None
            tabela_ativa = True

            for idx, c in enumerate(row_low):
                if any(k in c for k in ("descri", "produto", "material", "especifica", "discrimina")) and col_desc is None:
                    col_desc = idx
                elif re.search(r"\b(dn|bitola|medida|diam|diâm|ref|código|codigo)\b", c) and col_dn_ref is None:
                    col_dn_ref = idx
                elif any(k in c for k in ("qtd", "qtde", "quant")) and col_qtd is None:
                    col_qtd = idx
                elif re.search(r"\b(un|und|unid)\b", c) and col_un is None:
                    col_un = idx
                elif (
                    "unit" in c
                    or "vl. unit" in c
                    or "v. unit" in c
                    or "vlr. unit" in c
                    or "preço unit" in c
                    or "preco unit" in c
                ) and col_unit is None:
                    col_unit = idx
                elif "total" in c and col_total is None:
                    col_total = idx
                elif ("prazo" in c or "entr" in c or "prz" in c) and col_prazo is None:
                    col_prazo = idx
            continue

        if tabela_ativa and (col_desc is not None or col_dn_ref is not None or col_unit is not None or col_total is not None):
            desc_val = ""
            if col_desc is not None and col_desc < len(row_clean):
                desc_val = _limpar_descricao_item(row_clean[col_desc])
            elif col_dn_ref is not None and col_dn_ref < len(row_clean) and row_clean[col_dn_ref]:
                dn_txt = row_clean[col_dn_ref]
                if espec_geral:
                    base_esp = re.sub(r"\bDN\s*\d+(?:\s*mm)?\b", "", espec_geral, flags=re.IGNORECASE).strip(" -")
                    desc_val = f"{base_esp} - DN {dn_txt}" if not dn_txt.upper().startswith("DN") else f"{base_esp} - {dn_txt}"
                else:
                    desc_val = f"Item DN {dn_txt}" if not dn_txt.upper().startswith("DN") else dn_txt
            else:
                candidatos_texto = [
                    c for c in row_clean if c and not _NUM_DECIMAL_RE.fullmatch(c.strip()) and not _UNIDADES_RE.match(c.strip())
                ]
                desc_val = _limpar_descricao_item(max(candidatos_texto, key=len)) if candidatos_texto else ""

            if not desc_val or len(desc_val) < 3:
                continue
            if any(desc_val.lower().startswith(p) for p in ("total", "subtotal", "ncm", "icms", "pis", "cofins", "ipi")):
                tabela_ativa = False
                continue

            qtd_val = 1.0
            if col_qtd is not None and col_qtd < len(row_clean) and row_clean[col_qtd]:
                q_parsed = _parse_numero_br(row_clean[col_qtd])
                if 0 < q_parsed <= 100000:
                    qtd_val = q_parsed

            un_val = "UN"
            if col_un is not None and col_un < len(row_clean) and row_clean[col_un]:
                un_cand = re.sub(r"[^A-Za-z0-9%]", "", row_clean[col_un]).upper()
                if un_cand:
                    un_val = un_cand[:8]
            else:
                for cell in row_clean:
                    if _UNIDADES_RE.match(cell.strip()):
                        un_val = cell.strip().upper()
                        break

            v_unit = 0.0
            v_total = 0.0
            if col_unit is not None and col_unit < len(row_clean) and row_clean[col_unit]:
                v_unit = round(_parse_numero_br(row_clean[col_unit]), 4)
            if col_total is not None and col_total < len(row_clean) and row_clean[col_total]:
                v_total = round(_parse_numero_br(row_clean[col_total]), 2)

            if v_unit <= 0 or v_total <= 0:
                nums_linha = [_parse_numero_br(m.group(1)) for c in row_clean for m in _NUM_DECIMAL_RE.finditer(c)]
                nums_grandes = [n for n in nums_linha if n > 0 and n != qtd_val]
                u_p, t_p = _emparelhar_valores(nums_grandes, qtd_val)
                if v_unit <= 0:
                    v_unit = u_p
                if v_total <= 0:
                    v_total = t_p

            if v_total <= 0 and v_unit > 0:
                v_total = round(qtd_val * v_unit, 2)
            elif v_unit <= 0 and v_total > 0 and qtd_val > 0:
                v_unit = round(v_total / qtd_val, 4)

            prazo_val = None
            if col_prazo is not None and col_prazo < len(row_clean) and row_clean[col_prazo]:
                prazo_val = row_clean[col_prazo].strip() or None

            if v_unit <= 0 and v_total <= 0 and itens and len(desc_val) > 3:
                itens[-1]["descricao"] = f"{itens[-1]['descricao']} {desc_val}".strip()
                continue

            specs = extrair_especificacoes_tecnicas(desc_val, texto_contexto=texto_completo[:2000])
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


def _parsear_linhas_tabulares_layout(linhas: List[str], prazo_geral: Optional[str], texto_completo: str) -> List[Dict[str, Any]]:
    itens: List[Dict[str, Any]] = []
    padrao_linha_preco = re.compile(
        r"^(?:0?\d{1,3}\s+)?(.{5,140}?)\s+(\d+(?:[.,]\d+)?)\s+(UN|UND|UNID|PC|PÇ|M|MT|MTS|KG|L|LT|CX|CJ|JG|RL|TB|BR|PAR)\s+(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2,4}|\d+[.,]\d{2,4})\s+(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2,4}|\d+[.,]\d{2,4})",
        re.IGNORECASE,
    )

    for ln in linhas:
        low = ln.lower()
        if any(k in low for k in ("subtotal", "total geral", "valor total", "ncm", "icms", "ipi", "cofins")):
            continue
        m = padrao_linha_preco.search(ln)
        if m:
            desc = _limpar_descricao_item(m.group(1))
            qtd = _parse_numero_br(m.group(2)) or 1.0
            un = m.group(3).upper()
            v_unit = _parse_numero_br(m.group(4))
            v_tot = _parse_numero_br(m.group(5))

            if len(desc) >= 3 and (v_unit > 0 or v_tot > 0):
                specs = extrair_especificacoes_tecnicas(desc, texto_contexto=texto_completo[:2000])
                itens.append(
                    {
                        "descricao": desc,
                        "fabricante": specs["fabricante"],
                        "modelo": specs["modelo"],
                        "tag": specs["tag"],
                        "dn": specs["dn"],
                        "de": specs["de"],
                        "pn": specs["pn"],
                        "quantidade": qtd,
                        "unidade": un,
                        "valor_unitario": round(v_unit, 4),
                        "valor_total": round(v_tot, 2),
                        "prazo_entrega": prazo_geral,
                        "grupo_tecnico": classificar_grupo_tecnico(desc),
                        "material_id": None,
                        "criar_novo_material": False,
                        "aprovado_revisado": False,
                        "bloqueio_tecnico": False,
                        "alerta": False,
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

    for idx, ln in enumerate(linhas[:55]):
        up = ln.upper()
        if not fornecedor and re.search(r"\b(LTDA|S/A|S\.A\.|EIRELI|ME|EPP)\b", up):
            if not any(
                k in up
                for k in (
                    "MPB SANEAMENTO",
                    "COMPANHIA AGUAS",
                    "COMPANHIA ÁGUAS",
                    "PREFEITURA",
                    "MULTA",
                    "CANCELAMENTO",
                )
            ):
                cand_forn = re.sub(r"^\s*\[P\d+\]\s*", "", ln).strip(" |")
                if idx > 0 and re.match(
                    r"^(?:V[ÁA]LVULAS|TUBOS|CONEX[ÕO]ES|COM[ÉE]RCIO|IND[ÚU]STRIA|ENGENHARIA|DO BRASIL)",
                    cand_forn,
                    re.IGNORECASE,
                ):
                    prev_ln = linhas[idx - 1].strip(" |")
                    if 2 <= len(prev_ln) <= 35 and not any(
                        x in prev_ln.lower() for x in ("segue", "orçamento", "orcamento", "prezado", "data", "de:", "para:")
                    ):
                        cand_forn = f"{prev_ln} {cand_forn}"
                fornecedor = cand_forn[:120]

        if not numero:
            m_num = re.search(
                r"\b(?:PROPOSTA|ORÇAMENTO|ORCAMENTO|COTAÇÃO|COTACAO|PEDIDO|PROCESSO)\s*(?:N[º°o.]?|NR\.?|NUM\.?)?\s*[:\-]?\s*([A-Z0-9./-]{2,20})\b",
                ln,
                re.IGNORECASE,
            )
            if m_num:
                cand = m_num.group(1).strip(" .:-")
                if cand.lower() not in ("de", "do", "da", "em", "com", "para", "nº", "no", "avk"):
                    numero = cand

        if not data_emissao:
            m_dt = re.search(
                r"\b(?:DATA|EMISSÃO|EMISSAO)\s*(?:[:\-]|\s+(?:SEG|TER|QUA|QUI|SEX|S[ÁA]B|DOM)[A-Z-]*,?)?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b",
                ln,
                re.IGNORECASE,
            )
            if m_dt:
                data_emissao = m_dt.group(1).strip()

    if not numero:
        for ln in linhas[:20]:
            m_subj = re.search(r"^(?:RES|ENC|FW|RE)\s*:\s*(.+)$", ln, re.IGNORECASE)
            if m_subj:
                numero = m_subj.group(1).strip()[:60]
                break

    if not data_emissao:
        for idx_dt, ln in enumerate(linhas[:45]):
            if "outlook" in ln.lower() and idx_dt == 0:
                continue
            m_dt = re.search(r"\b(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b", ln)
            if m_dt:
                data_emissao = m_dt.group(1).strip()
                break

    prazo_geral: Optional[str] = None
    for ln in linhas:
        m_pr = re.search(
            r"\b(?:PRAZO\s*(?:DE\s*ENTREGA)?|ENTREGA)\s*[:\-]?\s*((?:AT[ÉE]\s*)?\d{1,3}\s*DIAS?)\b",
            ln,
            re.IGNORECASE,
        )
        if m_pr:
            prazo_geral = re.sub(r"\s+", " ", m_pr.group(1).lower()).strip()
            break
    if not prazo_geral:
        for ln in linhas:
            m_pr2 = re.search(r"\b(\d{1,3})\s*dias?\b", ln, re.IGNORECASE)
            if m_pr2 and len(ln) <= 45:
                prazo_geral = f"{m_pr2.group(1)} dias"
                break

    itens_finais = _parsear_tabelas_genericas(tabelas or [], texto_completo=texto)

    if not itens_finais:
        itens_finais = _parsear_linhas_tabulares_layout(linhas, prazo_geral, texto)

    if not itens_finais:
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
                    "lista de componentes",
                    "referências e dimensões",
                    "referencias e dimensoes",
                    "multas por cancelamento",
                    "política de cobrança",
                    "politica de cobranca",
                )
            ):
                break

            if re.search(r"\b(ncm|icms|pis|cofins|ipi|difal)\b", low):
                if bloco_atual is not None:
                    bloco_atual["linhas_pos"].append(ln)
                continue

            m_num_item = re.match(r"^(?:ITEM\s*)?0?([1-9]\d?)(?:\s*[-–.)|:]|\s+)(.+)$", ln, re.IGNORECASE)
            m_qtd_desc = re.match(r"^(\d+(?:[.,]\d+)?)\s+([A-Za-zÀ-ÿ]{3,}.*)$", ln)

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

                nums_linha = [_parse_numero_br(m.group(1)) for m in _NUM_DECIMAL_RE.finditer(ln_sem_med)]
                vals_relevantes = [n for n in nums_linha if n >= 1.0]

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


def _tokens_relevantes(texto: str) -> Set[str]:
    limpo = re.sub(r"[^a-z0-9à-ÿ\s]", " ", (texto or "").lower())
    return {w for w in limpo.split() if len(w) > 2}


def _enriquecer_sugestoes_materiais(itens: List[Dict[str, Any]], materiais: List[Dict[str, Any]]) -> None:
    for item in itens:
        desc_tokens = _tokens_relevantes(item.get("descricao", ""))
        melhor_mat = None
        melhor_score = 0.0

        for m in materiais:
            mat_texto = f"{m.get('codigo') or ''} {m.get('nome') or ''} {m.get('descricao') or ''} {m.get('especificacao') or ''}"
            mat_tokens = _tokens_relevantes(mat_texto)
            if not mat_tokens or not desc_tokens:
                continue
            inter = len(desc_tokens & mat_tokens)
            score = inter / max(len(desc_tokens), 1)
            if score > melhor_score:
                melhor_score = score
                melhor_mat = m

        if melhor_mat and melhor_score >= 0.45:
            item["material_id"] = int(melhor_mat["id"])
            item["sugestao_material_nome"] = f"{melhor_mat.get('codigo') or ''} - {melhor_mat.get('nome') or melhor_mat.get('descricao') or ''}".strip(" -")
            item["sugestao_score"] = round(melhor_score, 2)


def _verificar_duplicidade(
    conn,
    hash_arquivo: Optional[str],
    numero: Optional[str],
    fornecedor_nome: Optional[str],
) -> Tuple[bool, Optional[str]]:
    if IS_SHEETS:
        cots = _sheets_get_all("cotacoes")
        for c in cots:
            if hash_arquivo and str(c.get("hash_arquivo") or "").strip() == hash_arquivo.strip():
                return True, f"Este mesmo ficheiro PDF já foi importado anteriormente (Cotação #{c.get('id')})."
            if numero and fornecedor_nome:
                num_c = str(c.get("numero") or c.get("processo") or "").strip().lower()
                forn_c = str(c.get("fornecedor_nome") or "").strip().lower()
                if num_c == numero.strip().lower() and forn_c == fornecedor_nome.strip().lower():
                    return True, f"Já existe a cotação '{numero}' para o fornecedor '{fornecedor_nome}'."
        return False, None

    cur = conn.cursor()
    cols = _get_table_columns(conn, "cotacoes")
    if hash_arquivo and "hash_arquivo" in cols:
        cur.execute(_sql("SELECT id FROM cotacoes WHERE hash_arquivo = ? LIMIT 1"), (hash_arquivo,))
        row = cur.fetchone()
        if row:
            return True, f"Este mesmo ficheiro PDF já foi importado anteriormente (Cotação #{_row_id(row)})."

    if numero and fornecedor_nome and "numero" in cols and "fornecedor_nome" in cols:
        cur.execute(
            _sql("SELECT id FROM cotacoes WHERE LOWER(TRIM(numero)) = LOWER(TRIM(?)) AND LOWER(TRIM(fornecedor_nome)) = LOWER(TRIM(?)) LIMIT 1"),
            (numero, fornecedor_nome),
        )
        row = cur.fetchone()
        if row:
            return True, f"Já existe a cotação '{numero}' para o fornecedor '{fornecedor_nome}'."

    return False, None


def _carregar_contexto_cotacoes(conn) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, Dict[str, Any]], Dict[int, Dict[str, Any]]]:
    if IS_SHEETS:
        mats = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
        forns = [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
        cots_raw = _sheets_get_all("cotacoes")
        itens_raw = _sheets_get_all("cotacao_itens")
    else:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        mats = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]

        cur.execute("SELECT * FROM fornecedores")
        forns = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]

        cur.execute("SELECT * FROM cotacoes ORDER BY id DESC")
        cots_raw = _rows_to_dicts(cur, cur.fetchall())

        cur.execute("SELECT * FROM cotacao_itens ORDER BY id ASC")
        itens_raw = _rows_to_dicts(cur, cur.fetchall())

    mat_map = {int(m["id"]): m for m in mats if m.get("id") not in (None, "")}
    forn_map = {int(f["id"]): f for f in forns if f.get("id") not in (None, "")}

    cots_temp: Dict[int, Dict[str, Any]] = {}
    for c in cots_raw:
        if c.get("id") not in (None, ""):
            cots_temp[int(c["id"])] = _normalizar_cotacao(c)

    itens_norm = [_normalizar_item_cotacao(it, mat_map, forn_map, cots_temp) for it in itens_raw]
    itens_por_cotacao: Dict[int, List[Dict[str, Any]]] = {}
    for it in itens_norm:
        cid = it.get("cotacao_id")
        if cid not in (None, ""):
            itens_por_cotacao.setdefault(int(cid), []).append(it)

    cotacoes_finais: List[Dict[str, Any]] = []
    for c in cots_raw:
        cid = int(c["id"]) if c.get("id") not in (None, "") else 0
        c_itens = itens_por_cotacao.get(cid, [])
        cot_norm = _normalizar_cotacao(c, c_itens)
        cot_norm["qtd_itens"] = len(c_itens)
        cotacoes_finais.append(cot_norm)

    cotacoes_finais.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
    return cotacoes_finais, itens_norm, mat_map, forn_map


# ============================================================================
# ROTAS DE SAÚDE E BOOTSTRAP ÚNICO (OTIMIZAÇÃO DE LATÊNCIA)
# ============================================================================
@app.get("/api/health")
def health_check():
    return {"ok": True, "ts": _now_iso()}


@app.get("/api/bootstrap")
def obter_bootstrap():
    """
    Retorna todo o estado inicial em uma única chamada HTTP para reduzir
    drasticamente a latência de rede (Oregon <-> Brasil <-> Google Sheets).
    """
    conn = _get_conn()
    try:
        if IS_SHEETS:
            materiais = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
            materiais.sort(key=lambda x: int(x.get("id") or 0), reverse=True)

            fornecedores = [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
            fornecedores.sort(key=lambda x: int(x.get("id") or 0), reverse=True)

            vinculos_raw = _sheets_get_all("material_fornecedor_vinculos")
            mat_map = {int(m["id"]): m for m in materiais if m.get("id") not in (None, "")}
            forn_map = {int(f["id"]): f for f in fornecedores if f.get("id") not in (None, "")}

            vinculos: List[Dict[str, Any]] = []
            for v in vinculos_raw:
                m = mat_map.get(int(v["material_id"])) if v.get("material_id") not in (None, "") else None
                f = forn_map.get(int(v["fornecedor_id"])) if v.get("fornecedor_id") not in (None, "") else None
                item = dict(v)
                item["material_codigo"] = m.get("codigo") if m else None
                item["material_nome"] = (m.get("nome") or m.get("descricao")) if m else None
                item["fornecedor_nome"] = (f.get("razao_social") or f.get("nome")) if f else None
                vinculos.append(item)
            vinculos.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        else:
            cur = conn.cursor()
            cur.execute("SELECT * FROM materiais ORDER BY id DESC")
            materiais = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]

            cur.execute("SELECT * FROM fornecedores ORDER BY id DESC")
            fornecedores = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]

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
            vinculos = _rows_to_dicts(cur, cur.fetchall())

        cotacoes, comparativo, _, _ = _carregar_contexto_cotacoes(conn)
        comparativo_ord = sorted(
            comparativo,
            key=lambda x: (float(x.get("valor_unitario") or 0.0), -int(x.get("id") or 0)),
        )

        return {
            "materiais": materiais,
            "fornecedores": fornecedores,
            "vinculos": vinculos,
            "cotacoes": cotacoes,
            "comparativo": comparativo_ord,
        }
    finally:
        if conn:
            conn.close()


# ============================================================================
# ROTAS DE MATERIAIS
# ============================================================================
@app.get("/api/materiais")
def listar_materiais():
    if IS_SHEETS:
        mats = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
        mats.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        return mats

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais ORDER BY id DESC")
        return [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    finally:
        conn.close()


@app.post("/api/materiais")
def criar_material(payload: MaterialIn):
    nome_final = (payload.nome or payload.descricao or "").strip()
    if not nome_final:
        raise HTTPException(status_code=400, detail="Descrição/nome do material é obrigatório.")

    grupo_final = payload.grupo_tecnico or payload.categoria or classificar_grupo_tecnico(nome_final)
    aplicacao_final = (payload.aplicacao or "").strip() or _detectar_aplicacao_texto(
        f"{nome_final} {payload.especificacao or ''} {payload.descricao_tecnica or ''} {grupo_final or ''}"
    )

    dados = {
        "codigo": payload.codigo,
        "nome": nome_final,
        "descricao": nome_final,
        "unidade": payload.unidade or "UN",
        "categoria": grupo_final,
        "grupo_tecnico": grupo_final,
        "especificacao": payload.especificacao,
        "dn": payload.dn,
        "pn": payload.pn,
        "de": payload.de,
        "fabricante": payload.fabricante,
        "modelo": payload.modelo,
        "material_fabricacao": payload.material_fabricacao,
        "tipo_conexao": payload.tipo_conexao,
        "acionamento": payload.acionamento,
        "aplicacao": aplicacao_final,
        "descricao_tecnica": payload.descricao_tecnica,
        "status": payload.status or "Em revisão",
        "criado_em": _now_iso(),
    }

    if IS_SHEETS:
        new_id = _sheets_insert("materiais", dados)
        return {"ok": True, "id": new_id}

    conn = _get_conn()
    try:
        new_id = _insert_dynamic(conn, "materiais", dados, return_id=True)
        conn.commit()
        return {"ok": True, "id": new_id}
    finally:
        conn.close()


@app.put("/api/materiais/{material_id}")
def atualizar_material(material_id: int, payload: Dict[str, Any] = Body(...)):
    if not payload:
        raise HTTPException(status_code=400, detail="Nenhum campo enviado para atualização.")

    dados_atualizados = dict(payload)
    if "nome" in dados_atualizados and dados_atualizados["nome"]:
        dados_atualizados["descricao"] = dados_atualizados["nome"]
    elif "descricao" in dados_atualizados and dados_atualizados["descricao"]:
        dados_atualizados["nome"] = dados_atualizados["descricao"]

    if "grupo_tecnico" in dados_atualizados and dados_atualizados["grupo_tecnico"]:
        dados_atualizados["categoria"] = dados_atualizados["grupo_tecnico"]
    elif "categoria" in dados_atualizados and dados_atualizados["categoria"]:
        dados_atualizados["grupo_tecnico"] = dados_atualizados["categoria"]

    if IS_SHEETS:
        _sheets_update("materiais", material_id, dados_atualizados)
        return {"ok": True, "id": material_id}

    conn = _get_conn()
    try:
        _update_dynamic(conn, "materiais", material_id, dados_atualizados)
        conn.commit()
        return {"ok": True, "id": material_id}
    finally:
        conn.close()


@app.delete("/api/materiais/{material_id}")
def excluir_material(material_id: int):
    if IS_SHEETS:
        _sheets_delete("materiais", "id", material_id)
        return {"ok": True, "id": material_id}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM materiais WHERE id = ?"), (material_id,))
        conn.commit()
        return {"ok": True, "id": material_id}
    finally:
        conn.close()


def _parse_bool_form(val: Any) -> bool:
    return str(val or "").strip().lower() in ("1", "true", "sim", "yes", "on")


@app.post("/api/materiais/importar")
@app.post("/api/importar/base-itens")
async def importar_base_itens(
    file: UploadFile = File(...),
    aba: str = Form("Base de itens"),
    nome_aba: str = Form(""),
    atualizar_existentes: str = Form("true"),
):
    if openpyxl is None:
        raise HTTPException(status_code=500, detail="Biblioteca openpyxl não instalada no servidor.")

    conteudo = await file.read()
    if not conteudo:
        raise HTTPException(status_code=400, detail="Arquivo de planilha vazio.")

    wb = openpyxl.load_workbook(io.BytesIO(conteudo), data_only=True)
    aba_alvo = (nome_aba or aba or "Base de itens").strip()
    if aba_alvo in wb.sheetnames:
        ws = wb[aba_alvo]
    else:
        ws = wb[wb.sheetnames[0]]

    linhas = list(ws.iter_rows(values_only=True))
    if not linhas:
        raise HTTPException(status_code=400, detail="Planilha vazia.")

    header_idx = 0
    col_cod = -1
    col_desc = -1
    col_un = -1
    col_cat = -1
    col_aplic = -1
    col_fab = -1
    col_status = -1
    col_spec = -1

    for idx_r, row in enumerate(linhas[:15]):
        row_low = [str(c or "").strip().lower() for c in row]
        for idx_c, cell in enumerate(row_low):
            if col_cod == -1 and any(k in cell for k in ("código", "codigo", "caj", "cod")):
                col_cod = idx_c
            elif col_desc == -1 and any(k in cell for k in ("descri", "material", "nome", "item")):
                col_desc = idx_c
            elif col_un == -1 and cell in ("un", "und", "unid", "unidade"):
                col_un = idx_c
            elif col_cat == -1 and any(k in cell for k in ("categoria", "grupo", "classe", "família", "familia")):
                col_cat = idx_c
            elif col_aplic == -1 and any(k in cell for k in ("aplicação", "aplicacao", "sistema", "uso")):
                col_aplic = idx_c
            elif col_fab == -1 and any(k in cell for k in ("fabricante", "marca")):
                col_fab = idx_c
            elif col_status == -1 and "status" in cell:
                col_status = idx_c
            elif col_spec == -1 and any(k in cell for k in ("especifica", "detalhe", "técnica", "tecnica", "obs")):
                col_spec = idx_c

        if col_desc != -1:
            header_idx = idx_r
            break

    if col_desc == -1:
        col_cod = 0
        col_desc = 1

    atualizar = _parse_bool_form(atualizar_existentes)
    agora = _now_iso()
    inseridos = 0
    atualizados = 0

    if IS_SHEETS:
        existentes = _sheets_get_all("materiais", force_refresh=True)
    else:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        existentes = _rows_to_dicts(cur, cur.fetchall())

    por_codigo: Dict[str, Dict[str, Any]] = {}
    por_nome: Dict[str, Dict[str, Any]] = {}
    for m in existentes:
        c = str(m.get("codigo") or "").strip().lower()
        n = str(m.get("nome") or m.get("descricao") or "").strip().lower()
        if c:
            por_codigo[c] = m
        if n:
            por_nome[n] = m

    try:
        for row in linhas[header_idx + 1 :]:
            if not row or not any(row):
                continue
            desc = str(row[col_desc] or "").strip() if col_desc < len(row) else ""
            if not desc or desc.lower() in ("descrição", "descricao", "total"):
                continue

            cod = str(row[col_cod] or "").strip() if (col_cod >= 0 and col_cod < len(row)) else ""
            un = str(row[col_un] or "UN").strip() if (col_un >= 0 and col_un < len(row)) else "UN"
            cat = str(row[col_cat] or "").strip() if (col_cat >= 0 and col_cat < len(row)) else ""
            aplic = str(row[col_aplic] or "").strip() if (col_aplic >= 0 and col_aplic < len(row)) else ""
            fab = str(row[col_fab] or "").strip() if (col_fab >= 0 and col_fab < len(row)) else ""
            spec = str(row[col_spec] or "").strip() if (col_spec >= 0 and col_spec < len(row)) else ""
            st_raw = str(row[col_status] or "").strip() if (col_status >= 0 and col_status < len(row)) else ""

            specs_auto = extrair_especificacoes_tecnicas(f"{desc} {spec}")
            grupo_auto = cat or classificar_grupo_tecnico(desc)
            aplic_auto = aplic or _detectar_aplicacao_texto(f"{desc} {spec} {cat}")
            status_final = "Validado" if "valid" in st_raw.lower() else (st_raw or "Em revisão")

            existente = None
            if cod and cod.lower() in por_codigo:
                existente = por_codigo[cod.lower()]
            elif desc.lower() in por_nome:
                existente = por_nome[desc.lower()]

            dados_mat = {
                "codigo": cod or (existente.get("codigo") if existente else None),
                "nome": desc,
                "descricao": desc,
                "unidade": un or "UN",
                "categoria": grupo_auto,
                "grupo_tecnico": grupo_auto,
                "aplicacao": aplic_auto,
                "especificacao": spec or None,
                "dn": specs_auto.get("dn"),
                "pn": specs_auto.get("pn"),
                "de": specs_auto.get("de"),
                "fabricante": fab or specs_auto.get("fabricante"),
                "modelo": specs_auto.get("modelo"),
                "status": status_final,
            }

            if existente:
                if atualizar:
                    if IS_SHEETS:
                        _sheets_update("materiais", existente["id"], dados_mat)
                    else:
                        _update_dynamic(conn, "materiais", existente["id"], dados_mat)
                    atualizados += 1
            else:
                dados_mat["criado_em"] = agora
                if IS_SHEETS:
                    new_id = _sheets_insert("materiais", dados_mat)
                    dados_mat["id"] = new_id
                else:
                    new_id = _insert_dynamic(conn, "materiais", dados_mat, return_id=True)
                    dados_mat["id"] = new_id
                if cod:
                    por_codigo[cod.lower()] = dados_mat
                por_nome[desc.lower()] = dados_mat
                inseridos += 1

        if not IS_SHEETS:
            conn.commit()
    finally:
        if not IS_SHEETS:
            conn.close()

    return {"ok": True, "inseridos": inseridos, "atualizados": atualizados}


# ============================================================================
# ROTAS DE FORNECEDORES
# ============================================================================
@app.get("/api/fornecedores")
def listar_fornecedores():
    if IS_SHEETS:
        forns = [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
        forns.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        return forns

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM fornecedores ORDER BY id DESC")
        return [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    finally:
        conn.close()


@app.post("/api/fornecedores")
def criar_fornecedor(payload: FornecedorIn):
    nome_final = (payload.razao_social or payload.nome or payload.nome_fantasia or "").strip()
    if not nome_final:
        raise HTTPException(status_code=400, detail="Nome / Razão Social do fornecedor é obrigatório.")

    dados = {
        "nome": nome_final,
        "razao_social": nome_final,
        "nome_fantasia": payload.nome_fantasia,
        "cnpj": payload.cnpj,
        "contato": payload.contato,
        "email": payload.email,
        "telefone": payload.telefone,
        "site": payload.site,
        "observacoes": payload.observacoes,
        "criado_em": _now_iso(),
    }

    if IS_SHEETS:
        new_id = _sheets_insert("fornecedores", dados)
        return {"ok": True, "id": new_id}

    conn = _get_conn()
    try:
        new_id = _insert_dynamic(conn, "fornecedores", dados, return_id=True)
        conn.commit()
        return {"ok": True, "id": new_id}
    finally:
        conn.close()


@app.put("/api/fornecedores/{fornecedor_id}")
def atualizar_fornecedor(fornecedor_id: int, payload: Dict[str, Any] = Body(...)):
    dados = dict(payload)
    if "razao_social" in dados and dados["razao_social"]:
        dados["nome"] = dados["razao_social"]
    elif "nome" in dados and dados["nome"]:
        dados["razao_social"] = dados["nome"]

    if IS_SHEETS:
        _sheets_update("fornecedores", fornecedor_id, dados)
        return {"ok": True, "id": fornecedor_id}

    conn = _get_conn()
    try:
        _update_dynamic(conn, "fornecedores", fornecedor_id, dados)
        conn.commit()
        return {"ok": True, "id": fornecedor_id}
    finally:
        conn.close()


@app.delete("/api/fornecedores/{fornecedor_id}")
def excluir_fornecedor(fornecedor_id: int):
    if IS_SHEETS:
        _sheets_delete("fornecedores", "id", fornecedor_id)
        return {"ok": True, "id": fornecedor_id}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM fornecedores WHERE id = ?"), (fornecedor_id,))
        conn.commit()
        return {"ok": True, "id": fornecedor_id}
    finally:
        conn.close()


# ============================================================================
# ROTAS DE VÍNCULOS MATERIAL <-> FORNECEDOR
# ============================================================================
@app.get("/api/vinculos")
def listar_vinculos():
    if IS_SHEETS:
        vincs = _sheets_get_all("material_fornecedor_vinculos")
        mats = {int(m["id"]): m for m in _sheets_get_all("materiais") if m.get("id") not in (None, "")}
        forns = {int(f["id"]): f for f in _sheets_get_all("fornecedores") if f.get("id") not in (None, "")}
        saida: List[Dict[str, Any]] = []
        for v in vincs:
            m = mats.get(int(v["material_id"])) if v.get("material_id") not in (None, "") else None
            f = forns.get(int(v["fornecedor_id"])) if v.get("fornecedor_id") not in (None, "") else None
            item = dict(v)
            item["material_codigo"] = m.get("codigo") if m else None
            item["material_nome"] = (m.get("nome") or m.get("descricao")) if m else None
            item["fornecedor_nome"] = (f.get("razao_social") or f.get("nome")) if f else None
            saida.append(item)
        saida.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        return saida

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
    dados = {
        "material_id": payload.material_id,
        "fornecedor_id": payload.fornecedor_id,
        "tipo_relacao": payload.tipo_relacao or "Fornecedor",
        "fabricante_ofertado": payload.fabricante_ofertado,
        "data_interacao": payload.data_interacao or _today_str(),
        "criado_em": _now_iso(),
    }

    if IS_SHEETS:
        new_id = _sheets_insert("material_fornecedor_vinculos", dados)
        return {"ok": True, "id": new_id}

    conn = _get_conn()
    try:
        new_id = _insert_dynamic(conn, "material_fornecedor_vinculos", dados, return_id=True)
        conn.commit()
        return {"ok": True, "id": new_id}
    finally:
        conn.close()


@app.delete("/api/vinculos/{vinculo_id}")
def excluir_vinculo(vinculo_id: int):
    if IS_SHEETS:
        _sheets_delete("material_fornecedor_vinculos", "id", vinculo_id)
        return {"ok": True, "id": vinculo_id}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(_sql("DELETE FROM material_fornecedor_vinculos WHERE id = ?"), (vinculo_id,))
        conn.commit()
        return {"ok": True, "id": vinculo_id}
    finally:
        conn.close()


# ============================================================================
# ROTAS DE COTAÇÕES, COMPARATIVO E IMPORTAÇÃO (PDF / JSON)
# ============================================================================
@app.get("/api/cotacoes")
def listar_cotacoes():
    conn = _get_conn()
    try:
        cotacoes, _, _, _ = _carregar_contexto_cotacoes(conn)
        return cotacoes
    finally:
        if conn:
            conn.close()


@app.get("/api/cotacoes/{cotacao_id}")
def detalhar_cotacao(cotacao_id: int):
    conn = _get_conn()
    try:
        cotacoes, itens, _, _ = _carregar_contexto_cotacoes(conn)
        cot_obj = next((c for c in cotacoes if int(c.get("id") or 0) == int(cotacao_id)), None)
        if not cot_obj:
            raise HTTPException(status_code=404, detail="Cotação não encontrada.")
        c_itens = [it for it in itens if int(it.get("cotacao_id") or 0) == int(cotacao_id)]
        return {"cotacao": cot_obj, "itens": c_itens}
    finally:
        if conn:
            conn.close()


@app.delete("/api/cotacoes/{cotacao_id}")
def excluir_cotacao(cotacao_id: int):
    if IS_SHEETS:
        _sheets_delete("cotacao_itens", "cotacao_id", cotacao_id)
        _sheets_delete("cotacoes", "id", cotacao_id)
        return {"ok": True, "id": cotacao_id}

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
            resultado = [it for it in resultado if it.get("material_id") not in (None, "") and int(it["material_id"]) == int(material_id)]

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
        if conn:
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
        if IS_SHEETS:
            materiais = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
        else:
            cur = conn.cursor()
            cur.execute("SELECT * FROM materiais")
            materiais = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
        _enriquecer_sugestoes_materiais(itens, materiais)
        dup, msg_dup = _verificar_duplicidade(conn, hash_sha256, cab.get("numero"), cab.get("fornecedor"))
    finally:
        if conn:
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

    if IS_SHEETS:
        dup, msg_dup = _verificar_duplicidade(None, payload.hash_arquivo, numero, fornecedor_nome)
        if dup and not payload.permitir_duplicado:
            raise HTTPException(status_code=409, detail=msg_dup or "Cotação possivelmente duplicada.")

        forns = _sheets_get_all("fornecedores")
        fornecedor_id: Optional[int] = None
        if fornecedor_nome:
            fn_low = fornecedor_nome.lower()
            for f in forns:
                if str(f.get("razao_social") or f.get("nome") or "").strip().lower() == fn_low:
                    fornecedor_id = int(f["id"])
                    break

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
                raise HTTPException(status_code=400, detail=f"Item '{item.descricao}' sem valor unitário ou total.")

            item_forn_id = item.fornecedor_id or fornecedor_id
            if not item_forn_id:
                item_forn_id = int(
                    _sheets_insert(
                        "fornecedores",
                        {
                            "nome": fornecedor_nome,
                            "razao_social": fornecedor_nome,
                            "criado_em": agora,
                        },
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

                mat_id = _sheets_insert(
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
                )
            else:
                mat_id = item.material_id
                grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)

            if not mat_id:
                aplic = _detectar_aplicacao_texto(item.descricao)
                mat_id = _sheets_insert(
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

        cotacao_id = _sheets_insert(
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
                "nome_arquivo": payload.nome_arquivo,
                "criado_em": agora,
            },
        )

        for ir in itens_resolvidos:
            item_sheet = dict(ir)
            item_sheet["cotacao_id"] = cotacao_id
            _sheets_insert("cotacao_itens", item_sheet)

        return {
            "ok": True,
            "cotacao_id": cotacao_id,
            "valor_total": total_cotacao,
            "itens_importados": len(itens_resolvidos),
        }

    conn = _get_conn()
    try:
        dup, msg_dup = _verificar_duplicidade(conn, payload.hash_arquivo, numero, fornecedor_nome)
        if dup and not payload.permitir_duplicado:
            raise HTTPException(status_code=409, detail=msg_dup or "Cotação possivelmente duplicada.")

        cur = conn.cursor()
        fornecedor_id_sql: Optional[int] = None
        if fornecedor_nome:
            cur.execute(
                _sql("SELECT id FROM fornecedores WHERE LOWER(TRIM(COALESCE(razao_social, nome))) = LOWER(TRIM(?)) LIMIT 1"),
                (fornecedor_nome,),
            )
            f_row = cur.fetchone()
            if f_row:
                fornecedor_id_sql = int(_row_id(f_row))

        agora = _now_iso()
        total_cotacao = 0.0
        itens_resolvidos = []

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

            item_forn_id = item.fornecedor_id or fornecedor_id_sql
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
                fornecedor_id_sql = item_forn_id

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
                "fornecedor_id": fornecedor_id_sql,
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


# ============================================================================
# ROTAS DE BACKUP E RESTAURAÇÃO COMPLETA
# ============================================================================
@app.get("/api/backup/export")
def exportar_backup():
    conn = _get_conn()
    try:
        if IS_SHEETS:
            return {
                "exportado_em": _now_iso(),
                "materiais": _sheets_get_all("materiais"),
                "fornecedores": _sheets_get_all("fornecedores"),
                "vinculos": _sheets_get_all("material_fornecedor_vinculos"),
                "cotacoes": _sheets_get_all("cotacoes"),
                "cotacao_itens": _sheets_get_all("cotacao_itens"),
            }
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        mats = _rows_to_dicts(cur, cur.fetchall())
        cur.execute("SELECT * FROM fornecedores")
        forns = _rows_to_dicts(cur, cur.fetchall())
        cur.execute("SELECT * FROM material_fornecedor_vinculos")
        vincs = _rows_to_dicts(cur, cur.fetchall())
        cur.execute("SELECT * FROM cotacoes")
        cots = _rows_to_dicts(cur, cur.fetchall())
        cur.execute("SELECT * FROM cotacao_itens")
        itens = _rows_to_dicts(cur, cur.fetchall())
        return {
            "exportado_em": _now_iso(),
            "materiais": mats,
            "fornecedores": forns,
            "vinculos": vincs,
            "cotacoes": cots,
            "cotacao_itens": itens,
        }
    finally:
        if conn:
            conn.close()


@app.post("/api/backup/import")
def importar_backup(payload: BackupPayloadIn):
    if IS_SHEETS:
        if payload.substituir_existentes:
            _sheets_replace_all("materiais", payload.materiais)
            _sheets_replace_all("fornecedores", payload.fornecedores)
            _sheets_replace_all("material_fornecedor_vinculos", payload.vinculos)
            _sheets_replace_all("cotacoes", payload.cotacoes)
            _sheets_replace_all("cotacao_itens", payload.cotacao_itens)
        else:
            for m in payload.materiais:
                _sheets_insert("materiais", m, assign_id=True)
            for f in payload.fornecedores:
                _sheets_insert("fornecedores", f, assign_id=True)
            for v in payload.vinculos:
                _sheets_insert("material_fornecedor_vinculos", v, assign_id=True)
            for c in payload.cotacoes:
                _sheets_insert("cotacoes", c, assign_id=True)
            for it in payload.cotacao_itens:
                _sheets_insert("cotacao_itens", it, assign_id=True)
        return {"ok": True}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        if payload.substituir_existentes:
            cur.execute("DELETE FROM cotacao_itens")
            cur.execute("DELETE FROM cotacoes")
            cur.execute("DELETE FROM material_fornecedor_vinculos")
            cur.execute("DELETE FROM fornecedores")
            cur.execute("DELETE FROM materiais")

        for m in payload.materiais:
            _insert_dynamic(conn, "materiais", m, return_id=False)
        for f in payload.fornecedores:
            _insert_dynamic(conn, "fornecedores", f, return_id=False)
        for v in payload.vinculos:
            _insert_dynamic(conn, "material_fornecedor_vinculos", v, return_id=False)
        for c in payload.cotacoes:
            _insert_dynamic(conn, "cotacoes", c, return_id=False)
        for it in payload.cotacao_itens:
            _insert_dynamic(conn, "cotacao_itens", it, return_id=False)

        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


if (BASE_DIR / "index.html").exists():
    @app.get("/")
    def servir_index():
        return FileResponse(BASE_DIR / "index.html")

app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="static")