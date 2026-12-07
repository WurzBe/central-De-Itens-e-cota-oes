const API_BASE = (() => {
  if (window.location.port === "8000") return "/api";
  const host = window.location.hostname;
  if (host === "localhost" || host === "127.0.0.1") {
    return "http://127.0.0.1:8000/api";
  }
  return "/api";
})();

const state = {
  materiais: [],
  fornecedores: [],
  cotacoes: [],
  vinculos: [],
  materialSelecionado: null,
  fornecedorSelecionado: null,
  cotacaoSelecionada: null,
  cotacaoDraftItens: [],
  pdfPreview: null,
  modoVisualizacao: "cards",
  paginaAtual: 1
};

function $(sel, root = document) {
  return root.querySelector(sel);
}

function $$(sel, root = document) {
  return Array.from(root.querySelectorAll(sel));
}

function escapeHtml(v) {
  if (v === null || v === undefined) return "";
  return String(v)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatCurrency(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return "R$ 0,00";
  return n.toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
}

function parseNumberBR(val) {
  if (typeof val === "number") return Number.isFinite(val) ? val : 0;
  if (!val) return 0;
  const s = String(val).trim().replace(/R\$\s*/gi, "").replace(/\s+/g, "");
  if (!s) return 0;
  if (s.includes(",") && s.includes(".")) {
    const n = Number(s.replace(/\./g, "").replace(",", "."));
    return Number.isFinite(n) ? n : 0;
  }
  if (s.includes(",")) {
    const n = Number(s.replace(",", "."));
    return Number.isFinite(n) ? n : 0;
  }
  const n = Number(s);
  return Number.isFinite(n) ? n : 0;
}

function showToast(msg, type = "info") {
  const el = $("#toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast toast-${type}`;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.add("hidden");
  }, 3500);
}

function setFeedback(selector, htmlOrText, type = "info") {
  const box = $(selector);
  if (!box) return;
  box.className = `import-feedback feedback-${type}`;
  box.classList.remove("hidden");
  box.innerHTML = htmlOrText;
}

