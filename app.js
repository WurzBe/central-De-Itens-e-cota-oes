const API_URL = window.location.port === "8000" ? "/api" : "http://127.0.0.1:8000/api";

const state = {
  page: 1,
  pageSize: 50,
  total: 0,
  items: [],
  selectedId: null,
  viewMode: "cards",
  activeTab: "precos",
  detailData: null,
};

const cadState = {
  meta: null,
  materiais: [],
  selectedMatId: null,
  fornecedores: [],
  selectedFornId: null,
};

const cotState = {
  materiaisResumo: [],
  fornecedoresResumo: [],
  draftItens: [],
  cotacoes: [],
  selectedCotId: null,
};

const anxState = {
  meta: null,
  anexos: [],
};

const matExplorerState = {
  grupos: [],
  filtroBusca: "",
  materialSelecionado: null,
  escopoAtivo: "itens",
};

const fmtBRL = (val) => {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "Sem cotação";
  return Number(val).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

const formatarBadgeAplicacao = (aplic) => {
  if (!aplic) return "";
  if (aplic === "Esgoto") return "🟤 Esgoto";
  if (aplic === "Água potável") return "💧 Água potável";
  if (aplic === "Drenagem") return "🌧️ Drenagem";
  return `🔧 ${aplic}`;
};

function lerArquivoComoBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Não foi possível ler o arquivo no navegador (feche o arquivo se estiver aberto)."));
    reader.readAsDataURL(file);
  });
}

function dispararDownloadBase64(filename, base64Data) {
  const b64Clean = base64Data.includes(",") ? base64Data.split(",")[1] : base64Data;
  const binStr = atob(b64Clean);
  const bytes = new Uint8Array(binStr.length);
  for (let i = 0; i < binStr.length; i++) {
    bytes[i] = binStr.charCodeAt(i);
  }
  const blob = new Blob([bytes]);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || "download";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function showToast(msg, duration = 3500) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), duration);
}

function setFeedback(elId, type, htmlContent) {
  const el = document.getElementById(elId);
  if (!el) return;
  el.className = `import-feedback ${type || ""}`.trim();
  el.innerHTML = htmlContent;
}

function ajustarResumoLateralSemAnexos() {
  const kpiAx = document.getElementById("kpi-ax");
  if (kpiAx) {
    const cardAx = kpiAx.closest(".kpi-card, .mini-kpi, .stat-card, .summary-card, div");
    if (cardAx && cardAx.id !== "kpi-ax" && !cardAx.contains(document.getElementById("kpi-cot"))) {
      cardAx.remove();
    } else {
      kpiAx.parentElement?.remove();
    }
  }

  const kpiMat = document.getElementById("kpi-mat");
  if (kpiMat) {
    const cardMat = kpiMat.closest(".kpi-card, .mini-kpi, .stat-card, .summary-card") || kpiMat.parentElement;
    if (cardMat && !cardMat.dataset.matExplorerBound) {
      cardMat.dataset.matExplorerBound = "1";
      cardMat.style.cursor = "pointer";
      cardMat.title = "Clique para ver todos os materiais e empresas que fornecem";
      cardMat.addEventListener("click", () => abrirExploradorMateriais(""));
    }
  }
}

function garantirEstilosExploradorMateriais() {
  if (document.getElementById("estilo-explorador-materiais")) return;
  const style = document.createElement("style");
  style.id = "estilo-explorador-materiais";
  style.textContent = `
    .sep-mode-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      margin-bottom: 0.75rem;
    }
    .sep-mode-chip {
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.42rem 0.8rem;
      border-radius: 8px;
      border: 1px solid #263042;
      background: #111722;
      color: #8b9bb4;
      font-size: 0.85rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .sep-mode-chip:hover {
      background: #182232;
      color: #cbd5e1;
      border-color: #36455f;
    }
    .sep-mode-chip.active {
      background: #2b4c7e;
      color: #f8fafc;
      border-color: #4f7ec4;
      box-shadow: 0 0 0 1px rgba(79, 126, 196, 0.25);
    }
    .mat-explorer-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(15, 23, 42, 0.55);
      z-index: 9999;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1rem;
    }
    .mat-explorer-backdrop.hidden {
      display: none;
    }
    .mat-explorer-modal {
      width: 100%;
      max-width: 920px;
      max-height: 86vh;
      background: #f8fafc;
      border-radius: 14px;
      box-shadow: 0 24px 60px rgba(15, 23, 42, 0.28);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      border: 1px solid #e2e8f0;
    }
    .mat-explorer-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      padding: 1rem 1.25rem;
      background: #fff;
      border-bottom: 1px solid #e2e8f0;
    }
    .mat-explorer-body {
      padding: 1.25rem;
      overflow-y: auto;
      display: grid;
      grid-template-columns: 1fr 1.15fr;
      gap: 1rem;
    }
    @media (max-width: 780px) {
      .mat-explorer-body {
        grid-template-columns: 1fr;
      }
    }
    .mat-pill-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(185px, 1fr));
      gap: 0.65rem;
    }
    .mat-choice-card {
      background: #fff;
      border: 1.5px solid #e2e8f0;
      border-radius: 10px;
      padding: 0.8rem;
      text-align: left;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .mat-choice-card:hover {
      border-color: #3b82f6;
      transform: translateY(-1px);
    }
    .mat-choice-card.active {
      border-color: #2563eb;
      background: #eff6ff;
    }
    .mat-choice-title {
      font-weight: 700;
      color: #0f172a;
      font-size: 0.92rem;
      margin-bottom: 0.25rem;
    }
    .mat-choice-sub {
      font-size: 0.78rem;
      color: #475569;
    }
    .forn-result-card {
      background: #fff;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 0.85rem 1rem;
      margin-bottom: 0.65rem;
    }
    .forn-result-name {
      font-weight: 700;
      color: #0f172a;
      font-size: 0.96rem;
    }
    .forn-result-meta {
      margin-top: 0.35rem;
      font-size: 0.85rem;
      color: #334155;
      display: flex;
      flex-direction: column;
      gap: 0.2rem;
    }
  `;
  document.head.appendChild(style);
}

function garantirModalExploradorMateriais() {
  if (document.getElementById("mat-explorer-backdrop")) return;
  const el = document.createElement("div");
  el.id = "mat-explorer-backdrop";
  el.className = "mat-explorer-backdrop hidden";
  el.innerHTML = `
    <div class="mat-explorer-modal" onclick="event.stopPropagation()">
      <div class="mat-explorer-header">
        <div>
          <h3 style="margin:0;">🧱 Materiais & Empresas que Fornecem</h3>
          <p class="muted-text" style="margin:0.15rem 0 0;">Clique em um material para ver nome, número e e-mail das empresas.</p>
        </div>
        <button type="button" class="btn-secondary" onclick="fecharExploradorMateriais()">✖ Fechar</button>
      </div>
      <div style="padding: 0.85rem 1.25rem 0; background: #fff;">
        <input type="text" id="busca-modal-materiais" placeholder="🔍 Filtrar material (ex: PEAD, Ferro fundido dúctil, Inox, PVC)..." style="width:100%;" oninput="filtrarModalMateriais(this.value)" />
      </div>
      <div class="mat-explorer-body">
        <div>
          <h4 style="margin:0 0 0.65rem;">Todos os Materiais</h4>
          <div id="grid-modal-materiais" class="mat-pill-grid"></div>
        </div>
        <div id="painel-fornecedores-do-material" class="card" style="margin:0;">
          <p class="muted-text">Selecione um material à esquerda para ver as empresas fornecedoras.</p>
        </div>
      </div>
    </div>
  `;
  el.addEventListener("click", fecharExploradorMateriais);
  document.body.appendChild(el);
}

async function abrirExploradorMateriais(materialInicial = "") {
  garantirEstilosExploradorMateriais();
  garantirModalExploradorMateriais();

  const backdrop = document.getElementById("mat-explorer-backdrop");
  backdrop.classList.remove("hidden");

  const data = await fetch(`${API_URL}/materiais/por-material-fabricacao`).then((r) => r.json());
  matExplorerState.grupos = data.grupos || [];
  matExplorerState.filtroBusca = materialInicial || "";

  const inpBusca = document.getElementById("busca-modal-materiais");
  if (inpBusca) inpBusca.value = matExplorerState.filtroBusca;

  renderGridModalMateriais();

  const alvo = materialInicial
    ? matExplorerState.grupos.find((g) => g.material_fabricacao.toLowerCase() === materialInicial.toLowerCase())
    : matExplorerState.grupos[0];

  if (alvo) {
    selecionarMaterialNoExplorador(alvo.material_fabricacao);
  }
}

function fecharExploradorMateriais() {
  const backdrop = document.getElementById("mat-explorer-backdrop");
  if (backdrop) backdrop.classList.add("hidden");
}

function filtrarModalMateriais(texto) {
  matExplorerState.filtroBusca = texto || "";
  renderGridModalMateriais();
}

