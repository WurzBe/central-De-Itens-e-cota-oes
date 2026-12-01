import base64
import io
import os
import re
import sqlite3
import traceback
import unicodedata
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

BASE_DIR = Path(__file__).resolve().parent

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


def _decode_base64_file(b64_str: str) -> bytes:
    if not b64_str:
        return b""
    if "," in b64_str and b64_str.startswith("data:"):
        b64_str = b64_str.split(",", 1)[1]
    return base64.b64decode(b64_str)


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
        s = s.replace(",", ".")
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


def extrair_specs_descricao(descricao: str):
    desc_s = str(descricao).strip()
    m_dn = re.search(r"DN\s*(\d+(?:\s*x\s*\d+)?)", desc_s, re.IGNORECASE)
    dn_val = m_dn.group(1) if m_dn else ""
    m_pn = re.search(r"PN\s*(\d+)", desc_s, re.IGNORECASE)
    pn_val = f"PN{m_pn.group(1)}" if m_pn else ""

    u = desc_s.upper()
    sufixo_match = re.search(
        r"(?:[-–/,(]|\b)\s*(F\.?G\.?|F°G°|F\.?F\.?D\.?|F°F°|FFD|FD|FC|FF|INOX|PEAD|CPVC|PVC|DEFOFO|PPR|PP|PTFE|EPDM|NBR|LATÃO|LATAO|BRONZE|COBRE|ALUM[ÍI]NIO|ALUMINIO|PRFV|GRP)[\s)\].]*$",
        u,
    )
    sufixo = sufixo_match.group(1).replace(".", "").replace("°", "") if sufixo_match else ""

    if re.search(r"\b(ART|RRT|SERVI[ÇC]O|SERVICOS|M[ÃA]O DE OBRA|MAO DE OBRA|LOCA[ÇC][ÃA]O|LOCACAO|ENSAIO|LAUDO|PROJETO|INSTALA[ÇC][ÃA]O|INSTALACAO|MANUTEN[ÇC][ÃA]O|MANUTENCAO|TOPOGRAFIA|SONDAGEM|TRANSPORTE|FRETE)\b", u):
        cat_val = "Serviços / Engenharia"
    elif u.startswith(("TUBO", "ELETRODUTO", "MANGUEIRA", "MANGOTE")) or re.search(r"\bTUBO\b", u):
        cat_val = "Tubos"
    elif u.startswith(("CURVA", "TÊ", "TE ", "LUVA", "TOCO", "EXTREMIDADE", "REDUÇÃO", "REDUCAO", "UNIÃO", "UNIAO", "FLANGE", "NIPLE", "BUCHA", "CAP", "TAMPÃO", "TAMPAO", "ADAPTADOR", "COLAR", "CRUZETA", "Y ", "JUNTA DE DESMONTAGEM", "JUNTA TRAVADA", "JUNTA GIBAUT", "JUNTA GIBAULT")):
        cat_val = "Conexões"
    elif u.startswith(("VÁLVULA", "VALVULA", "REGISTRO", "TAMPA", "VENTOSA", "RETENÇÃO", "RETENCAO")) or re.search(r"\b(V[ÁA]LVULA|VALVULA|REGISTRO|VENTOSA)\b", u):
        cat_val = "Válvulas"
    elif u.startswith(("MEDIDOR", "HIDRÔMETRO", "HIDROMETRO", "MACROMEDIDOR", "ROTÂMETRO", "ROTAMETRO", "CALHA PARSHALL")) or "MEDIDOR DE VAZ" in u:
        cat_val = "Medidores"
    elif u.startswith(("MANÔMETRO", "MANOMETRO", "SENSOR", "TRANSMISSOR", "PRESSOSTATO", "CHAVE DE NÍVEL", "CHAVE DE NIVEL", "TERMÔMETRO", "TERMOMETRO")):
        cat_val = "Instrumentação"
    elif u.startswith(("BOMBA", "MOTOBOMBA")):
        cat_val = "Bombas"
    elif u.startswith("ATUADOR"):
        cat_val = "Atuadores"
    elif re.search(r"\b(JUNTA DE VEDA[ÇC][ÃA]O|ANEL|GAXETA|PARAFUSO|PORCA|ARRUELA|CHUMBADOR|ESTOJO|ABRA[ÇC]ADEIRA|VEDA ROSCA)\b", u):
        cat_val = "Vedação e Fixação"
    elif re.search(r"\b(CABO|FIO|DISJUNTOR|QUADRO EL[ÉE]TRICO|PAINEL EL[ÉE]TRICO|INVERSOR|SOFT STARTER|CONTATOR|REL[ÉE]|LUMIN[ÁA]RIA|POSTE)\b", u):
        cat_val = "Materiais elétricos"
    elif re.search(r"\b(LINHA DE VIDA|TRAVA[- ]QUEDAS|GUARDA[- ]CORPO|ESCADA MARINHEIRO|EPI)\b", u):
        cat_val = "Segurança / Acesso"
    elif re.search(r"\b(CONCRETO|ARGAMASSA|CIMENTO|BRITA|AREIA|BLOCO|TIJOLO|VERGALH[ÃA]O|CA-50|CA-60|MADEIRA|COMPENSADO|IMPERMEABILIZANTE|TINTA)\b", u):
        cat_val = "Materiais Civis"
    else:
        cat_val = ""

    if sufixo == "FG" or "GALVANIZADO" in u or "FERRO GALV" in u or "AÇO GALV" in u or "ACO GALV" in u or re.search(r"\b(FG|F\.G\.|F°G°)\b", u):
        mat_val = "Ferro galvanizado"
    elif sufixo == "FC" or "FERRO CINZENTO" in u or "FUNDIDO CINZENTO" in u:
        mat_val = "Ferro fundido cinzento"
    elif sufixo in ("FD", "FFD", "FF") or "FERRO FUNDIDO" in u or "DÚCTIL" in u or "DUCTIL" in u or re.search(r"\b(FD|FFD|F\.F\.D\.|F°F°)\b", u):
        mat_val = "Ferro fundido dúctil"
    elif sufixo in ("LATÃO", "LATAO") or "LATÃO" in u or "LATAO" in u:
        mat_val = "Latão"
    elif sufixo == "BRONZE" or "BRONZE" in u:
        mat_val = "Bronze"
    elif sufixo == "COBRE" or "COBRE" in u:
        mat_val = "Cobre"
    elif sufixo in ("ALUMÍNIO", "ALUMINIO") or "ALUMÍNIO" in u or "ALUMINIO" in u:
        mat_val = "Alumínio"
    elif sufixo == "INOX" or "INOX" in u or re.search(r"\bAISI\s*3(04|16)L?\b", u):
        mat_val = "Aço inoxidável"
    elif "AÇO CARBONO" in u or "ACO CARBONO" in u or re.search(r"\b(A[ÇC]O|ASTM\s*A36|ASTM\s*A53|CA-50|CA-60)\b", u):
        mat_val = "Aço carbono"
    elif sufixo == "PEAD" or "PEAD" in u or "POLIETILENO" in u or re.search(r"\bPE\s*(80|100)\b", u):
        mat_val = "PEAD"
    elif sufixo == "CPVC" or "CPVC" in u:
        mat_val = "CPVC"
    elif sufixo == "PPR" or "PPR" in u:
        mat_val = "PPR"
    elif sufixo == "PP" or "POLIPROPILENO" in u or re.search(r"\bPP\b", u):
        mat_val = "Polipropileno (PP)"
    elif sufixo == "PTFE" or "PTFE" in u or "TEFLON" in u:
        mat_val = "PTFE / Teflon"
    elif sufixo in ("EPDM", "NBR") or re.search(r"\b(EPDM|NBR|NEOPRENE|VITON|BORRACHA|ELAST[ÔO]MERO)\b", u):
        mat_val = "Elastômero / Borracha"
    elif sufixo in ("PRFV", "GRP") or "PRFV" in u or "FIBRA DE VIDRO" in u:
        mat_val = "PRFV / Fibra de vidro"
    elif sufixo in ("PVC", "DEFOFO") or "PVC" in u or "DEFOFO" in u or re.search(r"\bPBA\b", u):
        mat_val = "PVC"
    elif re.search(r"\b(CONCRETO|ARGAMASSA|CIMENTO)\b", u):
        mat_val = "Concreto / Argamassa"
    elif re.search(r"\b(MADEIRA|COMPENSADO|PINUS|EUCALIPTO)\b", u):
        mat_val = "Madeira"
    elif re.search(r"\bFERRO\b", u):
        mat_val = "Ferro fundido dúctil"
    else:
        mat_val = ""

    return dn_val, pn_val, mat_val, cat_val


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
    observacoes: str = ""
    itens: List[CotacaoItemIn]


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


