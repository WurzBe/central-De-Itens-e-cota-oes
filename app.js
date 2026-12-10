const API_BASE = "/api";
const CACHE_BOOTSTRAP_KEY = "central_cotacoes_bootstrap_v1";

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
    textoBuscaMateriais: new Map()
  },
  cacheFiltro: {
    chave: "",
    lista: []
  },
  renderToken: 0
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function normalizarTextoBusca(str) {
  return (str || "")
    .toString()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

function normalizarSemAcentosRapido(str) {
  if (!str) return "";
  return String(str)
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
}

function formatNum(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return "0";
  return Number.isInteger(num)
    ? String(num)
    : num.toLocaleString("pt-BR", { maximumFractionDigits: 4 });
}

function formatDateBR(iso) {
  if (!iso) return "—";
  const s = String(iso).trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (m) return `${m[3]}/${m[2]}/${m[1]}`;
  return s;
}

function formatBRL(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return "R$ 0,00";
  return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

function showToast(msg, type = "info") {
  const toastEl = $("#toast");
  if (toastEl) {
    toastEl.textContent = msg;
    toastEl.className = `toast ${type}`;
    toastEl.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      toastEl.classList.add("hidden");
    }, 3800);
    return;
  }

  let container = $("#toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "fixed bottom-5 right-5 z-50 flex flex-col gap-2 max-w-sm";
    document.body.appendChild(container);
  }

  const toast = document.createElement("div");
  const cores = {
    success: "bg-emerald-600 text-white border-emerald-500",
    error: "bg-rose-600 text-white border-rose-500",
    warning: "bg-amber-500 text-slate-950 border-amber-400",
    info: "bg-slate-800 text-slate-100 border-slate-700"
  };

  toast.className = `px-4 py-3 rounded-xl border shadow-lg text-sm font-medium transition-all duration-300 ${
    cores[type] || cores.info
  }`;
  toast.textContent = msg;
  container.appendChild(toast);

  setTimeout(() => {
    toast.classList.add("opacity-0", "translate-y-2");
    setTimeout(() => toast.remove(), 300);
  }, 3800);
}

async function apiRequest(path, options = {}, tentativas = 2) {
  const headers = new Headers(options.headers || {});
  const isFormData = options.body instanceof FormData;
  if (!isFormData && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  for (let tentativa = 0; tentativa <= tentativas; tentativa += 1) {
    try {
      const resp = await fetch(`${API_BASE}${path}`, {
        ...options,
        headers,
        credentials: "same-origin"
      });

      if (resp.status === 401) {
        throw new Error("Sessão não autenticada (401). Verifique usuário e senha.");
      }

      if (!resp.ok) {
        let detalhe = `HTTP ${resp.status}`;
        try {
          const errJson = await resp.json();
          detalhe = errJson.detail || errJson.erro || errJson.message || detalhe;
        } catch {
          const txt = await resp.text().catch(() => "");
          if (txt) detalhe = txt.slice(0, 220);
        }

        const transitorio = [502, 503, 504].includes(resp.status);
        if (transitorio && tentativa < tentativas) {
          await new Promise((r) => setTimeout(r, 450 * (tentativa + 1)));
          continue;
        }
        throw new Error(detalhe);
      }

      const contentType = resp.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        return await resp.json();
      }
      return await resp.text();
    } catch (err) {
      const msg = String(err?.message || "");
      const redeTemporaria =
        err?.name === "TypeError" || /failed to fetch|network|load failed|timeout/i.test(msg);
      if (redeTemporaria && tentativa < tentativas) {
        await new Promise((r) => setTimeout(r, 450 * (tentativa + 1)));
        continue;
      }
      throw err;
    }
  }
}

function classificarGrupoLocal(texto) {
  const t = normalizarTextoBusca(texto);
  if (
    /vazao|hidrometro|eletromagnetico|ultrassonico|pressao|transmissor|manometro|sensor|piezometro|inclinometro|instrumentacao|nivel/.test(
      t
    )
  ) {
    return "medicao_vazao_instrumentacao";
  }
  if (
    /\btubo\b|conexao|flange|valvula|curva|joelho|luva|registro|pvc|pead|aco carbono|ferro fundido|\bdn\b|\bpn\b|hidraulica/.test(
      t
    )
  ) {
    return "tubos_conexoes_hidraulica";
  }
  if (
    /\bcabo\b|disjuntor|contator|painel|\bclp\b|\bihm\b|rele|transformador|inversor|comando|automacao|eletrica|borne/.test(
      t
    )
  ) {
    return "eletrica_automacao";
  }
  return "outros";
}

function labelGrupoTecnico(grupo) {
  const mapa = {
    medicao_vazao_instrumentacao: "Medição, Vazão & Instrumentação",
    tubos_conexoes_hidraulica: "Tubos, Conexões & Hidráulica",
    eletrica_automacao: "Elétrica & Automação",
    outros: "Geral / Outros"
  };
  return mapa[grupo] || grupo || "Geral / Outros";
}

function detectarAplicacaoMaterial(m) {
  const texto = normalizarTextoBusca(
    `${m?.nome || ""} ${m?.descricao || ""} ${m?.especificacao || ""} ${m?.descricao_tecnica || ""} ${m?.categoria || ""} ${m?.aplicacao || ""}`
  );
  const apps = [];
  if (/\besgoto\b|rede coletora|\bjei\b|serie normal/.test(texto)) apps.push("Esgoto");
  if (/drenagem|agua pluvial|aguas pluviais|galeria/.test(texto)) apps.push("Drenagem");
  if (/\bagua\b|adutora|potavel|reservatorio/.test(texto)) apps.push("Água");
  if (/incendio|hidrante/.test(texto)) apps.push("Incêndio");
  return apps;
}

function resumoPrecoMaterial(materialId) {
  const idNum = Number(materialId);
  if (state.indices.resumoPrecoPorMaterialId.has(idNum)) {
    return state.indices.resumoPrecoPorMaterialId.get(idNum);
  }

  const itens = state.indices.itensPorMaterialId.get(idNum) || [];
  let menor = null;
  let qtdCots = 0;

  for (const it of itens) {
    const vAtual = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
    if (vAtual > 0) {
      qtdCots += 1;
      if (menor === null || vAtual < menor.valor) {
        menor = {
          valor: vAtual,
          fornecedor: it.fornecedor_nome || "—",
          data: it.data_emissao || "—"
        };
      }
    }
  }

  const resumo = menor
    ? {
        menorPreco: menor.valor,
        melhorFornecedor: menor.fornecedor,
        ultimaData: menor.data,
        qtdCots
      }
    : { menorPreco: null, melhorFornecedor: "—", ultimaData: "—", qtdCots: 0 };

  state.indices.resumoPrecoPorMaterialId.set(idNum, resumo);
  return resumo;
}

function reconstruirIndices() {
  state.indices.materiaisPorId.clear();
  state.indices.fornecedoresPorId.clear();
  state.indices.itensPorMaterialId.clear();
  state.indices.resumoPrecoPorMaterialId.clear();
  state.indices.textoBuscaMateriais.clear();
  state.cacheFiltro.chave = "";
  state.cacheFiltro.lista = [];

  for (const m of state.materiais) {
    if (m?.id !== undefined && m?.id !== null) {
      const mId = Number(m.id);
      state.indices.materiaisPorId.set(mId, m);
      state.indices.textoBuscaMateriais.set(
        mId,
        normalizarSemAcentosRapido(
          `${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${m.especificacao || ""} ${m.fabricante || ""} ${m.modelo || ""} ${m.dn || ""} ${m.pn || ""} ${m.aplicacao || ""}`
        ).trim()
      );
    }
  }

  for (const f of state.fornecedores) {
    if (f?.id !== undefined && f?.id !== null) {
      state.indices.fornecedoresPorId.set(Number(f.id), f);
    }
  }

  for (const it of state.comparativoItens) {
    if (it?.material_id !== undefined && it?.material_id !== null) {
      const mId = Number(it.material_id);
      if (!state.indices.itensPorMaterialId.has(mId)) {
        state.indices.itensPorMaterialId.set(mId, []);
      }
      state.indices.itensPorMaterialId.get(mId).push(it);
    }
  }
}

function marcarTodasViewsSujas() {
  Object.keys(state.sujas).forEach((k) => {
    state.sujas[k] = true;
  });
}

function atualizarContadoresDashboard() {
  const totalMat = state.materiais.length;
  const validados = state.materiais.filter(
    (m) => normalizarTextoBusca(m.status || "").includes("valid")
  ).length;
  const emRevisao = Math.max(totalMat - validados, 0);
  const totalForn = state.fornecedores.length;
  const totalVinc = state.vinculos.length;
  const totalCots = state.cotacoes.length;

  const setTxt = (seletores, valor) => {
    for (const sel of seletores) {
      const el = $(sel);
      if (el) el.textContent = String(valor);
    }
  };

  setTxt(["#kpi-mat", "#resumo-materiais", "#kpi-total-materiais", "#stat-materiais", "#kpi-c-mat"], totalMat);
  setTxt(["#kpi-c-val", "#kpi-validados", "#stat-validados"], validados);
  setTxt(["#kpi-c-rev", "#kpi-revisao", "#stat-revisao"], emRevisao);
  setTxt(["#kpi-forn", "#resumo-fornecedores", "#kpi-fornecedores", "#stat-fornecedores", "#kpi-c-forn"], totalForn);
  setTxt(["#kpi-cot", "#resumo-cotacoes", "#kpi-cotacoes", "#stat-cotacoes"], totalCots);
  setTxt(["#kpi-ax", "#resumo-vinculos", "#kpi-vinculos", "#stat-vinculos", "#kpi-c-vinc"], totalVinc);
}

// Em renderGestaoMateriais: conecta também ao #lista-gestao-mat do index.html
function renderGestaoMateriais() {
  const tbody = $("#tbody-gestao-materiais") || $("#tbody-materiais");
  const listaCardsEl = $("#lista-gestao-mat");
  if (!tbody && !listaCardsEl) return;

  const busca = normalizarSemAcentosRapido(
    $("#busca-gestao-materiais")?.value || $("#busca-gestao-mat")?.value || ""
  ).trim();
  const statusFiltro = ($("#filtro-status-gestao-mat")?.value || "").trim().toLowerCase();

  const lista = state.materiais.filter((m) => {
    if (statusFiltro && String(m.status || "Em revisão").toLowerCase() !== statusFiltro) {
      return false;
    }
    if (!busca) return true;
    const blob =
      state.indices.textoBuscaMateriais.get(Number(m.id)) ||
      normalizarSemAcentosRapido(
        `${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${
          m.categoria || ""
        } ${m.fabricante || ""}`
      );
    return blob.includes(busca);
  });

  if (listaCardsEl) {
    if (!lista.length) {
      listaCardsEl.innerHTML = `<div class="empty-state">Nenhum material encontrado na gestão.</div>`;
    } else {
      listaCardsEl.innerHTML = lista
        .slice(0, 150)
        .map((m) => {
          const preco = resumoPrecoMaterial(m.id);
          return `
            <div class="mat-card" onclick="editarMaterialForm(${m.id})">
              <div class="mat-card-top">
                <span><span class="code-tag">${escapeHtml(m.codigo || "SEM CÓD.")}</span> — ${escapeHtml(
            m.nome || m.descricao || "—"
          )}</span>
                <span class="price-tag">${
                  preco.menorPreco !== null ? formatBRL(preco.menorPreco) : "Sem cotação"
                }</span>
              </div>
              <div class="mat-card-meta">
                ${escapeHtml(labelGrupoTecnico(m.categoria || m.grupo_tecnico))} • ${escapeHtml(
            m.unidade || "UN"
          )} • ${escapeHtml(m.status || "Em revisão")}
              </div>
            </div>`;
        })
        .join("");
    }
  }

  if (!tbody) return;

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-slate-400">Nenhum material encontrado na gestão.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .slice(0, 200)
    .map((m) => {
      const preco = resumoPrecoMaterial(m.id);
      return `
        <tr class="border-b border-slate-800/80 text-xs hover:bg-slate-800/40">
          <td class="px-3 py-2 font-mono text-amber-400">${escapeHtml(m.codigo || "—")}</td>
          <td class="px-3 py-2 font-medium text-slate-100">${escapeHtml(
            m.nome || m.descricao || "—"
          )}</td>
          <td class="px-3 py-2 text-slate-300">${escapeHtml(
            labelGrupoTecnico(m.categoria || m.grupo_tecnico)
          )}</td>
          <td class="px-3 py-2 text-slate-400">${escapeHtml(m.unidade || "UN")}</td>
          <td class="px-3 py-2 font-semibold text-emerald-400">${
            preco.menorPreco !== null ? formatBRL(preco.menorPreco) : "Sem cotação"
          }</td>
          <td class="px-3 py-2 text-right whitespace-nowrap space-x-1.5">
            <button type="button" onclick="editarMaterialForm(${m.id})"
              class="rounded-lg bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700">Editar</button>
            <button type="button" onclick="excluirMaterial(${m.id})"
              class="rounded-lg bg-rose-500/15 px-2.5 py-1 text-rose-300 hover:bg-rose-500/25">Excluir</button>
          </td>
        </tr>`;
    })
    .join("");
}