function renderGridModalMateriais() {
  const grid = document.getElementById("grid-modal-materiais");
  if (!grid) return;

  const q = matExplorerState.filtroBusca.trim().toLowerCase();
  const filtrados = matExplorerState.grupos.filter((g) => {
    if (!q) return true;
    return (
      g.material_fabricacao.toLowerCase().includes(q) ||
      g.fornecedores.some((f) => f.nome.toLowerCase().includes(q))
    );
  });

  if (!filtrados.length) {
    grid.innerHTML = `<p class="muted-text">Nenhum material encontrado.</p>`;
    return;
  }

  grid.innerHTML = filtrados.map((g) => {
    const active = matExplorerState.materialSelecionado === g.material_fabricacao ? "active" : "";
    const escNome = g.material_fabricacao.replace(/'/g, "\\'");
    return `
      <button type="button" class="mat-choice-card ${active}" onclick="selecionarMaterialNoExplorador('${escNome}')">
        <div class="mat-choice-title">🧱 ${g.material_fabricacao}</div>
        <div class="mat-choice-sub">${g.qtd_itens} item(ns) • ${g.qtd_fornecedores} empresa(s)</div>
      </button>
    `;
  }).join("");
}

function selecionarMaterialNoExplorador(nomeMaterial) {
  matExplorerState.materialSelecionado = nomeMaterial;
  renderGridModalMateriais();

  const painel = document.getElementById("painel-fornecedores-do-material");
  if (!painel) return;

  const grupo = matExplorerState.grupos.find((g) => g.material_fabricacao === nomeMaterial);
  if (!grupo) return;

  const fornsHtml = grupo.fornecedores.length
    ? grupo.fornecedores.map((f) => {
        const telTexto = f.telefone || "Número não informado";
        const mailLink = f.email ? `<a href="mailto:${f.email}">${f.email}</a>` : "E-mail não informado";
        return `
          <div class="forn-result-card">
            <div class="forn-result-name">🏢 ${f.nome}${f.nome_fantasia ? ` <span class="muted-text">(${f.nome_fantasia})</span>` : ""}</div>
            <div class="forn-result-meta">
              <div>📞 <strong>Número:</strong> ${telTexto}</div>
              <div>✉️ <strong>E-mail:</strong> ${mailLink}</div>
              ${f.contato ? `<div>👤 <strong>Contato:</strong> ${f.contato}</div>` : ""}
              <div class="muted-text">Vínculo: ${f.origem}${f.fabricante ? ` • Fabricante: ${f.fabricante}` : ""}</div>
            </div>
          </div>
        `;
      }).join("")
    : `<p class="muted-text">Nenhuma empresa vinculada a este material até o momento. Vincule em <strong>Cadastros → Vínculos</strong> ou importe cotações.</p>`;

  painel.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; margin-bottom:0.75rem;">
      <div>
        <h4 style="margin:0;">🏢 Empresas que fornecem: ${grupo.material_fabricacao}</h4>
        <span class="muted-text">${grupo.qtd_fornecedores} empresa(s) • ${grupo.qtd_itens} item(ns) no catálogo</span>
      </div>
    </div>
    <div>${fornsHtml}</div>
  `;
}

function garantirVisaoItensEMateriais() {
  garantirEstilosExploradorMateriais();
  garantirModalExploradorMateriais();

  const listaCards = document.getElementById("lista-cards");
  if (!listaCards || document.getElementById("barra-separada-itens-materiais")) return;

  const bar = document.createElement("div");
  bar.id = "barra-separada-itens-materiais";
  bar.className = "sep-mode-bar";
  bar.innerHTML = `
    <button type="button" id="btn-escopo-itens" class="sep-mode-chip active" onclick="alternarEscopoCatalogo('itens')">
      📦 Itens
    </button>
    <button type="button" id="btn-escopo-materiais" class="sep-mode-chip" onclick="alternarEscopoCatalogo('materiais_itens')">
      🧱 Materiais dos itens
    </button>
  `;
  listaCards.parentNode.insertBefore(bar, listaCards);
}

async function alternarEscopoCatalogo(escopo) {
  matExplorerState.escopoAtivo = escopo;
  document.getElementById("btn-escopo-itens")?.classList.toggle("active", escopo === "itens");
  document.getElementById("btn-escopo-materiais")?.classList.toggle("active", escopo === "materiais_itens");

  const listaCards = document.getElementById("lista-cards");
  if (!listaCards) return;

  if (escopo === "itens") {
    await carregarMateriais();
    return;
  }

  const data = await fetch(`${API_URL}/materiais/por-material-fabricacao`).then((r) => r.json());
  const grupos = data.grupos || [];
  if (!grupos.length) {
    listaCards.innerHTML = `<div class="empty-state">Nenhum material encontrado.</div>`;
    return;
  }

  listaCards.innerHTML = grupos.map((g) => {
    const escNome = g.material_fabricacao.replace(/'/g, "\\'");
    return `
      <div class="mat-card" onclick="abrirExploradorMateriais('${escNome}')">
        <div class="mat-card-top">
          <span>🧱 ${g.material_fabricacao}</span>
          <span class="price-tag">${g.qtd_fornecedores} empresa(s)</span>
        </div>
        <div class="mat-card-meta">${g.qtd_itens} item(ns) cadastrados • Clique para ver fornecedores</div>
      </div>
    `;
  }).join("");
}

function garantirFiltroAplicacaoCatalogo(aplicacoes = []) {
  const selMat = document.getElementById("filtro-material");
  if (!selMat) return;
  let selAplic = document.getElementById("filtro-aplicacao");
  if (!selAplic) {
    selAplic = document.createElement("select");
    selAplic.id = "filtro-aplicacao";
    selAplic.addEventListener("change", () => {
      state.page = 1;
      carregarMateriais();
    });
    selMat.insertAdjacentElement("afterend", selAplic);
  }
  const baseOpts = ["Água potável", "Esgoto", "Drenagem", ...aplicacoes];
  const unicas = [...new Set(baseOpts.filter(Boolean))];
  const atual = selAplic.value;
  selAplic.innerHTML =
    `<option value="">Água / Esgoto (Todas)</option>` +
    unicas.map((a) => `<option value="${a}" ${a === atual ? "selected" : ""}>${a}</option>`).join("");
}

function garantirControlesFreteEFormatos() {
  const inpCot = document.getElementById("arq-cotacao");
  if (inpCot) {
    inpCot.setAttribute("accept", ".pdf,.xlsx,.xlsb,.xls,.csv,.txt,.json");
  }
  const inpBase = document.getElementById("arq-base-itens");
  if (inpBase) {
    inpBase.setAttribute("accept", ".xlsx,.xlsb,.xls,.csv,.txt,.json");
  }

  const formImpCot = document.getElementById("form-import-cotacao");
  if (formImpCot && !document.getElementById("frete-import-cotacao")) {
    const labelFrete = document.createElement("label");
    labelFrete.innerHTML = `Frete (CIF / FOB / automático)
      <select id="frete-import-cotacao">
        <option value="">Detectar automaticamente / Sem frete</option>
        <option value="CIF">CIF</option>
        <option value="FOB">FOB</option>
        <option value="EXW">EXW</option>
        <option value="DDP">DDP</option>
        <option value="FCA">FCA</option>
      </select>`;
    const btnSubmit = document.getElementById("btn-submit-import-cotacao");
    if (btnSubmit) {
      formImpCot.insertBefore(labelFrete, btnSubmit);
    } else {
      formImpCot.appendChild(labelFrete);
    }
  }

  const inpDataMan = document.getElementById("cot-man-data");
  if (inpDataMan && !document.getElementById("cot-man-frete") && inpDataMan.closest("label")) {
    const labelFreteMan = document.createElement("label");
    labelFreteMan.innerHTML = `Frete
      <select id="cot-man-frete">
        <option value="">Não informado</option>
        <option value="CIF">CIF</option>
        <option value="FOB">FOB</option>
        <option value="EXW">EXW</option>
        <option value="DDP">DDP</option>
        <option value="FCA">FCA</option>
      </select>`;
    inpDataMan.closest("label").insertAdjacentElement("afterend", labelFreteMan);
  }
}

async function carregarResumoEFiltros() {
  garantirControlesFreteEFormatos();
  const [resResumo, resFiltros] = await Promise.all([
    fetch(`${API_URL}/resumo`).then((r) => r.json()),
    fetch(`${API_URL}/filtros`).then((r) => r.json()),
  ]);

  document.getElementById("kpi-mat").textContent = resResumo.materiais;
  document.getElementById("kpi-forn").textContent = resResumo.fornecedores;
  document.getElementById("kpi-cot").textContent = resResumo.cotacoes;
  const kpiAx = document.getElementById("kpi-ax");
  if (kpiAx) kpiAx.textContent = resResumo.anexos;
  ajustarResumoLateralSemAnexos();

  const selCat = document.getElementById("filtro-categoria");
  selCat.innerHTML = `<option value="">Todas as categorias</option>` +
    resFiltros.categorias.map((c) => `<option value="${c}">${c}</option>`).join("");

  const selMat = document.getElementById("filtro-material");
  selMat.innerHTML = `<option value="">Todos os materiais</option>` +
    resFiltros.materiais_fabricacao.map((m) => `<option value="${m}">${m}</option>`).join("");

  garantirFiltroAplicacaoCatalogo(resFiltros.aplicacoes || []);
}

async function carregarMateriais() {
  const buscaInput = document.getElementById("filtro-busca");
  if (buscaInput) {
    buscaInput.placeholder = "🔍 Buscar por código (dígitos), descrição, DN, DE, água/esgoto...";
  }

  const params = new URLSearchParams({
    q: document.getElementById("filtro-busca").value,
    categoria: document.getElementById("filtro-categoria").value,
    material_fab: document.getElementById("filtro-material").value,
    aplicacao: document.getElementById("filtro-aplicacao")?.value || "",
    status: document.getElementById("filtro-status").value,
    ordem: document.getElementById("filtro-ordem").value,
    page: state.page,
    page_size: state.pageSize,
  });

  const data = await fetch(`${API_URL}/materiais?${params}`).then((r) => r.json());
  state.total = data.total;
  state.items = data.items;

  const totalPaginas = Math.max(1, Math.ceil(state.total / state.pageSize));
  document.getElementById("contador-resultados").innerHTML =
    `Exibindo <b>${state.items.length}</b> de <b>${state.total}</b> material(is) • Página <b>${state.page}</b> de <b>${totalPaginas}</b>`;
  document.getElementById("info-pagina").textContent = `Página ${state.page} de ${totalPaginas}`;
  document.getElementById("btn-pag-ant").disabled = state.page <= 1;
  document.getElementById("btn-pag-prox").disabled = state.page >= totalPaginas;

  if (state.items.length > 0 && !state.items.some((i) => i.id === state.selectedId)) {
    state.selectedId = state.items[0].id;
  }

  renderLista();
  if (state.selectedId) {
    await carregarDetalhe(state.selectedId);
  } else {
    document.getElementById("painel-detalhe").innerHTML =
      `<div class="empty-state">Nenhum material encontrado com esses filtros.</div>`;
  }
}

function renderLista() {
  const containerCards = document.getElementById("lista-cards");
  const tbody = document.getElementById("tabela-tbody");

  containerCards.innerHTML = state.items.map((m) => {
    const selected = m.id === state.selectedId ? "selected" : "";
    const badgeAplic = formatarBadgeAplicacao(m.aplicacao);
    const specs = [
      m.codigo ? `<span class="code-tag">#${m.codigo}</span>` : "",
      m.material_fabricacao || "",
      badgeAplic,
      m.dn ? `DN ${m.dn}` : "",
      m.de ? `DE ${m.de}` : "",
      m.pn || "",
      m.frete ? `🚚 ${m.frete}` : "",
    ].filter(Boolean).join(" • ");

    return `
      <div class="mat-card ${selected}" onclick="selecionarMaterial(${m.id})">
        <div class="mat-card-top">
          <span>${m.descricao}</span>
          <span class="price-tag">${fmtBRL(m.menor_preco)}</span>
        </div>
        ${specs ? `<div class="mat-card-meta">${specs}</div>` : ""}
        <div class="mat-card-meta">
          <strong>${m.melhor_fornecedor || "Sem fornecedor"}</strong> • ${m.status || "Em revisão"} • ${m.qtd_cotacoes} cot.
        </div>
      </div>
    `;
  }).join("");

  garantirVisaoItensEMateriais();

  tbody.innerHTML = state.items.map((m) => {
    const selected = m.id === state.selectedId ? "selected" : "";
    const dim = [m.dn ? `DN ${m.dn}` : "", m.de ? `DE ${m.de}` : ""].filter(Boolean).join(" / ");
    const aplicTxt = formatarBadgeAplicacao(m.aplicacao);
    return `
      <tr class="${selected}" onclick="selecionarMaterial(${m.id})">
        <td>${m.codigo || "—"}</td>
        <td>${m.descricao}${dim ? ` <small class="muted-text">(${dim})</small>` : ""}${aplicTxt ? ` <small class="muted-text">[${aplicTxt}]</small>` : ""}</td>
        <td>${m.material_fabricacao || "—"}</td>
        <td>${fmtBRL(m.menor_preco)}</td>
        <td>${m.melhor_fornecedor || "—"}</td>
        <td>${m.qtd_cotacoes}</td>
        <td>${m.status || "—"}</td>
      </tr>
    `;
  }).join("");
}