async function apiRequest(path, options = {}) {
  const url = `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
  const isFormData = options.body instanceof FormData;
  const headers = { ...(options.headers || {}) };
  if (!isFormData && !headers["Content-Type"] && options.body) {
    headers["Content-Type"] = "application/json";
  }

  const resp = await fetch(url, { ...options, headers });
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json().catch(() => null);
  } else {
    const txt = await resp.text().catch(() => "");
    data = txt ? { detail: txt } : null;
  }

  if (!resp.ok) {
    const err = new Error(data?.detail || data?.message || `Erro HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

function popularSelectsEstaticos() {
  const categorias = ["Válvulas", "Tubulações", "Conexões", "Instrumentação", "Elétrica", "Bombeamento", "Outros"];
  const statusOpts = ["Em revisão", "Validado", "Inativo"];
  const materiaisFab = ["Aço Carbono", "Aço Inox", "Ferro Fundido", "PVC / CPVC", "PEAD", "Latão / Bronze", "Outro"];
  const conexoes = ["Flangeada", "Rosqueada", "Soldável", "Ponta e Bolsa", "Wafer / Lug", "Outro"];
  const acionamentos = ["Manual (Volante / Alavanca)", "Motorizado / Elétrico", "Pneumático", "Hidráulico", "N/A"];
  const aplicacoes = ["Água Bruta", "Água Tratada", "Esgoto", "Utilidades / Ar", "Químicos", "Geral"];
  const relacoes = ["Fornecedor Homologado", "Cotou Recentemente", "Fabricante", "Distribuidor", "Alternativo"];

  const fill = (id, list, placeholder = "") => {
    const sel = $(id);
    if (!sel) return;
    const prev = sel.value;
    const head = placeholder ? `<option value="">${escapeHtml(placeholder)}</option>` : "";
    sel.innerHTML = head + list.map((x) => `<option value="${escapeHtml(x)}">${escapeHtml(x)}</option>`).join("");
    if (prev) sel.value = prev;
  };

  fill("#filtro-categoria", categorias, "Todas as categorias");
  fill("#filtro-material", materiaisFab, "Todos os materiais");
  fill("#novo-mat-cat", categorias, "Selecione...");
  fill("#novo-mat-status", statusOpts);
  fill("#novo-mat-fab", materiaisFab, "Selecione...");
  fill("#novo-mat-conex", conexoes, "Selecione...");
  fill("#novo-mat-ac", acionamentos, "Selecione...");
  fill("#novo-mat-aplic", aplicacoes, "Selecione...");
  fill("#vinc-tipo-select", relacoes);

  const dataVinc = $("#vinc-data-input");
  const dataMan = $("#cot-man-data");
  const dataImp = $("#data-import-cotacao");
  const hoje = new Date().toISOString().slice(0, 10);
  if (dataVinc && !dataVinc.value) dataVinc.value = hoje;
  if (dataMan && !dataMan.value) dataMan.value = hoje;
  if (dataImp && !dataImp.value) dataImp.value = hoje;
}

function atualizarKpis() {
  const mats = state.materiais;
  const forns = state.fornecedores;
  const cots = state.cotacoes;
  const vincs = state.vinculos;

  const setTxt = (id, val) => {
    const el = $(id);
    if (el) el.textContent = String(val);
  };

  setTxt("#kpi-mat", mats.length);
  setTxt("#kpi-forn", forns.length);
  setTxt("#kpi-cot", cots.length);
  setTxt("#kpi-ax", 0);

  const validados = mats.filter((m) => (m.status || "").toLowerCase() === "validado").length;
  const revisao = mats.filter((m) => {
    const st = (m.status || "em revisão").toLowerCase();
    return st === "em revisão" || st === "em revisao";
  }).length;

  setTxt("#kpi-c-mat", mats.length);
  setTxt("#kpi-c-val", validados);
  setTxt("#kpi-c-rev", revisao);
  setTxt("#kpi-c-forn", forns.length);
  setTxt("#kpi-c-vinc", vincs.length);
}

function atualizarSelectsDinamicos() {
  const matOptions =
    `<option value="">Selecione um material...</option>` +
    state.materiais
      .map((m) => {
        const label = `${m.codigo ? `[${m.codigo}] ` : ""}${m.nome || m.descricao || "Sem descrição"}`;
        return `<option value="${escapeHtml(m.id)}">${escapeHtml(label)}</option>`;
      })
      .join("");

  if ($("#vinc-mat-select")) $("#vinc-mat-select").innerHTML = matOptions;
  if ($("#cot-item-mat")) $("#cot-item-mat").innerHTML = matOptions;

  const fornOptions =
    `<option value="">Selecione um fornecedor...</option>` +
    state.fornecedores
      .map((f) => {
        const label = f.razao_social || f.nome || f.nome_fantasia || `Fornecedor #${f.id}`;
        return `<option value="${escapeHtml(f.id)}">${escapeHtml(label)}</option>`;
      })
      .join("");

  if ($("#vinc-forn-select")) $("#vinc-forn-select").innerHTML = fornOptions;
  if ($("#cot-man-forn-select")) $("#cot-man-forn-select").innerHTML = fornOptions;
}

async function carregarTudo() {
  try {
    const [matsRes, fornsRes, cotsRes] = await Promise.all([
      apiRequest("/materiais").catch(() => []),
      apiRequest("/fornecedores").catch(() => []),
      apiRequest("/cotacoes").catch(() => [])
    ]);

    state.materiais = Array.isArray(matsRes) ? matsRes : matsRes?.itens || [];
    state.fornecedores = Array.isArray(fornsRes) ? fornsRes : fornsRes?.itens || [];
    state.cotacoes = Array.isArray(cotsRes) ? cotsRes : cotsRes?.itens || [];

    atualizarKpis();
    atualizarSelectsDinamicos();
    renderCatalogo();
    renderGestaoMateriais();
    renderGestaoFornecedores();
    renderVinculos();
    renderHistoricoCotacoes();
  } catch (err) {
    showToast(`Erro ao carregar dados: ${err.message}`, "error");
  }
}

function getMateriaisFiltrados() {
  const busca = ($("#filtro-busca")?.value || "").trim().toLowerCase();
  const cat = ($("#filtro-categoria")?.value || "").trim().toLowerCase();
  const matFab = ($("#filtro-material")?.value || "").trim().toLowerCase();
  const status = ($("#filtro-status")?.value || "").trim().toLowerCase();
  const ordem = $("#filtro-ordem")?.value || "codigo";

  let lista = state.materiais.filter((m) => {
    const desc = (m.nome || m.descricao || "").toLowerCase();
    const cod = (m.codigo || "").toLowerCase();
    const spec = (m.especificacao || m.material_fabricacao || "").toLowerCase();
    const dn = String(m.dn || "").toLowerCase();
    const fab = (m.fabricante || "").toLowerCase();
    const mCat = (m.categoria || m.grupo_tecnico || "").toLowerCase();
    const mSt = (m.status || "em revisão").toLowerCase();

    if (busca && !`${cod} ${desc} ${spec} ${dn} ${fab}`.includes(busca)) return false;
    if (cat && !mCat.includes(cat)) return false;
    if (matFab && !`${spec} ${desc}`.includes(matFab)) return false;
    if (status && mSt !== status) return false;
    return true;
  });

  lista.sort((a, b) => {
    if (ordem === "descricao_asc") return (a.nome || a.descricao || "").localeCompare(b.nome || b.descricao || "");
    if (ordem === "descricao_desc") return (b.nome || b.descricao || "").localeCompare(a.nome || a.descricao || "");
    if (ordem === "categoria") return (a.categoria || a.grupo_tecnico || "").localeCompare(b.categoria || b.grupo_tecnico || "");
    if (ordem === "dn") return (Number(a.dn) || 0) - (Number(b.dn) || 0);
    if (ordem === "recentes") return (Number(b.id) || 0) - (Number(a.id) || 0);
    return String(a.codigo || a.id || "").localeCompare(String(b.codigo || b.id || ""));
  });

  return lista;
}

function renderDetalheMaterial(mat) {
  const box = $("#painel-detalhe");
  if (!box) return;
  if (!mat) {
    box.innerHTML = `<div class="empty-state">Selecione um material na lista ao lado para ver os detalhes.</div>`;
    return;
  }
  const desc = mat.nome || mat.descricao || "Sem descrição";
  box.innerHTML = `
    <h3>${escapeHtml(desc)}</h3>
    <p class="muted-text">Código: <strong>${escapeHtml(mat.codigo || `#${mat.id}`)}</strong> · Unidade: <strong>${escapeHtml(mat.unidade || "UN")}</strong></p>
    <hr />
    <p><strong>Categoria / Grupo:</strong> ${escapeHtml(mat.categoria || mat.grupo_tecnico || "-")}</p>
    <p><strong>Especificação:</strong> ${escapeHtml(mat.especificacao || "-")}</p>
    <p><strong>Status:</strong> ${escapeHtml(mat.status || "Em revisão")}</p>
    <p><strong>DN / PN:</strong> ${escapeHtml(mat.dn || "-")} / ${escapeHtml(mat.pn || "-")}</p>
    <p><strong>Fabricante / Modelo:</strong> ${escapeHtml(mat.fabricante || "-")} / ${escapeHtml(mat.modelo || "-")}</p>
  `;
}

function renderCatalogo() {
  const filtrados = getMateriaisFiltrados();
  const porPagina = Number($("#filtro-tamanho")?.value || 50);
  const totalPaginas = Math.max(1, Math.ceil(filtrados.length / porPagina));
  if (state.paginaAtual > totalPaginas) state.paginaAtual = 1;

  const inicio = (state.paginaAtual - 1) * porPagina;
  const paginaItens = filtrados.slice(inicio, inicio + porPagina);

  const contador = $("#contador-resultados");
  if (contador) contador.textContent = `${filtrados.length} material(is) encontrado(s)`;

  const infoPag = $("#info-pagina");
  if (infoPag) infoPag.textContent = `Página ${state.paginaAtual} de ${totalPaginas}`;

  if ($("#btn-pag-ant")) $("#btn-pag-ant").disabled = state.paginaAtual <= 1;
  if ($("#btn-pag-prox")) $("#btn-pag-prox").disabled = state.paginaAtual >= totalPaginas;

  const cardsEl = $("#lista-cards");
  const tabelaWrap = $("#lista-tabela");
  const tbodyEl = $("#tabela-tbody");

  if (state.modoVisualizacao === "tabela") {
    cardsEl?.classList.add("hidden");
    tabelaWrap?.classList.remove("hidden");
    if (tbodyEl) {
      if (!paginaItens.length) {
        tbodyEl.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum material encontrado.</td></tr>`;
      } else {
        tbodyEl.innerHTML = paginaItens
          .map(
            (m) => `
          <tr class="selectable-row" data-mat-id="${escapeHtml(m.id)}">
            <td>${escapeHtml(m.codigo || m.id)}</td>
            <td>${escapeHtml(m.nome || m.descricao || "-")}</td>
            <td>${escapeHtml(m.especificacao || m.grupo_tecnico || "-")}</td>
            <td>—</td>
            <td>—</td>
            <td>0</td>
            <td>${escapeHtml(m.status || "Em revisão")}</td>
          </tr>
        `
          )
          .join("");
      }
    }
  } else {
    tabelaWrap?.classList.add("hidden");
    cardsEl?.classList.remove("hidden");
    if (cardsEl) {
      if (!paginaItens.length) {
        cardsEl.innerHTML = `<div class="card empty-state">Nenhum material encontrado com os filtros atuais.</div>`;
      } else {
        cardsEl.innerHTML = paginaItens
          .map(
            (m) => `
          <div class="card item-card selectable-card ${state.materialSelecionado?.id === m.id ? "selected" : ""}" data-mat-id="${escapeHtml(m.id)}">
            <div class="card-top">
              <strong>${escapeHtml(m.codigo || `#${m.id}`)}</strong>
              <span class="badge">${escapeHtml(m.status || "Em revisão")}</span>
            </div>
            <div class="card-title">${escapeHtml(m.nome || m.descricao || "Sem descrição")}</div>
            <div class="muted-text">${escapeHtml(m.especificacao || m.grupo_tecnico || m.unidade || "UN")}</div>
          </div>
        `
          )
          .join("");
      }
    }
  }
}

function renderGestaoMateriais() {
  const listaEl = $("#lista-gestao-mat");
  if (!listaEl) return;
  const busca = ($("#busca-gestao-mat")?.value || "").trim().toLowerCase();
  const status = ($("#filtro-status-gestao-mat")?.value || "").trim().toLowerCase();

  const filtrados = state.materiais.filter((m) => {
    const txt = `${m.codigo || ""} ${m.nome || m.descricao || ""} ${m.especificacao || ""} ${m.dn || ""}`.toLowerCase();
    const st = (m.status || "em revisão").toLowerCase();
    if (busca && !txt.includes(busca)) return false;
    if (status && st !== status) return false;
    return true;
  });

  if (!filtrados.length) {
    listaEl.innerHTML = `<div class="card empty-state">Nenhum material na gestão.</div>`;
    return;
  }

  listaEl.innerHTML = filtrados
    .map(
      (m) => `
    <div class="card item-card" data-edit-mat-id="${escapeHtml(m.id)}">
      <strong>${escapeHtml(m.codigo || `#${m.id}`)} — ${escapeHtml(m.nome || m.descricao || "")}</strong>
      <div class="muted-text">${escapeHtml(m.especificacao || m.unidade || "UN")} · ${escapeHtml(m.status || "Em revisão")}</div>
    </div>
  `
    )
    .join("");
}

function renderGestaoFornecedores() {
  const listaEl = $("#lista-gestao-forn");
  if (!listaEl) return;
  const busca = ($("#busca-gestao-forn")?.value || "").trim().toLowerCase();

  const filtrados = state.fornecedores.filter((f) => {
    const txt = `${f.razao_social || f.nome || ""} ${f.nome_fantasia || ""} ${f.cnpj || ""} ${f.email || ""}`.toLowerCase();
    return !busca || txt.includes(busca);
  });

  if (!filtrados.length) {
    listaEl.innerHTML = `<div class="card empty-state">Nenhum fornecedor cadastrado.</div>`;
    return;
  }

  listaEl.innerHTML = filtrados
    .map(
      (f) => `
    <div class="card item-card" data-edit-forn-id="${escapeHtml(f.id)}">
      <strong>${escapeHtml(f.razao_social || f.nome || "Sem nome")}</strong>
      <div class="muted-text">${escapeHtml(f.cnpj || "Sem CNPJ")} · ${escapeHtml(f.email || "Sem e-mail")}</div>
    </div>
  `
    )
    .join("");
}

function renderVinculos() {
  const tbody = $("#tabela-vinculos-tbody");
  if (!tbody) return;
  if (!state.vinculos.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text">Nenhum vínculo registado ainda.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.vinculos
    .map(
      (v) => `
    <tr>
      <td>${escapeHtml(v.material_nome || v.material_id)}</td>
      <td>${escapeHtml(v.fornecedor_nome || v.fornecedor_id)}</td>
      <td>${escapeHtml(v.tipo_relacao || "-")}</td>
      <td>${escapeHtml(v.fabricante_ofertado || "-")}</td>
      <td>${escapeHtml(v.data_interacao || "-")}</td>
    </tr>
  `
    )
    .join("");
}

function renderDraftCotacao() {
  const tbody = $("#cot-draft-tbody");
  const totalEl = $("#cot-draft-total");
  if (!tbody) return;

  if (!state.cotacaoDraftItens.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum item adicionado ainda.</td></tr>`;
    if (totalEl) totalEl.textContent = "Total da Cotação: R$ 0,00";
    return;
  }

  let total = 0;
  tbody.innerHTML = state.cotacaoDraftItens
    .map((it, idx) => {
      const sub = Number(it.quantidade) * Number(it.valor_unitario);
      total += sub;
      return `
      <tr>
        <td>${escapeHtml(it.descricao)}</td>
        <td>${escapeHtml(it.quantidade)}</td>
        <td>${escapeHtml(it.unidade)}</td>
        <td>${formatCurrency(it.valor_unitario)}</td>
        <td>${formatCurrency(sub)}</td>
        <td>${escapeHtml(it.prazo || "-")}</td>
        <td><button type="button" class="btn-secondary btn-remover-draft" data-idx="${idx}">✕</button></td>
      </tr>
    `;
    })
    .join("");

  if (totalEl) totalEl.textContent = `Total da Cotação: ${formatCurrency(total)}`;
}

function renderHistoricoCotacoes() {
  const lista = $("#lista-cotacoes");
  if (!lista) return;
  const busca = ($("#busca-cotacoes")?.value || "").trim().toLowerCase();

  const filtradas = state.cotacoes.filter((c) => {
    const txt = `${c.numero || ""} ${c.fornecedor_nome || ""} ${c.data_emissao || ""} ${c.observacoes || ""}`.toLowerCase();
    return !busca || txt.includes(busca);
  });

  if (!filtradas.length) {
    lista.innerHTML = `<div class="card empty-state">Nenhuma cotação encontrada.</div>`;
    return;
  }

  lista.innerHTML = filtradas
    .map(
      (c) => `
    <div class="card item-card" data-cot-id="${escapeHtml(c.id)}">
      <div class="card-top">
        <strong>${escapeHtml(c.numero || `Cotação #${c.id}`)}</strong>
        <strong>${formatCurrency(c.valor_total || 0)}</strong>
      </div>
      <div class="muted-text">${escapeHtml(c.fornecedor_nome || "Fornecedor não informado")} · ${escapeHtml(c.data_emissao || "-")}</div>
    </div>
  `
    )
    .join("");
}

async function lerXlsxParaItens(file, nomeAba) {
  if (typeof XLSX === "undefined") {
    throw new Error("Biblioteca XLSX não carregada na página.");
  }
  const buffer = await file.arrayBuffer();
  const wb = XLSX.read(buffer, { type: "array" });
  const sheetName =
    nomeAba && wb.SheetNames.includes(nomeAba)
      ? nomeAba
      : wb.SheetNames.find((n) => n.toLowerCase().includes("base")) || wb.SheetNames[0];

  const ws = wb.Sheets[sheetName];
  const rows = XLSX.utils.sheet_to_json(ws, { defval: "" });
  return rows
    .map((r) => {
      const codigo = String(r.codigo || r.Código || r.CODIGO || r.cod || r.CAJ || "").trim();
      const nome = String(
        r.nome || r.descricao || r.Descrição || r.DESCRICAO || r.material || r.Material || r.item || ""
      ).trim();
      const unidade = String(r.unidade || r.Unidade || r.UN || r.unid || "UN").trim() || "UN";
      const especificacao = String(
        r.especificacao || r.Especificação || r.Especificacao || r.specs || r.observacoes || ""
      ).trim();
      const grupo_tecnico = String(r.grupo_tecnico || r.categoria || r.Categoria || r.grupo || "").trim();
      return { codigo, nome, descricao: nome, unidade, especificacao, grupo_tecnico };
    })
    .filter((x) => x.nome);
}

function bindNavegacao() {
  document.addEventListener("click", (e) => {
    // 1. Navegação principal da sidebar (data-view)
    const navBtn = e.target.closest(".nav-btn[data-view]");
    if (navBtn) {
      const viewName = navBtn.dataset.view;
      $$(".nav-btn[data-view]").forEach((b) => b.classList.toggle("active", b === navBtn));

      const targetSection = $(`#view-${viewName}`) || $("#view-placeholder");
      $$("main .view").forEach((sec) => {
        sec.classList.toggle("active", sec === targetSection);
      });

      if (!$(`#view-${viewName}`) && $("#placeholder-titulo")) {
        $("#placeholder-titulo").textContent = navBtn.textContent.trim();
      }
      return;
    }

    // 2. Sub-abas de Materiais & Fornecedores (data-subtab)
    const subtabBtn = e.target.closest(".main-subtabs .tab-btn[data-subtab]");
    if (subtabBtn) {
      const alvoId = subtabBtn.dataset.subtab;
      $$(".main-subtabs .tab-btn[data-subtab]").forEach((b) => b.classList.toggle("active", b === subtabBtn));
      $$("#view-cadastros > .subtab-panel").forEach((p) => {
        p.classList.toggle("active", p.id === alvoId);
        p.classList.toggle("hidden", p.id !== alvoId);
      });
      return;
    }

    // 3. Modos dentro de Gestão de Materiais (data-matmode)
    const matModeBtn = e.target.closest(".tab-btn[data-matmode]");
    if (matModeBtn) {
      const mode = matModeBtn.dataset.matmode;
      $$(".tab-btn[data-matmode]").forEach((b) => b.classList.toggle("active", b === matModeBtn));
      $("#mat-mode-edit")?.classList.toggle("hidden", mode !== "edit");
      $("#mat-mode-new")?.classList.toggle("hidden", mode !== "new");
      $("#mat-mode-import")?.classList.toggle("hidden", mode !== "import");
      return;
    }

    // 4. Modos dentro de Gestão de Fornecedores (data-fornmode)
    const fornModeBtn = e.target.closest(".tab-btn[data-fornmode]");
    if (fornModeBtn) {
      const mode = fornModeBtn.dataset.fornmode;
      $$(".tab-btn[data-fornmode]").forEach((b) => b.classList.toggle("active", b === fornModeBtn));
      $("#forn-mode-dir")?.classList.toggle("hidden", mode !== "dir");
      $("#forn-mode-new")?.classList.toggle("hidden", mode !== "new");
      return;
    }

    // 5. Modos dentro de Cotações & Preços (data-cotmode)
    const cotModeBtn = e.target.closest(".cot-subtabs .tab-btn[data-cotmode]");
    if (cotModeBtn) {
      const mode = cotModeBtn.dataset.cotmode;
      $$(".cot-subtabs .tab-btn[data-cotmode]").forEach((b) => b.classList.toggle("active", b === cotModeBtn));
      $("#cot-mode-manual")?.classList.toggle("hidden", mode !== "manual");
      $("#cot-mode-import")?.classList.toggle("hidden", mode !== "import");
      $("#cot-mode-historico")?.classList.toggle("hidden", mode !== "historico");
      return;
    }

    // 6. Seleção de material no catálogo
    const matCard = e.target.closest("[data-mat-id]");
    if (matCard) {
      const id = String(matCard.dataset.matId);
      const found = state.materiais.find((m) => String(m.id) === id) || null;
      state.materialSelecionado = found;
      renderDetalheMaterial(found);
      renderCatalogo();
      return;
    }

    // 7. Remover item do rascunho de cotação
    const remDraft = e.target.closest(".btn-remover-draft");
    if (remDraft) {
      const idx = Number(remDraft.dataset.idx);
      state.cotacaoDraftItens.splice(idx, 1);
      renderDraftCotacao();
    }
  });
}

