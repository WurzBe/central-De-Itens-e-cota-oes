const API_URL = "http://127.0.0.1:8000/api";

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

const fmtBRL = (val) => {
  if (val === null || val === undefined) return "Sem cotação";
  return Number(val).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 2800);
}

async function carregarResumoEFiltros() {
  const [resResumo, resFiltros] = await Promise.all([
    fetch(`${API_URL}/resumo`).then((r) => r.json()),
    fetch(`${API_URL}/filtros`).then((r) => r.json()),
  ]);

  document.getElementById("kpi-mat").textContent = resResumo.materiais;
  document.getElementById("kpi-forn").textContent = resResumo.fornecedores;
  document.getElementById("kpi-cot").textContent = resResumo.cotacoes;
  document.getElementById("kpi-ax").textContent = resResumo.anexos;

  const selCat = document.getElementById("filtro-categoria");
  resFiltros.categorias.forEach((c) => {
    selCat.insertAdjacentHTML("beforeend", `<option value="${c}">${c}</option>`);
  });

  const selMat = document.getElementById("filtro-material");
  resFiltros.materiais_fabricacao.forEach((m) => {
    selMat.insertAdjacentHTML("beforeend", `<option value="${m}">${m}</option>`);
  });
}

async function carregarMateriais() {
  const params = new URLSearchParams({
    q: document.getElementById("filtro-busca").value,
    categoria: document.getElementById("filtro-categoria").value,
    material_fab: document.getElementById("filtro-material").value,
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
    const specs = [
      m.codigo ? `<span class="code-tag">${m.codigo}</span>` : "",
      m.material_fabricacao || "",
      m.dn ? `DN ${m.dn}` : "",
      m.pn || "",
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

  tbody.innerHTML = state.items.map((m) => {
    const selected = m.id === state.selectedId ? "selected" : "";
    return `
      <tr class="${selected}" onclick="selecionarMaterial(${m.id})">
        <td>${m.codigo || "—"}</td>
        <td>${m.descricao}</td>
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

  const pills = [
    m.categoria ? `📁 ${m.categoria}` : "",
    m.material_fabricacao ? `🧱 ${m.material_fabricacao}` : "",
    m.dn ? `📏 DN ${m.dn}` : "",
    m.pn ? `⚙️ ${m.pn}` : "",
    m.tipo_conexao ? `🔗 ${m.tipo_conexao}` : "",
  ].filter(Boolean).map((p) => `<span class="pill">${p}</span>`).join("");

  let tabHtml = "";
  if (state.activeTab === "precos") {
    tabHtml = precos.length
      ? `<table>
          <thead><tr><th>Data</th><th>Processo</th><th>Fornecedor</th><th>Qtd</th><th>Preço Unit.</th></tr></thead>
          <tbody>
            ${precos.map((p) => `
              <tr>
                <td>${p.data || "—"}</td>
                <td>${p.processo || "—"}</td>
                <td>${p.fornecedor}</td>
                <td>${p.qtd} ${p.unid}</td>
                <td><strong>${fmtBRL(p.preco_unitario)}</strong></td>
              </tr>`).join("")}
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
      ? documentos.map((d) => `<div class="mat-card-meta">📎 <strong>${d.tipo_documento}:</strong> ${d.nome_original}</div>`).join("")
      : `<p class="muted-text">Nenhum arquivo técnico anexado diretamente a este item.</p>`;
  }

  painel.innerHTML = `
    <div class="detail-header">
      <h3>${m.codigo ? `<span class="code-tag">[${m.codigo}]</span> ` : ""}${m.descricao}</h3>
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

// Eventos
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
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;
    document.getElementById("view-catalogo").classList.toggle("active", view === "catalogo");
    document.getElementById("view-placeholder").classList.toggle("active", view !== "catalogo");
    document.getElementById("placeholder-titulo").textContent = btn.textContent;
  });
});

(async () => {
  await carregarResumoEFiltros();
  await carregarMateriais();
})();