async function selecionarMaterial(id) {
  state.selectedId = id;
  renderLista();
  await carregarDetalhe(id);
}

async function carregarDetalhe(id) {
  const data = await fetch(`${API_URL}/materiais/${id}`).then((r) => r.json());
  state.detailData = data;
  renderDetalhe();
}

function renderDetalhe() {
  const painel = document.getElementById("painel-detalhe");
  if (!state.detailData) return;

  const { material: m, precos, fornecedores, documentos } = state.detailData;
  const itemLista = state.items.find((i) => i.id === m.id) || {};
  const freteAtual = m.frete || itemLista.frete || "Não informado";
  const badgeAplic = formatarBadgeAplicacao(m.aplicacao);

  const pills = [
    m.categoria ? `📁 ${m.categoria}` : "",
    m.material_fabricacao ? `🧱 ${m.material_fabricacao}` : "",
    badgeAplic,
    m.dn ? `📏 DN ${m.dn}` : "",
    m.de ? `⭕ DE ${m.de}` : "",
    m.pn ? `⚙️ ${m.pn}` : "",
    m.tipo_conexao ? `🔗 ${m.tipo_conexao}` : "",
    freteAtual !== "Não informado" ? `🚚 Frete: ${freteAtual}` : "",
  ].filter(Boolean).map((p) => `<span class="pill">${p}</span>`).join("");

  let tabHtml = "";
  if (state.activeTab === "precos") {
    tabHtml = precos.length
      ? `<table>
          <thead><tr><th>Data</th><th>Processo</th><th>Fornecedor</th><th>Qtd</th><th>Unit.</th><th>Total</th><th>Frete</th></tr></thead>
          <tbody>
            ${precos.map((p) => {
              const totLinha = p.subtotal || (Number(p.qtd || 1) * Number(p.preco_unitario || 0));
              return `
              <tr>
                <td>${p.data || "—"}</td>
                <td>${p.processo || "—"}</td>
                <td>${p.fornecedor}</td>
                <td>${p.qtd} ${p.unid}</td>
                <td>${fmtBRL(p.preco_unitario)}</td>
                <td><strong>${fmtBRL(totLinha)}</strong></td>
                <td>${p.frete || "—"}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>`
      : `<p class="muted-text">Sem cotações registradas para este item.</p>`;
  } else if (state.activeTab === "fornecedores") {
    tabHtml = fornecedores.length
      ? `<table>
          <thead><tr><th>Fornecedor</th><th>Relação</th><th>Fabricante</th><th>Data</th></tr></thead>
          <tbody>
            ${fornecedores.map((f) => `
              <tr>
                <td>${f.fornecedor}</td>
                <td>${f.relacao}</td>
                <td>${f.fabricante || "—"}</td>
                <td>${f.data || "—"}</td>
              </tr>`).join("")}
          </tbody>
        </table>`
      : `<p class="muted-text">Sem fornecedores relacionados.</p>`;
  } else {
    tabHtml = documentos.length
      ? documentos.map((d) => `
          <div class="mat-card-meta">
            📎 <strong>${d.tipo_documento}:</strong> ${d.nome_original}
            ${d.id ? `<button type="button" class="btn-link" onclick="baixarAnexoPorId(${d.id})">⬇️ Baixar</button>` : ""}
          </div>`).join("")
      : `<p class="muted-text">Nenhum arquivo técnico anexado diretamente a este item.</p>`;
  }

  painel.innerHTML = `
    <div class="detail-header">
      <h3>${m.codigo ? `<span class="code-tag">[#${m.codigo}]</span> ` : ""}${m.descricao}</h3>
      <select onchange="alterarStatus(${m.id}, this.value)">
        ${["Em revisão", "Validado", "Inativo"].map((st) =>
          `<option value="${st}" ${m.status === st ? "selected" : ""}>${st}</option>`
        ).join("")}
      </select>
    </div>

    <div class="pills">${pills}</div>

    <div class="detail-kpis">
      <div class="mini-kpi"><span>Menor Preço Cotado</span><strong>${fmtBRL(itemLista.menor_preco)}</strong></div>
      <div class="mini-kpi"><span>Melhor Fornecedor</span><strong>${itemLista.melhor_fornecedor || "—"}</strong></div>
      <div class="mini-kpi"><span>Frete</span><strong>${freteAtual}</strong></div>
    </div>

    <div class="tabs">
      <button class="tab-btn ${state.activeTab === "precos" ? "active" : ""}" onclick="trocarAba('precos')">💲 Preços (${precos.length})</button>
      <button class="tab-btn ${state.activeTab === "fornecedores" ? "active" : ""}" onclick="trocarAba('fornecedores')">🏢 Fornecedores (${fornecedores.length})</button>
      <button class="tab-btn ${state.activeTab === "docs" ? "active" : ""}" onclick="trocarAba('docs')">📄 Docs (${documentos.length})</button>
    </div>

    <div>${tabHtml}</div>
  `;
}

function trocarAba(aba) {
  state.activeTab = aba;
  renderDetalhe();
}

async function alterarStatus(id, novoStatus) {
  await fetch(`${API_URL}/materiais/${id}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: novoStatus }),
  });
  showToast(`Status atualizado para "${novoStatus}"!`);
  await carregarMateriais();
}

function preencherSelect(selectId, opcoes, formatFn = (x) => x || "—") {
  const el = document.getElementById(selectId);
  if (!el) return;
  el.innerHTML = opcoes.map((op) => `<option value="${op}">${formatFn(op)}</option>`).join("");
}

function garantirCampoDENoFormNovoMaterial() {
  const formNovo = document.getElementById("form-novo-material");
  if (!formNovo || formNovo.querySelector('[name="de"]')) return;
  const inputDn = formNovo.querySelector('[name="dn"]');
  if (inputDn && inputDn.closest("label")) {
    const labelDe = document.createElement("label");
    labelDe.innerHTML = `DE (Diâm. Externo) <input type="text" name="de" placeholder="Ex: 63, 110..." />`;
    inputDn.closest("label").insertAdjacentElement("afterend", labelDe);
  }
}