window.editarMaterialForm = function (id) {
  const m =
    state.indices.materiaisPorId.get(Number(id)) ||
    state.materiais.find((x) => Number(x.id) === Number(id));
  if (!m) return;

  const editContainer = $("#form-edicao-mat-container");
  if (editContainer) {
    editContainer.innerHTML = `
      <h3>Editar Material #${escapeHtml(m.id)}</h3>
      <form id="form-editar-material-inline" class="form-grid" data-edit-id="${escapeHtml(m.id)}">
        <label>Descrição * <input type="text" name="descricao" value="${escapeHtml(
          m.nome || m.descricao || ""
        )}" required /></label>
        <label>Código CAJ <input type="text" name="codigo" value="${escapeHtml(
          m.codigo || ""
        )}" /></label>
        <label>Unidade <input type="text" name="unidade" value="${escapeHtml(
          m.unidade || "UN"
        )}" /></label>
        <label>Status
          <select name="status">
            <option value="Em revisão" ${
              (m.status || "Em revisão") === "Em revisão" ? "selected" : ""
            }>Em revisão</option>
            <option value="Validado" ${m.status === "Validado" ? "selected" : ""}>Validado</option>
            <option value="Inativo" ${m.status === "Inativo" ? "selected" : ""}>Inativo</option>
          </select>
        </label>
        <label class="span-2">Especificação / Observações
          <textarea name="especificacao" rows="3">${escapeHtml(
            m.especificacao || m.descricao_tecnica || ""
          )}</textarea>
        </label>
        <button type="submit" class="btn-primary span-2">💾 Salvar alterações</button>
      </form>
      <div class="danger-zone">
        <button type="button" class="btn-danger" onclick="excluirMaterial(${m.id})">🗑️ Excluir material</button>
      </div>`;

    $("#form-editar-material-inline")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const nomeEdit = String(fd.get("descricao") || "").trim();
      if (!nomeEdit) {
        showToast("Informe a descrição do material.", "warning");
        return;
      }
      try {
        await apiRequest(`/materiais/${m.id}`, {
          method: "PUT",
          body: JSON.stringify({
            codigo: String(fd.get("codigo") || "").trim() || null,
            nome: nomeEdit,
            descricao: nomeEdit,
            unidade: String(fd.get("unidade") || "UN").trim() || "UN",
            status: String(fd.get("status") || "Em revisão").trim(),
            especificacao: String(fd.get("especificacao") || "").trim() || null
          })
        });
        showToast("Material atualizado com sucesso.", "success");
        await carregarTudo({ forcarRede: true });
      } catch (err) {
        showToast(`Erro ao atualizar material: ${err.message}`, "error");
      }
    });
  }

  if ($("#mat-edit-id")) $("#mat-edit-id").value = m.id;
  if ($("#mat-codigo")) $("#mat-codigo").value = m.codigo || "";
  if ($("#mat-nome")) $("#mat-nome").value = m.nome || m.descricao || "";
  if ($("#mat-unidade")) $("#mat-unidade").value = m.unidade || "UN";
  if ($("#mat-categoria")) {
    $("#mat-categoria").value = m.categoria || m.grupo_tecnico || "";
  }
  if ($("#mat-especificacao")) {
    $("#mat-especificacao").value = m.especificacao || m.descricao_tecnica || "";
  }
  if ($("#mat-status")) $("#mat-status").value = m.status || "Em revisão";

  $("#mat-nome")?.focus();
  showToast(`Editando material #${m.id}`, "info");
};

window.excluirMaterial = async function (id) {
  try {
    await apiRequest(`/materiais/${id}`, { method: "DELETE" });
    showToast("Material excluído.", "success");
    await carregarTudo({ forcarRede: true });
  } catch (err) {
    showToast(`Erro ao excluir material: ${err.message}`, "error");
  }
};

function atualizarSelectsGlobais() {
  const matOptions = state.materiais
    .map(
      (m) =>
        `<option value="${m.id}">${escapeHtml(m.codigo ? `[${m.codigo}] ` : "")}${escapeHtml(
          m.nome || m.descricao
        )}</option>`
    )
    .join("");

  const fornOptions = state.fornecedores
    .map(
      (f) => `<option value="${f.id}">${escapeHtml(f.razao_social || f.nome)}</option>`
    )
    .join("");

  if ($("#vinc-mat-select")) {
    $("#vinc-mat-select").innerHTML = `<option value="">Selecione o material...</option>${matOptions}`;
  }
  if ($("#vinc-forn-select")) {
    $("#vinc-forn-select").innerHTML = `<option value="">Selecione o fornecedor...</option>${fornOptions}`;
  }
  if ($("#vinc-mat")) {
    $("#vinc-mat").innerHTML = `<option value="">Selecione o material...</option>${matOptions}`;
  }
  if ($("#vinc-forn")) {
    $("#vinc-forn").innerHTML = `<option value="">Selecione o fornecedor...</option>${fornOptions}`;
  }
  if ($("#cot-man-forn-select")) {
    $("#cot-man-forn-select").innerHTML = `<option value="">Selecione ou digite no campo...</option>${fornOptions}`;
  }
  if ($("#cot-forn")) {
    $("#cot-forn").innerHTML = `<option value="">Selecione ou digite no campo...</option>${fornOptions}`;
  }
  if ($("#cot-item-mat")) {
    $("#cot-item-mat").innerHTML = `<option value="">(Avulso / Criar automático)</option>${matOptions}`;
  }

  const catSel = $("#filtro-categoria") || $("#filtro-cat");
  if (catSel) {
    const atual = catSel.value;
    const cats = new Set();
    for (const m of state.materiais) {
      if (m.categoria) cats.add(m.categoria);
      if (m.grupo_tecnico) cats.add(m.grupo_tecnico);
    }
    catSel.innerHTML =
      `<option value="">Todas as categorias</option>` +
      Array.from(cats)
        .sort()
        .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(labelGrupoTecnico(c))}</option>`)
        .join("");
    if (atual) catSel.value = atual;
  }

  const fabSel = $("#filtro-material");
  if (fabSel) {
    const atualFab = fabSel.value;
    const fabs = new Set();
    for (const m of state.materiais) {
      if (m.material_fabricacao) fabs.add(String(m.material_fabricacao).trim());
      if (m.fabricante) fabs.add(String(m.fabricante).trim());
    }
    fabSel.innerHTML =
      `<option value="">Todos os materiais</option>` +
      Array.from(fabs)
        .filter(Boolean)
        .sort((a, b) => a.localeCompare(b, "pt-BR"))
        .map((f) => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`)
        .join("");
    if (atualFab) fabSel.value = atualFab;
  }
}

function renderizarViewsNecessarias(viewAlvo = state.viewAtual) {
  atualizarContadoresDashboard();

  if (state.sujas.selects) {
    atualizarSelectsGlobais();
    state.sujas.selects = false;
  }

  const v = String(viewAlvo || "catalogo").toLowerCase();

  if (
    (v === "catalogo" || v === "inicio" || v === "dashboard" || v === "") &&
    state.sujas.catalogo
  ) {
    renderCatalogo();
    state.sujas.catalogo = false;
  }

  if (
    v === "cadastros" ||
    v === "materiais" ||
    v === "fornecedores" ||
    v === "vinculos"
  ) {
    if (typeof renderGestaoMateriais === "function") {
      renderGestaoMateriais();
    }
    if (typeof renderGestaoFornecedores === "function") {
      renderGestaoFornecedores();
    }
    if (typeof renderVinculos === "function") {
      renderVinculos();
    }
    state.sujas.gestaoMateriais = false;
    state.sujas.gestaoFornecedores = false;
    state.sujas.vinculos = false;
  }

  if (v === "cotacoes" || v === "historico") {
    renderHistoricoCotacoes();
    state.sujas.historicoCotacoes = false;
  }

  if (v === "comparativo") {
    renderComparativoGeral();
    state.sujas.comparativo = false;
  }
}

function aplicarDadosNoEstado(dados) {
  state.materiais = Array.isArray(dados?.materiais) ? dados.materiais : [];
  state.fornecedores = Array.isArray(dados?.fornecedores) ? dados.fornecedores : [];
  state.vinculos = Array.isArray(dados?.vinculos) ? dados.vinculos : [];
  state.cotacoes = Array.isArray(dados?.cotacoes) ? dados.cotacoes : [];
  state.comparativoItens = Array.isArray(dados?.comparativo) ? dados.comparativo : [];

  console.log("[Central] Dados recebidos no estado:", {
    materiais: state.materiais.length,
    fornecedores: state.fornecedores.length,
    vinculos: state.vinculos.length,
    cotacoes: state.cotacoes.length,
    comparativo: state.comparativoItens.length
  });

  reconstruirIndices();
  marcarTodasViewsSujas();

  requestAnimationFrame(() => {
    try {
      renderizarViewsNecessarias(state.viewAtual);
    } catch (err) {
      console.error("[Central] Falha ao renderizar views:", err);
    }
  });
}

async function carregarTudo({ forcarRede = false } = {}) {
  let exibiuCache = false;
  if (!forcarRede) {
    try {
      const cachedRaw = localStorage.getItem(CACHE_BOOTSTRAP_KEY);
      if (cachedRaw) {
        const cached = JSON.parse(cachedRaw);
        if (cached && typeof cached === "object") {
          aplicarDadosNoEstado(cached);
          exibiuCache = true;
        }
      }
    } catch {
      // Ignora cache corrompido
    }
  }

  try {
    const boot = await apiRequest("/bootstrap", {}, 1);
    aplicarDadosNoEstado(boot);
    try {
      localStorage.setItem(CACHE_BOOTSTRAP_KEY, JSON.stringify(boot));
    } catch {
      // Ignora limite de quota
    }
  } catch (err) {
    try {
      const [materiais, fornecedores, vinculos, cotacoes, comparativo] = await Promise.all([
        apiRequest("/materiais", {}, 1),
        apiRequest("/fornecedores", {}, 1),
        apiRequest("/vinculos", {}, 1),
        apiRequest("/cotacoes", {}, 1),
        apiRequest("/comparativo", {}, 1)
      ]);
      const fallbackData = { materiais, fornecedores, vinculos, cotacoes, comparativo };
      aplicarDadosNoEstado(fallbackData);
      try {
        localStorage.setItem(CACHE_BOOTSTRAP_KEY, JSON.stringify(fallbackData));
      } catch {
        // Ignora limite de quota
      }
    } catch (errFallback) {
      if (!exibiuCache && $("#catalogo-contador")) {
        $("#catalogo-contador").textContent = "Erro ao carregar materiais.";
      }
      showToast(`Erro ao carregar dados: ${errFallback.message || err.message}`, "error");
    }
  }
}

