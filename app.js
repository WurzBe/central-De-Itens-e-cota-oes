const API_BASE = "/api";
const CACHE_BOOTSTRAP_KEY = "central_cotacoes_bootstrap_v1";

// Estado global da aplicação no navegador
const state = {
  materiais: [],
  fornecedores: [],
  vinculos: [],
  cotacoes: [],
  comparativoItens: [],
  materialSelecionado: null,
  fornecedorSelecionado: null,
  cotacaoSelecionada: null,
  pdfPreview: null,
  rascunhoCotacao: [],
  modoVisualizacao: "cards",
  paginaAtual: 1,
  itensPorPagina: 50,
  viewAtual: "catalogo",
  sujas: {
    catalogo: true,
    gestaoMateriais: true,
    gestaoFornecedores: true,
    vinculos: true,
    historicoCotacoes: true,
    comparativo: true,
    selects: true
  },
  indices: {
    materiaisPorId: new Map(),
    fornecedoresPorId: new Map(),
    itensPorMaterialId: new Map(),
    resumoPrecoPorMaterialId: new Map(),
    categorias: [],
    materiaisFabricacao: []
  }
};

// Constantes auxiliares de seleção e opções
const STATUS_OPCOES = ["Em revisão", "Validado", "Inativo"];
const TIPOS_RELACAO_VINCULO = ["Fornecedor", "Fabricante", "Distribuidor", "Cotação", "Aprovado"];

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

// Formata valores numéricos em moeda brasileira (R$)
function fmtMoeda(val) {
  const num = Number(val);
  if (!Number.isFinite(num) || num <= 0) return "Sem cotação";
  return num.toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: 2,
    maximumFractionDigits: 4
  });
}

// Exibe mensagem temporária de aviso/sucesso na tela
function showToast(msg, tipo = "info") {
  const el = $("#toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast ${tipo}`;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.add("hidden");
  }, 4200);
}

// Atualiza os blocos de feedback inline de formulários/importações
function setFeedbackBox(selector, mensagem, tipo = "info", mostrarSpinner = false) {
  const box = $(selector);
  if (!box) return;
  if (!mensagem) {
    box.className = "import-feedback hidden";
    box.innerHTML = "";
    return;
  }
  box.className = `import-feedback ${tipo}`;
  const spinnerHtml = mostrarSpinner ? `<span class="spinner" aria-hidden="true"></span>` : "";
  const textoEscapado = escapeHtml(mensagem);
  box.innerHTML = `${spinnerHtml}<span>${textoEscapado}</span>`;
  box.classList.remove("hidden");
}

// Alterna estado visual de carregamento em botões
function setBotaoCarregando(btn, carregando, textoCarregando = "Processando...") {
  if (!btn) return;
  if (carregando) {
    if (!btn.dataset.originalHtml) {
      btn.dataset.originalHtml = btn.innerHTML;
    }
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner" aria-hidden="true"></span><span>${escapeHtml(textoCarregando)}</span>`;
  } else {
    btn.disabled = false;
    if (btn.dataset.originalHtml) {
      btn.innerHTML = btn.dataset.originalHtml;
      delete btn.dataset.originalHtml;
    }
  }
}

// Escapa caracteres HTML para evitar injeção na renderização dinâmica
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Extrai mensagem de erro legível de respostas HTTP ou exceções
function extrairMensagemErro(err, fallback = "Erro na requisição.") {
  if (!err) return fallback;
  if (typeof err === "string") return err;
  if (err.detail) {
    return typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
  }
  if (err.erro) return String(err.erro);
  if (err.message) return String(err.message);
  return fallback;
}

// Wrapper de chamadas JSON à API
async function apiJson(path, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  let resp;
  try {
    resp = await fetch(`${API_BASE}${path}`, Object.assign({}, options, { headers }));
  } catch (networkErr) {
    throw new Error(`Falha de rede ao acessar ${path}: ${networkErr.message || "sem conexão"}`);
  }

  const contentType = resp.headers.get("content-type") || "";
  let data = null;
  if (contentType.includes("application/json")) {
    data = await resp.json().catch(() => null);
  } else {
    const text = await resp.text().catch(() => "");
    data = text ? { detail: text } : null;
  }

  if (!resp.ok) {
    throw new Error(extrairMensagemErro(data, `Erro HTTP ${resp.status}`));
  }
  return data;
}

// Wrapper para upload de arquivos via FormData
async function apiForm(path, formData, method = "POST") {
  let resp;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      method,
      body: formData
    });
  } catch (networkErr) {
    throw new Error(`Falha de rede ao enviar arquivo para ${path}: ${networkErr.message || "sem conexão"}`);
  }

  const contentType = resp.headers.get("content-type") || "";
  let data = null;
  if (contentType.includes("application/json")) {
    data = await resp.json().catch(() => null);
  } else {
    const text = await resp.text().catch(() => "");
    data = text ? { detail: text } : null;
  }

  if (!resp.ok) {
    throw new Error(extrairMensagemErro(data, `Erro HTTP ${resp.status}`));
  }
  return data;
}