@app.get("/api/meta-cadastros")
def get_meta_cadastros():
    kpis = read("""
        SELECT (SELECT COUNT(*) FROM materiais) AS tot_m,
               (SELECT COUNT(*) FROM materiais WHERE status='Validado') AS val_m,
               (SELECT COUNT(*) FROM materiais WHERE status='Em revisão') AS rev_m,
               (SELECT COUNT(*) FROM fornecedores) AS tot_f,
               (SELECT COUNT(*) FROM fornecimentos) AS tot_v
    """).iloc[0].to_dict()
    mats = read("SELECT id, codigo, descricao, dn FROM materiais ORDER BY descricao").fillna("").to_dict(orient="records")
    forns = read("SELECT id, razao_social FROM fornecedores ORDER BY razao_social").fillna("").to_dict(orient="records")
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
        },
        "materiais_resumo": mats,
        "fornecedores_resumo": forns,
    }


@app.get("/api/gestao/materiais")
def listar_gestao_materiais(q: str = "", status: str = ""):
    df = read("SELECT * FROM materiais ORDER BY id DESC").fillna("")
    if q.strip():
        t = norm(q)
        df = df[df.apply(lambda r: t in norm(f"{r['codigo']} {r['descricao']} {r['dn']} {r['material_fabricacao']} {r['categoria']}"), axis=1)]
    if status:
        df = df[df["status"] == status]
    return df.to_dict(orient="records")