function getMateriaisFiltrados() {
  const busca = normalizarSemAcentosRapido(
    $("#filtro-busca")?.value || $("#busca-catalogo")?.value || ""
  ).trim();
  const cat = ($("#filtro-categoria")?.value || $("#filtro-cat")?.value || "").trim().toLowerCase();
  const fabFiltro = ($("#filtro-material")?.value || "").trim().toLowerCase();
  const aplic = ($("#filtro-aplicacao")?.value || "").trim().toLowerCase();
  const status = ($("#filtro-status")?.value || "").trim().toLowerCase();
  const apenasCotados = Boolean($("#filtro-so-cotados")?.checked);
  const ordem = ($("#filtro-ordem")?.value || $("#ordem-catalogo")?.value || "codigo").trim();

  const chaveAtual = `${state.materiais.length}|${busca}|${cat}|${fabFiltro}|${aplic}|${status}|${apenasCotados}|${ordem}`;
  if (state.cacheFiltro.chave === chaveAtual) {
    return state.cacheFiltro.lista;
  }

  const filtrados = [];

  for (const m of state.materiais) {
    if (cat && String(m.categoria || m.grupo_tecnico || "").toLowerCase() !== cat) continue;
    if (fabFiltro) {
      const mFab = String(m.material_fabricacao || m.fabricante || "").trim().toLowerCase();
      if (mFab !== fabFiltro) continue;
    }
    if (status && String(m.status || "Em revisão").toLowerCase() !== status) continue;

    if (aplic) {
      const apps = detectarAplicacaoMaterial(m).map((a) => a.toLowerCase());
      if (!apps.includes(aplic)) continue;
    }

    if (apenasCotados) {
      const p = resumoPrecoMaterial(m.id);
      if (p.qtdCots === 0) continue;
    }

    if (busca) {
      const blob =
        state.indices.textoBuscaMateriais.get(Number(m.id)) ||
        normalizarSemAcentosRapido(
          `${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${m.especificacao || ""} ${m.fabricante || ""} ${m.material_fabricacao || ""} ${m.modelo || ""} ${m.dn || ""} ${m.pn || ""} ${m.aplicacao || ""}`
        );
      if (!blob.includes(busca)) continue;
    }

    filtrados.push(m);
  }

  filtrados.sort((a, b) => {
    if (ordem === "descricao_asc" || ordem === "nome_asc") {
      return String(a.nome || a.descricao || "").localeCompare(
        String(b.nome || b.descricao || ""),
        "pt-BR"
      );
    }
    if (ordem === "descricao_desc") {
      return String(b.nome || b.descricao || "").localeCompare(
        String(a.nome || a.descricao || ""),
        "pt-BR"
      );
    }
    if (ordem === "categoria") {
      return String(a.categoria || a.grupo_tecnico || "").localeCompare(
        String(b.categoria || b.grupo_tecnico || ""),
        "pt-BR"
      );
    }
    if (ordem === "dn") {
      return String(a.dn || "").localeCompare(String(b.dn || ""), "pt-BR", { numeric: true });
    }
    if (ordem === "menor_preco") {
      const pa = resumoPrecoMaterial(a.id).menorPreco ?? Infinity;
      const pb = resumoPrecoMaterial(b.id).menorPreco ?? Infinity;
      return pa - pb;
    }
    if (ordem === "recentes") {
      return Number(b.id || 0) - Number(a.id || 0);
    }
    return String(a.codigo || "").localeCompare(String(b.codigo || ""), "pt-BR", {
      numeric: true
    });
  });

  state.cacheFiltro.chave = chaveAtual;
  state.cacheFiltro.lista = filtrados;
  return filtrados;
}

function montarCardMaterialHtml(m) {
  const preco = resumoPrecoMaterial(m.id);
  const apps = detectarAplicacaoMaterial(m);
  const specs = [
    m.dn ? `DN ${m.dn}` : "",
    m.pn ? `PN ${m.pn}` : "",
    m.fabricante ? m.fabricante : ""
  ]
    .filter(Boolean)
    .join(" • ");

  const sel = state.materialSelecionado && Number(state.materialSelecionado.id) === Number(m.id);

  return `
    <article onclick="abrirDetalheMaterial(${m.id})"
      class="group cursor-pointer rounded-2xl border p-4 transition flex flex-col justify-between gap-3 ${
        sel
          ? "border-amber-400 bg-slate-900 shadow-lg shadow-amber-500/10"
          : "border-slate-800 bg-slate-900/75 hover:border-slate-700 hover:bg-slate-900"
      }">
      <div class="space-y-2">
        <div class="flex items-center justify-between gap-2">
          <span class="rounded-lg bg-slate-800 px-2.5 py-1 font-mono text-xs font-semibold text-amber-400">
            ${escapeHtml(m.codigo || "SEM CÓDIGO")}
          </span>
          <span class="rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
            normalizarSemAcentosRapido(m.status || "").includes("valid")
              ? "bg-emerald-500/15 text-emerald-300"
              : "bg-amber-500/15 text-amber-300"
          }">
            ${escapeHtml(m.status || "Em revisão")}
          </span>
        </div>

        <h3 class="text-sm font-semibold leading-snug text-slate-100 group-hover:text-amber-300 transition">
          ${escapeHtml(m.nome || m.descricao || "Material sem descrição")}
        </h3>

        ${
          specs
            ? `<p class="text-xs text-slate-400 truncate">${escapeHtml(specs)}</p>`
            : `<p class="text-xs text-slate-500">${escapeHtml(
                labelGrupoTecnico(m.categoria || m.grupo_tecnico)
              )}</p>`
        }

        ${
          apps.length
            ? `<div class="flex flex-wrap gap-1 pt-0.5">${apps
                .map(
                  (a) =>
                    `<span class="rounded bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">${escapeHtml(
                      a
                    )}</span>`
                )
                .join("")}</div>`
            : ""
        }
      </div>

      <div class="border-t border-slate-800/80 pt-3 flex items-end justify-between gap-2">
        <div>
          <div class="text-[11px] uppercase tracking-wider text-slate-500">Menor Preço (${escapeHtml(
            m.unidade || "UN"
          )})</div>
          <div class="text-base font-bold ${
            preco.menorPreco !== null ? "text-emerald-400" : "text-slate-500"
          }">
            ${preco.menorPreco !== null ? formatBRL(preco.menorPreco) : "Não cotado"}
          </div>
        </div>
        <div class="text-right">
          <div class="text-[11px] text-slate-400 max-w-[140px] truncate" title="${escapeHtml(
            preco.melhorFornecedor
          )}">${escapeHtml(preco.melhorFornecedor)}</div>
          <div class="text-[11px] text-slate-500">${preco.qtdCots} cotação(ões)</div>
        </div>
      </div>
    </article>`;
}

function montarLinhaTabelaMaterialHtml(m) {
  const preco = resumoPrecoMaterial(m.id);
  const sel = state.materialSelecionado && Number(state.materialSelecionado.id) === Number(m.id);
  return `
    <tr onclick="abrirDetalheMaterial(${m.id})"
        class="cursor-pointer border-b border-slate-800/80 transition hover:bg-slate-800/60 ${
          sel ? "bg-amber-500/10" : ""
        }">
      <td class="px-3 py-2.5 font-mono text-xs text-amber-400">${escapeHtml(m.codigo || "—")}</td>
      <td class="px-3 py-2.5 text-sm font-medium text-slate-100">${escapeHtml(
        m.nome || m.descricao || "Sem nome"
      )}</td>
      <td class="px-3 py-2.5 text-xs text-slate-300">${escapeHtml(
        labelGrupoTecnico(m.categoria || m.grupo_tecnico)
      )}</td>
      <td class="px-3 py-2.5 text-xs text-slate-400">${escapeHtml(m.unidade || "UN")}</td>
      <td class="px-3 py-2.5 text-xs font-semibold text-emerald-400">${
        preco.menorPreco !== null ? formatBRL(preco.menorPreco) : "Sem cotação"
      }</td>
      <td class="px-3 py-2.5 text-xs text-slate-300">${escapeHtml(preco.melhorFornecedor)}</td>
      <td class="px-3 py-2.5 text-xs">
        <span class="rounded-full px-2 py-0.5 text-[11px] ${
          normalizarSemAcentosRapido(m.status || "").includes("valid")
            ? "bg-emerald-500/15 text-emerald-300"
            : "bg-amber-500/15 text-amber-300"
        }">${escapeHtml(m.status || "Em revisão")}</span>
      </td>
    </tr>`;
}