async function carregarModuloCadastros() {
  garantirCampoDENoFormNovoMaterial();
  const meta = await fetch(`${API_URL}/meta-cadastros`).then((r) => r.json());
  cadState.meta = meta;

  document.getElementById("kpi-c-mat").textContent = meta.kpis.tot_m;
  document.getElementById("kpi-c-val").textContent = meta.kpis.val_m;
  document.getElementById("kpi-c-rev").textContent = meta.kpis.rev_m;
  document.getElementById("kpi-c-forn").textContent = meta.kpis.tot_f;
  document.getElementById("kpi-c-vinc").textContent = meta.kpis.tot_v;

  preencherSelect("novo-mat-cat", meta.opcoes.categorias, (c) => c || "(Sem categoria)");
  preencherSelect("novo-mat-fab", meta.opcoes.materiais_fabricacao, (m) => m || "(Não especificado)");
  preencherSelect("novo-mat-conex", meta.opcoes.conexoes, (c) => c || "(Não especificada)");
  preencherSelect("novo-mat-ac", meta.opcoes.acionamentos, (a) => a || "(Não especificado)");
  preencherSelect("novo-mat-aplic", meta.opcoes.aplicacoes, (a) => a || "(Não especificada)");
  preencherSelect("novo-mat-status", meta.opcoes.status, (s) => s);
  preencherSelect("vinc-tipo-select", meta.opcoes.tipos_relacao, (t) => t);

  document.getElementById("vinc-mat-select").innerHTML = meta.materiais_resumo
    .map((m) => {
      const dims = [m.dn ? `DN ${m.dn}` : "", m.de ? `DE ${m.de}` : ""].filter(Boolean).join(" / ");
      return `<option value="${m.id}">${m.codigo ? `[#${m.codigo}] ` : ""}${m.descricao}${dims ? ` (${dims})` : ""}</option>`;
    })
    .join("");

  document.getElementById("vinc-forn-select").innerHTML = meta.fornecedores_resumo
    .map((f) => `<option value="${f.id}">${f.razao_social}</option>`)
    .join("");

  const dataInput = document.getElementById("vinc-data-input");
  if (dataInput && !dataInput.value) {
    dataInput.value = new Date().toISOString().slice(0, 10);
  }

  await Promise.all([carregarGestaoMateriais(), carregarGestaoFornecedores(), carregarVinculos()]);
}

async function carregarGestaoMateriais() {
  const q = document.getElementById("busca-gestao-mat").value || "";
  const status = document.getElementById("filtro-status-gestao-mat").value || "";
  const params = new URLSearchParams({ q, status });
  const rows = await fetch(`${API_URL}/gestao/materiais?${params}`).then((r) => r.json());
  cadState.materiais = rows;

  const lista = document.getElementById("lista-gestao-mat");
  if (!rows.length) {
    lista.innerHTML = `<p class="muted-text">Nenhum material encontrado.</p>`;
    document.getElementById("form-edicao-mat-container").innerHTML = `<p class="muted-text">Sem item selecionado.</p>`;
    return;
  }

  if (!rows.some((r) => r.id === cadState.selectedMatId)) {
    cadState.selectedMatId = rows[0].id;
  }

  lista.innerHTML = rows.slice(0, 80).map((m) => {
    const sel = m.id === cadState.selectedMatId ? "selected" : "";
    const meta = [
      m.codigo ? `<span class="code-tag">#${m.codigo}</span>` : "",
      m.material_fabricacao,
      formatarBadgeAplicacao(m.aplicacao),
      m.dn ? `DN ${m.dn}` : "",
      m.de ? `DE ${m.de}` : "",
      m.categoria,
    ].filter(Boolean).join(" • ");
    return `
      <div class="mat-card ${sel}" onclick="selecionarGestaoMaterial(${m.id})">
        <div class="mat-card-top"><span>${m.descricao}</span><span>${m.status || "Em revisão"}</span></div>
        ${meta ? `<div class="mat-card-meta">${meta}</div>` : ""}
      </div>
    `;
  }).join("");

  renderFormEdicaoMaterial();
}

function selecionarGestaoMaterial(id) {
  cadState.selectedMatId = id;
  carregarGestaoMateriais();
}

function renderFormEdicaoMaterial() {
  const item = cadState.materiais.find((m) => m.id === cadState.selectedMatId);
  const cont = document.getElementById("form-edicao-mat-container");
  if (!item || !cadState.meta) return;

  const opts = (arr, val) => arr.map((o) => `<option value="${o}" ${o === val ? "selected" : ""}>${o || "—"}</option>`).join("");

  cont.innerHTML = `
    <h4>Editando: ${item.descricao}</h4>
    <form id="form-editar-mat-ativo" class="form-grid">
      <label>Descrição * <input type="text" name="descricao" value="${item.descricao}" required /></label>
      <label>Código (apenas dígitos) <input type="text" name="codigo" value="${item.codigo || ""}" /></label>
      <label>Categoria <select name="categoria">${opts(cadState.meta.opcoes.categorias, item.categoria)}</select></label>
      <label>Subcategoria <input type="text" name="subcategoria" value="${item.subcategoria || ""}" /></label>
      <label>Status <select name="status">${opts(cadState.meta.opcoes.status, item.status)}</select></label>
      <label>Material de fabricação <select name="material_fabricacao">${opts(cadState.meta.opcoes.materiais_fabricacao, item.material_fabricacao)}</select></label>
      <label>DN (Diâm. Nominal) <input type="text" name="dn" value="${item.dn || ""}" /></label>
      <label>DE (Diâm. Externo) <input type="text" name="de" value="${item.de || ""}" /></label>
      <label>PN <input type="text" name="pn" value="${item.pn || ""}" /></label>
      <label>Tipo de conexão <select name="tipo_conexao">${opts(cadState.meta.opcoes.conexoes, item.tipo_conexao)}</select></label>
      <label>Acionamento <select name="acionamento">${opts(cadState.meta.opcoes.acionamentos, item.acionamento)}</select></label>
      <label>Aplicação <select name="aplicacao">${opts(cadState.meta.opcoes.aplicacoes, item.aplicacao)}</select></label>
      <label>Fabricante <input type="text" name="fabricante" value="${item.fabricante || ""}" /></label>
      <label>Modelo <input type="text" name="modelo" value="${item.modelo || ""}" /></label>
      <label>Código fabricante <input type="text" name="codigo_fabricante" value="${item.codigo_fabricante || ""}" /></label>
      <label class="span-2">Palavras-chave <input type="text" name="palavras_chave" value="${item.palavras_chave || ""}" /></label>
      <label class="span-2">Descrição técnica <textarea name="descricao_tecnica" rows="2">${item.descricao_tecnica || ""}</textarea></label>
      <button type="submit" class="btn-primary span-2">💾 Salvar alterações</button>
    </form>
    <div class="danger-zone">
      <label class="checkbox-row"><input type="checkbox" id="chk-del-mat" /> Confirmo a exclusão permanente deste material</label>
      <button type="button" class="btn-danger" onclick="excluirMaterialAtivo(${item.id})">🗑️ Excluir material selecionado</button>
    </div>
  `;

  document.getElementById("form-editar-mat-ativo").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = Object.fromEntries(new FormData(e.target).entries());
    const resp = await fetch(`${API_URL}/gestao/materiais/${item.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json();
      return showToast(err.detail || "Erro ao salvar material.");
    }
    showToast("Material atualizado com sucesso!");
    await carregarModuloCadastros();
  });
}

async function excluirMaterialAtivo(id) {
  if (!document.getElementById("chk-del-mat").checked) {
    return showToast("Marque a confirmação antes de excluir.");
  }
  await fetch(`${API_URL}/gestao/materiais/${id}`, { method: "DELETE" });
  showToast("Material excluído.");
  await carregarModuloCadastros();
}

async function carregarGestaoFornecedores() {
  const q = document.getElementById("busca-gestao-forn").value || "";
  const rows = await fetch(`${API_URL}/gestao/fornecedores?q=${encodeURIComponent(q)}`).then((r) => r.json());
  cadState.fornecedores = rows;

  const lista = document.getElementById("lista-gestao-forn");
  if (!rows.length) {
    lista.innerHTML = `<p class="muted-text">Nenhum fornecedor encontrado.</p>`;
    document.getElementById("form-edicao-forn-container").innerHTML = `<p class="muted-text">Sem item selecionado.</p>`;
    return;
  }
  if (!rows.some((r) => r.id === cadState.selectedFornId)) {
    cadState.selectedFornId = rows[0].id;
  }

  lista.innerHTML = rows.map((f) => {
    const sel = f.id === cadState.selectedFornId ? "selected" : "";
    const sub = [f.cnpj ? `CNPJ: ${f.cnpj}` : "", f.contato ? `Contato: ${f.contato}` : "", f.telefone].filter(Boolean).join(" • ");
    return `
      <div class="mat-card ${sel}" onclick="selecionarGestaoFornecedor(${f.id})">
        <div class="mat-card-top"><span>${f.razao_social}</span><span>${f.qtd_cots} prop.</span></div>
        ${sub ? `<div class="mat-card-meta">${sub}</div>` : ""}
      </div>
    `;
  }).join("");

  renderFormEdicaoFornecedor();
}

function selecionarGestaoFornecedor(id) {
  cadState.selectedFornId = id;
  carregarGestaoFornecedores();
}

function renderFormEdicaoFornecedor() {
  const f = cadState.fornecedores.find((x) => x.id === cadState.selectedFornId);
  const cont = document.getElementById("form-edicao-forn-container");
  if (!f) return;

  cont.innerHTML = `
    <h4>🏢 ${f.razao_social}</h4>
    <form id="form-editar-forn-ativo" class="form-grid">
      <label>Razão social * <input type="text" name="razao_social" value="${f.razao_social}" required /></label>
      <label>Nome fantasia <input type="text" name="nome_fantasia" value="${f.nome_fantasia || ""}" /></label>
      <label>CNPJ <input type="text" name="cnpj" value="${f.cnpj || ""}" /></label>
      <label>Contato comercial <input type="text" name="contato" value="${f.contato || ""}" /></label>
      <label>E-mail <input type="email" name="email" value="${f.email || ""}" /></label>
      <label>Telefone <input type="text" name="telefone" value="${f.telefone || ""}" /></label>
      <label>Site <input type="text" name="site" value="${f.site || ""}" /></label>
      <label class="span-2">Observações <textarea name="observacoes" rows="2">${f.observacoes || ""}</textarea></label>
      <button type="submit" class="btn-primary span-2">💾 Salvar alterações</button>
    </form>
    <div class="danger-zone">
      <label class="checkbox-row"><input type="checkbox" id="chk-del-forn" /> Confirmo a exclusão permanente deste fornecedor</label>
      <button type="button" class="btn-danger" onclick="excluirFornecedorAtivo(${f.id})">🗑️ Excluir fornecedor selecionado</button>
    </div>
  `;

  document.getElementById("form-editar-forn-ativo").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = Object.fromEntries(new FormData(e.target).entries());
    const resp = await fetch(`${API_URL}/gestao/fornecedores/${f.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json();
      return showToast(err.detail || "Erro ao atualizar fornecedor.");
    }
    showToast("Fornecedor atualizado!");
    await carregarModuloCadastros();
  });
}