// Lê cache local de bootstrap para exibição imediata
function lerCacheBootstrap() {
  try {
    const raw = localStorage.getItem(CACHE_BOOTSTRAP_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    return parsed;
  } catch {
    return null;
  }
}

// Salva snapshot leve no localStorage
function salvarCacheBootstrap(payload) {
  try {
    localStorage.setItem(CACHE_BOOTSTRAP_KEY, JSON.stringify({
      ts: Date.now(),
      materiais: payload.materiais || [],
      fornecedores: payload.fornecedores || [],
      vinculos: payload.vinculos || [],
      cotacoes: payload.cotacoes || [],
      comparativo: payload.comparativo || []
    }));
  } catch {
    // Ignora quota excedida
  }
}

// Marca todas as views como sujas para re-renderização
function marcarTodasSujas() {
  state.sujas.catalogo = true;
  state.sujas.gestaoMateriais = true;
  state.sujas.gestaoFornecedores = true;
  state.sujas.vinculos = true;
  state.sujas.historicoCotacoes = true;
  state.sujas.comparativo = true;
  state.sujas.selects = true;
}

// Reconstrói índices em memória para buscas e resumos de preços rápidos
function reconstruirIndices() {
  const matMap = new Map();
  const fornMap = new Map();
  const itensPorMat = new Map();
  const resumoPreco = new Map();
  const categoriasSet = new Set();
  const fabMatSet = new Set();

  for (const m of state.materiais) {
    if (m && m.id !== undefined && m.id !== null) {
      matMap.set(Number(m.id), m);
    }
    const cat = String(m.categoria || m.grupo_tecnico || "").trim();
    if (cat) categoriasSet.add(cat);
    const fabMat = String(m.material_fabricacao || "").trim();
    if (fabMat) fabMatSet.add(fabMat);
  }

  for (const f of state.fornecedores) {
    if (f && f.id !== undefined && f.id !== null) {
      fornMap.set(Number(f.id), f);
    }
  }

  for (const item of state.comparativoItens) {
    const matId = Number(item.material_id);
    if (!Number.isFinite(matId) || matId <= 0) continue;

    if (!itensPorMat.has(matId)) {
      itensPorMat.set(matId, []);
    }
    itensPorMat.get(matId).push(item);

    const precoUnit = Number(item.valor_unitario ?? item.preco_unitario ?? 0);
    if (Number.isFinite(precoUnit) && precoUnit > 0) {
      const atual = resumoPreco.get(matId);
      const fornNome = item.fornecedor_nome ||
        (item.fornecedor_id ? (fornMap.get(Number(item.fornecedor_id))?.razao_social || fornMap.get(Number(item.fornecedor_id))?.nome) : "") ||
        "—";

      if (!atual || precoUnit < atual.menorPreco) {
        resumoPreco.set(matId, {
          menorPreco: precoUnit,
          melhorFornecedor: fornNome,
          qtdCotacoes: (atual?.qtdCotacoes || 0) + 1
        });
      } else {
        atual.qtdCotacoes += 1;
      }
    }
  }

  state.indices.materiaisPorId = matMap;
  state.indices.fornecedoresPorId = fornMap;
  state.indices.itensPorMaterialId = itensPorMat;
  state.indices.resumoPrecoPorMaterialId = resumoPreco;
  state.indices.categorias = Array.from(categoriasSet).sort((a, b) => a.localeCompare(b, "pt-BR"));
  state.indices.materiaisFabricacao = Array.from(fabMatSet).sort((a, b) => a.localeCompare(b, "pt-BR"));
}

// ============================================================================
// CARREGAMENTO DE DADOS E BOOTSTRAP
// ============================================================================
function aplicarPayloadEstado(payload) {
  state.materiais = Array.isArray(payload.materiais) ? payload.materiais : [];
  state.fornecedores = Array.isArray(payload.fornecedores) ? payload.fornecedores : [];
  state.vinculos = Array.isArray(payload.vinculos) ? payload.vinculos : [];
  state.cotacoes = Array.isArray(payload.cotacoes) ? payload.cotacoes : [];
  state.comparativoItens = Array.isArray(payload.comparativo) ? payload.comparativo : [];
  reconstruirIndices();
  marcarTodasSujas();
  atualizarKpis();
  renderizarViewAtiva();
}

async function carregarTudo(silencioso = false) {
  if (!silencioso) {
    const cache = lerCacheBootstrap();
    if (cache && (cache.materiais?.length || cache.cotacoes?.length)) {
      aplicarPayloadEstado(cache);
    }
  }

  try {
    const data = await apiJson("/bootstrap");
    if (data && typeof data === "object") {
      salvarCacheBootstrap(data);
      aplicarPayloadEstado(data);
    }
  } catch (err) {
    try {
      const [mats, forns, vincs, cots, comp] = await Promise.all([
        apiJson("/materiais").catch(() => []),
        apiJson("/fornecedores").catch(() => []),
        apiJson("/vinculos").catch(() => []),
        apiJson("/cotacoes").catch(() => []),
        apiJson("/comparativo").catch(() => [])
      ]);
      const fallback = { materiais: mats, fornecedores: forns, vinculos: vincs, cotacoes: cots, comparativo: comp };
      salvarCacheBootstrap(fallback);
      aplicarPayloadEstado(fallback);
    } catch (e2) {
      if (!silencioso) {
        showToast(extrairMensagemErro(e2, "Erro ao carregar dados do servidor."), "error");
      }
    }
  }
}

// ============================================================================
// ATUALIZAÇÃO DE KPIS E SELECTS
// ============================================================================
function atualizarKpis() {
  const totalMat = state.materiais.length;
  const totalForn = state.fornecedores.length;
  const totalCot = state.cotacoes.length;
  const totalVinc = state.vinculos.length;
  const validados = state.materiais.filter(m => String(m.status || "").toLowerCase() === "validado").length;
  const emRevisao = totalMat - validados;

  const setTxt = (id, val) => {
    const el = $(id);
    if (el) el.textContent = String(val);
  };

  setTxt("#kpi-mat", totalMat);
  setTxt("#kpi-forn", totalForn);
  setTxt("#kpi-cot", totalCot);
  setTxt("#kpi-ax", totalVinc);

  setTxt("#kpi-c-mat", totalMat);
  setTxt("#kpi-c-val", validados);
  setTxt("#kpi-c-rev", emRevisao);
  setTxt("#kpi-c-forn", totalForn);
  setTxt("#kpi-c-vinc", totalVinc);
}

function preencherSelectsGlobais() {
  if (!state.sujas.selects) return;
  state.sujas.selects = false;

  const selCat = $("#filtro-categoria");
  if (selCat) {
    const atual = selCat.value;
    selCat.innerHTML = `<option value="">Todas as categorias</option>` +
      state.indices.categorias.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
    selCat.value = atual;
  }

  const selMatFab = $("#filtro-material");
  if (selMatFab) {
    const atual = selMatFab.value;
    selMatFab.innerHTML = `<option value="">Todos os materiais</option>` +
      state.indices.materiaisFabricacao.map(f => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join("");
    selMatFab.value = atual;
  }

  const opcoesMateriais = `<option value="">Selecione um material...</option>` +
    state.materiais.map(m => {
      const label = `${m.codigo ? `[${m.codigo}] ` : ""}${m.nome || m.descricao || ""}`;
      return `<option value="${m.id}">${escapeHtml(label)}</option>`;
    }).join("");

  const opcoesFornecedores = `<option value="">Selecione um fornecedor...</option>` +
    state.fornecedores.map(f => {
      const label = f.razao_social || f.nome || f.nome_fantasia || `Fornecedor #${f.id}`;
      return `<option value="${f.id}">${escapeHtml(label)}</option>`;
    }).join("");

  ["#vinc-mat-select", "#cot-item-mat"].forEach(sel => {
    const el = $(sel);
    if (el) {
      const prev = el.value;
      el.innerHTML = opcoesMateriais;
      if (prev) el.value = prev;
    }
  });

  ["#vinc-forn-select", "#cot-man-forn-select"].forEach(sel => {
    const el = $(sel);
    if (el) {
      const prev = el.value;
      el.innerHTML = opcoesFornecedores;
      if (prev) el.value = prev;
    }
  });

  const vincTipo = $("#vinc-tipo-select");
  if (vincTipo && !vincTipo.options.length) {
    vincTipo.innerHTML = TIPOS_RELACAO_VINCULO.map(t => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join("");
  }

  const novoStatus = $("#novo-mat-status");
  if (novoStatus && !novoStatus.options.length) {
    novoStatus.innerHTML = STATUS_OPCOES.map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
  }

  const popularDatalistOuSelect = (selId, lista, placeholder = "—") => {
    const el = $(selId);
    if (!el) return;
    el.innerHTML = `<option value="">${placeholder}</option>` +
      lista.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join("");
  };

  popularDatalistOuSelect("#novo-mat-cat", state.indices.categorias, "Selecione ou deixe automático");
  popularDatalistOuSelect("#novo-mat-fab", ["PVC", "PEAD", "Ferro Fundido", "Aço Carbono", "Aço Inox", "Bronze", "Latão", "PP"], "Selecione...");
  popularDatalistOuSelect("#novo-mat-conex", ["JEI", "JGS", "Flangeado", "Roscável", "Soldável", "Ponta e Bolsa", "PB"], "Selecione...");
  popularDatalistOuSelect("#novo-mat-ac", ["Manual", "Volante", "Alavanca", "Atuador Elétrico", "Pneumático", "Automático"], "Selecione...");
  popularDatalistOuSelect("#novo-mat-aplic", ["Água", "Esgoto", "Drenagem", "Incêndio", "Industrial"], "Selecione...");
}

// ============================================================================
// NAVEGAÇÃO ENTRE VIEWS E SUB-ABAS
// ============================================================================
function trocarView(viewName) {
  state.viewAtual = viewName;
  $$(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === viewName));
  $$(".view").forEach(v => v.classList.remove("active"));

  const alvo = $(`#view-${viewName}`);
  if (alvo) {
    alvo.classList.add("active");
  } else {
    const ph = $("#view-placeholder");
    if (ph) {
      ph.classList.add("active");
      const tit = $("#placeholder-titulo");
      if (tit) tit.textContent = "Módulo em desenvolvimento";
    }
  }
  renderizarViewAtiva();
}

function renderizarViewAtiva() {
  preencherSelectsGlobais();
  if (state.viewAtual === "catalogo") {
    renderCatalogo();
  } else if (state.viewAtual === "cadastros") {
    renderGestaoMateriais();
    renderGestaoFornecedores();
    renderVinculos();
  } else if (state.viewAtual === "cotacoes") {
    renderHistoricoCotacoes();
  }
}

// ============================================================================
// 1. PESQUISA & CATÁLOGO TÉCNICO
// ============================================================================
function filtrarMateriaisCatalogo() {
  const termo = String($("#filtro-busca")?.value || "").trim().toLowerCase();
  const cat = String($("#filtro-categoria")?.value || "").trim();
  const matFab = String($("#filtro-material")?.value || "").trim();
  const status = String($("#filtro-status")?.value || "").trim();
  const ordem = String($("#filtro-ordem")?.value || "codigo");

  let lista = state.materiais.filter(m => {
    if (cat && String(m.categoria || m.grupo_tecnico || "").trim() !== cat) return false;
    if (matFab && String(m.material_fabricacao || "").trim() !== matFab) return false;
    if (status && String(m.status || "").trim() !== status) return false;
    if (termo) {
      const blob = [
        m.codigo, m.nome, m.descricao, m.categoria, m.dn, m.pn, m.de,
        m.fabricante, m.modelo, m.material_fabricacao, m.aplicacao, m.especificacao
      ].join(" ").toLowerCase();
      if (!blob.includes(termo)) return false;
    }
    return true;
  });

  lista.sort((a, b) => {
    if (ordem === "descricao_asc") {
      return String(a.nome || a.descricao || "").localeCompare(String(b.nome || b.descricao || ""), "pt-BR");
    }
    if (ordem === "descricao_desc") {
      return String(b.nome || b.descricao || "").localeCompare(String(a.nome || a.descricao || ""), "pt-BR");
    }
    if (ordem === "categoria") {
      return String(a.categoria || "").localeCompare(String(b.categoria || ""), "pt-BR");
    }
    if (ordem === "dn") {
      return (parseFloat(a.dn) || 999999) - (parseFloat(b.dn) || 999999);
    }
    if (ordem === "recentes") {
      return (Number(b.id) || 0) - (Number(a.id) || 0);
    }
    const ca = String(a.codigo || "");
    const cb = String(b.codigo || "");
    const na = parseFloat(ca);
    const nb = parseFloat(cb);
    if (!Number.isNaN(na) && !Number.isNaN(nb)) return na - nb;
    return ca.localeCompare(cb, "pt-BR");
  });

  return lista;
}

function renderCatalogo() {
  const filtrados = filtrarMateriaisCatalogo();
  const tam = Number($("#filtro-tamanho")?.value || 50) || 50;
  state.itensPorPagina = tam;

  const totalItens = filtrados.length;
  const totalPaginas = Math.max(1, Math.ceil(totalItens / tam));
  if (state.paginaAtual > totalPaginas) state.paginaAtual = totalPaginas;
  if (state.paginaAtual < 1) state.paginaAtual = 1;

  const inicio = (state.paginaAtual - 1) * tam;
  const fim = Math.min(inicio + tam, totalItens);
  const paginaItens = filtrados.slice(inicio, fim);

  const contador = $("#contador-resultados");
  if (contador) {
    contador.textContent = totalItens
      ? `Exibindo ${inicio + 1}–${fim} de ${totalItens} materiais`
      : "Nenhum material encontrado com os filtros atuais";
  }

  const infoPag = $("#info-pagina");
  if (infoPag) infoPag.textContent = `Página ${state.paginaAtual} de ${totalPaginas}`;
  if ($("#btn-pag-ant")) $("#btn-pag-ant").disabled = state.paginaAtual <= 1;
  if ($("#btn-pag-prox")) $("#btn-pag-prox").disabled = state.paginaAtual >= totalPaginas;

  const cardsEl = $("#lista-cards");
  const tabelaWrap = $("#lista-tabela");
  const tbodyEl = $("#tabela-tbody");

  if (state.modoVisualizacao === "cards") {
    cardsEl?.classList.remove("hidden");
    tabelaWrap?.classList.add("hidden");
    if (cardsEl) {
      if (!paginaItens.length) {
        cardsEl.innerHTML = `<div class="empty-state span-2">Nenhum material cadastrado ou correspondente ao filtro.</div>`;
      } else {
        cardsEl.innerHTML = paginaItens.map(m => {
          const resumo = state.indices.resumoPrecoPorMaterialId.get(Number(m.id));
          const isSel = Number(state.materialSelecionado) === Number(m.id);
          const statusCls = String(m.status || "").toLowerCase() === "validado" ? "validado" : "";
          return `
            <article class="mat-card ${isSel ? "selected" : ""}" data-mat-id="${m.id}">
              <div>
                <div class="mat-card-top">
                  <span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span>
                  <span class="status-badge ${statusCls}">${escapeHtml(m.status || "Em revisão")}</span>
                </div>
                <div class="mat-card-title">${escapeHtml(m.nome || m.descricao || "")}</div>
                <div class="mat-card-meta">${escapeHtml(m.categoria || "Sem categoria")}${m.aplicacao ? ` • ${escapeHtml(m.aplicacao)}` : ""}</div>
              </div>
              <div class="mat-card-footer">
                <div>
                  <span class="muted-text" style="font-size:0.74rem;display:block;">Menor Preço (${escapeHtml(m.unidade || "UN")})</span>
                  <span class="price-tag">${resumo ? fmtMoeda(resumo.menorPreco) : "Não cotado"}</span>
                </div>
                <div style="text-align:right;">
                  <span class="muted-text" style="font-size:0.74rem;display:block;">${escapeHtml(resumo?.melhorFornecedor || "—")}</span>
                  <span class="muted-text" style="font-size:0.74rem;">${resumo?.qtdCotacoes || 0} cotação(ões)</span>
                </div>
              </div>
            </article>
          `;
        }).join("");
      }
    }
  } else {
    cardsEl?.classList.add("hidden");
    tabelaWrap?.classList.remove("hidden");
    if (tbodyEl) {
      if (!paginaItens.length) {
        tbodyEl.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum material encontrado.</td></tr>`;
      } else {
        tbodyEl.innerHTML = paginaItens.map(m => {
          const resumo = state.indices.resumoPrecoPorMaterialId.get(Number(m.id));
          const isSel = Number(state.materialSelecionado) === Number(m.id);
          return `
            <tr class="${isSel ? "selected" : ""}" data-mat-id="${m.id}">
              <td><strong>${escapeHtml(m.codigo || `#${m.id}`)}</strong></td>
              <td>${escapeHtml(m.nome || m.descricao || "")}</td>
              <td>${escapeHtml(m.material_fabricacao || m.categoria || "—")}</td>
              <td class="price-tag">${resumo ? fmtMoeda(resumo.menorPreco) : "Não cotado"}</td>
              <td>${escapeHtml(resumo?.melhorFornecedor || "—")}</td>
              <td>${resumo?.qtdCotacoes || 0}</td>
              <td>${escapeHtml(m.status || "Em revisão")}</td>
            </tr>
          `;
        }).join("");
      }
    }
  }

  renderDetalheMaterial();
}

function renderDetalheMaterial() {
  const painel = $("#painel-detalhe");
  if (!painel) return;
  const mat = state.indices.materiaisPorId.get(Number(state.materialSelecionado));
  if (!mat) {
    painel.innerHTML = `<div class="empty-state">Selecione um material na lista ao lado para ver os detalhes.</div>`;
    return;
  }

  const resumo = state.indices.resumoPrecoPorMaterialId.get(Number(mat.id));
  const cotsItem = state.indices.itensPorMaterialId.get(Number(mat.id)) || [];

  painel.innerHTML = `
    <div class="detalhe-header">
      <div>
        <span class="code-tag">${escapeHtml(mat.codigo || `#${mat.id}`)}</span>
        <h3>${escapeHtml(mat.nome || mat.descricao || "")}</h3>
        <p class="muted-text">${escapeHtml(mat.descricao_tecnica || mat.especificacao || mat.descricao || "")}</p>
      </div>
      <span class="status-badge ${String(mat.status || "").toLowerCase() === "validado" ? "validado" : ""}">${escapeHtml(mat.status || "Em revisão")}</span>
    </div>

    <div class="detalhe-specs">
      <div><strong>Código:</strong> ${escapeHtml(mat.codigo || "—")}</div>
      <div><strong>Unidade:</strong> ${escapeHtml(mat.unidade || "UN")}</div>
      <div><strong>Categoria:</strong> ${escapeHtml(mat.categoria || "—")}</div>
      <div><strong>Aplicação:</strong> ${escapeHtml(mat.aplicacao || "—")}</div>
      <div><strong>DN / PN / DE:</strong> ${escapeHtml([mat.dn && `DN ${mat.dn}`, mat.pn && `PN ${mat.pn}`, mat.de && `DE ${mat.de}`].filter(Boolean).join(" • ") || "—")}</div>
      <div><strong>Fabricante:</strong> ${escapeHtml(mat.fabricante || "—")}</div>
    </div>

    <div class="detalhe-preco">
      <div>
        <span>Menor Preço</span>
        <strong class="price-tag">${resumo ? fmtMoeda(resumo.menorPreco) : "Sem cotação"}</strong>
      </div>
      <div>
        <span>Melhor Fornecedor</span>
        <strong>${escapeHtml(resumo?.melhorFornecedor || "—")}</strong>
      </div>
    </div>

    <div class="detalhe-cots">
      <h4>Histórico de Cotações (${cotsItem.length})</h4>
      ${cotsItem.length ? `
        <ul>
          ${cotsItem.map(c => `
            <li class="card" style="padding:0.55rem 0.7rem;">
              <div style="display:flex;justify-content:space-between;gap:0.5rem;">
                <strong>${escapeHtml(c.fornecedor_nome || "Fornecedor")}</strong>
                <span class="price-tag">${fmtMoeda(c.valor_unitario ?? c.preco_unitario)}</span>
              </div>
              <div class="muted-text" style="font-size:0.76rem;">
                Cotação ${escapeHtml(c.cotacao_numero || `#${c.cotacao_id}`)} • Qtd: ${c.quantidade || 1} ${escapeHtml(c.unidade || "UN")} • Data: ${escapeHtml(c.data_emissao || "—")}
              </div>
            </li>
          `).join("")}
        </ul>
      ` : `<p class="muted-text">Nenhuma cotação registrada para este material.</p>`}
    </div>
  `;
}

// ============================================================================
// 2. GESTÃO DE MATERIAIS, FORNECEDORES & VÍNCULOS
// ============================================================================
function renderGestaoMateriais() {
  const listaEl = $("#lista-gestao-mat");
  if (!listaEl) return;

  const busca = String($("#busca-gestao-mat")?.value || "").trim().toLowerCase();
  const st = String($("#filtro-status-gestao-mat")?.value || "").trim();

  const filtrados = state.materiais.filter(m => {
    if (st && String(m.status || "").trim() !== st) return false;
    if (busca) {
      const blob = `${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${m.dn || ""} ${m.material_fabricacao || ""}`.toLowerCase();
      if (!blob.includes(busca)) return false;
    }
    return true;
  }).slice(0, 120);

  if (!filtrados.length) {
    listaEl.innerHTML = `<div class="empty-state span-2">Nenhum material encontrado.</div>`;
    return;
  }

  listaEl.innerHTML = filtrados.map(m => `
    <article class="mat-card" data-edit-mat-id="${m.id}">
      <div class="mat-card-top">
        <span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span>
        <span class="status-badge">${escapeHtml(m.status || "Em revisão")}</span>
      </div>
      <div class="mat-card-title">${escapeHtml(m.nome || m.descricao || "")}</div>
      <div class="mat-card-meta">${escapeHtml(m.categoria || "Sem categoria")} • ${escapeHtml(m.unidade || "UN")}</div>
    </article>
  `).join("");
}

function abrirEdicaoMaterial(matId) {
  const container = $("#form-edicao-mat-container");
  const m = state.indices.materiaisPorId.get(Number(matId));
  if (!container || !m) return;

  container.innerHTML = `
    <h3>Editar Material #${m.id}</h3>
    <form id="form-editar-material" class="form-grid" data-mat-id="${m.id}">
      <label class="span-2">Descrição / Nome * <input type="text" name="nome" value="${escapeHtml(m.nome || m.descricao || "")}" required /></label>
      <label>Código CAJ <input type="text" name="codigo" value="${escapeHtml(m.codigo || "")}" /></label>
      <label>Unidade <input type="text" name="unidade" value="${escapeHtml(m.unidade || "UN")}" /></label>
      <label>Categoria <input type="text" name="categoria" value="${escapeHtml(m.categoria || "")}" /></label>
      <label>Status
        <select name="status">
          ${STATUS_OPCOES.map(s => `<option value="${escapeHtml(s)}" ${m.status === s ? "selected" : ""}>${escapeHtml(s)}</option>`).join("")}
        </select>
      </label>
      <label>DN <input type="text" name="dn" value="${escapeHtml(m.dn || "")}" /></label>
      <label>PN <input type="text" name="pn" value="${escapeHtml(m.pn || "")}" /></label>
      <label>Material de fabricação <input type="text" name="material_fabricacao" value="${escapeHtml(m.material_fabricacao || "")}" /></label>
      <label>Aplicação <input type="text" name="aplicacao" value="${escapeHtml(m.aplicacao || "")}" /></label>
      <label>Fabricante <input type="text" name="fabricante" value="${escapeHtml(m.fabricante || "")}" /></label>
      <label>Modelo <input type="text" name="modelo" value="${escapeHtml(m.modelo || "")}" /></label>
      <label class="span-2">Descrição técnica <textarea name="descricao_tecnica" rows="3">${escapeHtml(m.descricao_tecnica || "")}</textarea></label>
      <button type="submit" class="btn-primary">💾 Salvar Alterações</button>
      <button type="button" class="btn-danger" id="btn-excluir-mat-edicao" data-mat-id="${m.id}">🗑️ Excluir Material</button>
    </form>
  `;
}

function renderGestaoFornecedores() {
  const listaEl = $("#lista-gestao-forn");
  if (!listaEl) return;

  const busca = String($("#busca-gestao-forn")?.value || "").trim().toLowerCase();
  const filtrados = state.fornecedores.filter(f => {
    if (!busca) return true;
    const blob = `${f.razao_social || ""} ${f.nome || ""} ${f.nome_fantasia || ""} ${f.cnpj || ""} ${f.contato || ""} ${f.email || ""}`.toLowerCase();
    return blob.includes(busca);
  });

  if (!filtrados.length) {
    listaEl.innerHTML = `<div class="empty-state span-2">Nenhum fornecedor cadastrado.</div>`;
    return;
  }

  listaEl.innerHTML = filtrados.map(f => `
    <article class="mat-card" data-edit-forn-id="${f.id}">
      <div class="mat-card-top">
        <span class="code-tag">#${f.id}</span>
        <span class="muted-text">${escapeHtml(f.cnpj || "Sem CNPJ")}</span>
      </div>
      <div class="mat-card-title">${escapeHtml(f.razao_social || f.nome || "")}</div>
      <div class="mat-card-meta">${escapeHtml([f.contato, f.telefone, f.email].filter(Boolean).join(" • ") || "Sem contato cadastrado")}</div>
    </article>
  `).join("");
}

function abrirEdicaoFornecedor(fornId) {
  const container = $("#form-edicao-forn-container");
  const f = state.indices.fornecedoresPorId.get(Number(fornId));
  if (!container || !f) return;

  container.innerHTML = `
    <h3>Editar Fornecedor #${f.id}</h3>
    <form id="form-editar-fornecedor" class="form-grid" data-forn-id="${f.id}">
      <label class="span-2">Razão Social * <input type="text" name="razao_social" value="${escapeHtml(f.razao_social || f.nome || "")}" required /></label>
      <label>Nome Fantasia <input type="text" name="nome_fantasia" value="${escapeHtml(f.nome_fantasia || "")}" /></label>
      <label>CNPJ <input type="text" name="cnpj" value="${escapeHtml(f.cnpj || "")}" /></label>
      <label>Contato <input type="text" name="contato" value="${escapeHtml(f.contato || "")}" /></label>
      <label>Telefone <input type="text" name="telefone" value="${escapeHtml(f.telefone || "")}" /></label>
      <label>E-mail <input type="email" name="email" value="${escapeHtml(f.email || "")}" /></label>
      <label>Site <input type="text" name="site" value="${escapeHtml(f.site || "")}" /></label>
      <label class="span-2">Observações <textarea name="observacoes" rows="3">${escapeHtml(f.observacoes || "")}</textarea></label>
      <button type="submit" class="btn-primary">💾 Salvar Fornecedor</button>
      <button type="button" class="btn-danger" id="btn-excluir-forn-edicao" data-forn-id="${f.id}">🗑️ Excluir Fornecedor</button>
    </form>
  `;
}

function renderVinculos() {
  const tbody = $("#tabela-vinculos-tbody");
  if (!tbody) return;
  if (!state.vinculos.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text">Nenhum vínculo cadastrado.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.vinculos.map(v => `
    <tr>
      <td>${escapeHtml(v.material_nome || `#${v.material_id}`)}</td>
      <td>${escapeHtml(v.fornecedor_nome || `#${v.fornecedor_id}`)}</td>
      <td>${escapeHtml(v.tipo_relacao || "Fornecedor")}</td>
      <td>${escapeHtml(v.fabricante_ofertado || "—")}</td>
      <td>
        ${escapeHtml(v.data_interacao || "—")}
        <button type="button" class="btn-link-danger" data-del-vinc-id="${v.id}" title="Remover vínculo">✕</button>
      </td>
    </tr>
  `).join("");
}

// ============================================================================
// 3. COTAÇÕES MANUAIS, IMPORTAÇÃO DE PDF/PLANILHA E HISTÓRICO
// ============================================================================
function renderRascunhoCotacaoManual() {
  const tbody = $("#cot-draft-tbody");
  const totalEl = $("#cot-draft-total");
  if (!tbody) return;

  if (!state.rascunhoCotacao.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum item adicionado ainda.</td></tr>`;
    if (totalEl) totalEl.textContent = "Total da Cotação: R$ 0,00";
    return;
  }

  let soma = 0;
  tbody.innerHTML = state.rascunhoCotacao.map((it, idx) => {
    const sub = Number(it.quantidade || 1) * Number(it.valor_unitario || 0);
    soma += sub;
    return `
      <tr>
        <td>${escapeHtml(it.descricao)}</td>
        <td>${it.quantidade}</td>
        <td>${escapeHtml(it.unidade)}</td>
        <td>${fmtMoeda(it.valor_unitario)}</td>
        <td><strong>${fmtMoeda(sub)}</strong></td>
        <td>${escapeHtml(it.prazo_entrega || "—")}</td>
        <td><button type="button" class="btn-link-danger" data-rm-draft-idx="${idx}">Remover</button></td>
      </tr>
    `;
  }).join("");

  if (totalEl) {
    totalEl.textContent = `Total da Cotação: ${soma.toLocaleString("pt-BR", { style: "currency", currency: "BRL" })}`;
  }
}

function abrirPainelPreviewCotacao(preview) {
  state.pdfPreview = preview;
  const panel = $("#pdf-preview-panel");
  if (!panel) return;
  panel.classList.remove("hidden");

  const cab = preview.cabecalho || {};
  const itens = preview.itens || [];

  const sumEl = $("#pdf-preview-summary");
  if (sumEl) {
    sumEl.textContent = `${itens.length} item(ns) detectado(s) em "${preview.nome_arquivo || "arquivo"}" — revise os valores antes de confirmar.`;
  }

  const metaEl = $("#pdf-preview-meta");
  if (metaEl) {
    metaEl.innerHTML = `
      <span><strong>Fornecedor:</strong> ${escapeHtml(cab.fornecedor || "Não identificado")}</span>
      <span><strong>Processo/Nº:</strong> ${escapeHtml(cab.numero || "Automático")}</span>
      <span><strong>Data:</strong> ${escapeHtml(cab.data_emissao || "Hoje")}</span>
      <span><strong>Frete:</strong> ${escapeHtml(cab.frete || "A confirmar")}</span>
      <span><strong>Total Estimado:</strong> ${fmtMoeda(preview.valor_total_estimado)}</span>
    `;
  }

  const rowsEl = $("#pdf-preview-rows");
  if (rowsEl) {
    rowsEl.innerHTML = itens.map((it, idx) => `
      <tr data-preview-idx="${idx}">
        <td><input type="text" data-field="tag" value="${escapeHtml(it.tag || "")}" placeholder="Cód/Tag" /></td>
        <td><textarea class="desc" data-field="descricao">${escapeHtml(it.descricao || "")}</textarea></td>
        <td><input type="number" step="0.01" data-field="quantidade" value="${Number(it.quantidade || 1)}" /></td>
        <td><input type="text" data-field="unidade" value="${escapeHtml(it.unidade || "UN")}" /></td>
        <td><input type="number" step="0.0001" class="price" data-field="valor_unitario" value="${Number(it.valor_unitario || 0)}" /></td>
        <td><input type="number" step="0.01" class="price" data-field="valor_total" value="${Number(it.valor_total || 0)}" /></td>
        <td><input type="text" data-field="prazo_entrega" value="${escapeHtml(it.prazo_entrega || "")}" /></td>
        <td><input type="text" data-field="fabricante" value="${escapeHtml(it.fabricante || "")}" /></td>
        <td><span class="pdf-confidence ${it.alerta ? "baixo" : "alto"}">${it.alerta ? "Revisar" : "OK"}</span></td>
        <td><input type="checkbox" data-field="incluir" checked /></td>
      </tr>
    `).join("");
  }

  const warnEl = $("#pdf-preview-warnings");
  if (warnEl) {
    warnEl.textContent = (preview.avisos || []).join(" • ");
  }
}

function lerPlanilhaCotacaoLocal(file, abaNome, cabecalhoPadrao) {
  return new Promise((resolve, reject) => {
    if (typeof XLSX === "undefined") {
      reject(new Error("Biblioteca XLSX não carregada no navegador."));
      return;
    }
    const reader = new FileReader();
    reader.onload = (ev) => {
      try {
        const wb = XLSX.read(ev.target.result, { type: "array" });
        const sheetName = (abaNome && wb.SheetNames.includes(abaNome)) ? abaNome : wb.SheetNames[0];
        const sheet = wb.Sheets[sheetName];
        const matriz = XLSX.utils.sheet_to_json(sheet, { header: 1, defval: "" });

        // Detecta automaticamente a linha real de cabeçalho nas primeiras 15 linhas
        let headerRowIdx = 0;
        for (let r = 0; r < Math.min(matriz.length, 15); r++) {
          const linhaLow = (matriz[r] || []).map(c => String(c || "").trim().toLowerCase());
          const temDesc = linhaLow.some(c => /descri|material|produto|especifica/.test(c));
          const temPrecoOuQtd = linhaLow.some(c => /qtd|qtde|quant|unit|preco|preço|total|vlr/.test(c));
          if (temDesc && temPrecoOuQtd) {
            headerRowIdx = r;
            break;
          }
        }

        const headers = (matriz[headerRowIdx] || []).map((h, i) => String(h || `col_${i}`).trim());
        const itens = [];

        for (let r = headerRowIdx + 1; r < matriz.length; r++) {
          const rowArr = matriz[r] || [];
          if (!rowArr.some(c => String(c ?? "").trim() !== "")) continue;

          const obj = {};
          headers.forEach((h, i) => {
            obj[h] = rowArr[i] ?? "";
          });

          const keys = Object.keys(obj);
          const getVal = (regex) => {
            const k = keys.find(key => regex.test(key.trim().toLowerCase()));
            return k ? obj[k] : "";
          };

          const desc = String(getVal(/descri|material|produto|especifica|nome/) || "").trim();
          if (!desc || /^(total|subtotal)$/i.test(desc)) continue;

          const qtd = Number(String(getVal(/qtd|qtde|quant/) || "1").replace(",", ".")) || 1;
          const un = String(getVal(/^un|und|unid/) || "UN").trim() || "UN";
          const vUnit = Number(String(getVal(/unit|preco|preço|vlr/) || "0").replace(/[^\d,.-]/g, "").replace(",", ".")) || 0;
          const vTotRaw = Number(String(getVal(/total/) || "0").replace(/[^\d,.-]/g, "").replace(",", ".")) || 0;
          const vTot = vTotRaw > 0 ? vTotRaw : round2(qtd * vUnit);

          const rawCod = getVal(/c[oó]d|caj|tag|sku|ref|item/) || (headers.length > 1 && !/descri/i.test(headers[0]) ? rowArr[0] : "");
          const codLimpo = String(rawCod ?? "").trim().replace(/\.0$/, "");

          itens.push({
            descricao: desc,
            quantidade: qtd,
            unidade: un,
            valor_unitario: vUnit,
            valor_total: vTot,
            prazo_entrega: String(getVal(/prazo|entr/) || "").trim(),
            fabricante: String(getVal(/fab|marca/) || "").trim(),
            tag: codLimpo,
            alerta: !desc || (vUnit <= 0 && vTot <= 0)
          });
        }

        const totalEst = itens.reduce((acc, it) => acc + (Number(it.valor_total) || 0), 0);
        resolve({
          nome_arquivo: file.name,
          hash_arquivo: `${file.name}_${file.size}_${file.lastModified}`,
          cabecalho: cabecalhoPadrao,
          itens,
          valor_total_estimado: totalEst,
          avisos: itens.length ? [] : ["Nenhuma linha válida identificada na planilha."]
        });
      } catch (err) {
        reject(err);
      }
    };
    reader.onerror = () => reject(new Error("Não foi possível ler o arquivo selecionado."));
    reader.readAsArrayBuffer(file);
  });
}

function round2(n) {
  return Math.round((Number(n) || 0) * 100) / 100;
}

function renderHistoricoCotacoes() {
  const listaEl = $("#lista-cotacoes");
  if (!listaEl) return;

  const busca = String($("#busca-cotacoes")?.value || "").trim().toLowerCase();
  const filtradas = state.cotacoes.filter(c => {
    if (!busca) return true;
    const blob = `${c.numero || ""} ${c.processo || ""} ${c.fornecedor_nome || ""} ${c.data_emissao || ""} ${c.frete || ""} ${c.observacoes || ""}`.toLowerCase();
    return blob.includes(busca);
  });

  if (!filtradas.length) {
    listaEl.innerHTML = `<div class="empty-state span-2">Nenhuma cotação registrada.</div>`;
    return;
  }

  listaEl.innerHTML = filtradas.map(c => {
    const isSel = Number(state.cotacaoSelecionada) === Number(c.id);
    return `
      <article class="mat-card ${isSel ? "selected" : ""}" data-cot-id="${c.id}">
        <div class="mat-card-top">
          <span class="code-tag">${escapeHtml(c.numero || c.processo || `#${c.id}`)}</span>
          <span class="status-badge">${escapeHtml(c.status || "Importada")}</span>
        </div>
        <div class="mat-card-title">${escapeHtml(c.fornecedor_nome || "Fornecedor não informado")}</div>
        <div class="mat-card-meta">Data: ${escapeHtml(c.data_emissao || "—")} • Frete: ${escapeHtml(c.frete || "A confirmar")}</div>
        <div class="mat-card-footer">
          <span class="muted-text">${c.qtd_itens || 0} item(ns)</span>
          <span class="price-tag">${fmtMoeda(c.valor_total)}</span>
        </div>
      </article>
    `;
  }).join("");
}

async function abrirDetalheCotacao(cotacaoId) {
  state.cotacaoSelecionada = cotacaoId;
  renderHistoricoCotacoes();
  const box = $("#detalhe-cotacao-container");
  if (!box) return;
  box.innerHTML = `<p class="muted-text">Carregando itens da cotação...</p>`;

  try {
    const res = await apiJson(`/cotacoes/${cotacaoId}`);
    const cot = res.cotacao || {};
    const itens = res.itens || [];
    box.innerHTML = `
      <div class="detalhe-header">
        <div>
          <span class="code-tag">${escapeHtml(cot.numero || `#${cotacaoId}`)}</span>
          <h3>${escapeHtml(cot.fornecedor_nome || "Fornecedor")}</h3>
          <p class="muted-text">Data: ${escapeHtml(cot.data_emissao || "—")} • Frete: ${escapeHtml(cot.frete || "—")}</p>
        </div>
        <button type="button" class="btn-danger" id="btn-excluir-cotacao" data-cot-id="${cotacaoId}">🗑️ Excluir</button>
      </div>
      <div class="detalhe-preco">
        <div><span>Total da Cotação</span><strong class="price-tag">${fmtMoeda(cot.valor_total)}</strong></div>
        <div><span>Itens</span><strong>${itens.length}</strong></div>
      </div>
      <div class="detalhe-cots">
        <h4>Itens Lançados</h4>
        <ul>
          ${itens.map(it => `
            <li class="card" style="padding:0.55rem 0.7rem;">
              <strong>${escapeHtml(it.descricao)}</strong>
              <div class="muted-text" style="font-size:0.78rem;">
                Qtd: ${it.quantidade} ${escapeHtml(it.unidade || "UN")} × ${fmtMoeda(it.valor_unitario)} = <strong>${fmtMoeda(it.valor_total)}</strong>
              </div>
            </li>
          `).join("")}
        </ul>
      </div>
    `;
  } catch (err) {
    box.innerHTML = `<p class="muted-text">${escapeHtml(extrairMensagemErro(err))}</p>`;
  }
}

// ============================================================================
// EVENTOS DA INTERFACE
// ============================================================================
function bindEventos() {
  // Navegação principal
  $$(".nav-btn").forEach(btn => {
    btn.addEventListener("click", () => trocarView(btn.dataset.view));
  });

  // Alternância Cartões / Tabela
  $("#btn-modo-cards")?.addEventListener("click", () => {
    state.modoVisualizacao = "cards";
    $("#btn-modo-cards")?.classList.add("active");
    $("#btn-modo-tabela")?.classList.remove("active");
    renderCatalogo();
  });

  $("#btn-modo-tabela")?.addEventListener("click", () => {
    state.modoVisualizacao = "tabela";
    $("#btn-modo-tabela")?.classList.add("active");
    $("#btn-modo-cards")?.classList.remove("active");
    renderCatalogo();
  });

  // Filtros e paginação do catálogo
  ["#filtro-busca", "#filtro-categoria", "#filtro-material", "#filtro-status", "#filtro-ordem", "#filtro-tamanho"].forEach(sel => {
    const el = $(sel);
    if (!el) return;
    el.addEventListener(el.tagName === "INPUT" ? "input" : "change", () => {
      state.paginaAtual = 1;
      renderCatalogo();
    });
  });

  $("#btn-pag-ant")?.addEventListener("click", () => {
    if (state.paginaAtual > 1) {
      state.paginaAtual--;
      renderCatalogo();
    }
  });

  $("#btn-pag-prox")?.addEventListener("click", () => {
    state.paginaAtual++;
    renderCatalogo();
  });

  // Seleção de material no catálogo (cards e tabela)
  $("#lista-cards")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-mat-id]");
    if (!card) return;
    state.materialSelecionado = Number(card.dataset.matId);
    renderCatalogo();
  });

  $("#tabela-tbody")?.addEventListener("click", (e) => {
    const row = e.target.closest("[data-mat-id]");
    if (!row) return;
    state.materialSelecionado = Number(row.dataset.matId);
    renderCatalogo();
  });

  // Sub-abas de Cadastros
  $$("[data-subtab]").forEach(btn => {
    btn.addEventListener("click", () => {
      $$("[data-subtab]").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      $$(".subtab-panel").forEach(p => p.classList.remove("active", "hidden"));
      $$(".subtab-panel").forEach(p => {
        if (p.id === btn.dataset.subtab) p.classList.add("active");
        else p.classList.add("hidden");
      });
    });
  });

  $$("[data-matmode]").forEach(btn => {
    btn.addEventListener("click", () => {
      $$("[data-matmode]").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      ["edit", "new", "import"].forEach(m => {
        $(`#mat-mode-${m}`)?.classList.toggle("hidden", m !== btn.dataset.matmode);
      });
    });
  });

  $$("[data-fornmode]").forEach(btn => {
    btn.addEventListener("click", () => {
      $$("[data-fornmode]").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      ["dir", "new"].forEach(m => {
        $(`#forn-mode-${m}`)?.classList.toggle("hidden", m !== btn.dataset.fornmode);
      });
    });
  });

  $$("[data-cotmode]").forEach(btn => {
    btn.addEventListener("click", () => {
      $$("[data-cotmode]").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      ["manual", "import", "historico"].forEach(m => {
        $(`#cot-mode-${m}`)?.classList.toggle("hidden", m !== btn.dataset.cotmode);
      });
    });
  });

  // Botão Limpar Base de Itens (com confirmação dupla na própria tela)
  $("#btn-limpar-base-materiais")?.addEventListener("click", () => {
    $("#confirmar-limpar-base-box")?.classList.remove("hidden");
  });

  $("#btn-cancelar-limpar-base")?.addEventListener("click", () => {
    $("#confirmar-limpar-base-box")?.classList.add("hidden");
  });

  $("#btn-confirmar-limpar-base")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBotaoCarregando(btn, true, "Limpando base...");
    try {
      await apiJson("/materiais", { method: "DELETE" });
      $("#confirmar-limpar-base-box")?.classList.add("hidden");
      state.materialSelecionado = null;
      showToast("Base de materiais limpa com sucesso.", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err, "Erro ao limpar base de itens."), "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  // Atualizar Specs Pendentes
  $("#btn-preencher-specs")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBotaoCarregando(btn, true, "Analisando specs...");
    try {
      const res = await apiJson("/materiais/preencher-specs", { method: "POST" });
      showToast(`Especificações atualizadas em ${res?.atualizados ?? 0} material(is).`, "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  // Importar Base de Itens (.xlsx)
  $("#form-import-base")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = $("#arq-base-itens");
    const file = fileInput?.files?.[0];
    if (!file) {
      setFeedbackBox("#import-base-feedback", "Selecione uma planilha .xlsx antes de importar.", "error");
      showToast("Selecione uma planilha .xlsx.", "error");
      return;
    }

    const btn = $("#btn-submit-import-base");
    const fd = new FormData();
    fd.append("file", file);
    fd.append("aba", $("#nome-aba-base")?.value || "Base de itens");
    fd.append("nome_aba", $("#nome-aba-base")?.value || "Base de itens");
    fd.append("atualizar_existentes", $("#sobrescrever-base")?.checked ? "true" : "false");

    setBotaoCarregando(btn, true, "Importando base...");
    setFeedbackBox("#import-base-feedback", "Lendo planilha e gravando materiais...", "info", true);

    try {
      const res = await apiForm("/materiais/importar", fd);
      const msg = `Importação concluída: ${res?.inseridos ?? 0} inserido(s), ${res?.atualizados ?? 0} atualizado(s).`;
      setFeedbackBox("#import-base-feedback", msg, "success", false);
      showToast(msg, "success");
      if (fileInput) fileInput.value = "";
      await carregarTudo(true);
    } catch (err) {
      const msgErr = extrairMensagemErro(err, "Erro ao importar Base de itens.");
      setFeedbackBox("#import-base-feedback", msgErr, "error", false);
      showToast(msgErr, "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  // Cadastro, edição e exclusão de materiais
  $("#busca-gestao-mat")?.addEventListener("input", renderGestaoMateriais);
  $("#filtro-status-gestao-mat")?.addEventListener("change", renderGestaoMateriais);

  $("#lista-gestao-mat")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-edit-mat-id]");
    if (card) abrirEdicaoMaterial(Number(card.dataset.editMatId));
  });

  $("#form-novo-material")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    const payload = Object.fromEntries(fd.entries());
    try {
      await apiJson("/materiais", { method: "POST", body: JSON.stringify(payload) });
      form.reset();
      showToast("Material cadastrado com sucesso!", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  $("#form-edicao-mat-container")?.addEventListener("submit", async (e) => {
    if (e.target.id !== "form-editar-material") return;
    e.preventDefault();
    const matId = e.target.dataset.matId;
    const payload = Object.fromEntries(new FormData(e.target).entries());
    try {
      await apiJson(`/materiais/${matId}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Material atualizado!", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  $("#form-edicao-mat-container")?.addEventListener("click", async (e) => {
    const btn = e.target.closest("#btn-excluir-mat-edicao");
    if (!btn) return;
    try {
      await apiJson(`/materiais/${btn.dataset.matId}`, { method: "DELETE" });
      $("#form-edicao-mat-container").innerHTML = `<p class="muted-text">Material excluído.</p>`;
      showToast("Material excluído.", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  // Fornecedores
  $("#busca-gestao-forn")?.addEventListener("input", renderGestaoFornecedores);
  $("#lista-gestao-forn")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-edit-forn-id]");
    if (card) abrirEdicaoFornecedor(Number(card.dataset.editFornId));
  });

  $("#form-novo-fornecedor")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    try {
      await apiJson("/fornecedores", { method: "POST", body: JSON.stringify(payload) });
      form.reset();
      showToast("Fornecedor salvo com sucesso!", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  $("#form-edicao-forn-container")?.addEventListener("submit", async (e) => {
    if (e.target.id !== "form-editar-fornecedor") return;
    e.preventDefault();
    const fornId = e.target.dataset.fornId;
    const payload = Object.fromEntries(new FormData(e.target).entries());
    try {
      await apiJson(`/fornecedores/${fornId}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Fornecedor atualizado!", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  $("#form-edicao-forn-container")?.addEventListener("click", async (e) => {
    const btn = e.target.closest("#btn-excluir-forn-edicao");
    if (!btn) return;
    try {
      await apiJson(`/fornecedores/${btn.dataset.fornId}`, { method: "DELETE" });
      $("#form-edicao-forn-container").innerHTML = `<p class="muted-text">Fornecedor excluído.</p>`;
      showToast("Fornecedor excluído.", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  // Vínculos
  $("#btn-sincronizar-vinc")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBotaoCarregando(btn, true, "Sincronizando...");
    try {
      const res = await apiJson("/vinculos/sincronizar", { method: "POST" });
      showToast(`Sincronização concluída: ${res?.criados ?? 0} vínculo(s) criado(s).`, "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  $("#form-novo-vinculo")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.material_id = Number(payload.material_id);
    payload.fornecedor_id = Number(payload.fornecedor_id);
    try {
      await apiJson("/vinculos", { method: "POST", body: JSON.stringify(payload) });
      form.reset();
      showToast("Vínculo salvo!", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  $("#tabela-vinculos-tbody")?.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-del-vinc-id]");
    if (!btn) return;
    try {
      await apiJson(`/vinculos/${btn.dataset.delVincId}`, { method: "DELETE" });
      showToast("Vínculo removido.", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });

  // Cotação Manual
  $("#btn-add-cot-item")?.addEventListener("click", () => {
    const matId = Number($("#cot-item-mat")?.value || 0);
    const mat = state.indices.materiaisPorId.get(matId);
    const qtd = Number($("#cot-item-qtd")?.value || 0);
    const unid = String($("#cot-item-unid")?.value || "UN").trim() || "UN";
    const preco = Number($("#cot-item-preco")?.value || 0);
    const prazo = String($("#cot-item-prazo")?.value || "").trim();
    const obs = String($("#cot-item-obs")?.value || "").trim();

    if (!mat) {
      showToast("Selecione um material para incluir na cotação.", "error");
      return;
    }
    if (qtd <= 0 || preco <= 0) {
      showToast("Informe quantidade e preço unitário maiores que zero.", "error");
      return;
    }

    state.rascunhoCotacao.push({
      material_id: mat.id,
      descricao: mat.nome || mat.descricao,
      quantidade: qtd,
      unidade: unid,
      valor_unitario: preco,
      valor_total: round2(qtd * preco),
      prazo_entrega: prazo,
      observacoes: obs
    });

    if ($("#cot-item-preco")) $("#cot-item-preco").value = "";
    if ($("#cot-item-obs")) $("#cot-item-obs").value = "";
    renderRascunhoCotacaoManual();
  });

  $("#cot-draft-tbody")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rm-draft-idx]");
    if (!btn) return;
    state.rascunhoCotacao.splice(Number(btn.dataset.rmDraftIdx), 1);
    renderRascunhoCotacaoManual();
  });

  $("#btn-salvar-cotacao-manual")?.addEventListener("click", async (e) => {
    if (!state.rascunhoCotacao.length) {
      showToast("Adicione pelo menos um item à cotação.", "error");
      return;
    }
    const fornId = Number($("#cot-man-forn-select")?.value || 0);
    const fornObj = state.indices.fornecedoresPorId.get(fornId);
    const fornNovo = String($("#cot-man-forn-novo")?.value || "").trim();
    const fornNome = fornNovo || fornObj?.razao_social || fornObj?.nome || "";

    if (!fornNome) {
      showToast("Selecione um fornecedor cadastrado ou digite o nome de um novo.", "error");
      return;
    }

    const btn = e.currentTarget;
    setBotaoCarregando(btn, true, "Salvando cotação...");
    setFeedbackBox("#cot-manual-feedback", "Gravando cotação...", "info", true);

    try {
      const payload = {
        cabecalho: {
          fornecedor: fornNome,
          numero: String($("#cot-man-processo")?.value || "").trim(),
          processo: String($("#cot-man-processo")?.value || "").trim(),
          data_emissao: String($("#cot-man-data")?.value || "").trim(),
          observacoes: String($("#cot-man-obs")?.value || "").trim()
        },
        permitir_duplicado: true,
        itens: state.rascunhoCotacao.map(it => ({
          ...it,
          fornecedor_id: fornId || null
        }))
      };

      const res = await apiJson("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify(payload)
      });

      state.rascunhoCotacao = [];
      renderRascunhoCotacaoManual();
      const msg = `Cotação #${res?.cotacao_id || ""} salva com ${res?.itens_importados || 0} item(ns)!`;
      setFeedbackBox("#cot-manual-feedback", msg, "success", false);
      showToast(msg, "success");
      await carregarTudo(true);
    } catch (err) {
      const msgErr = extrairMensagemErro(err, "Erro ao salvar cotação.");
      setFeedbackBox("#cot-manual-feedback", msgErr, "error", false);
      showToast(msgErr, "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  // Importação de Cotação (PDF / XLSX / CSV)
  $("#form-import-cotacao")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = $("#arq-cotacao");
    const file = fileInput?.files?.[0];
    if (!file) {
      setFeedbackBox("#import-cot-feedback", "Selecione um arquivo PDF, XLSX ou CSV.", "error");
      showToast("Selecione um arquivo de cotação.", "error");
      return;
    }

    const btn = $("#btn-submit-import-cotacao");
    const nomeLower = file.name.toLowerCase();
    const cabPadrao = {
      fornecedor: String($("#forn-padrao-cotacao")?.value || "").trim(),
      numero: String($("#proc-import-cotacao")?.value || "").trim(),
      data_emissao: String($("#data-import-cotacao")?.value || "").trim(),
      frete: String($("#frete-import-cotacao")?.value || "").trim()
    };

    setBotaoCarregando(btn, true, "Lendo arquivo...");
    setFeedbackBox("#import-cot-feedback", "Processando arquivo para conferência...", "info", true);

    try {
      let preview;
      if (nomeLower.endsWith(".pdf")) {
        const fd = new FormData();
        fd.append("file", file);
        preview = await apiForm("/cotacoes/pdf/preview", fd);
        preview.cabecalho = {
          fornecedor: preview.cabecalho?.fornecedor || cabPadrao.fornecedor,
          numero: preview.cabecalho?.numero || cabPadrao.numero,
          data_emissao: preview.cabecalho?.data_emissao || cabPadrao.data_emissao,
          frete: preview.cabecalho?.frete || cabPadrao.frete
        };
      } else {
        preview = await lerPlanilhaCotacaoLocal(file, $("#nome-aba-cotacao")?.value, cabPadrao);
      }

      abrirPainelPreviewCotacao(preview);
      setFeedbackBox("#import-cot-feedback", "Leitura concluída! Confira os itens abaixo e clique em Confirmar.", "success", false);
    } catch (err) {
      const msgErr = extrairMensagemErro(err, "Erro ao ler arquivo de cotação.");
      setFeedbackBox("#import-cot-feedback", msgErr, "error", false);
      showToast(msgErr, "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  $("#btn-cancelar-preview")?.addEventListener("click", () => {
    state.pdfPreview = null;
    $("#pdf-preview-panel")?.classList.add("hidden");
  });

  $("#btn-confirmar-preview")?.addEventListener("click", async (e) => {
    if (!state.pdfPreview) return;
    const rows = $$("#pdf-preview-rows tr");
    const criarNovos = Boolean($("#criar-mat-faltantes")?.checked);
    const itensSelecionados = [];

    rows.forEach((tr) => {
      const idx = Number(tr.dataset.previewIdx);
      const orig = state.pdfPreview.itens?.[idx] || {};
      const incluir = tr.querySelector('[data-field="incluir"]')?.checked;
      if (!incluir) return;

      const qtd = Number(tr.querySelector('[data-field="quantidade"]')?.value || 1) || 1;
      const vUnit = Number(tr.querySelector('[data-field="valor_unitario"]')?.value || 0) || 0;
      const vTot = Number(tr.querySelector('[data-field="valor_total"]')?.value || 0) || round2(qtd * vUnit);

      itensSelecionados.push({
        material_id: orig.material_id || null,
        criar_novo_material: criarNovos && !orig.material_id,
        aprovado_revisado: true,
        tag: tr.querySelector('[data-field="tag"]')?.value || orig.tag || null,
        descricao: tr.querySelector('[data-field="descricao"]')?.value || orig.descricao || "",
        quantidade: qtd,
        unidade: tr.querySelector('[data-field="unidade"]')?.value || orig.unidade || "UN",
        valor_unitario: vUnit,
        valor_total: vTot,
        prazo_entrega: tr.querySelector('[data-field="prazo_entrega"]')?.value || orig.prazo_entrega || null,
        fabricante: tr.querySelector('[data-field="fabricante"]')?.value || orig.fabricante || null,
        dn: orig.dn || null,
        de: orig.de || null,
        pn: orig.pn || null,
        modelo: orig.modelo || null
      });
    });

    if (!itensSelecionados.length) {
      showToast("Marque pelo menos um item para importar.", "error");
      return;
    }

    const btn = e.currentTarget;
    setBotaoCarregando(btn, true, "Gravando cotação...");
    try {
      const res = await apiJson("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: state.pdfPreview.cabecalho || {},
          hash_arquivo: state.pdfPreview.hash_arquivo || null,
          nome_arquivo: state.pdfPreview.nome_arquivo || null,
          permitir_duplicado: true,
          itens: itensSelecionados
        })
      });

      state.pdfPreview = null;
      $("#pdf-preview-panel")?.classList.add("hidden");
      if ($("#arq-cotacao")) $("#arq-cotacao").value = "";
      const msg = `Cotação #${res?.cotacao_id || ""} importada com ${res?.itens_importados || 0} item(ns)!`;
      setFeedbackBox("#import-cot-feedback", msg, "success", false);
      showToast(msg, "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err, "Erro ao importar cotação."), "error");
    } finally {
      setBotaoCarregando(btn, false);
    }
  });

  // Histórico de Cotações
  $("#busca-cotacoes")?.addEventListener("input", renderHistoricoCotacoes);
  $("#btn-atualizar-cotacoes")?.addEventListener("click", () => carregarTudo(true));

  $("#lista-cotacoes")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-cot-id]");
    if (card) abrirDetalheCotacao(Number(card.dataset.cotId));
  });

  $("#detalhe-cotacao-container")?.addEventListener("click", async (e) => {
    const btn = e.target.closest("#btn-excluir-cotacao");
    if (!btn) return;
    try {
      await apiJson(`/cotacoes/${btn.dataset.cotId}`, { method: "DELETE" });
      $("#detalhe-cotacao-container").innerHTML = `<p class="muted-text">Cotação excluída.</p>`;
      showToast("Cotação excluída.", "success");
      await carregarTudo(true);
    } catch (err) {
      showToast(extrairMensagemErro(err), "error");
    }
  });
}

// ============================================================================
// INICIALIZAÇÃO
// ============================================================================
document.addEventListener("DOMContentLoaded", () => {
  bindEventos();
  carregarTudo();
});