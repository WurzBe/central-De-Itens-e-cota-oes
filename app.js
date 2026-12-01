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

const cadState = {
  meta: null,
  materiais: [],
  selectedMatId: null,
  fornecedores: [],
  selectedFornId: null,
};

const fmtBRL = (val) => {
  if (val === null || val === undefined) return "Sem cotação";
  return Number(val).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

function showToast(msg, duration = 3500) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), duration);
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
  selCat.innerHTML = `<option value="">Todas as categorias</option>` +
    resFiltros.categorias.map((c) => `<option value="${c}">${c}</option>`).join("");

  const selMat = document.getElementById("filtro-material");
  selMat.innerHTML = `<option value="">Todos os materiais</option>` +
    resFiltros.materiais_fabricacao.map((m) => `<option value="${m}">${m}</option>`).join("");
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

/* Módulo Materiais & Fornecedores */
function preencherSelect(selectId, opcoes, formatFn = (x) => x || "—") {
  const el = document.getElementById(selectId);
  if (!el) return;
  el.innerHTML = opcoes.map((op) => `<option value="${op}">${formatFn(op)}</option>`).join("");
}

async function carregarModuloCadastros() {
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
    .map((m) => `<option value="${m.id}">${m.descricao} (DN ${m.dn || "—"})</option>`)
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
    const meta = [m.codigo ? `<span class="code-tag">${m.codigo}</span>` : "", m.material_fabricacao, m.dn ? `DN ${m.dn}` : "", m.categoria]
      .filter(Boolean).join(" • ");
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
      <label>Código interno / CAJ <input type="text" name="codigo" value="${item.codigo || ""}" /></label>
      <label>Categoria <select name="categoria">${opts(cadState.meta.opcoes.categorias, item.categoria)}</select></label>
      <label>Subcategoria <input type="text" name="subcategoria" value="${item.subcategoria || ""}" /></label>
      <label>Status <select name="status">${opts(cadState.meta.opcoes.status, item.status)}</select></label>
      <label>Material de fabricação <select name="material_fabricacao">${opts(cadState.meta.opcoes.materiais_fabricacao, item.material_fabricacao)}</select></label>
      <label>DN <input type="text" name="dn" value="${item.dn || ""}" /></label>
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

/* Eventos */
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
    document.getElementById("view-placeholder").classList.toggle(
      "active",
      view !== "catalogo" && view !== "cadastros"
    );

    if (view === "cadastros") {
      await carregarModuloCadastros();
    } else if (view === "catalogo") {
      await carregarResumoEFiltros();
      await carregarMateriais();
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
  const arqInput = document.getElementById("arq-base-itens");
  const arq = arqInput.files[0];
  const feedback = document.getElementById("import-base-feedback");
  const btn = document.getElementById("btn-submit-import-base");

  if (!arq) {
    feedback.className = "import-feedback error";
    feedback.innerHTML = `⚠️ Selecione um arquivo <strong>.xlsx</strong> antes de importar.`;
    return;
  }

  const textoOrig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Enviando e importando planilha...`;
  feedback.className = "import-feedback";
  feedback.innerHTML = `<span class="spinner"></span> <span>Enviando <strong>${arq.name}</strong> e processando itens no banco...</span>`;

  try {
    const fd = new FormData();
    fd.append("arquivo", arq);
    fd.append("nome_aba", document.getElementById("nome-aba-base").value || "Base de itens");
    fd.append("sobrescrever_existentes", document.getElementById("sobrescrever-base").checked ? "true" : "false");

    const resp = await fetch(`${API_URL}/gestao/materiais/importar-base`, {
      method: "POST",
      body: fd,
    });

    const rawText = await resp.text();
    let data = {};
    try {
      data = JSON.parse(rawText);
    } catch {
      data = { detail: rawText || `Erro HTTP ${resp.status}` };
    }

    if (!resp.ok) {
      const msgErro = Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg).join("; ")
        : (data.detail || `Falha na importação (HTTP ${resp.status})`);
      feedback.className = "import-feedback error";
      feedback.innerHTML = `❌ <span>${msgErro}</span>`;
      showToast("Erro ao importar planilha.");
      return;
    }

    feedback.className = "import-feedback success";
    feedback.innerHTML = `✅ <span>Importação concluída! <strong>${data.inseridos}</strong> inserido(s), <strong>${data.atualizados}</strong> atualizado(s) e <strong>${data.ignorados}</strong> mantido(s) (de ${data.linhas_lidas} linhas válidas).</span>`;
    showToast(`Importados: ${data.inseridos} novos!`);
    await carregarModuloCadastros();
    await carregarResumoEFiltros();
  } catch (err) {
    feedback.className = "import-feedback error";
    feedback.innerHTML = `❌ <span>Não foi possível conectar ao servidor (${err.message}). Verifique se o <code>uvicorn</code> está rodando e se <code>python-multipart</code> e <code>openpyxl</code> estão instalados.</span>`;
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

document.getElementById("busca-gestao-mat").addEventListener("input", carregarGestaoMateriais);
document.getElementById("filtro-status-gestao-mat").addEventListener("change", carregarGestaoMateriais);
document.getElementById("busca-gestao-forn").addEventListener("input", carregarGestaoFornecedores);

(async () => {
  await carregarResumoEFiltros();
  await carregarMateriais();
})();