@app.post("/api/gestao/materiais")
def criar_material(body: MaterialIn):
    if not body.descricao.strip():
        raise HTTPException(status_code=400, detail="Descrição é obrigatória.")

    existentes = read("SELECT id, codigo, descricao, fabricante, modelo, dn, pn, status FROM materiais")
    desc_n, fab_n, mod_n, dn_n = norm(body.descricao), norm(body.fabricante), norm(body.modelo), norm(body.dn)

    if not existentes.empty:
        dup_exatos = existentes[existentes.apply(
            lambda r: bool(norm(r["descricao"]) == desc_n and norm(r["fabricante"]) == fab_n and norm(r["modelo"]) == mod_n and norm(r["dn"]) == dn_n),
            axis=1,
        )]
        if not dup_exatos.empty:
            raise HTTPException(status_code=409, detail="Este material já está cadastrado com os mesmos dados.")

        mesma_desc = existentes[existentes.apply(lambda r: bool(norm(r["descricao"]) == desc_n), axis=1)]
        if not mesma_desc.empty and not body.forcar_similar:
            raise HTTPException(status_code=409, detail="Já existe material com essa descrição. Marque 'forçar cadastro' para confirmar.")

    dn_auto, pn_auto, mat_auto, cat_auto = extrair_specs_descricao(body.descricao.strip())
    try:
        write(
            """INSERT INTO materiais(codigo,descricao,categoria,subcategoria,fabricante,modelo,
               codigo_fabricante,dn,pn,material_fabricacao,tipo_conexao,
               acionamento,aplicacao,palavras_chave,descricao_tecnica,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                (body.codigo or "").strip() or None, body.descricao.strip(),
                body.categoria or cat_auto, body.subcategoria.strip(), body.fabricante.strip(),
                body.modelo.strip(), body.codigo_fabricante.strip(), body.dn.strip() or dn_auto,
                body.pn.strip() or pn_auto, body.material_fabricacao or mat_auto, body.tipo_conexao,
                body.acionamento, body.aplicacao, body.palavras_chave.strip(), body.descricao_tecnica.strip(),
                body.status or "Em revisão",
            ),
        )
    except Exception as err:
        if _is_unique_violation(err):
            raise HTTPException(status_code=409, detail="Código interno já cadastrado.")
        raise HTTPException(status_code=500, detail=str(err))
    return {"ok": True}


@app.put("/api/gestao/materiais/{material_id}")
def atualizar_material(material_id: int, body: MaterialIn):
    if not body.descricao.strip():
        raise HTTPException(status_code=400, detail="Descrição é obrigatória.")
    try:
        write(
            """UPDATE materiais SET codigo=?, descricao=?, categoria=?, subcategoria=?, fabricante=?, modelo=?,
               codigo_fabricante=?, dn=?, pn=?, material_fabricacao=?, tipo_conexao=?,
               acionamento=?, aplicacao=?, palavras_chave=?, descricao_tecnica=?, status=? WHERE id=?""",
            (
                (body.codigo or "").strip() or None, body.descricao.strip(), body.categoria,
                body.subcategoria.strip(), body.fabricante.strip(), body.modelo.strip(),
                body.codigo_fabricante.strip(), body.dn.strip(), body.pn.strip(),
                body.material_fabricacao, body.tipo_conexao, body.acionamento, body.aplicacao,
                body.palavras_chave.strip(), body.descricao_tecnica.strip(), body.status, material_id,
            ),
        )
    except Exception as err:
        if _is_unique_violation(err):
            raise HTTPException(status_code=409, detail="Código interno já pertence a outro material.")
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
        """SELECT id, descricao, material_fabricacao, categoria, dn, pn
           FROM materiais
           WHERE material_fabricacao IS NULL OR TRIM(material_fabricacao)=''
              OR categoria IS NULL OR TRIM(categoria)=''
              OR dn IS NULL OR TRIM(dn)=''
              OR pn IS NULL OR TRIM(pn)=''"""
    )
    atualizados = 0
    for _, rm in df_pend.iterrows():
        dn_d, pn_d, mat_d, cat_d = extrair_specs_descricao(rm["descricao"] or "")
        cur_mat = (rm["material_fabricacao"] or "").strip()
        cur_cat = (rm["categoria"] or "").strip()
        cur_dn = (rm["dn"] or "").strip()
        cur_pn = (rm["pn"] or "").strip()
        novo_mat = cur_mat or mat_d
        novo_cat = cur_cat or cat_d
        novo_dn = cur_dn or dn_d
        novo_pn = cur_pn or pn_d
        if (novo_mat, novo_cat, novo_dn, novo_pn) != (cur_mat, cur_cat, cur_dn, cur_pn):
            write(
                "UPDATE materiais SET material_fabricacao=?, categoria=?, dn=?, pn=? WHERE id=?",
                (novo_mat, novo_cat, novo_dn, novo_pn, int(rm["id"])),
            )
            atualizados += 1
    return {"atualizados": atualizados}


@app.post("/api/gestao/materiais/importar-base-json")
def importar_base_itens_json(body: ImportBaseJsonIn):
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo:
            raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

        xl = pd.ExcelFile(io.BytesIO(conteudo))
        aba_alvo = (body.nome_aba or "").strip() or "Base de itens"
        if aba_alvo not in xl.sheet_names:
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
            return {"inseridos": 0, "atualizados": 0, "ignorados": 0, "linhas_lidas": 0}

        header_idx = None
        for idx, row in df_raw.iterrows():
            vals = {_norm_sem_acento(v) for v in row.tolist() if pd.notna(v)}
            if (vals & {"descricao", "discriminacao"}) and (vals & {"item", "codigo", "cod"}):
                header_idx = idx
                break

        if header_idx is None:
            raise HTTPException(status_code=400, detail="Cabeçalho ('Descrição' e 'Item' ou 'Código') não encontrado na aba.")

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
        if not col_desc:
            raise HTTPException(status_code=400, detail="Coluna 'Descrição' não encontrada.")

        registros = []
        for _, r in df.iterrows():
            desc_val = str(r[col_desc]).strip() if pd.notna(r[col_desc]) else ""
            if not desc_val or _norm_sem_acento(desc_val) in ("descricao", "discriminacao", "lista base de itens"):
                continue
            cod_raw = r[col_cod] if col_cod and col_cod in df.columns else None
            cod_limpo = ""
            if pd.notna(cod_raw) and str(cod_raw).strip() != "":
                try:
                    f_cod = float(str(cod_raw).strip().replace(",", "."))
                    cod_limpo = str(int(f_cod)) if f_cod.is_integer() else str(cod_raw).strip()
                except ValueError:
                    cod_limpo = str(cod_raw).strip()

            sigla_mat = str(r[col_mat]).strip() if (col_mat and pd.notna(r[col_mat])) else ""
            unid_limpa = str(r[col_unid]).strip() if (col_unid and pd.notna(r[col_unid])) else ""
            dn_a, pn_a, mat_a, cat_a = extrair_specs_descricao(desc_val)
            mat_map = _mapear_sigla_material(sigla_mat) or mat_a
            if sigla_mat.upper() == "SER" and not cat_a:
                cat_a = "Serviços / Engenharia"
            registros.append({
                "codigo": cod_limpo, "descricao": desc_val, "categoria": cat_a,
                "material_fabricacao": mat_map, "dn": dn_a, "pn": pn_a,
                "descricao_tecnica": f"Unidade base: {unid_limpa}" if unid_limpa else "",
            })

        cods_exist = {norm(x) for x in read("SELECT codigo FROM materiais WHERE codigo IS NOT NULL AND TRIM(codigo)<>''")["codigo"].tolist()}
        for reg in registros:
            if reg["codigo"]:
                cods_exist.add(norm(reg["codigo"]))
        max_num = max([int(x) for x in cods_exist if x.isdigit()], default=0)

        inseridos = atualizados = ignorados = 0
        for reg in registros:
            if not reg["codigo"]:
                while True:
                    max_num += 1
                    if norm(str(max_num)) not in cods_exist:
                        reg["codigo"] = str(max_num)
                        cods_exist.add(norm(reg["codigo"]))
                        break

            existente = read("SELECT id FROM materiais WHERE LOWER(TRIM(codigo))=LOWER(TRIM(?))", (reg["codigo"],))
            if existente.empty:
                write(
                    """INSERT INTO materiais(codigo, descricao, categoria, dn, pn, material_fabricacao, descricao_tecnica, status)
                       VALUES(?,?,?,?,?,?,?,'Em revisão')""",
                    (reg["codigo"], reg["descricao"], reg["categoria"], reg["dn"], reg["pn"], reg["material_fabricacao"], reg["descricao_tecnica"]),
                )
                inseridos += 1
            elif body.sobrescrever_existentes:
                mid_ex = int(existente.iloc[0]["id"])
                write(
                    """UPDATE materiais
                       SET descricao=?,
                           categoria=COALESCE(NULLIF(?,''), categoria),
                           material_fabricacao=COALESCE(NULLIF(?,''), material_fabricacao),
                           dn=COALESCE(NULLIF(?,''), dn),
                           pn=COALESCE(NULLIF(?,''), pn),
                           descricao_tecnica=COALESCE(NULLIF(?,''), descricao_tecnica)
                       WHERE id=?""",
                    (reg["descricao"], reg["categoria"], reg["material_fabricacao"], reg["dn"], reg["pn"], reg["descricao_tecnica"], mid_ex),
                )
                atualizados += 1
            else:
                ignorados += 1

        return {"inseridos": inseridos, "atualizados": atualizados, "ignorados": ignorados, "linhas_lidas": len(registros)}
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


# --- Módulo Cotações & Preços ---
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
        rows.append({
            "id": int(r["id"]),
            "processo": str(r["processo"]),
            "data_cotacao": str(r["data_cotacao"]),
            "observacoes": str(r["observacoes"]),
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

    write(
        "INSERT INTO cotacoes(processo, data_cotacao, observacoes) VALUES(?,?,?)",
        (body.processo.strip(), data_cot, body.observacoes.strip()),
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
        qtd = it.quantidade if it.quantidade > 0 else 1.0
        write(
            """INSERT INTO cotacao_itens(cotacao_id, material_id, fornecedor_id, quantidade, unidade, preco_unitario, prazo_entrega, observacoes)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                cot_id, int(it.material_id), forn_id, qtd,
                (it.unidade or "un").strip(), float(it.preco_unitario),
                it.prazo_entrega.strip(), it.observacoes.strip(),
            ),
        )
        _registrar_vinculo_cotacao(int(it.material_id), forn_id, data_cot)
        inseridos += 1

    if inseridos == 0:
        write("DELETE FROM cotacoes WHERE id=?", (cot_id,))
        raise HTTPException(status_code=400, detail="Nenhum item com preço unitário maior que zero foi informado.")

    return {"ok": True, "cotacao_id": cot_id, "itens_inseridos": inseridos}