async function excluirFornecedorAtivo(id) {
  if (!document.getElementById("chk-del-forn").checked) {
    return showToast("Marque a confirmação antes de excluir.");
  }
  await fetch(`${API_URL}/gestao/fornecedores/${id}`, { method: "DELETE" });
  showToast("Fornecedor excluído.");
  await carregarModuloCadastros();
}

async function carregarVinculos() {
  const rows = await fetch(`${API_URL}/gestao/vinculos`).then((r) => r.json());
  document.getElementById("tabela-vinculos-tbody").innerHTML = rows.map((r) => `
    <tr>
      <td>${r.material}</td>
      <td>${r.fornecedor}</td>
      <td>${r.relacao}</td>
      <td>${r.fabricante || "—"}</td>
      <td>${r.data || "—"}</td>
    </tr>
  `).join("");
}

async function carregarModuloCotacoes() {
  garantirControlesFreteEFormatos();
  const meta = await fetch(`${API_URL}/meta-cadastros`).then((r) => r.json());
  cotState.materiaisResumo = meta.materiais_resumo || [];
  cotState.fornecedoresResumo = meta.fornecedores_resumo || [];

  const selForn = document.getElementById("cot-man-forn-select");
  selForn.innerHTML = `<option value="">-- Selecione um fornecedor --</option>` +
    cotState.fornecedoresResumo.map((f) => `<option value="${f.id}">${f.razao_social}</option>`).join("");

  const selMat = document.getElementById("cot-item-mat");
  selMat.innerHTML = cotState.materiaisResumo
    .map((m) => {
      const dims = [m.dn ? `DN ${m.dn}` : "", m.de ? `DE ${m.de}` : ""].filter(Boolean).join(" / ");
      return `<option value="${m.id}">${m.codigo ? `[#${m.codigo}] ` : ""}${m.descricao}${dims ? ` (${dims})` : ""}</option>`;
    })
    .join("");

  const hoje = new Date().toISOString().slice(0, 10);
  if (!document.getElementById("cot-man-data").value) {
    document.getElementById("cot-man-data").value = hoje;
  }

  renderDraftCotacao();
  await carregarHistoricoCotacoes();
}

function renderDraftCotacao() {
  const tbody = document.getElementById("cot-draft-tbody");
  if (!cotState.draftItens.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum item adicionado ainda.</td></tr>`;
    document.getElementById("cot-draft-total").textContent = `Total da Cotação: ${fmtBRL(0)}`;
    return;
  }

  let total = 0;
  tbody.innerHTML = cotState.draftItens.map((it, idx) => {
    const sub = it.quantidade * it.preco_unitario;
    total += sub;
    return `
      <tr>
        <td>${it.material_label}</td>
        <td>${it.quantidade}</td>
        <td>${it.unidade}</td>
        <td>${fmtBRL(it.preco_unitario)}</td>
        <td><strong>${fmtBRL(sub)}</strong></td>
        <td>${it.prazo_entrega || "—"}</td>
        <td><button type="button" class="btn-link-danger" onclick="removerDraftItem(${idx})">✖ Remover</button></td>
      </tr>
    `;
  }).join("");

  document.getElementById("cot-draft-total").textContent = `Total da Cotação: ${fmtBRL(total)}`;
}

function removerDraftItem(idx) {
  cotState.draftItens.splice(idx, 1);
  renderDraftCotacao();
}

async function carregarHistoricoCotacoes() {
  const q = document.getElementById("busca-cotacoes").value || "";
  const rows = await fetch(`${API_URL}/cotacoes?q=${encodeURIComponent(q)}`).then((r) => r.json());
  cotState.cotacoes = rows;

  const lista = document.getElementById("lista-cotacoes");
  if (!rows.length) {
    lista.innerHTML = `<p class="muted-text">Nenhuma cotação encontrada.</p>`;
    document.getElementById("detalhe-cotacao-container").innerHTML = `<p class="muted-text">Sem cotação selecionada.</p>`;
    return;
  }

  if (!rows.some((r) => r.id === cotState.selectedCotId)) {
    cotState.selectedCotId = rows[0].id;
  }

  lista.innerHTML = rows.map((c) => {
    const sel = c.id === cotState.selectedCotId ? "selected" : "";
    return `
      <div class="mat-card ${sel}" onclick="selecionarCotacao(${c.id})">
        <div class="mat-card-top">
          <span>${c.processo}</span>
          <span class="price-tag">${fmtBRL(c.valor_total)}</span>
        </div>
        <div class="mat-card-meta">
          📅 ${c.data_cotacao || "—"} • ${c.frete ? `🚚 ${c.frete} • ` : ""}${c.qtd_itens} item(ns) • ${c.qtd_fornecedores} fornecedor(es)
        </div>
      </div>
    `;
  }).join("");

  await carregarDetalheCotacao(cotState.selectedCotId);
}

async function selecionarCotacao(id) {
  cotState.selectedCotId = id;
  await carregarHistoricoCotacoes();
}

async function carregarDetalheCotacao(id) {
  const cont = document.getElementById("detalhe-cotacao-container");
  if (!id) return;
  const data = await fetch(`${API_URL}/cotacoes/${id}`).then((r) => r.json());
  const { cotacao: c, itens } = data;

  cont.innerHTML = `
    <div class="detail-header">
      <div>
        <h3>${c.processo}</h3>
        <p class="muted-text">
          Data: ${c.data_cotacao || "—"}
          ${c.frete ? ` • Frete: <strong>${c.frete}</strong>` : ""}
          ${c.observacoes ? ` • ${c.observacoes}` : ""}
        </p>
      </div>
      <button type="button" class="btn-danger" onclick="excluirCotacaoAtiva(${c.id})">🗑️ Excluir</button>
    </div>

    <div class="table-container" style="margin-top: 0.85rem;">
      <table>
        <thead>
          <tr><th>Material</th><th>Fornecedor</th><th>Qtd</th><th>Unit.</th><th>Total</th></tr>
        </thead>
        <tbody>
          ${itens.map((it) => `
            <tr>
              <td>${it.material}</td>
              <td>${it.fornecedor}</td>
              <td>${it.quantidade} ${it.unidade}</td>
              <td>${fmtBRL(it.preco_unitario)}</td>
              <td><strong>${fmtBRL(it.subtotal)}</strong></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

async function excluirCotacaoAtiva(id) {
  await fetch(`${API_URL}/cotacoes/${id}`, { method: "DELETE" });
  showToast("Cotação excluída.");
  await carregarHistoricoCotacoes();
  await carregarResumoEFiltros();
}

function garantirEstruturaAnexosBackup() {
  const viewPlace = document.getElementById("view-placeholder");
  if (!viewPlace || document.getElementById("anexos-backup-workspace")) return;

  viewPlace.innerHTML = `
    <div id="anexos-backup-workspace" class="workspace-stack">
      <div class="card">
        <div class="detail-header">
          <div>
            <h3>📎 Anexos & Backup</h3>
            <p class="muted-text">Envio e download de documentos via JSON Base64 e cópia/restauração do banco de dados.</p>
          </div>
          <div class="subtabs">
            <button type="button" class="tab-btn active" data-abmode="anexos">📎 Anexos</button>
            <button type="button" class="tab-btn" data-abmode="backup">💾 Backup & Restauração</button>
          </div>
        </div>
      </div>

      <div id="ab-mode-anexos" class="two-col-grid">
        <div class="card">
          <h4>Novo Anexo (Base64)</h4>
          <form id="form-upload-anexo" class="form-grid">
            <label>Vincular a
              <select id="anexo-entidade-tipo">
                <option value="geral">Geral</option>
                <option value="material">Material</option>
                <option value="fornecedor">Fornecedor</option>
                <option value="cotacao">Cotação / Processo</option>
              </select>
            </label>
            <label id="anexo-entidade-id-wrap" class="hidden">Registro vinculado
              <select id="anexo-entidade-id"></select>
            </label>
            <label>Tipo de documento
              <input type="text" id="anexo-tipo-doc" value="Proposta / Catálogo" placeholder="Ex: Datasheet, Proposta, ART..." />
            </label>
            <label class="span-2">Arquivo
              <input type="file" id="arq-anexo" required />
            </label>
            <label class="span-2">Observações
              <textarea id="anexo-obs" rows="2" placeholder="Observações opcionais..."></textarea>
            </label>
            <button type="submit" id="btn-submit-anexo" class="btn-primary span-2">📤 Anexar arquivo</button>
          </form>
          <div id="anexo-upload-feedback" class="import-feedback"></div>
        </div>

        <div class="card">
          <div class="detail-header">
            <h4>Arquivos Anexados</h4>
            <input type="text" id="busca-anexos" placeholder="🔍 Filtrar anexos..." />
          </div>
          <div class="table-container" style="margin-top: 0.75rem;">
            <table>
              <thead>
                <tr>
                  <th>Arquivo</th>
                  <th>Tipo</th>
                  <th>Vínculo</th>
                  <th>Data</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody id="tabela-anexos-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>

      <div id="ab-mode-backup" class="two-col-grid hidden">
        <div class="card">
          <h4>Exportar Backup (.db em Base64)</h4>
          <p class="muted-text">Gera e baixa uma cópia completa do banco de dados <code>central.db</code>.</p>
          <button type="button" id="btn-exportar-backup" class="btn-primary" style="margin-top: 0.75rem;">⬇️ Baixar backup do banco</button>
          <div id="backup-export-feedback" class="import-feedback"></div>
        </div>

        <div class="card">
          <h4>Restaurar Backup (.db via Base64)</h4>
          <p class="muted-text">Envia um arquivo <code>.db</code> em Base64 para restaurar os dados (salva uma cópia de segurança automática antes).</p>
          <form id="form-restaurar-backup" class="form-grid" style="margin-top: 0.75rem;">
            <label class="span-2">Arquivo de backup (.db)
              <input type="file" id="arq-backup" accept=".db,.sqlite,.sqlite3" required />
            </label>
            <button type="submit" id="btn-restaurar-backup" class="btn-danger span-2">♻️ Restaurar banco de dados</button>
          </form>
          <div id="backup-restore-feedback" class="import-feedback"></div>
        </div>
      </div>
    </div>
  `;

  document.querySelectorAll("[data-abmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-abmode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const mode = btn.dataset.abmode;
      document.getElementById("ab-mode-anexos").classList.toggle("hidden", mode !== "anexos");
      document.getElementById("ab-mode-backup").classList.toggle("hidden", mode !== "backup");
    });
  });

  document.getElementById("anexo-entidade-tipo").addEventListener("change", atualizarComboEntidadeAnexo);
  document.getElementById("busca-anexos").addEventListener("input", carregarListaAnexos);

  document.getElementById("form-upload-anexo").addEventListener("submit", async (e) => {
    e.preventDefault();
    const arq = document.getElementById("arq-anexo").files[0];
    const btn = document.getElementById("btn-submit-anexo");
    if (!arq) {
      setFeedback("anexo-upload-feedback", "error", "⚠️ Selecione um arquivo para anexar.");
      return;
    }

    const textoOrig = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span> Codificando e enviando...`;
    setFeedback("anexo-upload-feedback", "", `<span class="spinner"></span> <span>Enviando <strong>${arq.name}</strong> em Base64...</span>`);

    try {
      const fileBase64 = await lerArquivoComoBase64(arq);
      const et = document.getElementById("anexo-entidade-tipo").value;
      const eidRaw = document.getElementById("anexo-entidade-id").value;
      const payload = {
        filename: arq.name,
        file_base64: fileBase64,
        entidade_tipo: et,
        entidade_id: et === "geral" || !eidRaw ? null : Number(eidRaw),
        tipo_documento: document.getElementById("anexo-tipo-doc").value || "Documento técnico",
        observacoes: document.getElementById("anexo-obs").value || "",
      };

      const resp = await fetch(`${API_URL}/anexos/upload-json`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setFeedback("anexo-upload-feedback", "error", `❌ <span>${data.detail || "Falha ao anexar."}</span>`);
        return;
      }

      e.target.reset();
      document.getElementById("anexo-entidade-tipo").value = "geral";
      atualizarComboEntidadeAnexo();
      setFeedback("anexo-upload-feedback", "success", `✅ <span>Anexo <strong>${data.nome_original}</strong> salvo (${data.tamanho_kb} KB).</span>`);
      showToast("Anexo salvo com sucesso!");
      await Promise.all([carregarListaAnexos(), carregarResumoEFiltros()]);
    } catch (err) {
      setFeedback("anexo-upload-feedback", "error", `❌ <span>${err.message}</span>`);
    } finally {
      btn.disabled = false;
      btn.innerHTML = textoOrig;
    }
  });

  document.getElementById("btn-exportar-backup").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const textoOrig = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span> Gerando backup...`;
    setFeedback("backup-export-feedback", "", `<span class="spinner"></span> <span>Preparando arquivo do banco em Base64...</span>`);

    try {
      const resp = await fetch(`${API_URL}/backup/exportar-json`);
      const data = await resp.json();
      if (!resp.ok) {
        setFeedback("backup-export-feedback", "error", `❌ <span>${data.detail || "Erro ao exportar backup."}</span>`);
        return;
      }
      dispararDownloadBase64(data.filename, data.file_base64);
      setFeedback("backup-export-feedback", "success", `✅ <span>Backup <strong>${data.filename}</strong> (${data.tamanho_kb} KB) baixado.</span>`);
      showToast("Backup exportado!");
    } catch (err) {
      setFeedback("backup-export-feedback", "error", `❌ <span>${err.message}</span>`);
    } finally {
      btn.disabled = false;
      btn.innerHTML = textoOrig;
    }
  });

  document.getElementById("form-restaurar-backup").addEventListener("submit", async (e) => {
    e.preventDefault();
    const arq = document.getElementById("arq-backup").files[0];
    const btn = document.getElementById("btn-restaurar-backup");
    if (!arq) {
      setFeedback("backup-restore-feedback", "error", "⚠️ Selecione um arquivo .db para restaurar.");
      return;
    }

    const textoOrig = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span> Restaurando...`;
    setFeedback("backup-restore-feedback", "", `<span class="spinner"></span> <span>Enviando backup <strong>${arq.name}</strong> em Base64...</span>`);

    try {
      const fileBase64 = await lerArquivoComoBase64(arq);
      const resp = await fetch(`${API_URL}/backup/restaurar-json`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: arq.name, file_base64: fileBase64 }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setFeedback("backup-restore-feedback", "error", `❌ <span>${data.detail || "Falha ao restaurar backup."}</span>`);
        return;
      }
      e.target.reset();
      setFeedback("backup-restore-feedback", "success", `✅ <span>Banco restaurado a partir de <strong>${data.filename}</strong> (${data.tamanho_kb} KB).</span>`);
      showToast("Banco de dados restaurado!");
      await Promise.all([carregarResumoEFiltros(), carregarMateriais(), carregarListaAnexos()]);
    } catch (err) {
      setFeedback("backup-restore-feedback", "error", `❌ <span>${err.message}</span>`);
    } finally {
      btn.disabled = false;
      btn.innerHTML = textoOrig;
    }
  });
}