function renderCatalogo() {
  const token = ++state.renderToken;
  const tamSel = Number($("#filtro-tamanho")?.value || 0);
  if (tamSel > 0) {
    state.itensPorPagina = tamSel;
  }

  const lista = getMateriaisFiltrados();
  const total = lista.length;
  const totalPaginas = Math.max(1, Math.ceil(total / state.itensPorPagina));
  if (state.paginaAtual > totalPaginas) state.paginaAtual = totalPaginas;
  if (state.paginaAtual < 1) state.paginaAtual = 1;

  const inicio = (state.paginaAtual - 1) * state.itensPorPagina;
  const paginaItens = lista.slice(inicio, inicio + state.itensPorPagina);

  const contador = $("#contador-resultados") || $("#catalogo-contador");
  if (contador) {
    contador.textContent =
      total === 0
        ? "Nenhum material encontrado com os filtros atuais."
        : `Exibindo ${inicio + 1}–${Math.min(inicio + paginaItens.length, total)} de ${total} materiais`;
  }

  const pagInfo = $("#info-pagina") || $("#paginacao-info");
  if (pagInfo) pagInfo.textContent = `Página ${state.paginaAtual} de ${totalPaginas}`;

  const btnPrev = $("#btn-pag-ant") || $("#btn-pag-prev");
  const btnNext = $("#btn-pag-prox") || $("#btn-pag-next");
  if (btnPrev) btnPrev.disabled = state.paginaAtual <= 1;
  if (btnNext) btnNext.disabled = state.paginaAtual >= totalPaginas;

  const gridEl = $("#lista-cards") || $("#catalogo-grid");
  const tableWrapEl = $("#lista-tabela") || $("#catalogo-tabela-wrap");
  const tbodyEl = $("#tabela-tbody") || $("#tbody-catalogo");

  if (!paginaItens.length) {
    const vazioHtml = `<div class="empty-state">Nenhum material corresponde ao filtro selecionado.</div>`;
    if (gridEl) gridEl.innerHTML = vazioHtml;
    if (tbodyEl) {
      tbodyEl.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum material encontrado.</td></tr>`;
    }
    return;
  }

  const emTabela = state.modoVisualizacao === "tabela" && tableWrapEl && tbodyEl;
  const alvoContainer = emTabela ? tbodyEl : gridEl;
  if (!alvoContainer) return;

  if (emTabela) {
    if (gridEl) gridEl.classList.add("hidden");
    tableWrapEl.classList.remove("hidden");
  } else {
    if (tableWrapEl) tableWrapEl.classList.add("hidden");
    if (gridEl) gridEl.classList.remove("hidden");
  }

  const tamanhoLote = 25;
  const primeiroLote = paginaItens.slice(0, tamanhoLote);
  alvoContainer.innerHTML = primeiroLote
    .map((m) => (emTabela ? montarLinhaTabelaMaterialHtml(m) : montarCardMaterialHtml(m)))
    .join("");

  if (paginaItens.length <= tamanhoLote) return;

  let cursor = tamanhoLote;
  const inserirProximoLote = () => {
    if (token !== state.renderToken) return;
    const pedaco = paginaItens.slice(cursor, cursor + tamanhoLote);
    if (!pedaco.length) return;
    const htmlLote = pedaco
      .map((m) => (emTabela ? montarLinhaTabelaMaterialHtml(m) : montarCardMaterialHtml(m)))
      .join("");
    alvoContainer.insertAdjacentHTML("beforeend", htmlLote);
    cursor += tamanhoLote;
    if (cursor < paginaItens.length) {
      requestAnimationFrame(inserirProximoLote);
    }
  };

  requestAnimationFrame(inserirProximoLote);
}

window.abrirDetalheMaterial = function (materialId) {
  const mat =
    state.indices.materiaisPorId.get(Number(materialId)) ||
    state.materiais.find((m) => Number(m.id) === Number(materialId));
  if (!mat) return;
  const idAnterior = state.materialSelecionado?.id;
  state.materialSelecionado = mat;

  const painelIndex = $("#painel-detalhe");
  if (painelIndex) {
    const preco = resumoPrecoMaterial(mat.id);
    const cotsMat = state.indices.itensPorMaterialId.get(Number(mat.id)) || [];
    const specsLista = [
      mat.codigo ? `<strong>Código:</strong> ${escapeHtml(mat.codigo)}` : "",
      `<strong>Unidade:</strong> ${escapeHtml(mat.unidade || "UN")}`,
      `<strong>Categoria:</strong> ${escapeHtml(labelGrupoTecnico(mat.categoria || mat.grupo_tecnico))}`,
      mat.material_fabricacao ? `<strong>Material:</strong> ${escapeHtml(mat.material_fabricacao)}` : "",
      mat.dn ? `<strong>DN:</strong> ${escapeHtml(mat.dn)}` : "",
      mat.pn ? `<strong>PN:</strong> ${escapeHtml(mat.pn)}` : "",
      mat.fabricante ? `<strong>Fabricante:</strong> ${escapeHtml(mat.fabricante)}` : "",
      `<strong>Status:</strong> ${escapeHtml(mat.status || "Em revisão")}`
    ].filter(Boolean);

    painelIndex.innerHTML = `
      <div class="detalhe-header">
        <span class="badge">${escapeHtml(mat.codigo || "SEM CÓDIGO")}</span>
        <h3>${escapeHtml(mat.nome || mat.descricao || "Material")}</h3>
        <p class="muted-text">${escapeHtml(mat.especificacao || mat.descricao_tecnica || mat.descricao || "")}</p>
      </div>
      <div class="detalhe-specs">
        ${specsLista.map((s) => `<div class="spec-item">${s}</div>`).join("")}
      </div>
      <div class="detalhe-preco">
        <div><span>Menor Preço</span><strong>${preco.menorPreco !== null ? formatBRL(preco.menorPreco) : "Sem cotação"}</strong></div>
        <div><span>Melhor Fornecedor</span><strong>${escapeHtml(preco.melhorFornecedor)}</strong></div>
      </div>
      <div class="detalhe-cots">
        <h4>Histórico de Cotações (${cotsMat.length})</h4>
        ${
          cotsMat.length
            ? `<ul>${cotsMat
                .map(
                  (it) =>
                    `<li><strong>${escapeHtml(it.fornecedor_nome || "—")}</strong>: ${formatBRL(
                      it.valor_unitario ?? it.preco_unitario ?? 0
                    )} (${escapeHtml(formatDateBR(it.data_emissao))})</li>`
                )
                .join("")}</ul>`
            : `<p class="muted-text">Nenhuma cotação registrada para este material.</p>`
        }
      </div>
    `;
  }

  const painel = $("#painel-detalhe-material");
  if (painel) painel.classList.remove("hidden");

  if ($("#det-mat-codigo")) $("#det-mat-codigo").textContent = mat.codigo || "Sem código";
  if ($("#det-mat-nome")) $("#det-mat-nome").textContent = mat.nome || mat.descricao || "—";
  if ($("#det-mat-descricao")) $("#det-mat-descricao").textContent = mat.descricao || mat.nome || "—";
  if ($("#det-mat-categoria")) {
    $("#det-mat-categoria").textContent = labelGrupoTecnico(mat.categoria || mat.grupo_tecnico);
  }
  if ($("#det-mat-unidade")) $("#det-mat-unidade").textContent = mat.unidade || "UN";
  if ($("#det-mat-status")) $("#det-mat-status").textContent = mat.status || "Em revisão";
  if ($("#det-mat-especificacao")) {
    $("#det-mat-especificacao").textContent =
      mat.especificacao || mat.descricao_tecnica || "Sem especificação adicional.";
  }

  const cotsMat = state.indices.itensPorMaterialId.get(Number(mat.id)) || [];
  const tbody = $("#tbody-det-mat-cotacoes");
  if (tbody) {
    if (!cotsMat.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="py-4 text-center text-xs text-slate-400">Nenhuma cotação registrada para este item.</td></tr>`;
    } else {
      const ordenadas = [...cotsMat].sort(
        (a, b) =>
          Number(a.valor_unitario ?? a.preco_unitario ?? Infinity) -
          Number(b.valor_unitario ?? b.preco_unitario ?? Infinity)
      );
      tbody.innerHTML = ordenadas
        .map((it, idx) => {
          const vUnit = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
          return `
            <tr class="border-b border-slate-800/70 text-xs">
              <td class="py-2 pr-2 font-medium text-slate-200">
                ${escapeHtml(it.fornecedor_nome || "—")}
                ${
                  idx === 0 && vUnit > 0
                    ? `<span class="ml-1.5 rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">Menor</span>`
                    : ""
                }
              </td>
              <td class="py-2 px-2 text-slate-400">${escapeHtml(it.cotacao_numero || "—")}</td>
              <td class="py-2 px-2 text-slate-400">${escapeHtml(formatDateBR(it.data_emissao))}</td>
              <td class="py-2 px-2 text-right text-slate-300">${formatNum(it.quantidade)} ${escapeHtml(
            it.unidade || "UN"
          )}</td>
              <td class="py-2 pl-2 text-right font-semibold text-emerald-400">${formatBRL(vUnit)}</td>
            </tr>`;
        })
        .join("");
    }
  }

  if (Number(idAnterior) !== Number(mat.id)) {
    renderCatalogo();
  }
};

function renderGestaoFornecedores() {
  const tbody = $("#tbody-fornecedores");
  const listaEl = $("#lista-gestao-forn");
  if (!tbody && !listaEl) return;

  const busca = normalizarTextoBusca($("#busca-gestao-forn")?.value || "");
  const lista = busca
    ? state.fornecedores.filter((f) =>
        normalizarTextoBusca(
          `${f.razao_social || ""} ${f.nome || ""} ${f.nome_fantasia || ""} ${f.cnpj || ""} ${
            f.contato || ""
          } ${f.email || ""}`
        ).includes(busca)
      )
    : state.fornecedores;

  if (listaEl) {
    if (!lista.length) {
      listaEl.innerHTML = `<div class="empty-state">Nenhum fornecedor encontrado.</div>`;
    } else {
      listaEl.innerHTML = lista
        .map(
          (f) => `
          <div class="mat-card" onclick="editarFornecedorForm(${f.id})">
            <div class="mat-card-top">
              <span>${escapeHtml(f.razao_social || f.nome || "—")}</span>
              <span class="code-tag">${escapeHtml(f.cnpj || "Sem CNPJ")}</span>
            </div>
            <div class="mat-card-meta">${escapeHtml(
              [f.contato, f.email, f.telefone].filter(Boolean).join(" • ") || "Sem contato"
            )}</div>
          </div>`
        )
        .join("");
    }
  }

  if (!tbody) return;

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="p-6 text-center text-slate-400">Nenhum fornecedor cadastrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map(
      (f) => `
      <tr class="border-b border-slate-800/80 text-xs hover:bg-slate-800/40">
        <td class="px-3 py-2 font-medium text-slate-100">${escapeHtml(f.razao_social || f.nome || "—")}</td>
        <td class="px-3 py-2 font-mono text-slate-400">${escapeHtml(f.cnpj || "—")}</td>
        <td class="px-3 py-2 text-slate-300">${escapeHtml(f.contato || f.email || "—")}</td>
        <td class="px-3 py-2 text-slate-400">${escapeHtml(f.telefone || "—")}</td>
        <td class="px-3 py-2 text-right whitespace-nowrap space-x-1.5">
          <button type="button" onclick="editarFornecedorForm(${f.id})"
            class="rounded-lg bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700">Editar</button>
          <button type="button" onclick="excluirFornecedor(${f.id})"
            class="rounded-lg bg-rose-500/15 px-2.5 py-1 text-rose-300 hover:bg-rose-500/25">Excluir</button>
        </td>
      </tr>`
    )
    .join("");
}

window.editarFornecedorForm = function (id) {
  const f =
    state.indices.fornecedoresPorId.get(Number(id)) ||
    state.fornecedores.find((x) => Number(x.id) === Number(id));
  if (!f) return;

  const container = $("#form-edicao-forn-container");
  if (container) {
    container.innerHTML = `
      <h3>Editar Fornecedor #${escapeHtml(f.id)}</h3>
      <form id="form-editar-fornecedor-inline" class="form-grid">
        <label>Razão social * <input type="text" name="razao_social" value="${escapeHtml(
          f.razao_social || f.nome || ""
        )}" required /></label>
        <label>CNPJ <input type="text" name="cnpj" value="${escapeHtml(f.cnpj || "")}" /></label>
        <label>Contato <input type="text" name="contato" value="${escapeHtml(
          f.contato || ""
        )}" /></label>
        <label>E-mail <input type="email" name="email" value="${escapeHtml(
          f.email || ""
        )}" /></label>
        <label>Telefone <input type="text" name="telefone" value="${escapeHtml(
          f.telefone || ""
        )}" /></label>
        <label class="span-2">Observações <textarea name="observacoes" rows="3">${escapeHtml(
          f.observacoes || ""
        )}</textarea></label>
        <button type="submit" class="btn-primary span-2">💾 Salvar fornecedor</button>
      </form>
      <div class="danger-zone">
        <button type="button" class="btn-danger" onclick="excluirFornecedor(${f.id})">🗑️ Excluir fornecedor</button>
      </div>`;

    $("#form-editar-fornecedor-inline")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const razao = String(fd.get("razao_social") || "").trim();
      if (!razao) {
        showToast("Informe a razão social.", "warning");
        return;
      }
      try {
        await apiRequest(`/fornecedores/${f.id}`, {
          method: "PUT",
          body: JSON.stringify({
            nome: razao,
            razao_social: razao,
            cnpj: String(fd.get("cnpj") || "").trim() || null,
            contato: String(fd.get("contato") || "").trim() || null,
            email: String(fd.get("email") || "").trim() || null,
            telefone: String(fd.get("telefone") || "").trim() || null,
            observacoes: String(fd.get("observacoes") || "").trim() || null
          })
        });
        showToast("Fornecedor atualizado.", "success");
        await carregarTudo({ forcarRede: true });
      } catch (err) {
        showToast(`Erro ao atualizar fornecedor: ${err.message}`, "error");
      }
    });
  }

  if ($("#forn-edit-id")) $("#forn-edit-id").value = f.id;
  if ($("#forn-nome")) $("#forn-nome").value = f.razao_social || f.nome || "";
  if ($("#forn-cnpj")) $("#forn-cnpj").value = f.cnpj || "";
  if ($("#forn-contato")) $("#forn-contato").value = f.contato || "";
  if ($("#forn-email")) $("#forn-email").value = f.email || "";
  if ($("#forn-telefone")) $("#forn-telefone").value = f.telefone || "";
  if ($("#forn-obs")) $("#forn-obs").value = f.observacoes || "";

  $("#forn-nome")?.focus();
  showToast(`Editando fornecedor #${f.id}`, "info");
};