@app.post("/api/cotacoes/importar-json")
def importar_cotacoes_planilha_json(body: ImportCotacaoJsonIn):
    try:
        conteudo = _decode_base64_file(body.file_base64)
        if not conteudo:
            raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

        nome_arq = (body.filename or "").lower()
        data_cot = (body.data_cotacao or "").strip() or pd.Timestamp.today().strftime("%Y-%m-%d")
        proc_nome = (body.processo or "").strip() or Path(body.filename or "Importacao").stem

        if nome_arq.endswith(".csv"):
            df_raw = pd.read_csv(io.BytesIO(conteudo), header=None, sep=None, engine="python")
        else:
            xl = pd.ExcelFile(io.BytesIO(conteudo))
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

        col_cod = _achar_col({"codigo", "cod", "cod caj", "caj", "item"})
        col_desc = _achar_col({"descricao", "discriminacao", "material", "item descricao", "especificacao"})
        col_qtd = _achar_col({"qtd", "qtde", "quantidade", "quant"})
        col_unid = _achar_col({"unid", "unidade", "und", "unidade de medida"})
        col_forn = _achar_col({"fornecedor", "empresa", "proponente", "razao social"})
        col_preco = _achar_col({"preco", "preco unit", "preco unitario", "valor", "valor unit", "valor unitario", "vl unit", "unit"})

        if not col_desc and not col_cod:
            raise HTTPException(status_code=400, detail="Não foi encontrada coluna de 'Descrição' ou 'Código/Item' na planilha.")

        cols_preco_forn = []
        for c in df.columns:
            if c in {col_cod, col_desc, col_qtd, col_unid, col_forn, col_preco}:
                continue
            base_nome = re.sub(r"_\d+$", "", c).strip()
            bn = _norm_sem_acento(base_nome)
            if not base_nome or bn.startswith("col_") or bn in {"prazo", "obs", "observacao", "observacoes", "total", "subtotal", "marca", "fabricante"}:
                continue
            amostra = df[c].dropna().head(15)
            precos_validos = [_parse_preco(v) for v in amostra]
            if sum(1 for x in precos_validos if x is not None) >= 1:
                cols_preco_forn.append((c, base_nome))

        mats_db = read("SELECT id, codigo, descricao FROM materiais").fillna("")
        by_cod = {}
        by_desc = {}
        for _, rm in mats_db.iterrows():
            if str(rm["codigo"]).strip():
                by_cod[norm(rm["codigo"])] = int(rm["id"])
            by_desc[norm(rm["descricao"])] = int(rm["id"])

        write(
            "INSERT INTO cotacoes(processo, data_cotacao, observacoes) VALUES(?,?,?)",
            (proc_nome, data_cot, f"Importado de {body.filename or 'planilha'}"),
        )
        df_cot = read(
            "SELECT id FROM cotacoes WHERE processo=? AND data_cotacao=? ORDER BY id DESC LIMIT 1",
            (proc_nome, data_cot),
        )
        cot_id = int(df_cot.iloc[0]["id"])

        itens_criados = 0
        materiais_criados = 0
        linhas_ignoradas = 0

        for _, r in df.iterrows():
            desc_val = str(r[col_desc]).strip() if (col_desc and pd.notna(r[col_desc])) else ""
            cod_val = str(r[col_cod]).strip() if (col_cod and pd.notna(r[col_cod])) else ""
            if not desc_val and not cod_val:
                continue
            if _norm_sem_acento(desc_val) in ("descricao", "discriminacao", "material", "total", "subtotal"):
                continue

            mat_id = by_cod.get(norm(cod_val)) if cod_val else None
            if not mat_id and desc_val:
                mat_id = by_desc.get(norm(desc_val))

            if not mat_id:
                if body.criar_materiais_faltantes and desc_val:
                    dn_a, pn_a, mat_a, cat_a = extrair_specs_descricao(desc_val)
                    cod_inserir = cod_val or None
                    if cod_inserir and norm(cod_inserir) in by_cod:
                        cod_inserir = None
                    write(
                        """INSERT INTO materiais(codigo, descricao, categoria, dn, pn, material_fabricacao, status)
                           VALUES(?,?,?,?,?,?,'Em revisão')""",
                        (cod_inserir, desc_val, cat_a, dn_a, pn_a, mat_a),
                    )
                    df_m_new = read("SELECT id FROM materiais WHERE LOWER(TRIM(descricao))=LOWER(TRIM(?)) ORDER BY id DESC LIMIT 1", (desc_val,))
                    if not df_m_new.empty:
                        mat_id = int(df_m_new.iloc[0]["id"])
                        by_desc[norm(desc_val)] = mat_id
                        if cod_inserir:
                            by_cod[norm(cod_inserir)] = mat_id
                        materiais_criados += 1
                else:
                    linhas_ignoradas += 1
                    continue

            qtd_val = 1.0
            if col_qtd and pd.notna(r[col_qtd]):
                q_num = _parse_preco(r[col_qtd])
                if q_num and q_num > 0:
                    qtd_val = q_num

            unid_val = str(r[col_unid]).strip() if (col_unid and pd.notna(r[col_unid]) and str(r[col_unid]).strip()) else "un"

            pares_forn_preco = []
            if cols_preco_forn:
                for c_nome, nome_forn in cols_preco_forn:
                    pr = _parse_preco(r[c_nome])
                    if pr is not None:
                        pares_forn_preco.append((nome_forn, pr))
            else:
                pr_dir = _parse_preco(r[col_preco]) if (col_preco and pd.notna(r[col_preco])) else None
                nome_f_dir = str(r[col_forn]).strip() if (col_forn and pd.notna(r[col_forn])) else ""
                if not nome_f_dir:
                    nome_f_dir = body.fornecedor_padrao.strip()
                if pr_dir is not None and nome_f_dir:
                    pares_forn_preco.append((nome_f_dir, pr_dir))

            if not pares_forn_preco:
                linhas_ignoradas += 1
                continue

            for nome_f, preco_u in pares_forn_preco:
                fid = _obter_ou_criar_fornecedor(nome_f)
                write(
                    """INSERT INTO cotacao_itens(cotacao_id, material_id, fornecedor_id, quantidade, unidade, preco_unitario, prazo_entrega, observacoes)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (cot_id, mat_id, fid, qtd_val, unid_val, preco_u, "", f"Importado: {body.filename or 'planilha'}"),
                )
                _registrar_vinculo_cotacao(mat_id, fid, data_cot)
                itens_criados += 1

        if itens_criados == 0:
            write("DELETE FROM cotacoes WHERE id=?", (cot_id,))
            raise HTTPException(
                status_code=400,
                detail="Nenhum preço válido foi encontrado na planilha (verifique colunas de preço ou fornecedor).",
            )

        return {
            "ok": True,
            "cotacao_id": cot_id,
            "processo": proc_nome,
            "itens_inseridos": itens_criados,
            "materiais_criados": materiais_criados,
            "linhas_ignoradas": linhas_ignoradas,
        }
    except HTTPException:
        raise
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro interno ao importar cotação: {type(exc).__name__}: {exc}")


if (BASE_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="static")