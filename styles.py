import os
import sqlite3
import unicodedata
from pathlib import Path
from typing import Optional
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

try:
    import psycopg2
    from psycopg2.pool import ThreadedConnectionPool
except ImportError:
    psycopg2 = None
    ThreadedConnectionPool = None

app = FastAPI(title="Central de Suprimentos API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_LOCAL = Path(__file__).resolve().parent.parent / "central.db"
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


def norm(texto) -> str:
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    return " ".join(str(texto).strip().lower().split())


class StatusUpdate(BaseModel):
    status: str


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
    return {"categorias": cats, "materiais_fabricacao": mats}


@app.get("/api/materiais")
def listar_materiais(
    q: str = "",
    categoria: str = "",
    material_fab: str = "",
    status: str = "",
    ordem: str = "codigo",
    page: int = 1,
    page_size: int = 50,
):
    sql_where = " WHERE 1=1"
    p = []
    if q.strip():
        sql_where += " AND (descricao LIKE ? OR codigo LIKE ? OR dn LIKE ? OR pn LIKE ? OR fabricante LIKE ? OR modelo LIKE ? OR palavras_chave LIKE ? OR descricao_tecnica LIKE ?)"
        p += [f"%{q.strip()}%"] * 8
    if categoria:
        sql_where += " AND categoria=?"
        p.append(categoria)
    if material_fab:
        sql_where += " AND material_fabricacao=?"
        p.append(material_fab)
    if status:
        sql_where += " AND status=?"
        p.append(status)

    total = int(read("SELECT COUNT(*) AS n FROM materiais" + sql_where, p)["n"].iloc[0])

    ordens = {
        "codigo": "CASE WHEN codigo IS NULL OR TRIM(codigo) = '' THEN 1 ELSE 0 END, codigo ASC, descricao ASC",
        "descricao_asc": "LOWER(descricao) ASC, codigo ASC",
        "descricao_desc": "LOWER(descricao) DESC, codigo ASC",
        "categoria": "CASE WHEN categoria IS NULL OR TRIM(categoria) = '' THEN 1 ELSE 0 END, LOWER(categoria) ASC, codigo ASC",
        "dn": "CASE WHEN dn IS NULL OR TRIM(dn) = '' THEN 1 ELSE 0 END, dn ASC, codigo ASC",
        "recentes": "id DESC",
    }
    order_by = ordens.get(ordem, ordens["codigo"])
    offset = (max(1, page) - 1) * page_size

    rows = read(f"SELECT * FROM materiais {sql_where} ORDER BY {order_by} LIMIT ? OFFSET ?", p + [page_size, offset])
    if rows.empty:
        return {"total": total, "page": page, "page_size": page_size, "items": []}

    ids = [int(x) for x in rows["id"].tolist()]
    ph = ",".join(["?"] * len(ids))

    hist = read(f"""
        SELECT ci.material_id, f.razao_social AS fornecedor, ci.preco_unitario
        FROM cotacao_itens ci
        JOIN fornecedores f ON f.id = ci.fornecedor_id
        WHERE ci.material_id IN ({ph})
        ORDER BY ci.preco_unitario ASC
    """, ids)

    resumo_preco = {}
    if not hist.empty:
        for mid, grp in hist.groupby("material_id"):
            resumo_preco[int(mid)] = {
                "menor_preco": float(grp["preco_unitario"].min()),
                "melhor_fornecedor": str(grp.iloc[0]["fornecedor"]),
                "qtd_cotacoes": int(len(grp)),
            }

    items = []
    for _, r in rows.iterrows():
        mid = int(r["id"])
        info_p = resumo_preco.get(mid, {"menor_preco": None, "melhor_fornecedor": None, "qtd_cotacoes": 0})
        item = {k: (None if pd.isna(v) else v) for k, v in r.to_dict().items()}
        item.update(info_p)
        items.append(item)

    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.get("/api/materiais/{material_id}")
def detalhe_material(material_id: int):
    df_m = read("SELECT * FROM materiais WHERE id=?", (material_id,))
    if df_m.empty:
        raise HTTPException(status_code=404, detail="Material não encontrado")

    mat = {k: (None if pd.isna(v) else v) for k, v in df_m.iloc[0].to_dict().items()}

    precos = read("""
        SELECT c.id AS cot_id, c.data_cotacao AS data, c.processo, f.razao_social AS fornecedor,
               ci.quantidade AS qtd, ci.unidade AS unid, ci.preco_unitario, ci.prazo_entrega AS prazo, ci.observacoes AS obs
        FROM cotacao_itens ci
        JOIN cotacoes c ON c.id = ci.cotacao_id
        JOIN fornecedores f ON f.id = ci.fornecedor_id
        WHERE ci.material_id=?
        ORDER BY ci.preco_unitario ASC, c.data_cotacao DESC
    """, (material_id,))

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
        "precos": precos.fillna("").to_dict(orient="records"),
        "fornecedores": fornecedores.fillna("").to_dict(orient="records"),
        "documentos": docs.fillna("").to_dict(orient="records"),
    }


@app.patch("/api/materiais/{material_id}/status")
def atualizar_status(material_id: int, body: StatusUpdate):
    write("UPDATE materiais SET status=? WHERE id=?", (body.status, material_id))
    return {"ok": True, "status": body.status}