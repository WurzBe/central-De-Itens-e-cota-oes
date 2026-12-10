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

app = FastAPI(title="Central de Cotações API", version="3.5.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def verificar_autenticacao(request: Request, call_next):
    # Permite verificação de saúde sem autenticação para monitores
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
            max_id = max(max_id, int(float(r.get("id") or 0)))
        except (ValueError, TypeError):
            pass
    return max_id + 1


def _sheets_insert_batch(sheet: str, rows: List[Dict[str, Any]]) -> List[Any]:
    """Insere múltiplos registros na planilha em uma única chamada (com fallback para insert unitário)."""
    if not rows:
        return []
    with _SHEETS_LOCK:
        try:
            res = _sheets_call({"action": "insert_batch", "sheet": sheet, "rows": rows})
            _sheets_invalidate(sheet)
            return res.get("ids") or [r.get("id") for r in rows]
        except Exception:
            ids: List[Any] = []
            for r in rows:
                registro = dict(r)
                _sheets_call({"action": "insert", "sheet": sheet, "data": registro})
                ids.append(registro.get("id"))
            _sheets_invalidate(sheet)
            return ids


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
    "XYLEM", "BERMAD", "DOROT", "AVK", "CONAUT", "HITER", "VALMICRO", "PAM", "KANAFLEX",
]