function atualizarComboEntidadeAnexo() {
  const tipo = document.getElementById("anexo-entidade-tipo")?.value || "geral";
  const wrap = document.getElementById("anexo-entidade-id-wrap");
  const sel = document.getElementById("anexo-entidade-id");
  if (!wrap || !sel || !anxState.meta) return;

  if (tipo === "geral") {
    wrap.classList.add("hidden");
    sel.innerHTML = "";
    return;
  }

  wrap.classList.remove("hidden");
  if (tipo === "material") {
    sel.innerHTML = (anxState.meta.materiais_resumo || [])
      .map((m) => `<option value="${m.id}">${m.codigo ? `[#${m.codigo}] ` : ""}${m.descricao}</option>`)
      .join("");
  } else if (tipo === "fornecedor") {
    sel.innerHTML = (anxState.meta.fornecedores_resumo || [])
      .map((f) => `<option value="${f.id}">${f.razao_social}</option>`)
      .join("");
  } else if (tipo === "cotacao") {
    sel.innerHTML = (anxState.meta.cotacoes_resumo || [])
      .map((c) => `<option value="${c.id}">${c.processo} (${c.data_cotacao || "—"})</option>`)
      .join("");
  }
}

async function carregarModuloAnexosBackup() {
  garantirEstruturaAnexosBackup();
  anxState.meta = await fetch(`${API_URL}/meta-cadastros`).then((r) => r.json());
  atualizarComboEntidadeAnexo();
  await carregarListaAnexos();
}

async function carregarListaAnexos() {
  const tbody = document.getElementById("tabela-anexos-tbody");
  if (!tbody) return;
  const q = document.getElementById("busca-anexos")?.value || "";
  const rows = await fetch(`${API_URL}/anexos?q=${encodeURIComponent(q)}`).then((r) => r.json());
  anxState.anexos = rows;

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text">Nenhum anexo encontrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = rows.map((a) => `
    <tr>
      <td>
        <strong>${a.nome_original}</strong>
        <div class="muted-text">${a.tamanho_kb} KB${a.observacoes ? ` • ${a.observacoes}` : ""}</div>
      </td>
      <td>${a.tipo_documento}</td>
      <td>${a.referencia}</td>
      <td>${a.data_upload || "—"}</td>
      <td>
        ${a.arquivo_disponivel ? `<button type="button" class="btn-link" onclick="baixarAnexoPorId(${a.id})">⬇️ Baixar</button>` : `<span class="muted-text">Sem arquivo</span>`}
        <button type="button" class="btn-link-danger" onclick="excluirAnexoPorId(${a.id})">✖</button>
      </td>
    </tr>
  `).join("");
}

async function baixarAnexoPorId(id) {
  const resp = await fetch(`${API_URL}/anexos/${id}/download-json`);
  const data = await resp.json();
  if (!resp.ok) {
    return showToast(data.detail || "Não foi possível baixar o anexo.");
  }
  dispararDownloadBase64(data.filename, data.file_base64);
  showToast(`Baixando "${data.filename}"...`);
}

async function excluirAnexoPorId(id) {
  await fetch(`${API_URL}/anexos/${id}`, { method: "DELETE" });
  showToast("Anexo removido.");
  await Promise.all([carregarListaAnexos(), carregarResumoEFiltros()]);
}

let debounceTimer;
document.getElementById("filtro-busca").addEventListener("input", () => {
  clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => { state.page = 1; carregarMateriais(); }, 250);
});

["filtro-categoria", "filtro-material", "filtro-status", "filtro-ordem"].forEach((id) => {
  document.getElementById(id).addEventListener("change", () => { state.page = 1; carregarMateriais(); });
});

document.getElementById("filtro-tamanho").addEventListener("change", (e) => {
  state.pageSize = Number(e.target.value);
  state.page = 1;
  carregarMateriais();
});

document.getElementById("btn-pag-ant").addEventListener("click", () => {
  if (state.page > 1) { state.page--; carregarMateriais(); }
});
document.getElementById("btn-pag-prox").addEventListener("click", () => {
  state.page++; carregarMateriais();
});

document.getElementById("btn-modo-cards").addEventListener("click", (e) => {
  state.viewMode = "cards";
  e.target.classList.add("active");
  document.getElementById("btn-modo-tabela").classList.remove("active");
  document.getElementById("lista-cards").classList.remove("hidden");
  document.getElementById("lista-tabela").classList.add("hidden");
});

document.getElementById("btn-modo-tabela").addEventListener("click", (e) => {
  state.viewMode = "table";
  e.target.classList.add("active");
  document.getElementById("btn-modo-cards").classList.remove("active");
  document.getElementById("lista-tabela").classList.remove("hidden");
  document.getElementById("lista-cards").classList.add("hidden");
});

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;

    document.getElementById("view-catalogo").classList.toggle("active", view === "catalogo");
    document.getElementById("view-cadastros").classList.toggle("active", view === "cadastros");
    document.getElementById("view-cotacoes").classList.toggle("active", view === "cotacoes");
    document.getElementById("view-placeholder").classList.toggle(
      "active",
      view !== "catalogo" && view !== "cadastros" && view !== "cotacoes"
    );

    if (view === "cadastros") {
      await carregarModuloCadastros();
    } else if (view === "cotacoes") {
      await carregarModuloCotacoes();
    } else if (view === "catalogo") {
      await carregarResumoEFiltros();
      await carregarMateriais();
    } else if (view === "anexos" || view === "backup" || /anexo|backup/i.test(btn.textContent || "")) {
      await carregarModuloAnexosBackup();
    } else {
      document.getElementById("placeholder-titulo").textContent = btn.textContent;
    }
  });
});

document.querySelectorAll(".main-subtabs .tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".main-subtabs .tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll(".subtab-panel").forEach((p) => {
      p.classList.add("hidden");
      p.classList.remove("active");
    });
    const target = document.getElementById(btn.dataset.subtab);
    target.classList.remove("hidden");
    target.classList.add("active");
  });
});

document.querySelectorAll("[data-matmode]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-matmode]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    ["edit", "new", "import"].forEach((m) => {
      document.getElementById(`mat-mode-${m}`).classList.toggle("hidden", m !== btn.dataset.matmode);
    });
  });
});

document.querySelectorAll("[data-fornmode]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-fornmode]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("forn-mode-dir").classList.toggle("hidden", btn.dataset.fornmode !== "dir");
    document.getElementById("forn-mode-new").classList.toggle("hidden", btn.dataset.fornmode !== "new");
  });
});

document.querySelectorAll("[data-cotmode]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    document.querySelectorAll("[data-cotmode]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    ["manual", "import", "historico"].forEach((m) => {
      document.getElementById(`cot-mode-${m}`).classList.toggle("hidden", m !== btn.dataset.cotmode);
    });
    if (btn.dataset.cotmode === "historico") {
      await carregarHistoricoCotacoes();
    }
  });
});

document.getElementById("form-novo-material").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const payload = Object.fromEntries(fd.entries());
  payload.forcar_similar = fd.get("forcar_similar") === "on";
  const resp = await fetch(`${API_URL}/gestao/materiais`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json();
    return showToast(err.detail || "Não foi possível cadastrar o material.");
  }
  e.target.reset();
  showToast("Material cadastrado no catálogo!");
  await carregarModuloCadastros();
});

document.getElementById("btn-preencher-specs").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const textoOrig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Analisando descrições...`;
  try {
    const res = await fetch(`${API_URL}/gestao/materiais/preencher-specs`, { method: "POST" }).then((r) => r.json());
    showToast(`${res.atualizados} material(is) atualizado(s)!`);
    await carregarModuloCadastros();
  } finally {
    btn.disabled = false;
    btn.innerHTML = textoOrig;
  }
});

document.getElementById("form-import-base").addEventListener("submit", async (e) => {
  e.preventDefault();
  const arq = document.getElementById("arq-base-itens").files[0];
  const btn = document.getElementById("btn-submit-import-base");

  if (!arq) {
    setFeedback("import-base-feedback", "error", `⚠️ Selecione um arquivo antes de importar.`);
    return;
  }

  const textoOrig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Lendo e enviando arquivo...`;
  setFeedback("import-base-feedback", "", `<span class="spinner"></span> <span>Lendo <strong>${arq.name}</strong> e importando itens no banco...</span>`);

  try {
    const fileBase64 = await lerArquivoComoBase64(arq);
    const payload = {
      filename: arq.name,
      file_base64: fileBase64,
      nome_aba: document.getElementById("nome-aba-base").value || "Base de itens",
      sobrescrever_existentes: document.getElementById("sobrescrever-base").checked,
    };

    const resp = await fetch(`${API_URL}/gestao/materiais/importar-base-json`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const rawText = await resp.text();
    let data = {};
    try { data = JSON.parse(rawText); } catch { data = { detail: rawText || `Erro HTTP ${resp.status}` }; }

    if (!resp.ok) {
      const msgErro = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : (data.detail || `Falha (HTTP ${resp.status})`);
      setFeedback("import-base-feedback", "error", `❌ <span>${msgErro}</span>`);
      showToast("Erro ao importar arquivo.");
      return;
    }

    setFeedback(
      "import-base-feedback",
      "success",
      `✅ <span>Importação concluída! <strong>${data.inseridos}</strong> novo(s), <strong>${data.atualizados}</strong> complementado(s) sem perder dados e <strong>${data.ignorados}</strong> mantido(s) (de ${data.linhas_lidas} linhas válidas).</span>`
    );
    showToast(`Importados: ${data.inseridos} novos!`);
    await carregarModuloCadastros();
    await carregarResumoEFiltros();
  } catch (err) {
    setFeedback("import-base-feedback", "error", `❌ <span>${err.message}</span>`);
  } finally {
    btn.disabled = false;
    btn.innerHTML = textoOrig;
  }
});

document.getElementById("form-novo-fornecedor").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = Object.fromEntries(new FormData(e.target).entries());
  const resp = await fetch(`${API_URL}/gestao/fornecedores`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json();
    return showToast(err.detail || "Erro ao cadastrar fornecedor.");
  }
  e.target.reset();
  showToast("Fornecedor cadastrado!");
  await carregarModuloCadastros();
});

document.getElementById("form-novo-vinculo").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = Object.fromEntries(new FormData(e.target).entries());
  payload.material_id = Number(payload.material_id);
  payload.fornecedor_id = Number(payload.fornecedor_id);
  await fetch(`${API_URL}/gestao/vinculos`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  showToast("Vínculo salvo!");
  await carregarModuloCadastros();
});

document.getElementById("btn-sincronizar-vinc").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const textoOrig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Sincronizando...`;
  try {
    const res = await fetch(`${API_URL}/gestao/vinculos/sincronizar`, { method: "POST" }).then((r) => r.json());
    showToast(`${res.criados} vínculo(s) sincronizado(s)!`);
    await carregarModuloCadastros();
  } finally {
    btn.disabled = false;
    btn.innerHTML = textoOrig;
  }
});

document.getElementById("btn-add-cot-item").addEventListener("click", () => {
  const selMat = document.getElementById("cot-item-mat");
  const materialId = Number(selMat.value);
  const materialLabel = selMat.options[selMat.selectedIndex]?.text || "";
  const qtd = Number(document.getElementById("cot-item-qtd").value || 1);
  const unid = (document.getElementById("cot-item-unid").value || "un").trim();
  const preco = Number(document.getElementById("cot-item-preco").value || 0);
  const prazo = (document.getElementById("cot-item-prazo").value || "").trim();
  const obs = (document.getElementById("cot-item-obs").value || "").trim();

  if (!materialId || preco <= 0) {
    return showToast("Selecione o material e informe um preço unitário maior que zero.");
  }

  cotState.draftItens.push({
    material_id: materialId,
    material_label: materialLabel,
    quantidade: qtd > 0 ? qtd : 1,
    unidade: unid || "un",
    preco_unitario: preco,
    prazo_entrega: prazo,
    observacoes: obs,
  });

  document.getElementById("cot-item-preco").value = "";
  document.getElementById("cot-item-prazo").value = "";
  document.getElementById("cot-item-obs").value = "";
  renderDraftCotacao();
});

document.getElementById("btn-salvar-cotacao-manual").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const processo = (document.getElementById("cot-man-processo").value || "").trim();
  const dataCot = document.getElementById("cot-man-data").value || "";
  const freteMan = document.getElementById("cot-man-frete")?.value || "";
  const fornIdRaw = document.getElementById("cot-man-forn-select").value;
  const fornNovo = (document.getElementById("cot-man-forn-novo").value || "").trim();
  const obs = (document.getElementById("cot-man-obs").value || "").trim();

  if (!processo) {
    setFeedback("cot-manual-feedback", "error", "⚠️ Informe o código ou nome do processo.");
    return;
  }
  if (!fornIdRaw && !fornNovo) {
    setFeedback("cot-manual-feedback", "error", "⚠️ Selecione um fornecedor cadastrado ou digite o nome de um novo.");
    return;
  }
  if (!cotState.draftItens.length) {
    setFeedback("cot-manual-feedback", "error", "⚠️ Adicione ao menos um item na lista antes de salvar.");
    return;
  }

  const textoOrig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Salvando cotação...`;
  setFeedback("cot-manual-feedback", "", `<span class="spinner"></span> <span>Gravando processo e itens no banco...</span>`);

  try {
    const payload = {
      processo,
      data_cotacao: dataCot,
      fornecedor_id: fornIdRaw ? Number(fornIdRaw) : null,
      fornecedor_nome: fornNovo,
      frete: freteMan,
      observacoes: obs,
      itens: cotState.draftItens.map((it) => ({
        material_id: it.material_id,
        quantidade: it.quantidade,
        unidade: it.unidade,
        preco_unitario: it.preco_unitario,
        prazo_entrega: it.prazo_entrega,
        observacoes: it.observacoes,
      })),
    };

    const resp = await fetch(`${API_URL}/cotacoes/manual`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setFeedback("cot-manual-feedback", "error", `❌ <span>${data.detail || "Erro ao salvar cotação."}</span>`);
      return;
    }

    cotState.draftItens = [];
    document.getElementById("cot-man-processo").value = "";
    document.getElementById("cot-man-forn-novo").value = "";
    document.getElementById("cot-man-obs").value = "";
    if (document.getElementById("cot-man-frete")) document.getElementById("cot-man-frete").value = "";
    renderDraftCotacao();

    setFeedback("cot-manual-feedback", "success", `✅ <span>Cotação salva com <strong>${data.itens_inseridos}</strong> item(ns)${data.frete ? ` • Frete <strong>${data.frete}</strong>` : ""}!</span>`);
    showToast("Cotação registrada com sucesso!");
    await carregarModuloCotacoes();
    await carregarResumoEFiltros();
  } catch (err) {
    setFeedback("cot-manual-feedback", "error", `❌ <span>Falha de conexão (${err.message}).</span>`);
  } finally {
    btn.disabled = false;
    btn.innerHTML = textoOrig;
  }
});

let pdfPreviewState = null;
function pdfEscape(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function renderPdfPreview(data) {
  pdfPreviewState = data;
  const panel = document.getElementById("pdf-preview-panel");
  const itens = data.itens || [];
  document.getElementById("pdf-preview-summary").textContent = `${data.arquivo || data.filename || "PDF"} • ${data.paginas} página(s) • ${itens.length} item(ns) candidato(s)`;
  const meta = [
    `Fornecedor sugerido: ${data.fornecedor_sugerido || "Não identificado"}`,
    `CNPJ: ${data.cnpj || "Não identificado"}`,
    `Proposta: ${data.numero_proposta || "Não identificada"}`,
    `Data: ${data.data_cotacao_sugerida || "Não identificada"}`,
    `Frete: ${data.frete_sugerido || "Não identificado"}`,
    `OCR: ${data.paginas_ocr || 0} página(s)`
  ];
  document.getElementById("pdf-preview-meta").innerHTML = meta.map(x => `<span>${pdfEscape(x)}</span>`).join("");
  document.getElementById("pdf-preview-rows").innerHTML = itens.map((it, i) => `
    <tr data-index="${i}">
      <td><input data-field="codigo" value="${pdfEscape(it.codigo)}" aria-label="Código"></td>
      <td><input class="desc" data-field="descricao" value="${pdfEscape(it.descricao)}" aria-label="Descrição"></td>
      <td><input data-field="quantidade" type="number" min="0.0001" step="any" value="${pdfEscape(it.quantidade)}" aria-label="Quantidade"></td>
      <td><input data-field="unidade" value="${pdfEscape(it.unidade || "un")}" aria-label="Unidade"></td>
      <td><input class="price" data-field="preco_unitario" value="${pdfEscape(Number(it.preco_unitario).toFixed(2))}" aria-label="Preço unitário"></td>
      <td><input data-field="prazo_entrega" value="${pdfEscape(it.prazo_entrega)}" aria-label="Prazo"></td>
      <td>${pdfEscape(it.pagina)}</td>
      <td class="pdf-confidence ${pdfEscape(it.confianca)}">${pdfEscape(it.confianca)}${it.origem_leitura === "ocr" ? " • OCR" : ""}</td>
      <td><input type="checkbox" data-field="incluir" ${it.revisar ? "" : "checked"} aria-label="Incluir item"></td>
    </tr>`).join("");
  const avisos = data.avisos || [];
  document.getElementById("pdf-preview-warnings").textContent = avisos.length ? `Avisos de OCR: ${avisos.join(" | ")}` : "Confira especialmente os itens marcados com confiança média ou baixa. A classificação é indicativa, não uma garantia de acerto.";
  panel.classList.remove("hidden");
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}
function lerItensRevisadosPdf() {
  return [...document.querySelectorAll("#pdf-preview-rows tr")].filter(tr => tr.querySelector('[data-field="incluir"]')?.checked).map(tr => {
    const get = (f) => tr.querySelector(`[data-field="${f}"]`)?.value ?? "";
    return { codigo:get("codigo"), tag:get("tag"), descricao:get("descricao"), descricao_tecnica:get("descricao_tecnica"), quantidade:Number(get("quantidade")), unidade:get("unidade") || "un", preco_unitario:Number(String(get("preco_unitario")).replace(/\./g,".").replace(",",".")), prazo_entrega:get("prazo_entrega") };
  }).filter(it => it.descricao.trim() && Number.isFinite(it.quantidade) && it.quantidade > 0 && Number.isFinite(it.preco_unitario) && it.preco_unitario > 0);
}

document.getElementById("btn-cancelar-preview")?.addEventListener("click", () => {
  pdfPreviewState = null;
  document.getElementById("pdf-preview-panel")?.classList.add("hidden");
  setFeedback("import-cot-feedback", "", "Pré-leitura cancelada. Nenhum dado foi gravado.");
});

document.getElementById("btn-confirmar-preview")?.addEventListener("click", async () => {
  if (!pdfPreviewState) return;
  const itens = lerItensRevisadosPdf();
  if (!itens.length) { setFeedback("import-cot-feedback", "error", "Selecione ao menos um item válido para importar."); return; }
  const btn = document.getElementById("btn-confirmar-preview");
  btn.disabled = true;
  const original = btn.textContent;
  btn.textContent = "Importando itens conferidos...";
  try {
    const payloadJson = {
      fornecedor: document.getElementById("forn-padrao-cotacao").value || pdfPreviewState.fornecedor_sugerido || "",
      data_cotacao: document.getElementById("data-import-cotacao").value || pdfPreviewState.data_cotacao_sugerida || "",
      frete: document.getElementById("frete-import-cotacao")?.value || pdfPreviewState.frete_sugerido || "",
      itens
    };
    if (!payloadJson.fornecedor.trim()) throw new Error("Informe o fornecedor antes de importar.");
    const blob = new Blob([JSON.stringify(payloadJson)], {type:"application/json"});
    const b64 = await new Promise((resolve,reject) => { const r=new FileReader(); r.onload=()=>resolve(String(r.result).split(",")[1] || ""); r.onerror=()=>reject(new Error("Falha ao preparar os itens revisados.")); r.readAsDataURL(blob); });
    const req = {
      filename: `${pdfPreviewState.arquivo || "cotacao"}.json`, file_base64:b64,
      processo: document.getElementById("proc-import-cotacao").value || pdfPreviewState.numero_proposta || pdfPreviewState.arquivo || "Cotação PDF",
      data_cotacao: payloadJson.data_cotacao, fornecedor_padrao:payloadJson.fornecedor,
      frete_padrao:payloadJson.frete, criar_materiais_faltantes:document.getElementById("criar-mat-faltantes").checked
    };
    const resp = await fetch(`${API_URL}/cotacoes/importar-json`, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(req)});
    const data = await resp.json().catch(()=>({detail:`Erro HTTP ${resp.status}`}));
    if (!resp.ok) throw new Error(data.detail || `Falha HTTP ${resp.status}`);
    setFeedback("import-cot-feedback", "success", `✅ Cotação importada: <strong>${data.itens_inseridos}</strong> item(ns), <strong>${data.materiais_criados}</strong> material(is) novo(s).`);
    document.getElementById("pdf-preview-panel").classList.add("hidden");
    pdfPreviewState = null;
    await carregarModuloCotacoes(); await carregarResumoEFiltros();
  } catch(err) { setFeedback("import-cot-feedback", "error", `❌ ${pdfEscape(err.message)}`); }
  finally { btn.disabled=false; btn.textContent=original; }
});

document.getElementById("form-import-cotacao").addEventListener("submit", async (e) => {
  e.preventDefault();
  const arq = document.getElementById("arq-cotacao").files[0];
  const btn = document.getElementById("btn-submit-import-cotacao");
  if (!arq) { setFeedback("import-cot-feedback", "error", "⚠️ Selecione um arquivo antes de importar."); return; }
  const textoOrig = btn.innerHTML; btn.disabled=true; btn.innerHTML=`<span class="spinner"></span> Lendo arquivo...`;
  setFeedback("import-cot-feedback", "", `<span class="spinner"></span> <span>Processando <strong>${pdfEscape(arq.name)}</strong>...</span>`);
  try {
    const fileBase64 = await lerArquivoComoBase64(arq);
    const payload = { filename:arq.name, file_base64:fileBase64, processo:document.getElementById("proc-import-cotacao").value||"", data_cotacao:document.getElementById("data-import-cotacao").value||"", nome_aba:document.getElementById("nome-aba-cotacao").value||"", fornecedor_padrao:document.getElementById("forn-padrao-cotacao").value||"", frete_padrao:document.getElementById("frete-import-cotacao")?.value||"", criar_materiais_faltantes:document.getElementById("criar-mat-faltantes").checked };
    if (arq.name.toLowerCase().endsWith(".pdf")) {
      const resp = await fetch(`${API_URL}/cotacoes/pdf/preview`, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      const data = await resp.json().catch(()=>({detail:`Erro HTTP ${resp.status}`}));
      if (!resp.ok) throw new Error(data.detail || `Falha HTTP ${resp.status}`);
      data.arquivo = arq.name; renderPdfPreview(data);
      setFeedback("import-cot-feedback", "success", `Pré-leitura concluída: ${data.itens.length} item(ns) candidato(s). Nada foi salvo ainda.`);
    } else {
      const resp = await fetch(`${API_URL}/cotacoes/importar-json`, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      const data = await resp.json().catch(()=>({detail:`Erro HTTP ${resp.status}`}));
      if (!resp.ok) throw new Error(data.detail || `Falha HTTP ${resp.status}`);
      setFeedback("import-cot-feedback", "success", `✅ Processo <strong>${pdfEscape(data.processo)}</strong> importado. <strong>${data.itens_inseridos}</strong> proposta(s), <strong>${data.materiais_criados}</strong> material(is) novo(s).`);
      await carregarModuloCotacoes(); await carregarResumoEFiltros();
    }
  } catch(err) { setFeedback("import-cot-feedback", "error", `❌ ${pdfEscape(err.message)}`); }
  finally { btn.disabled=false; btn.innerHTML=textoOrig; }
});

document.getElementById("busca-gestao-mat").addEventListener("input", carregarGestaoMateriais);
document.getElementById("filtro-status-gestao-mat").addEventListener("change", carregarGestaoMateriais);
document.getElementById("busca-gestao-forn").addEventListener("input", carregarGestaoFornecedores);
document.getElementById("busca-cotacoes").addEventListener("input", carregarHistoricoCotacoes);
document.getElementById("btn-atualizar-cotacoes").addEventListener("click", carregarHistoricoCotacoes);

(async () => {
  await carregarResumoEFiltros();
  await carregarMateriais();
})();