function bindAcoes() {
  $("#btn-modo-cards")?.addEventListener("click", () => {
    state.modoVisualizacao = "cards";
    $("#btn-modo-cards").classList.add("active");
    $("#btn-modo-tabela")?.classList.remove("active");
    renderCatalogo();
  });

  $("#btn-modo-tabela")?.addEventListener("click", () => {
    state.modoVisualizacao = "tabela";
    $("#btn-modo-tabela").classList.add("active");
    $("#btn-modo-cards")?.classList.remove("active");
    renderCatalogo();
  });

  ["#filtro-busca", "#filtro-categoria", "#filtro-material", "#filtro-status", "#filtro-ordem", "#filtro-tamanho"].forEach(
    (sel) => {
      $(sel)?.addEventListener("input", () => {
        state.paginaAtual = 1;
        renderCatalogo();
      });
      $(sel)?.addEventListener("change", () => {
        state.paginaAtual = 1;
        renderCatalogo();
      });
    }
  );

  $("#btn-pag-ant")?.addEventListener("click", () => {
    if (state.paginaAtual > 1) {
      state.paginaAtual -= 1;
      renderCatalogo();
    }
  });

  $("#btn-pag-prox")?.addEventListener("click", () => {
    state.paginaAtual += 1;
    renderCatalogo();
  });

  $("#busca-gestao-mat")?.addEventListener("input", renderGestaoMateriais);
  $("#filtro-status-gestao-mat")?.addEventListener("change", renderGestaoMateriais);
  $("#busca-gestao-forn")?.addEventListener("input", renderGestaoFornecedores);
  $("#busca-cotacoes")?.addEventListener("input", renderHistoricoCotacoes);
  $("#btn-atualizar-cotacoes")?.addEventListener("click", carregarTudo);

  // Cadastrar Novo Material
  $("#form-novo-material")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const data = Object.fromEntries(fd.entries());
    const payload = {
      codigo: (data.codigo || "").trim() || null,
      nome: (data.descricao || "").trim(),
      unidade: "UN",
      grupo_tecnico: (data.categoria || "").trim() || null,
      especificacao:
        [data.material_fabricacao, data.dn ? `DN ${data.dn}` : "", data.pn ? `PN ${data.pn}` : "", data.descricao_tecnica]
          .filter(Boolean)
          .join(" | ") || null
    };
    try {
      await apiRequest("/materiais", { method: "POST", body: JSON.stringify(payload) });
      e.target.reset();
      popularSelectsEstaticos();
      await carregarTudo();
      showToast("Material salvo no catálogo!", "success");
    } catch (err) {
      showToast(`Erro ao salvar material: ${err.message}`, "error");
    }
  });

  // Importar Base de Itens (.xlsx)
  $("#form-import-base")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = $("#arq-base-itens");
    const file = fileInput?.files?.[0];
    if (!file) {
      setFeedback("#import-base-feedback", "Selecione um ficheiro .xlsx antes de importar.", "error");
      showToast("Erro ao importar arquivo.", "error");
      return;
    }

    const nomeAba = ($("#nome-aba-base")?.value || "Base de itens").trim();
    const atualizarExistentes = Boolean($("#sobrescrever-base")?.checked);

    try {
      setFeedback("#import-base-feedback", "A ler planilha e a enviar itens...", "info");
      const itens = await lerXlsxParaItens(file, nomeAba);
      if (!itens.length) {
        setFeedback("#import-base-feedback", `Nenhum item válido encontrado na aba "${escapeHtml(nomeAba)}".`, "error");
        showToast("Erro ao importar arquivo.", "error");
        return;
      }

      const res = await apiRequest("/gestao/materiais/importar-base-json", {
        method: "POST",
        body: JSON.stringify({
          itens,
          atualizar_existentes: atualizarExistentes
        })
      });

      setFeedback(
        "#import-base-feedback",
        `Importação concluída: <strong>${res.inseridos ?? 0}</strong> inserido(s), <strong>${res.atualizados ?? 0}</strong> atualizado(s).`,
        "success"
      );
      await carregarTudo();
      showToast("Base de itens importada com sucesso!", "success");
    } catch (err) {
      setFeedback("#import-base-feedback", `Erro: ${escapeHtml(err.message)}`, "error");
      showToast("Erro ao importar arquivo.", "error");
    }
  });

  // Cadastrar Novo Fornecedor
  $("#form-novo-fornecedor")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const data = Object.fromEntries(fd.entries());
    const payload = {
      nome: (data.razao_social || data.nome_fantasia || "").trim(),
      cnpj: (data.cnpj || "").trim() || null,
      email: (data.email || "").trim() || null,
      telefone: (data.telefone || "").trim() || null
    };
    try {
      await apiRequest("/fornecedores", { method: "POST", body: JSON.stringify(payload) });
      e.target.reset();
      await carregarTudo();
      showToast("Fornecedor salvo com sucesso!", "success");
    } catch (err) {
      showToast(`Erro ao salvar fornecedor: ${err.message}`, "error");
    }
  });

  // Novo Vínculo Manual
  $("#form-novo-vinculo")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const data = Object.fromEntries(fd.entries());
    const mat = state.materiais.find((m) => String(m.id) === String(data.material_id));
    const forn = state.fornecedores.find((f) => String(f.id) === String(data.fornecedor_id));
    state.vinculos.unshift({
      material_id: data.material_id,
      material_nome: mat ? mat.nome || mat.descricao : `Material #${data.material_id}`,
      fornecedor_id: data.fornecedor_id,
      fornecedor_nome: forn ? forn.razao_social || forn.nome : `Fornecedor #${data.fornecedor_id}`,
      tipo_relacao: data.tipo_relacao || "",
      fabricante_ofertado: data.fabricante_ofertado || "",
      data_interacao: data.data_interacao || ""
    });
    atualizarKpis();
    renderVinculos();
    e.target.reset();
    showToast("Vínculo adicionado!", "success");
  });

  // Adicionar Item à Cotação Manual
  $("#btn-add-cot-item")?.addEventListener("click", () => {
    const matSel = $("#cot-item-mat");
    const matId = matSel?.value;
    const matObj = state.materiais.find((m) => String(m.id) === String(matId));
    const descricao = matObj ? matObj.nome || matObj.descricao : matSel?.selectedOptions?.[0]?.textContent || "";
    const quantidade = parseNumberBR($("#cot-item-qtd")?.value) || 1;
    const unidade = ($("#cot-item-unid")?.value || "un").trim();
    const valor_unitario = parseNumberBR($("#cot-item-preco")?.value);
    const prazo = ($("#cot-item-prazo")?.value || "").trim();

    if (!descricao || valor_unitario <= 0) {
      showToast("Selecione um material e informe um preço unitário válido.", "error");
      return;
    }

    state.cotacaoDraftItens.push({
      material_id: matId ? Number(matId) : null,
      descricao,
      quantidade,
      unidade,
      valor_unitario,
      valor_total: Number((quantidade * valor_unitario).toFixed(2)),
      prazo
    });
    renderDraftCotacao();
    if ($("#cot-item-preco")) $("#cot-item-preco").value = "";
  });

  // Salvar Cotação Completa (Manual)
  $("#btn-salvar-cotacao-manual")?.addEventListener("click", async () => {
    const processo = ($("#cot-man-processo")?.value || "").trim();
    const data_emissao = ($("#cot-man-data")?.value || "").trim();
    const fornNovo = ($("#cot-man-forn-novo")?.value || "").trim();
    const fornSelText = $("#cot-man-forn-select")?.selectedOptions?.[0]?.value
      ? $("#cot-man-forn-select")?.selectedOptions?.[0]?.textContent?.trim()
      : "";
    const fornecedor = fornNovo || fornSelText || "Fornecedor não informado";
    const observacoes = ($("#cot-man-obs")?.value || "").trim();

    if (!processo) {
      showToast("Informe o Processo / Requisição.", "error");
      return;
    }
    if (!state.cotacaoDraftItens.length) {
      showToast("Adicione ao menos um item à cotação.", "error");
      return;
    }

    try {
      await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: {
            numero: processo,
            fornecedor,
            data_emissao,
            observacoes
          },
          permitir_duplicado: true,
          itens: state.cotacaoDraftItens
        })
      });

      state.cotacaoDraftItens = [];
      renderDraftCotacao();
      $("#form-cotacao-manual")?.reset();
      await carregarTudo();
      setFeedback("#cot-manual-feedback", "Cotação salva com sucesso!", "success");
      showToast("Cotação salva com sucesso!", "success");
    } catch (err) {
      setFeedback("#cot-manual-feedback", `Erro ao salvar cotação: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao salvar cotação: ${err.message}`, "error");
    }
  });

  // Enviar PDF para pré-visualização quando selecionado em #arq-cotacao
  $("#arq-cotacao")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !file.name.toLowerCase().endsWith(".pdf")) return;
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiRequest("/cotacoes/pdf/preview", { method: "POST", body: fd });
      state.pdfPreview = res;
      const panel = $("#pdf-preview-panel");
      if (panel) {
        panel.classList.remove("hidden");
        $("#pdf-preview-summary").textContent = `${res.itens?.length || 0} item(ns) extraído(s) (${res.metodo_extracao || "pdf"})`;
        $("#pdf-preview-rows").innerHTML = (res.itens || [])
          .map(
            (it) => `
          <tr>
            <td>${escapeHtml(it.tag || "-")}</td>
            <td>${escapeHtml(it.descricao || "-")}</td>
            <td>${escapeHtml(it.quantidade ?? 1)}</td>
            <td>${escapeHtml(it.unidade || "UN")}</td>
            <td>${formatCurrency(it.valor_unitario || 0)}</td>
            <td>-</td>
            <td>${escapeHtml(it.tag || "-")}</td>
            <td>${escapeHtml([it.dn ? `DN ${it.dn}` : "", it.pn ? `PN ${it.pn}` : "", it.fabricante || ""].filter(Boolean).join(" · ") || "-")}</td>
            <td>1</td>
            <td>OK</td>
            <td><input type="checkbox" checked /></td>
          </tr>
        `
          )
          .join("");
      }
      showToast("Pré-leitura do PDF carregada.", "success");
    } catch (err) {
      showToast(`Erro na pré-leitura do PDF: ${err.message}`, "error");
    }
  });

  $("#btn-cancelar-preview")?.addEventListener("click", () => {
    state.pdfPreview = null;
    $("#pdf-preview-panel")?.classList.add("hidden");
  });

  $("#btn-confirmar-preview")?.addEventListener("click", async () => {
    if (!state.pdfPreview) return;
    try {
      await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: {
            numero: ($("#proc-import-cotacao")?.value || state.pdfPreview.cabecalho?.numero || "").trim(),
            fornecedor: ($("#forn-padrao-cotacao")?.value || state.pdfPreview.cabecalho?.fornecedor || "Fornecedor PDF").trim(),
            data_emissao: ($("#data-import-cotacao")?.value || state.pdfPreview.cabecalho?.data_emissao || "").trim(),
            observacoes: `Importado via conferência PDF: ${state.pdfPreview.nome_arquivo || ""}`
          },
          hash_arquivo: state.pdfPreview.hash_arquivo || null,
          nome_arquivo: state.pdfPreview.nome_arquivo || null,
          permitir_duplicado: true,
          itens: state.pdfPreview.itens || []
        })
      });
      state.pdfPreview = null;
      $("#pdf-preview-panel")?.classList.add("hidden");
      await carregarTudo();
      showToast("Itens do PDF importados com sucesso!", "success");
    } catch (err) {
      showToast(`Erro ao importar PDF: ${err.message}`, "error");
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  popularSelectsEstaticos();
  bindNavegacao();
  bindAcoes();
  carregarTudo();
});