def extrair_especificacoes_tecnicas(desc: str, texto_contexto: str = "") -> Dict[str, Optional[str]]:
    texto = desc or ""
    ctx = f"{texto} {texto_contexto or ''}"

    dn_match = re.search(r"\bDN\s*[-:]?\s*(\d{2,4})\b", texto, re.IGNORECASE)
    de_match = re.search(r"\bDE\s*[-:]?\s*(\d{2,4}(?:[.,]\d+)?)\b", texto, re.IGNORECASE)
    pn_match = re.search(r"\bPN\s*[-:]?\s*(\d{1,3})\b", texto, re.IGNORECASE)
    tag_match = re.search(r"\b(?:TAG|C[ÓO]D(?:IGO)?|CAJ|REF)\s*[-:]?\s*([A-Z0-9._-]{2,20})\b", texto, re.IGNORECASE)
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
_UNIDADES_RE = re.compile(r"^(UN|UND|UNID|PC|PÇ|M|MT|MTS|KG|L|LT|CX|CJ|JG|RL|TB|BR|PAR|M2|M3)$", re.IGNORECASE)
_NCM_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$|^\d{8}$")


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

                    tabelas_linhas = page.extract_tables() or []
                    tabelas_texto = page.extract_tables(
                        table_settings={
                            "vertical_strategy": "text",
                            "horizontal_strategy": "text",
                            "snap_tolerance": 4,
                            "join_tolerance": 4,
                        }
                    ) or []

                    todas_tabelas = tabelas_linhas + (tabelas_texto if not tabelas_linhas else [])
                    for tabela in todas_tabelas:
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
        m = re.search(r"\b(?:FRETE|TIPO\s+DE\s+FRETE|CONDI[ÇC][ÃA]O\s+DE\s+FRETE)\s*[:\-]?\s*([^\n|]+)", ln, re.IGNORECASE)
        if m:
            val = re.sub(r"\s+", " ", m.group(1)).strip(" -•|")
            if val:
                return val[:80]
        if re.search(r"\b(CIF|FOB|FRETE\s+INCLUSO|SEM\s+FRETE)\b", ln, re.IGNORECASE) and len(ln) <= 75:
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

    col_cod: Optional[int] = None
    col_desc: Optional[int] = None
    col_dn_ref: Optional[int] = None
    col_qtd: Optional[int] = None
    col_un: Optional[int] = None
    col_unit: Optional[int] = None
    col_total: Optional[int] = None
    col_prazo: Optional[int] = None
    col_ncm: Optional[int] = None
    tabela_ativa = False

    for row in tabelas:
        row_clean = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
        row_low = [c.lower() for c in row_clean]
        linha_unida = " ".join(row_low)

        if any(
            k in linha_unida
            for k in ("referência avk", "referencia avk", "peso teórico", "lista de componentes", "condições gerais")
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
                    "descri", "produto", "material", "especifica", "discrimina",
                    "item", "dn", "bitola", "medida", "diam", "diâm", "ref",
                    "código", "codigo", "cód", "cod", "caj", "tag",
                )
            )
            for c in row_low
        )

        if tem_preco and tem_id_item:
            col_cod = None
            col_desc = None
            col_dn_ref = None
            col_qtd = None
            col_un = None
            col_unit = None
            col_total = None
            col_prazo = None
            col_ncm = None
            tabela_ativa = True

            for idx, c in enumerate(row_low):
                if "ncm" in c and col_ncm is None:
                    col_ncm = idx
                elif any(k in c for k in ("código", "codigo", "cód", "cod", "caj", "tag", "sku", "ref")) and col_cod is None:
                    col_cod = idx
                elif any(k in c for k in ("descri", "produto", "material", "especifica", "discrimina")) and col_desc is None:
                    col_desc = idx
                elif re.search(r"\b(dn|bitola|medida|diam|diâm)\b", c) and col_dn_ref is None:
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
                elif c in ("item", "nº", "no") and col_cod is None:
                    col_cod = idx
            continue

        if tabela_ativa and (col_desc is not None or col_dn_ref is not None or col_unit is not None or col_total is not None):
            cod_val = ""
            if col_cod is not None and col_cod < len(row_clean):
                cand_cod = row_clean[col_cod].strip()
                if cand_cod and not _NCM_RE.match(cand_cod) and len(cand_cod) <= 22:
                    cod_val = cand_cod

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
                    c for idx_c, c in enumerate(row_clean)
                    if idx_c not in (col_cod, col_ncm)
                    and c
                    and not _NUM_DECIMAL_RE.fullmatch(c.strip())
                    and not _UNIDADES_RE.match(c.strip())
                    and not _NCM_RE.match(c.strip())
                ]
                desc_val = _limpar_descricao_item(max(candidatos_texto, key=len)) if candidatos_texto else ""

            if not desc_val or len(desc_val) < 3:
                continue
            if any(desc_val.lower().startswith(p) for p in ("total", "subtotal", "icms", "pis", "cofins", "ipi")):
                tabela_ativa = False
                continue

            qtd_val = 1.0
            un_val = "UN"
            if col_qtd is not None and col_qtd < len(row_clean) and row_clean[col_qtd]:
                raw_q = row_clean[col_qtd].strip()
                m_qu = re.match(r"^(\d+(?:[.,]\d+)?)\s*([A-Za-z]{1,6})?$", raw_q)
                if m_qu:
                    q_parsed = _parse_numero_br(m_qu.group(1))
                    if 0 < q_parsed <= 100000:
                        qtd_val = q_parsed
                    if m_qu.group(2) and _UNIDADES_RE.match(m_qu.group(2)):
                        un_val = m_qu.group(2).upper()
                else:
                    q_parsed = _parse_numero_br(raw_q)
                    if 0 < q_parsed <= 100000:
                        qtd_val = q_parsed

            if col_un is not None and col_un < len(row_clean) and row_clean[col_un]:
                un_cand = re.sub(r"[^A-Za-z0-9%]", "", row_clean[col_un]).upper()
                if un_cand:
                    un_val = un_cand[:8]
            elif un_val == "UN":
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
                nums_linha = [
                    _parse_numero_br(m.group(1))
                    for idx_c, c in enumerate(row_clean)
                    if idx_c not in (col_cod, col_ncm) and not _NCM_RE.match(c.strip())
                    for m in _NUM_DECIMAL_RE.finditer(c)
                ]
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

            specs = extrair_especificacoes_tecnicas(desc_val, texto_contexto=texto_completo[:2500])
            itens.append(
                {
                    "descricao": desc_val,
                    "fabricante": specs["fabricante"],
                    "modelo": specs["modelo"],
                    "tag": cod_val or specs["tag"],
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
        r"^(?:([A-Z0-9._-]{1,15})\s+)?(.{5,140}?)\s+(\d+(?:[.,]\d+)?)\s*(UN|UND|UNID|PC|PÇ|M|MT|MTS|KG|L|LT|CX|CJ|JG|RL|TB|BR|PAR|M2|M3)\s+(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2,4}|\d+[.,]\d{2,4})\s+(?:R\$\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2,4}|\d+[.,]\d{2,4})",
        re.IGNORECASE,
    )

    for ln in linhas:
        low = ln.lower()
        if any(k in low for k in ("subtotal", "total geral", "valor total", "icms", "ipi", "cofins")):
            continue
        m = padrao_linha_preco.search(ln)
        if m:
            cod_prefixo = (m.group(1) or "").strip()
            desc = _limpar_descricao_item(m.group(2))
            qtd = _parse_numero_br(m.group(3)) or 1.0
            un = m.group(4).upper()
            v_unit = _parse_numero_br(m.group(5))
            v_tot = _parse_numero_br(m.group(6))

            if len(desc) >= 3 and (v_unit > 0 or v_tot > 0):
                specs = extrair_especificacoes_tecnicas(desc, texto_contexto=texto_completo[:2500])
                itens.append(
                    {
                        "descricao": desc,
                        "fabricante": specs["fabricante"],
                        "modelo": specs["modelo"],
                        "tag": cod_prefixo or specs["tag"],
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

    for idx, ln in enumerate(linhas[:65]):
        up = ln.upper()
        if not fornecedor:
            m_rotulo = re.search(
                r"\b(?:FORNECEDOR|RAZ[ÃA]O\s+SOCIAL|EMPRESA|VENDEDOR)\s*[:\-]\s*(.+)$",
                ln,
                re.IGNORECASE,
            )
            if m_rotulo:
                cand_r = m_rotulo.group(1).strip(" |:-")
                if 3 <= len(cand_r) <= 120:
                    fornecedor = cand_r
            elif re.search(r"\b(LTDA|S/A|S\.A\.|EIRELI|ME|EPP)\b", up) or (
                "CNPJ" in up and idx > 0 and len(linhas[idx - 1]) >= 4
            ):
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
                    cand_forn = ln if re.search(r"\b(LTDA|S/A|S\.A\.|EIRELI|ME|EPP)\b", up) else linhas[idx - 1]
                    cand_forn = re.sub(r"^\s*\[P\d+\]\s*", "", cand_forn).strip(" |")
                    cand_forn = re.sub(r"\s+CNPJ.*$", "", cand_forn, flags=re.IGNORECASE).strip(" |-")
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
                    if 3 <= len(cand_forn) <= 120:
                        fornecedor = cand_forn

        if not numero:
            m_num = re.search(
                r"\b(?:PROPOSTA|ORÇAMENTO|ORCAMENTO|COTAÇÃO|COTACAO|PEDIDO|PROCESSO)\s*(?:N[º°o.]?|NR\.?|NUM\.?)?\s*[:\-]?\s*([A-Z0-9./-]{2,22})\b",
                ln,
                re.IGNORECASE,
            )
            if m_num:
                cand = m_num.group(1).strip(" .:-")
                if cand.lower() not in ("de", "do", "da", "em", "com", "para", "nº", "no", "avk"):
                    numero = cand

        if not data_emissao:
            m_dt = re.search(
                r"\b(?:DATA|EMISSÃO|EMISSAO)\s*(?:[:\-]|\s+(?:SEG|TER|QUA|QUI|SEX|S[ÁA]B|DOM)[A-Z-]*,?)?\s*(\d{2}[./-]\d{2}[./-]\d{4}|\d{4}-\d{2}-\d{2})\b",
                ln,
                re.IGNORECASE,
            )
            if m_dt:
                data_emissao = m_dt.group(1).strip()

    prazo_geral: Optional[str] = None
    for ln in linhas:
        m_pr = re.search(
            r"\b(?:PRAZO\s*(?:DE\s*ENTREGA)?|ENTREGA)\s*[:\-]?\s*((?:AT[ÉE]\s*)?\d{1,3}\s*DIAS?(?:\s+[ÚU]TEIS)?)\b",
            ln,
            re.IGNORECASE,
        )
        if m_pr:
            prazo_geral = re.sub(r"\s+", " ", m_pr.group(1).lower()).strip()
            break

    itens_finais = _parsear_tabelas_genericas(tabelas or [], texto_completo=texto)
    if not itens_finais:
        itens_finais = _parsear_linhas_tabulares_layout(linhas, prazo_geral, texto)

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
    por_codigo = {}
    for m in materiais:
        c = str(m.get("codigo") or "").strip().lower()
        if c:
            por_codigo[c] = m

    for item in itens:
        tag_cod = str(item.get("tag") or "").strip().lower()
        if tag_cod and tag_cod in por_codigo:
            m_exato = por_codigo[tag_cod]
            item["material_id"] = int(m_exato["id"])
            item["sugestao_material_nome"] = f"{m_exato.get('codigo') or ''} - {m_exato.get('nome') or m_exato.get('descricao') or ''}".strip(" -")
            item["sugestao_score"] = 1.0
            continue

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
                return True, f"Este mesmo arquivo PDF já foi importado anteriormente (Cotação #{c.get('id')})."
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
            return True, f"Este mesmo arquivo PDF já foi importado anteriormente (Cotação #{_row_id(row)})."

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


def _sincronizar_vinculos_cotacoes(conn) -> int:
    """Cria vínculos material x fornecedor ausentes a partir dos itens de cotação existentes."""
    criados = 0
    agora = _now_iso()
    hoje = _today_str()

    if IS_SHEETS:
        vincs = _sheets_get_all("material_fornecedor_vinculos")
        itens = _sheets_get_all("cotacao_itens")
        cots = _sheets_get_all("cotacoes")
        cot_forn = {
            int(c["id"]): c.get("fornecedor_id")
            for c in cots
            if c.get("id") not in (None, "") and c.get("fornecedor_id") not in (None, "")
        }
        pares_existentes = set()
        next_id = 1
        for v in vincs:
            try:
                next_id = max(next_id, int(float(v.get("id") or 0)) + 1)
            except (ValueError, TypeError):
                pass
            if v.get("material_id") not in (None, "") and v.get("fornecedor_id") not in (None, ""):
                pares_existentes.add((int(v["material_id"]), int(v["fornecedor_id"])))

        novos: List[Dict[str, Any]] = []
        for it in itens:
            mat_id = it.get("material_id")
            forn_id = it.get("fornecedor_id") or (cot_forn.get(int(it["cotacao_id"])) if it.get("cotacao_id") not in (None, "") else None)
            if mat_id not in (None, "") and forn_id not in (None, ""):
                par = (int(mat_id), int(forn_id))
                if par not in pares_existentes:
                    pares_existentes.add(par)
                    novos.append({
                        "id": next_id,
                        "material_id": par[0],
                        "fornecedor_id": par[1],
                        "tipo_relacao": "Cotação",
                        "fabricante_ofertado": it.get("fabricante"),
                        "data_interacao": hoje,
                        "criado_em": agora,
                    })
                    next_id += 1
                    criados += 1
        if novos:
            _sheets_insert_batch("material_fornecedor_vinculos", novos)
        return criados

    cur = conn.cursor()
    cur.execute("SELECT material_id, fornecedor_id FROM material_fornecedor_vinculos")
    pares_sql = {
        (int(r[0] if IS_POSTGRES else r["material_id"]), int(r[1] if IS_POSTGRES else r["fornecedor_id"]))
        for r in cur.fetchall()
    }
    cur.execute(
        """
        SELECT ci.material_id, COALESCE(ci.fornecedor_id, c.fornecedor_id) AS forn_id, ci.fabricante
        FROM cotacao_itens ci
        LEFT JOIN cotacoes c ON c.id = ci.cotacao_id
        WHERE ci.material_id IS NOT NULL
        """
    )
    for row in cur.fetchall():
        mat_id = row[0] if IS_POSTGRES else row["material_id"]
        forn_id = row[1] if IS_POSTGRES else row["forn_id"]
        fab = row[2] if IS_POSTGRES else row["fabricante"]
        if mat_id and forn_id:
            par = (int(mat_id), int(forn_id))
            if par not in pares_sql:
                pares_sql.add(par)
                _insert_dynamic(
                    conn,
                    "material_fornecedor_vinculos",
                    {
                        "material_id": par[0],
                        "fornecedor_id": par[1],
                        "tipo_relacao": "Cotação",
                        "fabricante_ofertado": fab,
                        "data_interacao": hoje,
                        "criado_em": agora,
                    },
                    return_id=False,
                )
                criados += 1
    conn.commit()
    return criados


# ============================================================================
# ROTAS DE SAÚDE E BOOTSTRAP
# ============================================================================
@app.get("/api/health")
def health_check():
    return {"ok": True, "ts": _now_iso()}


@app.get("/api/bootstrap")
def obter_bootstrap():
    conn = _get_conn()
    try:
        if IS_SHEETS:
            mats = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
            forns = [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
            vincs_raw = _sheets_get_all("material_fornecedor_vinculos")
            cots_raw = _sheets_get_all("cotacoes")
            itens_raw = _sheets_get_all("cotacao_itens")
        else:
            cur = conn.cursor()
            cur.execute("SELECT * FROM materiais")
            mats = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]

            cur.execute("SELECT * FROM fornecedores")
            forns = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]

            cur.execute("SELECT * FROM material_fornecedor_vinculos")
            vincs_raw = _rows_to_dicts(cur, cur.fetchall())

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

        vinculos_finais: List[Dict[str, Any]] = []
        for v in vincs_raw:
            item_v = dict(v)
            m_obj = mat_map.get(int(v["material_id"])) if v.get("material_id") not in (None, "") else None
            f_obj = forn_map.get(int(v["fornecedor_id"])) if v.get("fornecedor_id") not in (None, "") else None
            item_v["material_nome"] = (
                item_v.get("material_nome")
                or (m_obj.get("nome") or m_obj.get("descricao") if m_obj else None)
                or f"Material #{v.get('material_id')}"
            )
            item_v["fornecedor_nome"] = (
                item_v.get("fornecedor_nome")
                or (f_obj.get("razao_social") or f_obj.get("nome") if f_obj else None)
                or f"Fornecedor #{v.get('fornecedor_id')}"
            )
            vinculos_finais.append(item_v)

        return {
            "materiais": mats,
            "fornecedores": forns,
            "vinculos": vinculos_finais,
            "cotacoes": cotacoes_finais,
            "comparativo": itens_norm,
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
        return [_normalizar_material(r) for r in _sheets_get_all("materiais")]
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
        raise HTTPException(status_code=400, detail="Informe o nome ou descrição do material.")

    grupo_final = (payload.grupo_tecnico or payload.categoria or "").strip() or classificar_grupo_tecnico(nome_final)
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
        next_id = _sheets_next_id("materiais")
        dados["id"] = next_id
        _sheets_insert_batch("materiais", [dados])
        return {"ok": True, "id": next_id}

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


@app.delete("/api/materiais")
def limpar_base_materiais():
    if IS_SHEETS:
        _sheets_replace_all("materiais", [])
        return {"ok": True, "limpo": True}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM materiais")
        conn.commit()
        return {"ok": True, "limpo": True}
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
            if col_cod == -1 and any(k in cell for k in ("código", "codigo", "caj", "cod", "cód", "item", "sku", "ref")):
                col_cod = idx_c
            elif col_desc == -1 and any(k in cell for k in ("descri", "material", "nome", "produto")):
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
            if col_cod == -1 and col_desc > 0:
                col_cod = 0
            break

    if col_desc == -1:
        col_cod = 0
        col_desc = 1

    atualizar = _parse_bool_form(atualizar_existentes)
    agora = _now_iso()
    inseridos = 0
    atualizados = 0
    novos_sheets: List[Dict[str, Any]] = []
    proximo_id_sheets = 1

    if IS_SHEETS:
        existentes = _sheets_get_all("materiais", force_refresh=True)
        for m in existentes:
            try:
                proximo_id_sheets = max(proximo_id_sheets, int(float(m.get("id") or 0)) + 1)
            except (ValueError, TypeError):
                pass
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

            raw_cod = row[col_cod] if (col_cod >= 0 and col_cod < len(row)) else ""
            if isinstance(raw_cod, float) and raw_cod.is_integer():
                cod = str(int(raw_cod))
            else:
                cod = re.sub(r"\.0$", "", str(raw_cod or "").strip())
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
                    dados_mat["id"] = proximo_id_sheets
                    proximo_id_sheets += 1
                    novos_sheets.append(dados_mat)
                else:
                    new_id = _insert_dynamic(conn, "materiais", dados_mat, return_id=True)
                    dados_mat["id"] = new_id
                if cod:
                    por_codigo[cod.lower()] = dados_mat
                por_nome[desc.lower()] = dados_mat
                inseridos += 1

        if IS_SHEETS and novos_sheets:
            _sheets_insert_batch("materiais", novos_sheets)

        if not IS_SHEETS:
            conn.commit()
        return {"ok": True, "inseridos": inseridos, "atualizados": atualizados}
    finally:
        if not IS_SHEETS:
            conn.close()


@app.post("/api/materiais/preencher-specs")
def preencher_specs_materiais():
    """Preenche automaticamente categoria, aplicação, DN, PN, DE, fabricante e modelo nos materiais."""
    atualizados = 0
    if IS_SHEETS:
        mats = _sheets_get_all("materiais", force_refresh=True)
        for m in mats:
            texto = " ".join([
                str(m.get("nome") or m.get("descricao") or ""),
                str(m.get("especificacao") or ""),
                str(m.get("descricao_tecnica") or ""),
            ])
            specs = extrair_especificacoes_tecnicas(texto)
            grupo = m.get("categoria") or m.get("grupo_tecnico") or classificar_grupo_tecnico(texto)
            aplic = m.get("aplicacao") or _detectar_aplicacao_texto(texto)
            patch: Dict[str, Any] = {}
            if grupo and not m.get("categoria"):
                patch["categoria"] = grupo
                patch["grupo_tecnico"] = grupo
            if aplic and not m.get("aplicacao"):
                patch["aplicacao"] = aplic
            for k in ("dn", "pn", "de", "fabricante", "modelo"):
                if specs.get(k) and not m.get(k):
                    patch[k] = specs[k]
            if patch and m.get("id") not in (None, ""):
                _sheets_update("materiais", m["id"], patch)
                atualizados += 1
        return {"ok": True, "atualizados": atualizados}

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM materiais")
        mats = _rows_to_dicts(cur, cur.fetchall())
        for m in mats:
            texto = " ".join([
                str(m.get("nome") or m.get("descricao") or ""),
                str(m.get("especificacao") or ""),
                str(m.get("descricao_tecnica") or ""),
            ])
            specs = extrair_especificacoes_tecnicas(texto)
            grupo = m.get("categoria") or m.get("grupo_tecnico") or classificar_grupo_tecnico(texto)
            aplic = m.get("aplicacao") or _detectar_aplicacao_texto(texto)
            patch = {}
            if grupo and not m.get("categoria"):
                patch["categoria"] = grupo
                patch["grupo_tecnico"] = grupo
            if aplic and not m.get("aplicacao"):
                patch["aplicacao"] = aplic
            for k in ("dn", "pn", "de", "fabricante", "modelo"):
                if specs.get(k) and not m.get(k):
                    patch[k] = specs[k]
            if patch and m.get("id") is not None:
                _update_dynamic(conn, "materiais", m["id"], patch)
                atualizados += 1
        conn.commit()
        return {"ok": True, "atualizados": atualizados}
    finally:
        conn.close()


# ============================================================================
# ROTAS DE FORNECEDORES E VÍNCULOS
# ============================================================================
@app.get("/api/fornecedores")
def listar_fornecedores():
    if IS_SHEETS:
        return [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM fornecedores ORDER BY id DESC")
        return [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    finally:
        conn.close()


@app.post("/api/fornecedores")
def criar_fornecedor(payload: FornecedorIn):
    razao = (payload.razao_social or payload.nome or payload.nome_fantasia or "").strip()
    if not razao:
        raise HTTPException(status_code=400, detail="Informe a razão social ou nome do fornecedor.")

    dados = {
        "nome": (payload.nome or razao).strip(),
        "razao_social": razao,
        "nome_fantasia": (payload.nome_fantasia or "").strip() or None,
        "cnpj": (payload.cnpj or "").strip() or None,
        "contato": (payload.contato or "").strip() or None,
        "email": (payload.email or "").strip() or None,
        "telefone": (payload.telefone or "").strip() or None,
        "site": (payload.site or "").strip() or None,
        "observacoes": (payload.observacoes or "").strip() or None,
        "criado_em": _now_iso(),
    }

    if IS_SHEETS:
        next_id = _sheets_next_id("fornecedores")
        dados["id"] = next_id
        _sheets_insert_batch("fornecedores", [dados])
        return {"ok": True, "id": next_id}

    conn = _get_conn()
    try:
        new_id = _insert_dynamic(conn, "fornecedores", dados, return_id=True)
        conn.commit()
        return {"ok": True, "id": new_id}
    finally:
        conn.close()


@app.put("/api/fornecedores/{fornecedor_id}")
def atualizar_fornecedor(fornecedor_id: int, payload: Dict[str, Any] = Body(...)):
    if not payload:
        raise HTTPException(status_code=400, detail="Nenhum campo enviado para atualização.")
    dados = dict(payload)
    if dados.get("razao_social") and not dados.get("nome"):
        dados["nome"] = dados["razao_social"]
    elif dados.get("nome") and not dados.get("razao_social"):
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


@app.get("/api/vinculos")
def listar_vinculos():
    conn = _get_conn()
    try:
        if IS_SHEETS:
            mats = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
            forns = [_normalizar_fornecedor(r) for r in _sheets_get_all("fornecedores")]
            vincs = _sheets_get_all("material_fornecedor_vinculos")
        else:
            cur = conn.cursor()
            cur.execute("SELECT * FROM materiais")
            mats = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
            cur.execute("SELECT * FROM fornecedores")
            forns = [_normalizar_fornecedor(r) for r in _rows_to_dicts(cur, cur.fetchall())]
            cur.execute("SELECT * FROM material_fornecedor_vinculos ORDER BY id DESC")
            vincs = _rows_to_dicts(cur, cur.fetchall())

        mat_map = {int(m["id"]): m for m in mats if m.get("id") not in (None, "")}
        forn_map = {int(f["id"]): f for f in forns if f.get("id") not in (None, "")}

        out = []
        for v in vincs:
            item = dict(v)
            m_obj = mat_map.get(int(v["material_id"])) if v.get("material_id") not in (None, "") else None
            f_obj = forn_map.get(int(v["fornecedor_id"])) if v.get("fornecedor_id") not in (None, "") else None
            item["material_nome"] = item.get("material_nome") or (
                (m_obj.get("nome") or m_obj.get("descricao")) if m_obj else f"Material #{v.get('material_id')}"
            )
            item["fornecedor_nome"] = item.get("fornecedor_nome") or (
                (f_obj.get("razao_social") or f_obj.get("nome")) if f_obj else f"Fornecedor #{v.get('fornecedor_id')}"
            )
            out.append(item)
        return out
    finally:
        if conn:
            conn.close()


@app.post("/api/vinculos")
def criar_vinculo(payload: VinculoIn):
    if not payload.material_id or not payload.fornecedor_id:
        raise HTTPException(status_code=400, detail="Informe material_id e fornecedor_id.")

    dados = {
        "material_id": int(payload.material_id),
        "fornecedor_id": int(payload.fornecedor_id),
        "tipo_relacao": (payload.tipo_relacao or "Fornecedor").strip(),
        "fabricante_ofertado": (payload.fabricante_ofertado or "").strip() or None,
        "data_interacao": (payload.data_interacao or "").strip() or _today_str(),
        "criado_em": _now_iso(),
    }

    if IS_SHEETS:
        next_id = _sheets_next_id("material_fornecedor_vinculos")
        dados["id"] = next_id
        _sheets_insert_batch("material_fornecedor_vinculos", [dados])
        return {"ok": True, "id": next_id}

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


@app.post("/api/vinculos/sincronizar")
def sincronizar_vinculos():
    conn = _get_conn()
    try:
        criados = _sincronizar_vinculos_cotacoes(conn)
        return {"ok": True, "criados": criados}
    finally:
        if conn:
            conn.close()


# ============================================================================
# ROTAS DE COTAÇÕES, PREVIEW DE PDF E HISTÓRICO
# ============================================================================
@app.get("/api/cotacoes")
def listar_cotacoes():
    conn = _get_conn()
    try:
        cotacoes_finais, _, _, _ = _carregar_contexto_cotacoes(conn)
        return cotacoes_finais
    finally:
        if conn:
            conn.close()


@app.get("/api/comparativo")
def listar_comparativo():
    conn = _get_conn()
    try:
        _, itens_norm, _, _ = _carregar_contexto_cotacoes(conn)
        return itens_norm
    finally:
        if conn:
            conn.close()


@app.get("/api/cotacoes/{cotacao_id}")
def detalhar_cotacao(cotacao_id: int):
    conn = _get_conn()
    try:
        cotacoes_finais, itens_norm, _, _ = _carregar_contexto_cotacoes(conn)
        cot = next((c for c in cotacoes_finais if int(c.get("id") or 0) == int(cotacao_id)), None)
        if not cot:
            raise HTTPException(status_code=404, detail="Cotação não encontrada.")
        itens = [it for it in itens_norm if int(it.get("cotacao_id") or 0) == int(cotacao_id)]
        return {"ok": True, "cotacao": cot, "itens": itens}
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


@app.post("/api/cotacoes/pdf/preview")
async def preview_cotacao_pdf(file: UploadFile = File(...)):
    conteudo = await file.read()
    if not conteudo:
        raise HTTPException(status_code=400, detail="Arquivo PDF vazio.")

    hash_sha256 = hashlib.sha256(conteudo).hexdigest()
    texto, tabelas, metodo = extrair_texto_pdf(conteudo)
    parsed = parsear_cotacao_texto(texto, tabelas=tabelas)
    itens = parsed.get("itens") or []

    conn = _get_conn()
    try:
        if IS_SHEETS:
            mats = [_normalizar_material(r) for r in _sheets_get_all("materiais")]
        else:
            cur = conn.cursor()
            cur.execute("SELECT * FROM materiais")
            mats = [_normalizar_material(r) for r in _rows_to_dicts(cur, cur.fetchall())]
    finally:
        if conn:
            conn.close()

    _enriquecer_sugestoes_materiais(itens, mats)
    total_estimado = round(
        sum(
            float(
                it.get("valor_total")
                or (float(it.get("quantidade") or 1) * float(it.get("valor_unitario") or 0))
            )
            for it in itens
        ),
        2,
    )
    avisos: List[str] = []
    if not itens:
        avisos.append("Nenhum item estruturado foi detectado automaticamente; você pode adicionar ou revisar manualmente.")

    return {
        "ok": True,
        "nome_arquivo": file.filename,
        "hash_arquivo": hash_sha256,
        "metodo_extracao": metodo,
        "cabecalho": parsed.get("cabecalho") or {},
        "itens": itens,
        "valor_total_estimado": total_estimado,
        "avisos": avisos,
    }


@app.post("/api/cotacoes/importar-json")
def importar_cotacao_json(payload: ImportarCotacaoJsonIn):
    if not payload.itens:
        raise HTTPException(status_code=400, detail="Nenhum item enviado para importação.")

    cab = payload.cabecalho or CabecalhoCotacao()
    fornecedor_nome = (cab.fornecedor or "").strip() or "Fornecedor não informado"
    numero = (cab.numero or cab.processo or "").strip()
    data_emissao = (cab.data_emissao or cab.data_cotacao or "").strip() or _today_str()
    frete_val = (cab.frete or "").strip() or "A confirmar"

    conn = _get_conn()
    try:
        if not payload.permitir_duplicado:
            duplicado, motivo = _verificar_duplicidade(conn, payload.hash_arquivo, numero, fornecedor_nome)
            if duplicado:
                raise HTTPException(status_code=409, detail=motivo)

        agora = _now_iso()
        total_cotacao = 0.0
        itens_resolvidos: List[Dict[str, Any]] = []

        if IS_SHEETS:
            forns = _sheets_get_all("fornecedores")
            mats_sheets = _sheets_get_all("materiais")
            cots_sheets = _sheets_get_all("cotacoes")
            fornecedor_id_sheets: Optional[int] = None
            if fornecedor_nome:
                fn_low = fornecedor_nome.lower()
                for f in forns:
                    if str(f.get("razao_social") or f.get("nome") or "").strip().lower() == fn_low:
                        fornecedor_id_sheets = int(f["id"])
                        break

            next_forn_id = 1
            for f in forns:
                try:
                    next_forn_id = max(next_forn_id, int(float(f.get("id") or 0)) + 1)
                except (ValueError, TypeError):
                    pass

            next_mat_id = 1
            for m in mats_sheets:
                try:
                    next_mat_id = max(next_mat_id, int(float(m.get("id") or 0)) + 1)
                except (ValueError, TypeError):
                    pass

            next_cot_id = 1
            for c in cots_sheets:
                try:
                    next_cot_id = max(next_cot_id, int(float(c.get("id") or 0)) + 1)
                except (ValueError, TypeError):
                    pass

            novos_forns_sheets: List[Dict[str, Any]] = []
            novos_mats_sheets: List[Dict[str, Any]] = []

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

                item_forn_id = item.fornecedor_id or fornecedor_id_sheets
                if not item_forn_id:
                    item_forn_id = next_forn_id
                    next_forn_id += 1
                    fornecedor_id_sheets = item_forn_id
                    novos_forns_sheets.append(
                        {
                            "id": item_forn_id,
                            "nome": fornecedor_nome,
                            "razao_social": fornecedor_nome,
                            "criado_em": agora,
                        }
                    )

                mat_id = item.material_id
                grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)
                if not mat_id:
                    mat_id = next_mat_id
                    next_mat_id += 1
                    aplic = _detectar_aplicacao_texto(item.descricao)
                    novos_mats_sheets.append(
                        {
                            "id": mat_id,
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
                        }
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

            if novos_forns_sheets:
                _sheets_insert_batch("fornecedores", novos_forns_sheets)
            if novos_mats_sheets:
                _sheets_insert_batch("materiais", novos_mats_sheets)

            total_cotacao = round(total_cotacao, 2)
            numero_final = numero or f"COT-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
            cotacao_id = next_cot_id
            _sheets_insert_batch(
                "cotacoes",
                [
                    {
                        "id": cotacao_id,
                        "numero": numero_final,
                        "processo": numero_final,
                        "fornecedor_id": fornecedor_id_sheets,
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
                    }
                ],
            )
            itens_batch = []
            for ir in itens_resolvidos:
                item_sheet = dict(ir)
                item_sheet["cotacao_id"] = cotacao_id
                itens_batch.append(item_sheet)
            if itens_batch:
                _sheets_insert_batch("cotacao_itens", itens_batch)

            return {
                "ok": True,
                "cotacao_id": cotacao_id,
                "valor_total": total_cotacao,
                "itens_importados": len(itens_resolvidos),
            }

        cur = conn.cursor()
        cur.execute("SELECT * FROM fornecedores")
        forns_sql = _rows_to_dicts(cur, cur.fetchall())
        fornecedor_id_sql: Optional[int] = None
        if fornecedor_nome:
            fn_low = fornecedor_nome.lower()
            for f in forns_sql:
                if str(f.get("razao_social") or f.get("nome") or "").strip().lower() == fn_low:
                    fornecedor_id_sql = int(f["id"])
                    break

        if not fornecedor_id_sql:
            fornecedor_id_sql = _insert_dynamic(
                conn,
                "fornecedores",
                {
                    "nome": fornecedor_nome,
                    "razao_social": fornecedor_nome,
                    "criado_em": agora,
                },
                return_id=True,
            )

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

            mat_id = item.material_id
            grupo = item.grupo_tecnico or classificar_grupo_tecnico(item.descricao)
            if not mat_id and item.criar_novo_material:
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
                    "material_id": int(mat_id) if mat_id else None,
                    "fornecedor_id": int(fornecedor_id_sql) if fornecedor_id_sql else None,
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
                "nome_arquivo": payload.nome_arquivo,
                "criado_em": agora,
            },
            return_id=True,
        )

        for ir in itens_resolvidos:
            item_sql = dict(ir)
            item_sql["cotacao_id"] = cotacao_id
            _insert_dynamic(conn, "cotacao_itens", item_sql, return_id=False)

        conn.commit()
        return {
            "ok": True,
            "cotacao_id": cotacao_id,
            "valor_total": total_cotacao,
            "itens_importados": len(itens_resolvidos),
        }
    finally:
        if conn:
            conn.close()


if (BASE_DIR / "index.html").exists():
    @app.get("/")
    def servir_index():
        return FileResponse(BASE_DIR / "index.html")

app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="static")