window.excluirFornecedor = async function (id) {
  try {
    await apiRequest(`/fornecedores/${id}`, { method: "DELETE" });
    showToast("Fornecedor excluído.", "success");
    await carregarTudo({ forcarRede: true });
  } catch (err) {
    showToast(`Erro ao excluir fornecedor: ${err.message}`, "error");
  }
};

function renderVinculos() {
  const tbody = $("#tbody-vinculos") || $("#tabela-vinculos-tbody");
  if (!tbody) return;

  if (!state.vinculos.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="p-6 text-center text-slate-400">Nenhum vínculo cadastrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.vinculos
    .map(
      (v) => `
      <tr class="border-b border-slate-800/80 text-xs hover:bg-slate-800/40">
        <td class="px-3 py-2 text-slate-100">${escapeHtml(
          v.material_nome || `Material #${v.material_id}`
        )}</td>
        <td class="px-3 py-2 text-slate-200">${escapeHtml(
          v.fornecedor_nome || `Fornecedor #${v.fornecedor_id}`
        )}</td>
        <td class="px-3 py-2 text-slate-300">${escapeHtml(v.tipo_relacao || "Fornecedor")}</td>
        <td class="px-3 py-2 text-slate-400">${escapeHtml(
          v.fabricante_ofertado || formatDateBR(v.data_interacao)
        )}</td>
        <td class="px-3 py-2 text-right">
          <button type="button" onclick="excluirVinculo(${v.id})"
            class="rounded-lg bg-rose-500/15 px-2.5 py-1 text-rose-300 hover:bg-rose-500/25">Remover</button>
        </td>
      </tr>`
    )
    .join("");
}

window.excluirVinculo = async function (id) {
  try {
    await apiRequest(`/vinculos/${id}`, { method: "DELETE" });
    showToast("Vínculo removido.", "success");
    await carregarTudo({ forcarRede: true });
  } catch (err) {
    showToast(`Erro ao remover vínculo: ${err.message}`, "error");
  }
};

function renderHistoricoCotacoes() {
  const tbody = $("#tbody-cotacoes");
  const listaCards = $("#lista-cotacoes");
  if (!tbody && !listaCards) return;

  const busca = normalizarTextoBusca($("#busca-cotacoes")?.value || "");
  const lista = busca
    ? state.cotacoes.filter((c) =>
        normalizarTextoBusca(
          `${c.numero || ""} ${c.processo || ""} ${c.fornecedor_nome || ""} ${
            c.data_emissao || ""
          } ${c.frete || ""} ${c.observacoes || ""}`
        ).includes(busca)
      )
    : state.cotacoes;

  if (listaCards) {
    if (!lista.length) {
      listaCards.innerHTML = `<div class="empty-state">Nenhuma cotação encontrada.</div>`;
    } else {
      listaCards.innerHTML = lista
        .map(
          (c) => `
          <div class="mat-card" onclick="verDetalhesCotacao(${c.id})">
            <div class="mat-card-top">
              <span><span class="code-tag">${escapeHtml(c.numero || `#${c.id}`)}</span> — ${escapeHtml(
            c.fornecedor_nome || "—"
          )}</span>
              <span class="price-tag">${formatBRL(c.valor_total)}</span>
            </div>
            <div class="mat-card-meta">
              Data: ${escapeHtml(formatDateBR(c.data_emissao))} • Frete: ${escapeHtml(
            c.frete || "—"
          )} • Itens: ${escapeHtml(c.qtd_itens ?? "—")}
            </div>
          </div>`
        )
        .join("");
    }
  }

  if (!tbody) return;

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-slate-400">Nenhuma cotação importada ou cadastrada ainda.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map(
      (c) => `
      <tr class="border-b border-slate-800/80 text-xs hover:bg-slate-800/40">
        <td class="px-3 py-2.5 font-mono text-amber-400">${escapeHtml(c.numero || `#${c.id}`)}</td>
        <td class="px-3 py-2.5 font-medium text-slate-100">${escapeHtml(
          c.fornecedor_nome || "—"
        )}</td>
        <td class="px-3 py-2.5 text-slate-400">${escapeHtml(formatDateBR(c.data_emissao))}</td>
        <td class="px-3 py-2.5 text-slate-300">${escapeHtml(c.frete || "—")}</td>
        <td class="px-3 py-2.5 font-semibold text-emerald-400">${formatBRL(c.valor_total)}</td>
        <td class="px-3 py-2.5 text-right whitespace-nowrap space-x-1.5">
          <button type="button" onclick="verDetalhesCotacao(${c.id})"
            class="rounded-lg bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700">Itens</button>
          <button type="button" onclick="excluirCotacao(${c.id})"
            class="rounded-lg bg-rose-500/15 px-2.5 py-1 text-rose-300 hover:bg-rose-500/25">Excluir</button>
        </td>
      </tr>`
    )
    .join("");
}

window.verDetalhesCotacao = async function (cotacaoId) {
  try {
    const det = await apiRequest(`/cotacoes/${cotacaoId}`);
    const box = $("#detalhe-cotacao-box") || $("#detalhe-cotacao-container");
    if (!box) return;
    box.classList.remove("hidden");

    const itens = det.itens || [];
    box.innerHTML = `
      <div class="detail-header">
        <div>
          <h4>Cotação ${escapeHtml(det.cotacao?.numero || `#${cotacaoId}`)} — ${escapeHtml(
      det.cotacao?.fornecedor_nome || ""
    )}</h4>
          <p class="muted-text">Data: ${escapeHtml(
            formatDateBR(det.cotacao?.data_emissao)
          )} • Total: ${formatBRL(det.cotacao?.valor_total)}</p>
        </div>
        <button type="button" class="btn-danger" onclick="excluirCotacao(${cotacaoId})">🗑️ Excluir</button>
      </div>
      <div class="table-container" style="margin-top:0.75rem;">
        <table>
          <thead>
            <tr>
              <th>Descrição</th>
              <th>Qtd</th>
              <th>Unitário</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            ${itens
              .map(
                (i) => `
              <tr>
                <td>${escapeHtml(i.descricao)}</td>
                <td>${formatNum(i.quantidade)} ${escapeHtml(i.unidade || "UN")}</td>
                <td>${formatBRL(i.valor_unitario ?? i.preco_unitario)}</td>
                <td>${formatBRL(i.valor_total)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  } catch (err) {
    showToast(`Erro ao abrir cotação: ${err.message}`, "error");
  }
};

window.excluirCotacao = async function (cotacaoId) {
  try {
    await apiRequest(`/cotacoes/${cotacaoId}`, { method: "DELETE" });
    showToast("Cotação excluída.", "success");
    await carregarTudo({ forcarRede: true });
  } catch (err) {
    showToast(`Erro ao excluir cotação: ${err.message}`, "error");
  }
};

function renderComparativoGeral() {
  const tbody = $("#tbody-comparativo");
  if (!tbody) return;

  const busca = normalizarTextoBusca($("#busca-comparativo")?.value || "");
  const lista = busca
    ? state.comparativoItens.filter((it) =>
        normalizarTextoBusca(
          `${it.descricao || ""} ${it.fornecedor_nome || ""} ${it.cotacao_numero || ""} ${
            it.fabricante || ""
          }`
        ).includes(busca)
      )
    : state.comparativoItens;

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-slate-400">Nenhum item cotado disponível para comparação.</td></tr>`;
    return;
  }

  const menorPorChave = new Map();
  for (const it of lista) {
    const chave = it.material_id
      ? `mat_${Number(it.material_id)}`
      : `desc_${normalizarTextoBusca(it.descricao)}`;
    const v = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
    if (v > 0) {
      const atual = menorPorChave.get(chave);
      if (atual === undefined || v < atual) {
        menorPorChave.set(chave, v);
      }
    }
  }

  tbody.innerHTML = lista
    .slice(0, 300)
    .map((it) => {
      const chave = it.material_id
        ? `mat_${Number(it.material_id)}`
        : `desc_${normalizarTextoBusca(it.descricao)}`;
      const vUnit = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
      const isMenor = vUnit > 0 && menorPorChave.get(chave) === vUnit;

      return `
        <tr class="border-b border-slate-800/80 text-xs ${
          isMenor ? "bg-emerald-500/10" : "hover:bg-slate-800/40"
        }">
          <td class="px-3 py-2 font-medium text-slate-100">
            ${escapeHtml(it.descricao || "—")}
            ${
              isMenor
                ? `<span class="ml-1.5 rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300">Melhor Preço</span>`
                : ""
            }
          </td>
          <td class="px-3 py-2 text-slate-200">${escapeHtml(it.fornecedor_nome || "—")}</td>
          <td class="px-3 py-2 text-slate-400">${escapeHtml(it.cotacao_numero || "—")}</td>
          <td class="px-3 py-2 text-right text-slate-300">${formatNum(it.quantidade)} ${escapeHtml(
        it.unidade || "UN"
      )}</td>
          <td class="px-3 py-2 text-right font-bold ${
            isMenor ? "text-emerald-400" : "text-slate-100"
          }">${formatBRL(vUnit)}</td>
          <td class="px-3 py-2 text-right text-slate-200">${formatBRL(it.valor_total)}</td>
        </tr>`;
    })
    .join("");
}

function renderPreviewCotacao(preview) {
  state.pdfPreview = preview;
  const wrap = $("#preview-cotacao-wrap") || $("#pdf-preview-panel");
  if (!wrap) return;
  wrap.classList.remove("hidden");

  if ($("#prev-fornecedor")) $("#prev-fornecedor").value = preview.cabecalho?.fornecedor || "";
  if ($("#prev-numero")) $("#prev-numero").value = preview.cabecalho?.numero || "";
  if ($("#prev-data")) $("#prev-data").value = preview.cabecalho?.data_emissao || "";
  if ($("#prev-frete")) $("#prev-frete").value = preview.cabecalho?.frete || "";

  if ($("#pdf-preview-summary")) {
    $("#pdf-preview-summary").textContent = `${preview.itens?.length || 0} item(ns) • Arquivo: ${
      preview.nome_arquivo || "—"
    }`;
  }

  if ($("#pdf-preview-meta")) {
    const cab = preview.cabecalho || {};
    $("#pdf-preview-meta").innerHTML = [
      `<span>Fornecedor: <strong>${escapeHtml(cab.fornecedor || "Não identificado")}</strong></span>`,
      `<span>Processo/Nº: <strong>${escapeHtml(cab.numero || "—")}</strong></span>`,
      `<span>Data: <strong>${escapeHtml(cab.data_emissao || "—")}</strong></span>`,
      `<span>Frete: <strong>${escapeHtml(cab.frete || "—")}</strong></span>`,
      `<span>Total estimado: <strong>${formatBRL(preview.valor_total_estimado)}</strong></span>`
    ].join("");
  }

  const alertaEl = $("#prev-alerta-duplicata") || $("#pdf-preview-warnings");
  if (alertaEl) {
    if (preview.duplicada_existente) {
      alertaEl.classList.remove("hidden");
      alertaEl.textContent =
        preview.duplicada_mensagem || "Atenção: esta cotação parece já existir no sistema.";
    } else if (!preview.duplicada_existente && $("#prev-alerta-duplicata")) {
      alertaEl.classList.add("hidden");
      alertaEl.textContent = "";
    }
  }

  const tbody = $("#tbody-preview-itens") || $("#pdf-preview-rows");
  if (!tbody) return;

  const itens = preview.itens || [];
  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="muted-text">Nenhum item identificado automaticamente no arquivo.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens
    .map((it, idx) => {
      const vUnit = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
      const vTot = Number(it.valor_total ?? 0);
      return `
        <tr data-prev-idx="${idx}">
          <td><input type="text" class="prev-item-tag" data-field="tag" value="${escapeHtml(
            it.tag || ""
          )}" /></td>
          <td><textarea class="desc prev-item-desc">${escapeHtml(it.descricao || "")}</textarea></td>
          <td><input type="number" step="any" class="prev-item-qtd" value="${escapeHtml(
            it.quantidade ?? 1
          )}" /></td>
          <td><input type="text" class="prev-item-un" value="${escapeHtml(
            it.unidade || "UN"
          )}" /></td>
          <td><input type="number" step="0.01" class="price prev-item-unit" value="${escapeHtml(
            vUnit
          )}" /></td>
          <td><input type="number" step="0.01" class="price prev-item-tot" value="${escapeHtml(
            vTot
          )}" /></td>
          <td><input type="text" value="${escapeHtml(it.prazo_entrega || "")}" /></td>
          <td><input type="text" value="${escapeHtml(it.fabricante || "")}" /></td>
          <td><span class="pdf-confidence ${it.alerta ? "baixo" : "alto"}">${
        it.alerta ? "Revisar" : "OK"
      }</span></td>
          <td><input type="checkbox" class="prev-item-check" checked /></td>
        </tr>`;
    })
    .join("");
}

function coletarItensPreviewEditados() {
  const rows = $$(
    "#tbody-preview-itens tr[data-prev-idx], #pdf-preview-rows tr[data-prev-idx]"
  );
  const baseItens = state.pdfPreview?.itens || [];
  const selecionados = [];

  for (const tr of rows) {
    const checked = tr.querySelector(".prev-item-check")?.checked;
    if (!checked) continue;

    const idx = Number(tr.getAttribute("data-prev-idx"));
    const orig = baseItens[idx] || {};
    const descricao = (tr.querySelector(".prev-item-desc")?.value || "").trim();
    if (!descricao) continue;

    const tag = (tr.querySelector(".prev-item-tag")?.value || "").trim() || null;
    const quantidade = Number(tr.querySelector(".prev-item-qtd")?.value || 1) || 1;
    const unidade = (tr.querySelector(".prev-item-un")?.value || "UN").trim() || "UN";
    let valor_unitario = Number(tr.querySelector(".prev-item-unit")?.value || 0);
    let valor_total = Number(tr.querySelector(".prev-item-tot")?.value || 0);
    const criar_novo_material = Boolean(
      $("#criar-mat-faltantes")?.checked ??
        tr.querySelector(".prev-item-novo")?.checked ??
        orig.criar_novo_material ??
        !orig.material_id
    );

    if (valor_total <= 0 && valor_unitario > 0) {
      valor_total = Number((quantidade * valor_unitario).toFixed(2));
    } else if (valor_unitario <= 0 && valor_total > 0 && quantidade > 0) {
      valor_unitario = Number((valor_total / quantidade).toFixed(4));
    }

    selecionados.push({
      ...orig,
      tag,
      descricao,
      quantidade,
      unidade,
      valor_unitario,
      preco_unitario: valor_unitario,
      valor_total,
      criar_novo_material,
      aprovado_revisado: true
    });
  }

  return selecionados;
}

function parseCsvLinha(linha, sep) {
  const cols = [];
  let atual = "";
  let aspas = false;
  for (let i = 0; i < linha.length; i += 1) {
    const ch = linha[i];
    if (ch === '"') {
      if (aspas && linha[i + 1] === '"') {
        atual += '"';
        i += 1;
      } else {
        aspas = !aspas;
      }
    } else if (ch === sep && !aspas) {
      cols.push(atual.trim());
      atual = "";
    } else {
      atual += ch;
    }
  }
  cols.push(atual.trim());
  return cols;
}

function parseNumeroPlanilha(val) {
  if (typeof val === "number") return Number.isFinite(val) ? val : 0;
  if (!val) return 0;
  let s = String(val)
    .replace(/R\$/gi, "")
    .replace(/\s+/g, "")
    .trim();
  if (!s) return 0;
  if (s.includes(",") && s.includes(".")) {
    if (s.lastIndexOf(",") > s.lastIndexOf(".")) {
      s = s.replace(/\./g, "").replace(",", ".");
    } else {
      s = s.replace(/,/g, "");
    }
  } else if (s.includes(",")) {
    s = s.replace(",", ".");
  }
  const n = Number(s.replace(/[^0-9.-]/g, ""));
  return Number.isFinite(n) ? n : 0;
}

async function lerArquivoPlanilhaParaPreview(file) {
  const nome = (file.name || "").toLowerCase();
  const itens = [];

  if (nome.endsWith(".csv") || !window.XLSX) {
    const texto = await file.text();
    const linhas = texto
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (!linhas.length) return { cabecalho: {}, itens: [] };

    const sep = linhas[0].includes(";") ? ";" : linhas[0].includes("\t") ? "\t" : ",";
    const startIdx = /descri|item|produto|material|qtd|valor|preco/i.test(linhas[0]) ? 1 : 0;

    for (let i = startIdx; i < linhas.length; i += 1) {
      const cols = parseCsvLinha(linhas[i], sep);
      if (!cols.length || !cols[0]) continue;
      const descricao = cols[0];
      const quantidade = parseNumeroPlanilha(cols[1]) || 1;
      const unidade = (cols[2] || "UN").trim() || "UN";
      let valor_unitario = parseNumeroPlanilha(cols[3]);
      let valor_total = parseNumeroPlanilha(cols[4]);
      if (valor_total <= 0 && valor_unitario > 0) valor_total = quantidade * valor_unitario;
      if (valor_unitario <= 0 && valor_total > 0) valor_unitario = valor_total / quantidade;
      if (descricao && (valor_unitario > 0 || valor_total > 0 || cols.length >= 2)) {
        itens.push({
          descricao,
          quantidade,
          unidade,
          valor_unitario,
          valor_total,
          criar_novo_material: false
        });
      }
    }
    return {
      cabecalho: { fornecedor: "", numero: file.name, data_emissao: "" },
      itens
    };
  }

  const buffer = await file.arrayBuffer();
  const wb = window.XLSX.read(buffer, { type: "array" });
  const ws = wb.Sheets[wb.SheetNames[0]];
  const rows = window.XLSX.utils.sheet_to_json(ws, { header: 1, defval: "" });

  let headerIdx = 0;
  let cDesc = -1;
  let cQtd = -1;
  let cUn = -1;
  let cUnit = -1;
  let cTot = -1;

  for (let r = 0; r < Math.min(rows.length, 25); r += 1) {
    const low = (rows[r] || []).map((c) => normalizarTextoBusca(c));
    low.forEach((txt, idx) => {
      if (cDesc === -1 && /descri|produto|material|item|especific/.test(txt)) cDesc = idx;
      else if (cQtd === -1 && /qtd|qtde|quant/.test(txt)) cQtd = idx;
      else if (cUn === -1 && /^(un|und|unid|unidade)$/.test(txt)) cUn = idx;
      else if (cUnit === -1 && /unit|vlr unit|vl unit|preco unit/.test(txt)) cUnit = idx;
      else if (cTot === -1 && /total|subtotal|vlr total/.test(txt)) cTot = idx;
    });
    if (cDesc !== -1) {
      headerIdx = r;
      break;
    }
  }

  for (let r = headerIdx + 1; r < rows.length; r += 1) {
    const row = rows[r] || [];
    if (!row.some((cell) => String(cell || "").trim() !== "")) continue;

    let descricao = "";
    if (cDesc >= 0) {
      descricao = String(row[cDesc] || "").trim();
    } else {
      const textos = row
        .map((c) => String(c || "").trim())
        .filter((s) => s && Number.isNaN(Number(s.replace(",", "."))));
      descricao = textos.sort((a, b) => b.length - a.length)[0] || "";
    }

    if (!descricao || /^total\b/i.test(descricao)) continue;

    const quantidade = cQtd >= 0 ? parseNumeroPlanilha(row[cQtd]) || 1 : 1;
    const unidade = cUn >= 0 && String(row[cUn] || "").trim() ? String(row[cUn]).trim() : "UN";
    let valor_unitario = cUnit >= 0 ? parseNumeroPlanilha(row[cUnit]) : 0;
    let valor_total = cTot >= 0 ? parseNumeroPlanilha(row[cTot]) : 0;

    if (valor_unitario <= 0 && valor_total <= 0) {
      const nums = row
        .map((c) => parseNumeroPlanilha(c))
        .filter((n) => n > 0 && n !== quantidade);
      if (nums.length >= 2) {
        valor_unitario = Math.min(nums[0], nums[1]);
        valor_total = Math.max(nums[0], nums[1]);
      } else if (nums.length === 1) {
        valor_total = nums[0];
        valor_unitario = quantidade > 0 ? valor_total / quantidade : valor_total;
      }
    } else if (valor_total <= 0 && valor_unitario > 0) {
      valor_total = Number((quantidade * valor_unitario).toFixed(2));
    } else if (valor_unitario <= 0 && valor_total > 0 && quantidade > 0) {
      valor_unitario = Number((valor_total / quantidade).toFixed(4));
    }

    itens.push({
      descricao,
      quantidade,
      unidade,
      valor_unitario,
      valor_total,
      criar_novo_material: false
    });
  }

  return {
    cabecalho: { fornecedor: "", numero: file.name, data_emissao: "" },
    itens
  };
}

function ativarViewPrincipal(viewName) {
  if (!viewName) return;
  const limpo = String(viewName)
    .replace(/^#/, "")
    .replace(/^view-/, "")
    .replace(/^secao-/, "")
    .toLowerCase();
  state.viewAtual = limpo;

  console.log("[Central] Alternando para view:", limpo);

  const navBtns = $$("[data-view], [data-target], [data-section], .nav-btn, .menu-btn, nav button, nav a, aside button, aside a");
  for (const btn of navBtns) {
    const alvoRaw =
      btn.getAttribute("data-view") ||
      btn.getAttribute("data-target") ||
      btn.getAttribute("data-section") ||
      normalizarTextoBusca(btn.textContent || "");
    const alvoLimpo = alvoRaw
      .replace(/^#/, "")
      .replace(/^view-/, "")
      .replace(/^secao-/, "")
      .trim();

    const match =
      alvoLimpo === limpo ||
      (limpo === "catalogo" && /catalogo|pesquisa/.test(alvoLimpo)) ||
      (limpo === "cadastros" && /materiais|fornecedores|cadastros/.test(alvoLimpo)) ||
      (limpo === "cotacoes" && /cotacoes|precos|comparativo/.test(alvoLimpo)) ||
      (limpo === "anexos" && /anexos|backup|importar|arquivos|ferramentas/.test(alvoLimpo));

    btn.classList.toggle("active", match);
    btn.classList.toggle("bg-slate-800", match);
    btn.classList.toggle("text-amber-400", match);
  }

  const secoes = $$("[id^='view-'], [id^='secao-'], .view, .view-section, .page-section, main > section, main > div[id]");
  let encontrouSecao = false;
  let secaoAtiva = null;

  for (const sec of secoes) {
    const secId = normalizarTextoBusca(
      `${sec.id || ""} ${sec.getAttribute("data-view") || ""} ${sec.getAttribute("data-section") || ""}`
    )
      .replace(/^view-/, "")
      .replace(/^secao-/, "");

    const match =
      secId === limpo ||
      (limpo === "catalogo" && (secId === "catalogo" || /catalogo|pesquisa/.test(secId))) ||
      (limpo === "cadastros" && (secId === "cadastros" || /cadastros|materiais|fornecedores/.test(secId))) ||
      (limpo === "cotacoes" && (secId === "cotacoes" || /cotacoes|precos|comparativo/.test(secId))) ||
      (limpo === "anexos" && (/anexos|backup|importar|arquivos|ferramentas|placeholder/.test(secId)));

    if (match && !encontrouSecao) {
      encontrouSecao = true;
      secaoAtiva = sec;
    }
  }

  for (const sec of secoes) {
    const mostrar = sec === secaoAtiva;
    sec.classList.toggle("active", mostrar);
    sec.classList.toggle("hidden", !mostrar);
  }

  if (secaoAtiva && secaoAtiva.id === "view-placeholder") {
    const tituloEl = $("#placeholder-titulo", secaoAtiva);
    if (tituloEl) {
      tituloEl.textContent =
        limpo === "anexos" ? "Anexos & Backup" : `Módulo ${limpo}`;
    }
  }

  if (!encontrouSecao) {
    const fallbackSec = $("#view-catalogo") || $("[id^='view-']") || $("main section") || $("main");
    if (fallbackSec) {
      secaoAtiva = fallbackSec;
      secaoAtiva.classList.add("active");
      secaoAtiva.classList.remove("hidden");
    }
  }

  if (secaoAtiva) {
    const paineisInternos = $$("[id^='tab-'], [id^='subtab-'], .tab-panel, .subtab-panel", secaoAtiva);
    if (paineisInternos.length > 0) {
      const jaTemVisivel = paineisInternos.some(
        (p) => !p.classList.contains("hidden") && p.style.display !== "none"
      );
      if (!jaTemVisivel) {
        paineisInternos.forEach((p, idx) => {
          const mostrar = idx === 0;
          p.classList.toggle("hidden", !mostrar);
        });
      }
    }
  }

  renderizarViewsNecessarias(limpo);
}

function ativarSubAba(btn) {
  const grupo = btn.closest("[data-tabs-container]") || btn.parentElement || document;
  const alvoSel = btn.getAttribute("data-tab") || btn.getAttribute("data-subtab") || "";
  const alvoLimpo = alvoSel.replace(/^#/, "");

  const irmaos = $$(
    "[data-tab], [data-subtab], .tab-btn, .subtab-btn",
    grupo
  );
  for (const b of irmaos) {
    const ativo = b === btn;
    b.classList.toggle("active", ativo);
    b.classList.toggle("border-amber-400", ativo);
    b.classList.toggle("text-amber-400", ativo);
  }

  const paineis = $$("[id^='tab-'], [id^='subtab-'], .tab-panel, .subtab-panel");
  for (const p of paineis) {
    if (p.id === alvoLimpo || p.id === `tab-${alvoLimpo}` || p.id === `subtab-${alvoLimpo}`) {
      p.classList.remove("hidden");
    } else if (alvoLimpo) {
      p.classList.add("hidden");
    }
  }
}

function exportarCatalogoCsv() {
  const lista = getMateriaisFiltrados();
  if (!lista.length) {
    showToast("Nenhum material para exportar.", "warning");
    return;
  }

  const linhas = [
    ["Codigo", "Nome", "Categoria", "Unidade", "Menor Preco", "Melhor Fornecedor", "Status"]
      .map((col) => `"${String(col).replace(/"/g, '""')}"`)
      .join(";")
  ];

  for (const m of lista) {
    const preco = resumoPrecoMaterial(m.id);
    const cols = [
      m.codigo || "",
      m.nome || m.descricao || "",
      labelGrupoTecnico(m.categoria || m.grupo_tecnico),
      m.unidade || "UN",
      preco.menorPreco !== null ? preco.menorPreco.toFixed(2).replace(".", ",") : "",
      preco.melhorFornecedor || "",
      m.status || "Em revisão"
    ];
    linhas.push(cols.map((col) => `"${String(col).replace(/"/g, '""')}"`).join(";"));
  }

  const blob = new Blob(["\uFEFF" + linhas.join("\n")], {
    type: "text/csv;charset=utf-8;"
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `catalogo_materiais_${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast("CSV exportado com sucesso.", "success");
}

function aplicarAutocompleteCampos() {
  const campos = $$("input, select, textarea");
  for (const el of campos) {
    if (el.hasAttribute("autocomplete")) continue;

    const pista = normalizarTextoBusca(
      `${el.id || ""} ${el.name || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""}`
    );

    if (!pista) continue;

    if (/email|e-mail/.test(pista)) {
      el.setAttribute("autocomplete", "email");
    } else if (/telefone|fone|celular|whatsapp|tel/.test(pista)) {
      el.setAttribute("autocomplete", "tel");
    } else if (/cnpj|cpf|documento/.test(pista)) {
      el.setAttribute("autocomplete", "off");
    } else if (/fornecedor|razao|empresa|organizacao/.test(pista)) {
      el.setAttribute("autocomplete", "organization");
    } else if (/nome|contato|usuario|user/.test(pista)) {
      el.setAttribute("autocomplete", "name");
    } else if (/senha|password|pass/.test(pista)) {
      el.setAttribute("autocomplete", "current-password");
    } else if (/busca|pesquisa|filtro|buscar/.test(pista) || el.type === "search") {
      el.setAttribute("autocomplete", "off");
    } else {
      el.setAttribute("autocomplete", "on");
    }
  }
}

function bindEventos() {
  document.addEventListener("click", (e) => {
    const navEl = e.target.closest(
      "[data-view], [data-target], [data-section], nav button, nav a, aside button, aside a"
    );
    if (navEl) {
      let destino =
        navEl.getAttribute("data-view") ||
        navEl.getAttribute("data-target") ||
        navEl.getAttribute("data-section") ||
        "";

      if (!destino) {
        const txt = normalizarTextoBusca(navEl.textContent || "");
        if (/catalogo|pesquisa/.test(txt)) destino = "catalogo";
        else if (/materiais|fornecedores|cadastros/.test(txt)) destino = "cadastros";
        else if (/cotacoes|precos|comparativo/.test(txt)) destino = "cotacoes";
        else if (/anexos|backup|importar/.test(txt)) destino = "anexos";
      }

      if (destino) {
        e.preventDefault();
        ativarViewPrincipal(destino);
        return;
      }
    }

    const tabEl = e.target.closest("[data-tab], [data-subtab], [data-matmode], [data-fornmode], [data-cotmode]");
    if (tabEl) {
      e.preventDefault();
      ativarSubAba(tabEl);

      const matMode = tabEl.getAttribute("data-matmode");
      if (matMode) {
        ["edit", "new", "import"].forEach((m) => {
          $(`#mat-mode-${m}`)?.classList.toggle("hidden", m !== matMode);
        });
      }

      const fornMode = tabEl.getAttribute("data-fornmode");
      if (fornMode) {
        ["dir", "new"].forEach((m) => {
          $(`#forn-mode-${m}`)?.classList.toggle("hidden", m !== fornMode);
        });
      }

      const cotMode = tabEl.getAttribute("data-cotmode");
      if (cotMode) {
        ["manual", "import", "historico"].forEach((m) => {
          $(`#cot-mode-${m}`)?.classList.toggle("hidden", m !== cotMode);
        });
      }
    }
  });

  const filtrosCatalogo = [
    "#filtro-busca",
    "#busca-catalogo",
    "#filtro-categoria",
    "#filtro-cat",
    "#filtro-material",
    "#filtro-aplicacao",
    "#filtro-status",
    "#filtro-so-cotados",
    "#filtro-ordem",
    "#ordem-catalogo",
    "#filtro-tamanho"
  ];
  let buscaDebounceTimer = null;
  for (const sel of filtrosCatalogo) {
    const el = $(sel);
    if (el) {
      const evt = el.type === "text" || el.type === "search" ? "input" : "change";
      el.addEventListener(evt, () => {
        if (evt === "input") {
          clearTimeout(buscaDebounceTimer);
          buscaDebounceTimer = setTimeout(() => {
            state.paginaAtual = 1;
            renderCatalogo();
          }, 120);
          return;
        }
        state.paginaAtual = 1;
        renderCatalogo();
      });
    }
  }

  $("#btn-limpar-filtros")?.addEventListener("click", () => {
    if ($("#filtro-busca")) $("#filtro-busca").value = "";
    if ($("#busca-catalogo")) $("#busca-catalogo").value = "";
    if ($("#filtro-categoria")) $("#filtro-categoria").value = "";
    if ($("#filtro-cat")) $("#filtro-cat").value = "";
    if ($("#filtro-material")) $("#filtro-material").value = "";
    if ($("#filtro-aplicacao")) $("#filtro-aplicacao").value = "";
    if ($("#filtro-status")) $("#filtro-status").value = "";
    if ($("#filtro-so-cotados")) $("#filtro-so-cotados").checked = false;
    state.paginaAtual = 1;
    renderCatalogo();
  });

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

  const irPagAnterior = () => {
    if (state.paginaAtual > 1) {
      state.paginaAtual -= 1;
      renderCatalogo();
    }
  };
  const irPagProxima = () => {
    state.paginaAtual += 1;
    renderCatalogo();
  };
  $("#btn-pag-ant")?.addEventListener("click", irPagAnterior);
  $("#btn-pag-prev")?.addEventListener("click", irPagAnterior);
  $("#btn-pag-prox")?.addEventListener("click", irPagProxima);
  $("#btn-pag-next")?.addEventListener("click", irPagProxima);

  $("#btn-exportar-csv")?.addEventListener("click", exportarCatalogoCsv);

  $("#busca-gestao-materiais")?.addEventListener("input", () => {
    if (typeof renderGestaoMateriais === "function") renderGestaoMateriais();
  });
  $("#busca-gestao-mat")?.addEventListener("input", renderGestaoMateriais);
  $("#filtro-status-gestao-mat")?.addEventListener("change", renderGestaoMateriais);
  $("#busca-gestao-forn")?.addEventListener("input", renderGestaoFornecedores);
  $("#busca-cotacoes")?.addEventListener("input", renderHistoricoCotacoes);
  $("#btn-atualizar-cotacoes")?.addEventListener("click", () => carregarTudo({ forcarRede: true }));
  $("#busca-comparativo")?.addEventListener("input", renderComparativoGeral);

  // Cadastro de novo material no index.html (#form-novo-material)
  $("#form-novo-material")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const nome = String(fd.get("descricao") || "").trim();
    if (!nome) {
      showToast("Informe a descrição do material.", "warning");
      return;
    }

    const payload = {
      codigo: String(fd.get("codigo") || "").trim() || null,
      nome,
      descricao: nome,
      unidade: "UN",
      categoria: String(fd.get("categoria") || "").trim() || classificarGrupoLocal(nome),
      grupo_tecnico: String(fd.get("categoria") || "").trim() || classificarGrupoLocal(nome),
      dn: String(fd.get("dn") || "").trim() || null,
      pn: String(fd.get("pn") || "").trim() || null,
      material_fabricacao: String(fd.get("material_fabricacao") || "").trim() || null,
      tipo_conexao: String(fd.get("tipo_conexao") || "").trim() || null,
      acionamento: String(fd.get("acionamento") || "").trim() || null,
      aplicacao: String(fd.get("aplicacao") || "").trim() || null,
      fabricante: String(fd.get("fabricante") || "").trim() || null,
      modelo: String(fd.get("modelo") || "").trim() || null,
      especificacao: String(fd.get("descricao_tecnica") || "").trim() || null,
      descricao_tecnica: String(fd.get("descricao_tecnica") || "").trim() || null,
      status: String(fd.get("status") || "Em revisão").trim()
    };

    try {
      await apiRequest("/materiais", {
        method: "POST",
        body: JSON.stringify(payload)
      });
      showToast("Material cadastrado com sucesso.", "success");
      e.currentTarget.reset();
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      showToast(`Erro ao salvar material: ${err.message}`, "error");
    }
  });

  // Cadastro de novo fornecedor no index.html (#form-novo-fornecedor)
  $("#form-novo-fornecedor")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const razao = String(fd.get("razao_social") || "").trim();
    if (!razao) {
      showToast("Informe a razão social do fornecedor.", "warning");
      return;
    }

    try {
      await apiRequest("/fornecedores", {
        method: "POST",
        body: JSON.stringify({
          nome: razao,
          razao_social: razao,
          nome_fantasia: String(fd.get("nome_fantasia") || "").trim() || null,
          cnpj: String(fd.get("cnpj") || "").trim() || null,
          contato: String(fd.get("contato") || "").trim() || null,
          email: String(fd.get("email") || "").trim() || null,
          telefone: String(fd.get("telefone") || "").trim() || null,
          site: String(fd.get("site") || "").trim() || null,
          observacoes: String(fd.get("observacoes") || "").trim() || null
        })
      });
      showToast("Fornecedor cadastrado.", "success");
      e.currentTarget.reset();
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      showToast(`Erro ao salvar fornecedor: ${err.message}`, "error");
    }
  });

  // Novo vínculo no index.html (#form-novo-vinculo)
  $("#form-novo-vinculo")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const material_id = Number(fd.get("material_id") || 0);
    const fornecedor_id = Number(fd.get("fornecedor_id") || 0);
    if (!material_id || !fornecedor_id) {
      showToast("Selecione o material e o fornecedor.", "warning");
      return;
    }

    try {
      await apiRequest("/vinculos", {
        method: "POST",
        body: JSON.stringify({
          material_id,
          fornecedor_id,
          tipo_relacao: String(fd.get("tipo_relacao") || "Fornecedor").trim(),
          fabricante_ofertado: String(fd.get("fabricante_ofertado") || "").trim() || null,
          data_interacao: String(fd.get("data_interacao") || "").trim() || null
        })
      });
      showToast("Vínculo criado com sucesso.", "success");
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      showToast(`Erro ao criar vínculo: ${err.message}`, "error");
    }
  });
  // Importação da Base de Itens (#form-importar-base e #form-import-base)
  const formImportBase = $("#form-importar-base") || $("#form-import-base");
  formImportBase?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inputFile =
      $("#arquivo-base-itens") ||
      $("#planilha-base") ||
      $("#arq-base-itens") ||
      e.currentTarget.querySelector('input[type="file"]');
    const file = inputFile?.files?.[0];
    if (!file) {
      showToast("Selecione a planilha (.xlsx) da Base de itens.", "warning");
      return;
    }

    const nomeAba =
      ($("#nome-aba-base")?.value || $("#aba-base-itens")?.value || "Base de itens").trim() ||
      "Base de itens";
    const atualizarExistentes = Boolean(
      $("#atualizar-base-existentes")?.checked ?? $("#sobrescrever-base")?.checked ?? true
    );

    const fd = new FormData();
    fd.append("file", file);
    fd.append("aba", nomeAba);
    fd.append("nome_aba", nomeAba);
    fd.append("atualizar_existentes", String(atualizarExistentes));

    const msgBox =
      $("#msg-importar-base") || $("#resultado-importar-base") || $("#import-base-feedback");

    try {
      const res = await apiRequest("/materiais/importar", {
        method: "POST",
        body: fd
      });
      const resumo = `Importação concluída: ${res.inseridos || 0} novo(s), ${
        res.atualizados || 0
      } atualizado(s).`;
      if (msgBox) {
        msgBox.className = "import-feedback success";
        msgBox.textContent = resumo;
      }
      showToast(resumo, "success");
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      if (msgBox) {
        msgBox.className = "import-feedback error";
        msgBox.textContent = `Erro: ${err.message}`;
      }
      showToast(`Erro na importação: ${err.message}`, "error");
    }
  });

  // Lançamento manual de cotação no index.html
  const rascunhoItens = [];
  const renderRascunhoCotacao = () => {
    const tbody = $("#cot-draft-tbody");
    const totalEl = $("#cot-draft-total");
    if (!tbody) return;
    if (!rascunhoItens.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum item adicionado ainda.</td></tr>`;
      if (totalEl) totalEl.textContent = `Total da Cotação: ${formatBRL(0)}`;
      return;
    }
    const soma = rascunhoItens.reduce((acc, item) => acc + item.valor_total, 0);
    tbody.innerHTML = rascunhoItens
      .map(
        (it, idx) => `
        <tr>
          <td>${escapeHtml(it.descricao)}</td>
          <td>${formatNum(it.quantidade)}</td>
          <td>${escapeHtml(it.unidade)}</td>
          <td>${formatBRL(it.valor_unitario)}</td>
          <td>${formatBRL(it.valor_total)}</td>
          <td>${escapeHtml(it.prazo_entrega || "—")}</td>
          <td><button type="button" class="btn-link-danger" data-rm-idx="${idx}">Remover</button></td>
        </tr>`
      )
      .join("");
    if (totalEl) totalEl.textContent = `Total da Cotação: ${formatBRL(soma)}`;
  };

  $("#cot-draft-tbody")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rm-idx]");
    if (!btn) return;
    rascunhoItens.splice(Number(btn.getAttribute("data-rm-idx")), 1);
    renderRascunhoCotacao();
  });

  $("#btn-add-cot-item")?.addEventListener("click", () => {
    const matSel = $("#cot-item-mat");
    const matId = Number(matSel?.value || 0) || null;
    const matObj = matId ? state.indices.materiaisPorId.get(matId) : null;
    const descricao = (matObj?.nome || matObj?.descricao || matSel?.selectedOptions?.[0]?.textContent || "").trim();
    const quantidade = Number($("#cot-item-qtd")?.value || 1) || 1;
    const unidade = ($("#cot-item-unid")?.value || "UN").trim() || "UN";
    const valor_unitario = Number($("#cot-item-preco")?.value || 0);
    const prazo_entrega = ($("#cot-item-prazo")?.value || "").trim() || null;
    const observacoes = ($("#cot-item-obs")?.value || "").trim() || null;

    if (!descricao || valor_unitario <= 0) {
      showToast("Selecione um material e informe um preço unitário maior que zero.", "warning");
      return;
    }

    const valor_total = Number((quantidade * valor_unitario).toFixed(2));
    rascunhoItens.push({
      material_id: matId,
      descricao,
      quantidade,
      unidade,
      valor_unitario,
      preco_unitario: valor_unitario,
      valor_total,
      prazo_entrega,
      observacoes,
      criar_novo_material: !matId
    });
    renderRascunhoCotacao();
    if ($("#cot-item-preco")) $("#cot-item-preco").value = "";
    if ($("#cot-item-obs")) $("#cot-item-obs").value = "";
  });

  $("#btn-salvar-cotacao-manual")?.addEventListener("click", async () => {
    const processo = ($("#cot-man-processo")?.value || "").trim();
    const data_emissao = ($("#cot-man-data")?.value || "").trim();
    const fornNovo = ($("#cot-man-forn-novo")?.value || "").trim();
    const fornSelText = ($("#cot-man-forn-select")?.selectedOptions?.[0]?.textContent || "").trim();
    const fornecedor = fornNovo || fornSelText;
    const observacoes = ($("#cot-man-obs")?.value || "").trim();

    if (!processo) {
      showToast("Informe o processo / requisição.", "warning");
      return;
    }
    if (!rascunhoItens.length) {
      showToast("Adicione pelo menos um item à cotação.", "warning");
      return;
    }

    try {
      await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: {
            fornecedor,
            numero: processo,
            processo,
            data_emissao,
            observacoes
          },
          permitir_duplicado: true,
          itens: rascunhoItens
        })
      });
      rascunhoItens.length = 0;
      renderRascunhoCotacao();
      $("#form-cotacao-manual")?.reset();
      showToast("Cotação manual salva com sucesso!", "success");
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      showToast(`Erro ao salvar cotação: ${err.message}`, "error");
    }
  });

  // Upload de PDF / Planilha de Cotação (#form-upload-pdf e #form-import-cotacao)
  const formUploadCot = $("#form-upload-pdf") || $("#form-import-cotacao");
  formUploadCot?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inputFile =
      $("#arquivo-cotacao-pdf") ||
      $("#pdf-cotacao-file") ||
      $("#arq-cotacao") ||
      e.currentTarget.querySelector('input[type="file"]');
    const file = inputFile?.files?.[0];
    if (!file) {
      showToast("Selecione um arquivo PDF ou planilha (.xlsx/.csv).", "warning");
      return;
    }

    const nomeLow = (file.name || "").toLowerCase();
    try {
      if (nomeLow.endsWith(".pdf")) {
        const fd = new FormData();
        fd.append("file", file);
        const preview = await apiRequest("/cotacoes/pdf/preview", {
          method: "POST",
          body: fd
        });
        const procInput = ($("#proc-import-cotacao")?.value || "").trim();
        const dataInput = ($("#data-import-cotacao")?.value || "").trim();
        const fornInput = ($("#forn-padrao-cotacao")?.value || "").trim();
        const freteInput = ($("#frete-import-cotacao")?.value || "").trim();
        preview.cabecalho = {
          ...(preview.cabecalho || {}),
          numero: procInput || preview.cabecalho?.numero || "",
          data_emissao: dataInput || preview.cabecalho?.data_emissao || "",
          fornecedor: fornInput || preview.cabecalho?.fornecedor || "",
          frete: freteInput || preview.cabecalho?.frete || ""
        };
        renderPreviewCotacao(preview);
        showToast(
          `Pré-visualização gerada (${preview.itens?.length || 0} itens encontrados).`,
          "info"
        );
      } else {
        const preview = await lerArquivoPlanilhaParaPreview(file);
        renderPreviewCotacao(preview);
        showToast(
          `Planilha carregada para conferência (${preview.itens?.length || 0} itens).`,
          "info"
        );
      }
    } catch (err) {
      showToast(`Erro ao ler arquivo: ${err.message}`, "error");
    }
  });

  $("#btn-cancelar-preview")?.addEventListener("click", () => {
    $("#pdf-preview-panel")?.classList.add("hidden");
    $("#preview-cotacao-wrap")?.classList.add("hidden");
    state.pdfPreview = null;
  });

  const btnConfirmarImport =
    $("#btn-confirmar-importacao-cotacao") || $("#btn-confirmar-preview");
  btnConfirmarImport?.addEventListener("click", async () => {
    const itens = coletarItensPreviewEditados();
    if (!itens.length) {
      showToast("Marque pelo menos um item válido para importar.", "warning");
      return;
    }

    const payload = {
      cabecalho: {
        fornecedor:
          ($("#prev-fornecedor")?.value || $("#forn-padrao-cotacao")?.value || "").trim(),
        numero:
          ($("#prev-numero")?.value || $("#proc-import-cotacao")?.value || "").trim(),
        data_emissao:
          ($("#prev-data")?.value || $("#data-import-cotacao")?.value || "").trim(),
        frete:
          ($("#prev-frete")?.value || $("#frete-import-cotacao")?.value || "").trim(),
        observacoes: ""
      },
      hash_arquivo: state.pdfPreview?.hash_arquivo || null,
      nome_arquivo: state.pdfPreview?.nome_arquivo || null,
      permitir_duplicado: true,
      itens
    };

    try {
      const res = await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify(payload)
      });
      showToast(
        `Cotação importada com ${res.itens_importados || itens.length} item(ns)!`,
        "success"
      );
      $("#preview-cotacao-wrap")?.classList.add("hidden");
      $("#pdf-preview-panel")?.classList.add("hidden");
      state.pdfPreview = null;
      await carregarTudo({ forcarRede: true });
    } catch (err) {
      showToast(`Erro ao gravar cotação: ${err.message}`, "error");
    }
  });

  $("#btn-exportar-backup")?.addEventListener("click", async () => {
    try {
      const data = await apiRequest("/backup/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: "application/json"
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `backup_central_cotacoes_${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Backup JSON exportado.", "success");
    } catch (err) {
      showToast(`Erro ao exportar backup: ${err.message}`, "error");
    }
  });

  $("#btn-atualizar-tudo")?.addEventListener("click", async () => {
    await carregarTudo({ forcarRede: true });
    showToast("Dados sincronizados com o servidor.", "success");
  });
}

document.addEventListener("DOMContentLoaded", () => {
  aplicarAutocompleteCampos();
  bindEventos();
  ativarViewPrincipal("catalogo");
  carregarTudo();
});