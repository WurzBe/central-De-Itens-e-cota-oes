const API_BASE = window.location.origin.startsWith("http")
  ? `${window.location.origin}/api`
  : "http://127.0.0.1:8000/api";

const CACHE_BOOTSTRAP_KEY = "central_cotacoes_bootstrap_v2";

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
  itensPorPagina: 50
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function normalizarTextoBusca(str) {
  return String(str || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

function formatCurrency(val) {
  const num = Number(val);
  if (Number.isNaN(num)) return "R$ 0,00";
  return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

function parseLocaleNumber(raw) {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : 0;
  if (!raw) return 0;
  let str = String(raw).trim().replace(/R\$\s?/gi, "").replace(/\s+/g, "");
  str = str.replace(/[^\d.,-]/g, "");
  if (!str) return 0;
  const lastComma = str.lastIndexOf(",");
  const lastDot = str.lastIndexOf(".");
  if (lastComma > lastDot) {
    str = str.replace(/\./g, "").replace(",", ".");
  } else if (lastDot > lastComma && lastComma !== -1) {
    str = str.replace(/,/g, "");
  } else if (lastComma !== -1) {
    str = str.replace(",", ".");
  }
  const parsed = Number(str);
  return Number.isFinite(parsed) ? parsed : 0;
}

function showToast(msg, type = "info") {
  const container = $("#toast-container");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = msg;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(8px)";
    toast.style.transition = "all 0.25s ease";
    setTimeout(() => toast.remove(), 260);
  }, 3400);
}

function setFeedback(selector, html, type = "info", loading = false) {
  const el = $(selector);
  if (!el) return;
  el.classList.remove("hidden", "success", "error", "info");
  el.classList.add(type);
  el.innerHTML = loading ? `<span class="spinner"></span> ${html}` : html;
}

function esperarMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function apiRequest(path, options = {}, tentativas = 2) {
  const isFormData = options.body instanceof FormData;
  const headers = isFormData
    ? { ...(options.headers || {}) }
    : { "Content-Type": "application/json", ...(options.headers || {}) };

  let ultimoErro = null;

  for (let tentativa = 0; tentativa <= tentativas; tentativa++) {
    try {
      const resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
      let data = null;
      const contentType = resp.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        data = await resp.json();
      } else {
        const txt = await resp.text();
        data = txt ? { detail: txt } : {};
      }

      if (resp.status === 401) {
        throw new Error("Sessão não autenticada (401). Verifique usuário e senha.");
      }

      if (!resp.ok) {
        const errMsg = data?.detail || data?.erro || `Erro HTTP ${resp.status}`;
        const erroHttp = new Error(typeof errMsg === "string" ? errMsg : JSON.stringify(errMsg));
        erroHttp.status = resp.status;
        throw erroHttp;
      }

      return data;
    } catch (err) {
      ultimoErro = err;
      const status = err?.status;
      const podeTentarNovamente =
        tentativa < tentativas &&
        status !== 401 &&
        (status === undefined || status === 502 || status === 503 || status === 504);

      if (!podeTentarNovamente) {
        throw ultimoErro;
      }

      await esperarMs(450 * (tentativa + 1));
    }
  }

  throw ultimoErro || new Error("Falha na comunicação com o servidor.");
}

function detectarAplicacaoMaterial(m) {
  if (m.aplicacao) {
    return String(m.aplicacao)
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
  }
  const txt = normalizarTextoBusca(
    `${m.nome || ""} ${m.descricao || ""} ${m.especificacao || ""} ${m.descricao_tecnica || ""} ${m.categoria || ""} ${m.grupo_tecnico || ""}`
  );
  const apps = [];
  if (/\besgoto\b|rede coletora|\bjei\b|serie normal/.test(txt)) apps.push("Esgoto");
  if (/\bdrenagem\b|agua pluvial|aguas pluviais|galeria/.test(txt)) apps.push("Drenagem");
  if (/\bagua\b|adutora|potavel|reservatorio/.test(txt)) apps.push("Água");
  if (/\bincendido\b|\bincedio\b|hidrante/.test(txt)) apps.push("Incêndio");
  return apps;
}

function resumoPrecoMaterial(materialId) {
  const itens = state.comparativoItens.filter(
    (it) => Number(it.material_id) === Number(materialId) && Number(it.valor_unitario ?? it.preco_unitario ?? 0) > 0
  );
  if (!itens.length) {
    return { menorPreco: null, melhorFornecedor: "—", ultimaData: "—", qtdCots: 0 };
  }
  let menor = itens[0];
  for (const it of itens) {
    const vAtual = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
    const vMenor = Number(menor.valor_unitario ?? menor.preco_unitario ?? 0);
    if (vAtual < vMenor) menor = it;
  }
  return {
    menorPreco: Number(menor.valor_unitario ?? menor.preco_unitario ?? 0),
    melhorFornecedor: menor.fornecedor_nome || "—",
    ultimaData: menor.data_emissao || "—",
    qtdCots: itens.length
  };
}

function atualizarContadoresDashboard() {
  const totalMat = state.materiais.length;
  const totalForn = state.fornecedores.length;
  const totalCot = state.cotacoes.length;
  const totalVinc = state.vinculos.length;
  const validados = state.materiais.filter((m) => normalizarTextoBusca(m.status).includes("validad") || normalizarTextoBusca(m.status).includes("aprovad")).length;
  const emRevisao = totalMat - validados;

  const setTxt = (sels, val) => {
    for (const sel of sels) {
      const el = $(sel);
      if (el) el.textContent = String(val);
    }
  };

  setTxt(["#kpi-materiais", "#stat-materiais", "#resumo-materiais", "#count-materiais"], totalMat);
  setTxt(["#kpi-validados", "#stat-validados", "#count-validados"], validados);
  setTxt(["#kpi-revisao", "#stat-revisao", "#count-revisao"], emRevisao);
  setTxt(["#kpi-fornecedores", "#stat-fornecedores", "#resumo-fornecedores", "#count-fornecedores"], totalForn);
  setTxt(["#kpi-vinculos", "#stat-vinculos", "#resumo-vinculos", "#count-vinculos"], totalVinc);
  setTxt(["#kpi-cotacoes", "#stat-cotacoes", "#resumo-cotacoes", "#count-cotacoes"], totalCot);
}

function aplicarDadosNoEstado(dados) {
  console.log("[Central] Dados recebidos do bootstrap:", {
    materiais: Array.isArray(dados?.materiais) ? dados.materiais.length : typeof dados?.materiais,
    fornecedores: Array.isArray(dados?.fornecedores) ? dados.fornecedores.length : typeof dados?.fornecedores,
    vinculos: Array.isArray(dados?.vinculos) ? dados.vinculos.length : typeof dados?.vinculos,
    cotacoes: Array.isArray(dados?.cotacoes) ? dados.cotacoes.length : typeof dados?.cotacoes,
    comparativo: Array.isArray(dados?.comparativo) ? dados.comparativo.length : typeof dados?.comparativo,
  });

  state.materiais = Array.isArray(dados?.materiais) ? dados.materiais : [];
  state.fornecedores = Array.isArray(dados?.fornecedores) ? dados.fornecedores : [];
  state.vinculos = Array.isArray(dados?.vinculos) ? dados.vinculos : [];
  state.cotacoes = Array.isArray(dados?.cotacoes) ? dados.cotacoes : [];
  state.comparativoItens = Array.isArray(dados?.comparativo) ? dados.comparativo : [];

  const tarefas = [
    ["atualizarContadoresDashboard", atualizarContadoresDashboard],
    ["atualizarSelectsGlobais", atualizarSelectsGlobais],
    ["renderCatalogo", renderCatalogo],
    ["renderGestaoMateriais", renderGestaoMateriais],
    ["renderGestaoFornecedores", renderGestaoFornecedores],
    ["renderVinculos", renderVinculos],
    ["renderHistoricoCotacoes", renderHistoricoCotacoes],
    ["renderComparativoGeral", renderComparativoGeral],
  ];

  for (const [nome, fn] of tarefas) {
    try {
      fn();
    } catch (err) {
      console.error(`[Central] Falha ao executar ${nome}:`, err);
    }
  }
}

async function carregarTudo() {
  try {
    const cachedRaw = localStorage.getItem(CACHE_BOOTSTRAP_KEY);
    if (cachedRaw) {
      const cached = JSON.parse(cachedRaw);
      if (cached && typeof cached === "object") {
        aplicarDadosNoEstado(cached);
      }
    }
  } catch {
    // Ignora cache corrompido
  }

  try {
    const boot = await apiRequest("/bootstrap");
    aplicarDadosNoEstado(boot);
    try {
      localStorage.setItem(CACHE_BOOTSTRAP_KEY, JSON.stringify(boot));
    } catch {
      // Ignora limite de quota
    }
  } catch (err) {
    try {
      const [materiais, fornecedores, vinculos, cotacoes, comparativo] = await Promise.all([
        apiRequest("/materiais"),
        apiRequest("/fornecedores"),
        apiRequest("/vinculos"),
        apiRequest("/cotacoes"),
        apiRequest("/comparativo")
      ]);
      const fallbackData = { materiais, fornecedores, vinculos, cotacoes, comparativo };
      aplicarDadosNoEstado(fallbackData);
      localStorage.setItem(CACHE_BOOTSTRAP_KEY, JSON.stringify(fallbackData));
    } catch (errFallback) {
      if ($("#catalogo-contador")) {
        $("#catalogo-contador").textContent = "Erro ao carregar materiais.";
      }
      showToast(`Erro ao carregar dados: ${errFallback.message || err.message}`, "error");
    }
  }
}

function atualizarSelectsGlobais() {
  const matOptions = state.materiais
    .map(
      (m) =>
        `<option value="${m.id}">${escapeHtml(m.codigo ? `[${m.codigo}] ` : "")}${escapeHtml(m.nome || m.descricao)}</option>`
    )
    .join("");

  const fornOptions = state.fornecedores
    .map((f) => `<option value="${f.id}">${escapeHtml(f.razao_social || f.nome)}</option>`)
    .join("");

  if ($("#vinc-mat")) {
    $("#vinc-mat").innerHTML = `<option value="">Selecione o material...</option>${matOptions}`;
  }
  if ($("#vinc-forn")) {
    $("#vinc-forn").innerHTML = `<option value="">Selecione o fornecedor...</option>${fornOptions}`;
  }
  if ($("#cot-forn")) {
    $("#cot-forn").innerHTML = `<option value="">Selecione ou digite no campo...</option>${fornOptions}`;
  }
  if ($("#cot-item-mat")) {
    $("#cot-item-mat").innerHTML = `<option value="">(Avulso / Criar automático)</option>${matOptions}`;
  }

  const catSel = $("#filtro-cat");
  if (catSel) {
    const atual = catSel.value;
    const cats = new Set();
    state.materiais.forEach((m) => {
      if (m.categoria) cats.add(m.categoria);
      if (m.grupo_tecnico) cats.add(m.grupo_tecnico);
    });
    catSel.innerHTML =
      `<option value="">Todas as categorias</option>` +
      Array.from(cats)
        .sort()
        .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
        .join("");
    if (atual) catSel.value = atual;
  }
}

// ============================================================================
// CATÁLOGO DE MATERIAIS
// ============================================================================
function getMateriaisFiltrados() {
  const busca = normalizarTextoBusca($("#busca-catalogo")?.value || "");
  const cat = ($("#filtro-cat")?.value || "").trim().toLowerCase();
  const aplic = ($("#filtro-aplicacao")?.value || "").trim().toLowerCase();
  const status = ($("#filtro-status")?.value || "").trim().toLowerCase();
  const apenasCotados = Boolean($("#filtro-so-cotados")?.checked);
  const ordem = ($("#filtro-ordem")?.value || $("#ordem-catalogo")?.value || "codigo_asc").trim();

  const filtrados = state.materiais.filter((m) => {
    if (cat && String(m.categoria || m.grupo_tecnico || "").toLowerCase() !== cat) return false;
    if (status && String(m.status || "Em revisão").toLowerCase() !== status) return false;

    if (aplic) {
      const apps = detectarAplicacaoMaterial(m).map((a) => a.toLowerCase());
      if (!apps.includes(aplic)) return false;
    }

    if (apenasCotados) {
      const p = resumoPrecoMaterial(m.id);
      if (p.qtdCots === 0) return false;
    }

    if (busca) {
      const blob = normalizarTextoBusca(
        `${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${m.especificacao || ""} ${m.fabricante || ""} ${m.modelo || ""} ${m.dn || ""} ${m.pn || ""}`
      );
      if (!blob.includes(busca)) return false;
    }

    return true;
  });

  if (ordem === "nome_asc" || ordem === "desc_asc") {
    filtrados.sort((a, b) => String(a.nome || a.descricao || "").localeCompare(String(b.nome || b.descricao || "")));
  } else if (ordem === "recente") {
    filtrados.sort((a, b) => Number(b.id || 0) - Number(a.id || 0));
  } else {
    filtrados.sort((a, b) => String(a.codigo || a.id || "").localeCompare(String(b.codigo || b.id || ""), undefined, { numeric: true }));
  }

  return filtrados;
}

function renderCatalogo() {
  const perPageSel = $("#filtro-por-pagina") || $("#itens-por-pagina");
  if (perPageSel && Number(perPageSel.value) > 0) {
    state.itensPorPagina = Number(perPageSel.value);
  }

  const filtrados = getMateriaisFiltrados();
  const totalPaginas = Math.max(1, Math.ceil(filtrados.length / state.itensPorPagina));
  if (state.paginaAtual > totalPaginas) state.paginaAtual = totalPaginas;
  if (state.paginaAtual < 1) state.paginaAtual = 1;

  const inicio = (state.paginaAtual - 1) * state.itensPorPagina;
  const paginaItens = filtrados.slice(inicio, inicio + state.itensPorPagina);

  const contadorEl =
    $("#catalogo-contador") || $("#contador-catalogo") || $("#total-materiais-catalogo");
  if (contadorEl) {
    contadorEl.textContent = `Exibindo ${paginaItens.length} de ${filtrados.length} material(is)`;
  }
  if ($("#pag-info")) {
    $("#pag-info").textContent = `Página ${state.paginaAtual} de ${totalPaginas}`;
  }
  if ($("#btn-pag-ant")) $("#btn-pag-ant").disabled = state.paginaAtual <= 1;
  if ($("#btn-pag-prox")) $("#btn-pag-prox").disabled = state.paginaAtual >= totalPaginas;

  const gridEl =
    $("#catalogo-grid") || $("#grid-catalogo") || $("#lista-materiais-grid") || $("#catalogo-cards");
  const tabelaWrap =
    $("#catalogo-tabela-wrap") || $("#tabela-catalogo-wrap") || $("#catalogo-tabela");
  const tbodyEl =
    $("#tbody-catalogo") || $("#corpo-tabela-catalogo") || $("#catalogo-tbody");

  const mostrarElemento = (el, exibir) => {
    if (!el) return;
    el.classList.toggle("hidden", !exibir);
    if (exibir && el.style.display === "none") {
      el.style.display = "";
    }
  };

  if (state.modoVisualizacao === "tabela") {
    mostrarElemento(gridEl, false);
    mostrarElemento(tabelaWrap, true);
    if (tbodyEl) {
      if (!paginaItens.length) {
        tbodyEl.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhum material encontrado com os filtros atuais.</td></tr>`;
      } else {
        tbodyEl.innerHTML = paginaItens
          .map((m) => {
            const preco = resumoPrecoMaterial(m.id);
            const apps = detectarAplicacaoMaterial(m);
            return `
              <tr onclick="abrirDetalheMaterial(${m.id})" style="cursor:pointer;">
                <td><span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span></td>
                <td>
                  <strong>${escapeHtml(m.nome || m.descricao)}</strong>
                  ${m.especificacao ? `<div class="muted-text">${escapeHtml(m.especificacao)}</div>` : ""}
                </td>
                <td>${escapeHtml(m.categoria || "—")}</td>
                <td>${apps.length ? apps.map((a) => `<span class="pill">${escapeHtml(a)}</span>`).join(" ") : "—"}</td>
                <td>${escapeHtml(m.unidade || "UN")}</td>
                <td>
                  ${
                    preco.menorPreco !== null
                      ? `<strong>${formatCurrency(preco.menorPreco)}</strong><div class="muted-text">${escapeHtml(preco.melhorFornecedor)} (${preco.qtdCots})</div>`
                      : `<span class="muted-text">Sem cotação</span>`
                  }
                </td>
                <td>
                  <button type="button" class="btn-secondary btn-sm" onclick="event.stopPropagation(); abrirDetalheMaterial(${m.id})">Detalhes</button>
                </td>
              </tr>
            `;
          })
          .join("");
      }
    }
  } else {
    mostrarElemento(tabelaWrap, false);
    mostrarElemento(gridEl, true);
    if (gridEl) {
      if (!paginaItens.length) {
        gridEl.innerHTML = `<div class="card muted-text">Nenhum material encontrado com os filtros selecionados.</div>`;
      } else {
        gridEl.innerHTML = paginaItens
          .map((m) => {
            const preco = resumoPrecoMaterial(m.id);
            const apps = detectarAplicacaoMaterial(m);
            return `
              <article class="card material-card" onclick="abrirDetalheMaterial(${m.id})" style="cursor:pointer;">
                <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:0.5rem;">
                  <span class="code-tag">${escapeHtml(m.codigo || `MAT-${m.id}`)}</span>
                  <span class="pill">${escapeHtml(m.status || "Em revisão")}</span>
                </div>
                <h4 style="margin:0.5rem 0 0.35rem;">${escapeHtml(m.nome || m.descricao)}</h4>
                <p class="muted-text" style="font-size:0.85rem; min-height:2.4em;">
                  ${escapeHtml(m.especificacao || m.descricao_tecnica || m.categoria || "Sem especificação adicional")}
                </p>
                <div style="display:flex; flex-wrap:wrap; gap:0.35rem; margin:0.5rem 0;">
                  <span class="pill">Un: ${escapeHtml(m.unidade || "UN")}</span>
                  ${m.dn ? `<span class="pill">DN ${escapeHtml(m.dn)}</span>` : ""}
                  ${m.pn ? `<span class="pill">PN ${escapeHtml(m.pn)}</span>` : ""}
                  ${apps.map((a) => `<span class="pill" style="background:rgba(16,185,129,0.14);color:#10b981;">${escapeHtml(a)}</span>`).join("")}
                </div>
                <div style="margin-top:auto; padding-top:0.65rem; border-top:1px solid var(--border-color, #2a3441); display:flex; justify-content:space-between; align-items:center;">
                  <div>
                    <div class="muted-text" style="font-size:0.75rem;">Melhor Preço</div>
                    <strong>${preco.menorPreco !== null ? formatCurrency(preco.menorPreco) : "Sem cotação"}</strong>
                  </div>
                  <div style="text-align:right;">
                    <div class="muted-text" style="font-size:0.75rem;">${preco.qtdCots} oferta(s)</div>
                    <span style="font-size:0.8rem; color:var(--primary, #f97316);">Ver ficha →</span>
                  </div>
                </div>
              </article>
            `;
          })
          .join("");
      }
    } else {
      console.warn("[Central] Nenhum container de grid encontrado para renderizar o catálogo (184 materiais carregados).");
    }
  }
}

window.abrirDetalheMaterial = function (materialId) {
  const mat = state.materiais.find((m) => Number(m.id) === Number(materialId));
  if (!mat) return;
  state.materialSelecionado = mat;

  const panel = $("#material-detail-panel");
  if (!panel) return;
  panel.classList.remove("hidden");

  if ($("#det-mat-titulo")) {
    $("#det-mat-titulo").textContent = `${mat.codigo ? `[${mat.codigo}] ` : ""}${mat.nome || mat.descricao}`;
  }

  const infoBox = $("#det-mat-info");
  if (infoBox) {
    infoBox.innerHTML = `
      <div class="detail-grid" style="display:grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap:0.75rem; margin-bottom:1rem;">
        <div><strong>Código:</strong> ${escapeHtml(mat.codigo || "—")}</div>
        <div><strong>Unidade:</strong> ${escapeHtml(mat.unidade || "UN")}</div>
        <div><strong>Categoria:</strong> ${escapeHtml(mat.categoria || "—")}</div>
        <div><strong>Aplicação:</strong> ${escapeHtml(detectarAplicacaoMaterial(mat).join(", ") || "—")}</div>
        <div><strong>DN / DE / PN:</strong> ${escapeHtml([mat.dn && `DN ${mat.dn}`, mat.de && `DE ${mat.de}`, mat.pn && `PN ${mat.pn}`].filter(Boolean).join(" | ") || "—")}</div>
        <div><strong>Fabricante / Modelo:</strong> ${escapeHtml([mat.fabricante, mat.modelo].filter(Boolean).join(" - ") || "—")}</div>
        <div><strong>Status:</strong> ${escapeHtml(mat.status || "Em revisão")}</div>
      </div>
      ${mat.descricao_tecnica ? `<p class="muted-text" style="margin-bottom:1rem;">${escapeHtml(mat.descricao_tecnica)}</p>` : ""}
    `;
  }

  const cotsMat = state.comparativoItens.filter((it) => Number(it.material_id) === Number(mat.id));
  const tbody = $("#tbody-det-mat-cotacoes");
  if (tbody) {
    if (!cotsMat.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted-text">Nenhuma cotação vinculada a este material.</td></tr>`;
    } else {
      tbody.innerHTML = cotsMat
        .map(
          (it) => `
          <tr>
            <td><strong>${escapeHtml(it.fornecedor_nome || "—")}</strong></td>
            <td>${escapeHtml(it.cotacao_numero || `#${it.cotacao_id}`)}</td>
            <td>${escapeHtml(it.data_emissao || "—")}</td>
            <td>${escapeHtml(it.quantidade)} ${escapeHtml(it.unidade || "UN")}</td>
            <td><strong>${formatCurrency(it.valor_unitario ?? it.preco_unitario ?? 0)}</strong></td>
            <td>${escapeHtml(it.prazo_entrega || "—")}</td>
          </tr>
        `
        )
        .join("");
    }
  }
};

function exportarCatalogoCsv() {
  const filtrados = getMateriaisFiltrados();
  if (!filtrados.length) {
    showToast("Nenhum material visível para exportar.", "error");
    return;
  }

  const cabecalho = [
    "Código",
    "Descrição",
    "Categoria",
    "Aplicação",
    "Unidade",
    "Menor Preço Unit.",
    "Melhor Fornecedor",
    "Qtd Cotações",
    "Status"
  ];
  const linhas = filtrados.map((m) => {
    const p = resumoPrecoMaterial(m.id);
    const aplic = detectarAplicacaoMaterial(m).join(", ");
    return [
      m.codigo || "",
      m.nome || m.descricao || "",
      m.categoria || m.grupo_tecnico || "",
      aplic,
      m.unidade || "UN",
      p.menorPreco !== null ? p.menorPreco.toFixed(2).replace(".", ",") : "",
      p.melhorFornecedor !== "—" ? p.melhorFornecedor : "",
      p.qtdCots,
      m.status || "Em revisão"
    ]
      .map((val) => `"${String(val).replaceAll('"', '""')}"`)
      .join(";");
  });

  const csvContent = "\uFEFF" + [cabecalho.join(";"), ...linhas].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `catalogo_materiais_${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast(`${filtrados.length} material(is) exportados para CSV!`, "success");
}

// ============================================================================
// GESTÃO DE MATERIAIS, FORNECEDORES E VÍNCULOS
// ============================================================================
function renderGestaoMateriais() {
  const tbody = $("#tbody-gestao-materiais");
  if (!tbody) return;
  const q = normalizarTextoBusca($("#busca-gestao-mat")?.value || "");
  const lista = state.materiais.filter((m) => {
    if (!q) return true;
    return normalizarTextoBusca(`${m.codigo || ""} ${m.nome || ""} ${m.descricao || ""} ${m.categoria || ""}`).includes(q);
  });

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted-text">Nenhum material cadastrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map(
      (m) => `
      <tr>
        <td><span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span></td>
        <td><strong>${escapeHtml(m.nome || m.descricao)}</strong></td>
        <td>${escapeHtml(m.categoria || "—")}</td>
        <td>${escapeHtml(m.unidade || "UN")}</td>
        <td><span class="pill">${escapeHtml(m.status || "Em revisão")}</span></td>
        <td>
          <button type="button" class="btn-secondary btn-sm" onclick="editarMaterialForm(${m.id})">Editar</button>
          <button type="button" class="btn-danger btn-sm" onclick="deletarMaterial(${m.id})">Excluir</button>
        </td>
      </tr>
    `
    )
    .join("");
}

window.editarMaterialForm = function (id) {
  const m = state.materiais.find((x) => Number(x.id) === Number(id));
  if (!m) return;
  if ($("#mat-edit-id")) $("#mat-edit-id").value = m.id;
  if ($("#mat-codigo")) $("#mat-codigo").value = m.codigo || "";
  if ($("#mat-nome")) $("#mat-nome").value = m.nome || m.descricao || "";
  if ($("#mat-unidade")) $("#mat-unidade").value = m.unidade || "UN";
  if ($("#mat-categoria")) $("#mat-categoria").value = m.categoria || "";
  if ($("#mat-aplicacao")) $("#mat-aplicacao").value = m.aplicacao || "";
  if ($("#mat-dn")) $("#mat-dn").value = m.dn || "";
  if ($("#mat-pn")) $("#mat-pn").value = m.pn || "";
  if ($("#mat-fabricante")) $("#mat-fabricante").value = m.fabricante || "";
  if ($("#mat-modelo")) $("#mat-modelo").value = m.modelo || "";
  if ($("#mat-status")) $("#mat-status").value = m.status || "Em revisão";
  if ($("#mat-desc-tecnica")) $("#mat-desc-tecnica").value = m.descricao_tecnica || "";

  // Ativa aba de cadastro/edição caso esteja oculta
  const tabCadastro = document.querySelector('[data-subtab="subtab-cadastro-material"], [data-tab="tab-cadastro-material"]');
  if (tabCadastro) tabCadastro.click();
  $("#form-material")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
};

window.deletarMaterial = async function (id) {
  try {
    await apiRequest(`/materiais/${id}`, { method: "DELETE" });
    showToast("Material excluído com sucesso.", "success");
    await carregarTudo();
  } catch (err) {
    showToast(`Erro ao excluir material: ${err.message}`, "error");
  }
};

function renderGestaoFornecedores() {
  const tbody = $("#tbody-gestao-fornecedores");
  if (!tbody) return;
  const q = normalizarTextoBusca($("#busca-gestao-forn")?.value || "");
  const lista = state.fornecedores.filter((f) => {
    if (!q) return true;
    return normalizarTextoBusca(`${f.razao_social || ""} ${f.nome || ""} ${f.cnpj || ""} ${f.contato || ""}`).includes(q);
  });

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text">Nenhum fornecedor cadastrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map(
      (f) => `
      <tr>
        <td><strong>${escapeHtml(f.razao_social || f.nome)}</strong></td>
        <td>${escapeHtml(f.cnpj || "—")}</td>
        <td>${escapeHtml(f.contato || "—")}</td>
        <td>${escapeHtml([f.telefone, f.email].filter(Boolean).join(" · ") || "—")}</td>
        <td>
          <button type="button" class="btn-secondary btn-sm" onclick="editarFornecedorForm(${f.id})">Editar</button>
          <button type="button" class="btn-danger btn-sm" onclick="deletarFornecedor(${f.id})">Excluir</button>
        </td>
      </tr>
    `
    )
    .join("");
}

window.editarFornecedorForm = function (id) {
  const f = state.fornecedores.find((x) => Number(x.id) === Number(id));
  if (!f) return;
  if ($("#forn-edit-id")) $("#forn-edit-id").value = f.id;
  if ($("#forn-razao")) $("#forn-razao").value = f.razao_social || f.nome || "";
  if ($("#forn-fantasia")) $("#forn-fantasia").value = f.nome_fantasia || "";
  if ($("#forn-cnpj")) $("#forn-cnpj").value = f.cnpj || "";
  if ($("#forn-contato")) $("#forn-contato").value = f.contato || "";
  if ($("#forn-email")) $("#forn-email").value = f.email || "";
  if ($("#forn-telefone")) $("#forn-telefone").value = f.telefone || "";
  if ($("#forn-obs")) $("#forn-obs").value = f.observacoes || "";
  $("#form-fornecedor")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
};

window.deletarFornecedor = async function (id) {
  try {
    await apiRequest(`/fornecedores/${id}`, { method: "DELETE" });
    showToast("Fornecedor excluído com sucesso.", "success");
    await carregarTudo();
  } catch (err) {
    showToast(`Erro ao excluir fornecedor: ${err.message}`, "error");
  }
};

function renderVinculos() {
  const tbody = $("#tbody-vinculos");
  if (!tbody) return;
  if (!state.vinculos.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text">Nenhum vínculo cadastrado.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.vinculos
    .map(
      (v) => `
      <tr>
        <td><strong>${escapeHtml(v.material_nome || `MAT #${v.material_id}`)}</strong></td>
        <td>${escapeHtml(v.fornecedor_nome || `FORN #${v.fornecedor_id}`)}</td>
        <td>${escapeHtml(v.tipo_relacao || "Fornecedor")}</td>
        <td>${escapeHtml(v.fabricante_ofertado || "—")}</td>
        <td><button type="button" class="btn-danger btn-sm" onclick="deletarVinculo(${v.id})">Remover</button></td>
      </tr>
    `
    )
    .join("");
}

window.deletarVinculo = async function (id) {
  try {
    await apiRequest(`/vinculos/${id}`, { method: "DELETE" });
    showToast("Vínculo removido.", "success");
    await carregarTudo();
  } catch (err) {
    showToast(`Erro ao remover vínculo: ${err.message}`, "error");
  }
};

// ============================================================================
// LEITURA INTELIGENTE DE PLANILHAS (XLSX, XLS, CSV) E CONFERÊNCIA UNIFICADA
// ============================================================================
function splitCsvLine(line, sep) {
  const out = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === sep && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

function parsearMatrizPlanilha(rows2d) {
  if (!Array.isArray(rows2d) || !rows2d.length) return [];

  let headerIdx = -1;
  let colMap = { desc: -1, qtd: -1, un: -1, unit: -1, total: -1, fab: -1, prazo: -1, cod: -1 };

  const limiteBuscaHeader = Math.min(rows2d.length, 25);
  for (let r = 0; r < limiteBuscaHeader; r++) {
    const row = (rows2d[r] || []).map((c) => normalizarTextoBusca(c));
    let descIdx = -1;
    let qtdIdx = -1;
    let unIdx = -1;
    let unitIdx = -1;
    let totalIdx = -1;
    let fabIdx = -1;
    let prazoIdx = -1;
    let codIdx = -1;

    row.forEach((cell, idx) => {
      if (!cell) return;
      if (descIdx === -1 && /(descri|produto|material|especifica|discrimina|item|objeto)/.test(cell)) descIdx = idx;
      else if (codIdx === -1 && /^(cod|codigo|ref|tag)$/.test(cell)) codIdx = idx;
      else if (qtdIdx === -1 && /(qtd|qtde|quant)/.test(cell)) qtdIdx = idx;
      else if (unIdx === -1 && /^(un|und|unid|unidade|medida)$/.test(cell)) unIdx = idx;
      else if (unitIdx === -1 && /(unit|vl\.?\s*unit|valor\s*unit|preco\s*unit)/.test(cell)) unitIdx = idx;
      else if (totalIdx === -1 && /(total|vl\.?\s*total|valor\s*total)/.test(cell)) totalIdx = idx;
      else if (fabIdx === -1 && /(fab|fabricante|marca)/.test(cell)) fabIdx = idx;
      else if (prazoIdx === -1 && /(prazo|entrega)/.test(cell)) prazoIdx = idx;
    });

    if (descIdx !== -1 && (unitIdx !== -1 || totalIdx !== -1 || qtdIdx !== -1)) {
      headerIdx = r;
      colMap = { desc: descIdx, qtd: qtdIdx, un: unIdx, unit: unitIdx, total: totalIdx, fab: fabIdx, prazo: prazoIdx, cod: codIdx };
      break;
    }
  }

  const startRow = headerIdx >= 0 ? headerIdx + 1 : 0;
  const itens = [];

  for (let r = startRow; r < rows2d.length; r++) {
    const rawRow = (rows2d[r] || []).map((c) => (c === null || c === undefined ? "" : String(c).trim()));
    if (!rawRow.some(Boolean)) continue;

    let desc = "";
    let qtd = 1;
    let un = "UN";
    let vUnit = 0;
    let vTotal = 0;
    let fab = "";
    let prazo = "";

    if (headerIdx >= 0) {
      desc = colMap.desc >= 0 ? rawRow[colMap.desc] || "" : "";
      if (colMap.qtd >= 0 && rawRow[colMap.qtd]) {
        const q = parseLocaleNumber(rawRow[colMap.qtd]);
        if (q > 0) qtd = q;
      }
      if (colMap.un >= 0 && rawRow[colMap.un]) {
        un = rawRow[colMap.un].toUpperCase().slice(0, 8) || "UN";
      }
      if (colMap.unit >= 0 && rawRow[colMap.unit]) vUnit = parseLocaleNumber(rawRow[colMap.unit]);
      if (colMap.total >= 0 && rawRow[colMap.total]) vTotal = parseLocaleNumber(rawRow[colMap.total]);
      if (colMap.fab >= 0 && rawRow[colMap.fab]) fab = rawRow[colMap.fab];
      if (colMap.prazo >= 0 && rawRow[colMap.prazo]) prazo = rawRow[colMap.prazo];
    } else {
      const textos = rawRow.filter((c) => c.length > 3 && Number.isNaN(Number(c.replace(",", "."))));
      desc = textos.sort((a, b) => b.length - a.length)[0] || "";
      const nums = rawRow.map((c) => parseLocaleNumber(c)).filter((n) => n > 0);
      if (nums.length >= 3) {
        qtd = nums[0];
        vUnit = nums[1];
        vTotal = nums[2];
      } else if (nums.length === 2) {
        vUnit = nums[0];
        vTotal = nums[1];
      } else if (nums.length === 1) {
        vUnit = nums[0];
        vTotal = nums[0];
      }
    }

    const descLow = normalizarTextoBusca(desc);
    if (!desc || desc.length < 3 || /^(total|subtotal|observa|condic)/.test(descLow)) continue;

    if (vTotal <= 0 && vUnit > 0) vTotal = Number((qtd * vUnit).toFixed(2));
    if (vUnit <= 0 && vTotal > 0 && qtd > 0) vUnit = Number((vTotal / qtd).toFixed(4));
    if (vUnit <= 0 && vTotal <= 0) continue;

    itens.push({
      selecionado: true,
      descricao: desc,
      fabricante: fab || null,
      quantidade: qtd,
      unidade: un,
      valor_unitario: vUnit,
      valor_total: vTotal,
      prazo_entrega: prazo || null,
      material_id: null,
      criar_novo_material: true
    });
  }

  return itens;
}

async function lerArquivoCotacaoTabela(file, nomeAba = "") {
  const nomeLow = file.name.toLowerCase();
  if (nomeLow.endsWith(".csv") || nomeLow.endsWith(".txt")) {
    const txt = await file.text();
    const linhas = txt.split(/\r?\n/).filter((l) => l.trim());
    if (!linhas.length) return [];
    const primeira = linhas[0];
    const sep = primeira.includes(";") ? ";" : primeira.includes("\t") ? "\t" : ",";
    const matriz = linhas.map((l) => splitCsvLine(l, sep));
    return parsearMatrizPlanilha(matriz);
  }

  if (typeof XLSX === "undefined") {
    throw new Error("Biblioteca XLSX não carregada na página.");
  }

  const buf = await file.arrayBuffer();
  const wb = XLSX.read(buf, { type: "array" });
  const sheetName = nomeAba && wb.SheetNames.includes(nomeAba) ? nomeAba : wb.SheetNames[0];
  const ws = wb.Sheets[sheetName];
  const matriz = XLSX.utils.sheet_to_json(ws, { header: 1, defval: "" });
  return parsearMatrizPlanilha(matriz);
}

function abrirPainelConferenciaItens({ nomeArquivo, metodoExtracao, cabecalho, itens, hashArquivo = null, duplicadaMensagem = "" }) {
  const itensNormalizados = (itens || []).map((it) => ({
    ...it,
    selecionado: it.selecionado !== false,
    quantidade: Number(it.quantidade || 1) || 1,
    unidade: it.unidade || "UN",
    valor_unitario: Number(it.valor_unitario ?? it.preco_unitario ?? 0) || 0,
    valor_total: Number(it.valor_total || 0) || 0,
    criar_novo_material: it.material_id ? false : true
  }));

  state.pdfPreview = {
    nome_arquivo: nomeArquivo,
    metodo_extracao: metodoExtracao,
    hash_arquivo: hashArquivo,
    cabecalho: cabecalho || {},
    itens: itensNormalizados
  };

  if ($("#prev-fornecedor")) $("#prev-fornecedor").value = cabecalho?.fornecedor || $("#forn-padrao-cotacao")?.value || "";
  if ($("#prev-numero")) $("#prev-numero").value = cabecalho?.numero || $("#proc-import-cotacao")?.value || "";
  if ($("#prev-data")) $("#prev-data").value = cabecalho?.data_emissao || $("#data-import-cotacao")?.value || "";
  if ($("#prev-frete")) $("#prev-frete").value = cabecalho?.frete || "";

  if ($("#pdf-dup-warning")) {
    if (duplicadaMensagem) {
      $("#pdf-dup-warning").textContent = duplicadaMensagem;
      $("#pdf-dup-warning").classList.remove("hidden");
    } else {
      $("#pdf-dup-warning").classList.add("hidden");
    }
  }

  $("#pdf-preview-panel")?.classList.remove("hidden");
  renderTabelaConferenciaPreview();
  $("#pdf-preview-panel")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function renderTabelaConferenciaPreview() {
  const tbody = $("#tbody-pdf-preview");
  if (!tbody || !state.pdfPreview) return;

  const itens = state.pdfPreview.itens || [];
  const matOpts = state.materiais
    .map((m) => `<option value="${m.id}">${escapeHtml(m.codigo ? `[${m.codigo}] ` : "")}${escapeHtml(m.nome || m.descricao)}</option>`)
    .join("");

  tbody.innerHTML = itens
    .map((it, idx) => {
      const totalLinha = Number((it.quantidade * it.valor_unitario).toFixed(2));
      it.valor_total = totalLinha;
      return `
        <tr>
          <td><input type="checkbox" ${it.selecionado ? "checked" : ""} onchange="toggleItemPreview(${idx}, this.checked)" /></td>
          <td>
            <input type="text" value="${escapeHtml(it.descricao)}" onchange="atualizarCampoPreview(${idx}, 'descricao', this.value)" style="width:100%; min-width:220px;" />
          </td>
          <td>
            <select onchange="vincularMaterialPreview(${idx}, this.value)" style="max-width:200px;">
              <option value="">+ Criar novo material</option>
              ${matOpts}
            </select>
          </td>
          <td><input type="number" step="any" value="${it.quantidade}" onchange="atualizarCampoPreview(${idx}, 'quantidade', this.value)" style="width:75px;" /></td>
          <td><input type="text" value="${escapeHtml(it.unidade)}" onchange="atualizarCampoPreview(${idx}, 'unidade', this.value)" style="width:65px;" /></td>
          <td><input type="number" step="0.0001" value="${it.valor_unitario}" onchange="atualizarCampoPreview(${idx}, 'valor_unitario', this.value)" style="width:105px;" /></td>
          <td><strong>${formatCurrency(totalLinha)}</strong></td>
          <td><input type="text" value="${escapeHtml(it.prazo_entrega || "")}" onchange="atualizarCampoPreview(${idx}, 'prazo_entrega', this.value)" style="width:95px;" /></td>
        </tr>
      `;
    })
    .join("");

  itens.forEach((it, idx) => {
    if (it.material_id) {
      const row = tbody.children[idx];
      const sel = row?.querySelector("select");
      if (sel) sel.value = String(it.material_id);
    }
  });
}

window.toggleItemPreview = function (idx, checked) {
  if (!state.pdfPreview?.itens?.[idx]) return;
  state.pdfPreview.itens[idx].selecionado = Boolean(checked);
};

window.atualizarCampoPreview = function (idx, campo, valor) {
  if (!state.pdfPreview?.itens?.[idx]) return;
  const item = state.pdfPreview.itens[idx];
  if (campo === "quantidade" || campo === "valor_unitario") {
    item[campo] = parseLocaleNumber(valor);
  } else {
    item[campo] = valor;
  }
  renderTabelaConferenciaPreview();
};

window.vincularMaterialPreview = function (idx, matId) {
  if (!state.pdfPreview?.itens?.[idx]) return;
  const item = state.pdfPreview.itens[idx];
  if (matId) {
    item.material_id = Number(matId);
    item.criar_novo_material = false;
  } else {
    item.material_id = null;
    item.criar_novo_material = true;
  }
};

async function processarPreviewPdf(file) {
  setFeedback("#import-cot-feedback", `Lendo PDF "${escapeHtml(file.name)}"...`, "info", true);
  const fd = new FormData();
  fd.append("file", file);
  const res = await apiRequest("/cotacoes/pdf/preview", { method: "POST", body: fd });

  abrirPainelConferenciaItens({
    nomeArquivo: res.nome_arquivo || file.name,
    metodoExtracao: res.metodo_extracao || "pdf",
    cabecalho: res.cabecalho || {},
    itens: res.itens || [],
    hashArquivo: res.hash_arquivo || null,
    duplicadaMensagem: res.duplicada_mensagem || ""
  });

  setFeedback(
    "#import-cot-feedback",
    `Pré-leitura concluída: <strong>${res.itens?.length || 0}</strong> item(ns) encontrados. Confira data, frete, unidades e valores antes de importar.`,
    "success"
  );
}

// ============================================================================
// HISTÓRICO DE COTAÇÕES E COMPARATIVO GERAL
// ============================================================================
function renderHistoricoCotacoes() {
  const tbody = $("#tbody-historico-cotacoes");
  if (!tbody) return;
  if (!state.cotacoes.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted-text">Nenhuma cotação registrada ainda.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.cotacoes
    .map(
      (c) => `
      <tr>
        <td><span class="code-tag">${escapeHtml(c.numero || `#${c.id}`)}</span></td>
        <td><strong>${escapeHtml(c.fornecedor_nome || "—")}</strong></td>
        <td>${escapeHtml(c.data_emissao || "—")}</td>
        <td>${escapeHtml(c.frete || "—")}</td>
        <td>${escapeHtml(c.qtd_itens ?? "—")}</td>
        <td><strong>${formatCurrency(c.valor_total || 0)}</strong></td>
        <td>
          <button type="button" class="btn-secondary btn-sm" onclick="verDetalhesCotacao(${c.id})">Itens</button>
          <button type="button" class="btn-danger btn-sm" onclick="deletarCotacao(${c.id})">Excluir</button>
        </td>
      </tr>
    `
    )
    .join("");
}

window.verDetalhesCotacao = async function (cotacaoId) {
  try {
    const res = await apiRequest(`/cotacoes/${cotacaoId}`);
    const panel = $("#cotacao-detail-panel");
    if (!panel) return;
    panel.classList.remove("hidden");
    if ($("#det-cot-titulo")) {
      $("#det-cot-titulo").textContent = `Cotação ${res.cotacao.numero} — ${res.cotacao.fornecedor_nome}`;
    }
    const tbody = $("#tbody-det-cot-itens");
    if (tbody) {
      tbody.innerHTML = (res.itens || [])
        .map(
          (it) => `
          <tr>
            <td><strong>${escapeHtml(it.descricao)}</strong></td>
            <td>${escapeHtml(it.quantidade)} ${escapeHtml(it.unidade || "UN")}</td>
            <td>${formatCurrency(it.valor_unitario ?? it.preco_unitario ?? 0)}</td>
            <td><strong>${formatCurrency(it.valor_total || 0)}</strong></td>
            <td>${escapeHtml(it.prazo_entrega || "—")}</td>
          </tr>
        `
        )
        .join("");
    }
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    showToast(`Erro ao carregar itens da cotação: ${err.message}`, "error");
  }
};

window.deletarCotacao = async function (cotacaoId) {
  try {
    await apiRequest(`/cotacoes/${cotacaoId}`, { method: "DELETE" });
    showToast("Cotação excluída.", "success");
    await carregarTudo();
  } catch (err) {
    showToast(`Erro ao excluir cotação: ${err.message}`, "error");
  }
};

function renderComparativoGeral() {
  const secComp = $("#view-comparativo");
  if (!secComp) return;

  if (!$("#comparativo-dinamico-root")) {
    secComp.innerHTML = `
      <div id="comparativo-dinamico-root" class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:1rem;">
          <div>
            <h3>📊 Comparativo de Preços por Material</h3>
            <p class="muted-text">Compare ofertas registradas por fornecedor e identifique o menor preço unitário.</p>
          </div>
          <input type="search" id="busca-comparativo-geral" placeholder="Filtrar material, fornecedor ou cotação..." style="min-width:280px;" />
        </div>
        <div class="table-container">
          <table>
            <thead>
              <tr>
                <th>Material / Descrição</th>
                <th>Fornecedor</th>
                <th>Cotação</th>
                <th>Data</th>
                <th>Qtd / Un</th>
                <th>Preço Unit.</th>
                <th>Total</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody id="tbody-comparativo-geral"></tbody>
          </table>
        </div>
      </div>
    `;
    $("#busca-comparativo-geral")?.addEventListener("input", renderComparativoGeral);
  }

  const tbody = $("#tbody-comparativo-geral");
  if (!tbody) return;

  const busca = ($("#busca-comparativo-geral")?.value || "").trim().toLowerCase();
  const itens = state.comparativoItens.filter((it) => {
    if (!busca) return true;
    const txt = `${it.descricao || ""} ${it.fornecedor_nome || ""} ${it.cotacao_numero || ""} ${it.fabricante || ""}`.toLowerCase();
    return txt.includes(busca);
  });

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted-text">Nenhum item cotado encontrado.</td></tr>`;
    return;
  }

  const menoresPorChave = {};
  for (const it of itens) {
    const chave = it.material_id ? `mat:${it.material_id}` : `desc:${(it.descricao || "").trim().toLowerCase()}`;
    const vUnit = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
    if (vUnit > 0 && (!(chave in menoresPorChave) || vUnit < menoresPorChave[chave])) {
      menoresPorChave[chave] = vUnit;
    }
  }

  tbody.innerHTML = itens
    .map((it) => {
      const chave = it.material_id ? `mat:${it.material_id}` : `desc:${(it.descricao || "").trim().toLowerCase()}`;
      const vUnit = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
      const isMenor = vUnit > 0 && menoresPorChave[chave] === vUnit;
      return `
        <tr style="${isMenor ? "background: rgba(16, 185, 129, 0.08);" : ""}">
          <td><strong>${escapeHtml(it.descricao || "-")}</strong></td>
          <td>${escapeHtml(it.fornecedor_nome || "-")}</td>
          <td><span class="code-tag">${escapeHtml(it.cotacao_numero || `#${it.cotacao_id}`)}</span></td>
          <td>${escapeHtml(it.data_emissao || "-")}</td>
          <td>${escapeHtml(it.quantidade ?? 1)} ${escapeHtml(it.unidade || "UN")}</td>
          <td><strong>${formatCurrency(vUnit)}</strong></td>
          <td>${formatCurrency(it.valor_total || 0)}</td>
          <td>${isMenor ? `<span class="pill" style="background:#10b981;color:#fff;">Melhor Preço</span>` : `<span class="pill">Cotado</span>`}</td>
        </tr>
      `;
    })
    .join("");
}

function garantirPainelBackup() {
  const placeholder = $("#view-placeholder");
  if (!placeholder || $("#backup-panel-root")) return;

  const div = document.createElement("div");
  div.id = "backup-panel-root";
  div.className = "card";
  div.style.marginTop = "1rem";
  div.innerHTML = `
    <h4>💾 Backup e Restauração de Dados</h4>
    <p class="muted-text">Exporte ou restaure todos os materiais, fornecedores, vínculos e cotações em JSON.</p>
    <div style="display:flex; gap:0.75rem; flex-wrap:wrap; margin-top:0.75rem;">
      <button type="button" id="btn-exportar-backup" class="btn-primary">Baixar Backup JSON</button>
    </div>
  `;
  placeholder.appendChild(div);

  $("#btn-exportar-backup")?.addEventListener("click", async () => {
    try {
      const dados = await apiRequest("/backup/export");
      const blob = new Blob([JSON.stringify(dados, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `backup_central_cotacoes_${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Backup exportado!", "success");
    } catch (err) {
      showToast(`Erro ao exportar backup: ${err.message}`, "error");
    }
  });
}

// ============================================================================
// NAVEGAÇÃO PRINCIPAL E ABAS INTERNAS (DELEGAÇÃO DE EVENTOS UNIVERSAL)
// ============================================================================
function ativarViewPrincipal(viewName) {
  if (!viewName) return;
  const limpo = String(viewName).replace(/^#/, "").replace(/^view-/, "").replace(/^secao-/, "");
  console.log("[Central] Alternando para view:", limpo);

  $$(".nav-item, [data-view], [data-target]").forEach((b) => {
    const bView = String(b.getAttribute("data-view") || b.getAttribute("data-target") || "")
      .replace(/^#/, "")
      .replace(/^view-/, "")
      .replace(/^secao-/, "");
    if (bView) {
      b.classList.toggle("active", bView === limpo);
    }
  });

  const secoes = $$(".view-section, .page-section, .tab-content, .secao-view, [id^='view-'], [id^='secao-']");
  const target =
    $(`#view-${limpo}`) ||
    $(`#secao-${limpo}`) ||
    $(`#${limpo}`) ||
    $(`[data-section="${limpo}"]`) ||
    $("#view-placeholder");

  if (secoes.length) {
    secoes.forEach((sec) => {
      if (sec === target) return;
      if (target && target.contains(sec)) return;
      sec.classList.add("hidden");
      sec.classList.remove("active");
    });
  }

  if (target) {
    target.classList.remove("hidden");
    target.classList.add("active");
    if (target.style.display === "none") {
      target.style.display = "";
    }
  } else {
    console.warn("[Central] Nenhuma view encontrada para:", limpo);
  }

  if (target && target.id === "view-placeholder" && $("#placeholder-titulo")) {
    const activeBtn = $(`.nav-item[data-view="${limpo}"], .nav-item[data-view="view-${limpo}"], [data-view="${limpo}"]`);
    $("#placeholder-titulo").textContent = activeBtn ? activeBtn.textContent.trim() : limpo;
    garantirPainelBackup();
  }
  if (limpo === "comparativo") {
    try {
      renderComparativoGeral();
    } catch (err) {
      console.error("[Central] Falha ao renderizar comparativo:", err);
    }
  }
}

function bindNavegacao() {
  document.addEventListener("click", (e) => {
    const elementoClicado = e.target instanceof Element ? e.target : e.target?.parentElement;
    if (!elementoClicado) return;

    // 1. Navegação lateral principal
    const navBtn = elementoClicado.closest(".nav-item[data-view], .nav-item[data-target], [data-view]");
    if (navBtn && navBtn.matches(".nav-item, [data-view]")) {
      e.preventDefault();
      const viewName = navBtn.getAttribute("data-view") || navBtn.getAttribute("data-target");
      ativarViewPrincipal(viewName);
      return;
    }

    // 2. Abas e sub-abas internas (.tab-btn, .subtab-btn, [data-tab], [data-subtab])
    const tabBtn = elementoClicado.closest("[data-tab], [data-subtab], .tab-btn, .subtab-btn");
    if (tabBtn) {
      const targetId =
        tabBtn.getAttribute("data-tab") ||
        tabBtn.getAttribute("data-subtab") ||
        tabBtn.getAttribute("data-target");
      if (!targetId) return;

      e.preventDefault();
      const parentBar = tabBtn.parentElement;
      if (parentBar) {
        parentBar.querySelectorAll("button, .tab-btn, .subtab-btn").forEach((b) => b.classList.remove("active"));
      }
      tabBtn.classList.add("active");

      const targetEl = document.getElementById(targetId) || document.querySelector(`.${targetId}`);
      if (targetEl && targetEl.parentElement) {
        Array.from(targetEl.parentElement.children).forEach((sib) => {
          if (
            sib.classList.contains("tab-content") ||
            sib.classList.contains("subtab-content") ||
            sib.classList.contains("tab-pane") ||
            sib.id.startsWith("tab-") ||
            sib.id.startsWith("subtab-")
          ) {
            sib.classList.add("hidden");
          }
        });
        targetEl.classList.remove("hidden");
      }
    }
  });
}

function bindEventos() {
  [
    "#busca-catalogo",
    "#filtro-cat",
    "#filtro-aplicacao",
    "#filtro-status",
    "#filtro-so-cotados",
    "#filtro-ordem",
    "#ordem-catalogo",
    "#filtro-por-pagina",
    "#itens-por-pagina"
  ].forEach((sel) => {
    $(sel)?.addEventListener("input", () => {
      state.paginaAtual = 1;
      renderCatalogo();
    });
    $(sel)?.addEventListener("change", () => {
      state.paginaAtual = 1;
      renderCatalogo();
    });
  });

  $("#btn-view-cards")?.addEventListener("click", () => {
    state.modoVisualizacao = "cards";
    $("#btn-view-cards")?.classList.add("active");
    $("#btn-view-tabela")?.classList.remove("active");
    renderCatalogo();
  });

  $("#btn-view-tabela")?.addEventListener("click", () => {
    state.modoVisualizacao = "tabela";
    $("#btn-view-tabela")?.classList.add("active");
    $("#btn-view-cards")?.classList.remove("active");
    renderCatalogo();
  });

  $("#btn-pag-ant")?.addEventListener("click", () => {
    state.paginaAtual -= 1;
    renderCatalogo();
  });

  $("#btn-pag-prox")?.addEventListener("click", () => {
    state.paginaAtual += 1;
    renderCatalogo();
  });

  $("#btn-exportar-catalogo")?.addEventListener("click", exportarCatalogoCsv);

  $("#btn-fechar-detalhe-mat")?.addEventListener("click", () => {
    $("#material-detail-panel")?.classList.add("hidden");
  });

  $("#btn-fechar-detalhe-cot")?.addEventListener("click", () => {
    $("#cotacao-detail-panel")?.classList.add("hidden");
  });

  $("#busca-gestao-mat")?.addEventListener("input", renderGestaoMateriais);
  $("#busca-gestao-forn")?.addEventListener("input", renderGestaoFornecedores);

  // Importação em lote da planilha "Base de itens"
  const formBaseItens = $("#form-import-base") || $("#form-importar-base") || $("#form-base-itens");
  formBaseItens?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = formBaseItens.querySelector('input[type="file"]');
    const file = fileInput?.files?.[0];
    if (!file) {
      showToast("Selecione a planilha .xlsx antes de importar.", "error");
      return;
    }

    const abaInput = formBaseItens.querySelector('input[type="text"]');
    const checkAtualizar = formBaseItens.querySelector('input[type="checkbox"]');
    const feedbackEl = formBaseItens.querySelector(".feedback, [id*='feedback']") || $("#import-base-feedback");

    try {
      if (feedbackEl) {
        feedbackEl.classList.remove("hidden", "error", "success");
        feedbackEl.classList.add("info");
        feedbackEl.innerHTML = `<span class="spinner"></span> Importando planilha "${escapeHtml(file.name)}"...`;
      }

      const fd = new FormData();
      fd.append("file", file);
      fd.append("aba", (abaInput?.value || "Base de itens").trim());
      fd.append("atualizar_existentes", checkAtualizar?.checked ? "true" : "false");

      const res = await apiRequest("/materiais/importar", {
        method: "POST",
        body: fd
      });

      const msg = `Importação concluída: <strong>${res.inseridos ?? 0}</strong> novo(s), <strong>${res.atualizados ?? 0}</strong> atualizado(s).`;
      if (feedbackEl) {
        feedbackEl.classList.remove("info", "error");
        feedbackEl.classList.add("success");
        feedbackEl.innerHTML = msg;
      }
      showToast("Base de itens importada com sucesso!", "success");
      await carregarTudo();
    } catch (err) {
      if (feedbackEl) {
        feedbackEl.classList.remove("info", "success");
        feedbackEl.classList.add("error");
        feedbackEl.textContent = `Erro: ${err.message}`;
      }
      showToast(`Erro na importação: ${err.message}`, "error");
    }
  });

  // Cadastro / Edição de Material
  $("#form-material")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = ($("#mat-edit-id")?.value || "").trim();
    const payload = {
      codigo: ($("#mat-codigo")?.value || "").trim() || null,
      nome: ($("#mat-nome")?.value || "").trim(),
      unidade: ($("#mat-unidade")?.value || "UN").trim(),
      categoria: ($("#mat-categoria")?.value || "").trim() || null,
      aplicacao: ($("#mat-aplicacao")?.value || "").trim() || null,
      dn: ($("#mat-dn")?.value || "").trim() || null,
      pn: ($("#mat-pn")?.value || "").trim() || null,
      fabricante: ($("#mat-fabricante")?.value || "").trim() || null,
      modelo: ($("#mat-modelo")?.value || "").trim() || null,
      status: ($("#mat-status")?.value || "Em revisão").trim(),
      descricao_tecnica: ($("#mat-desc-tecnica")?.value || "").trim() || null
    };

    try {
      if (editId) {
        await apiRequest(`/materiais/${editId}`, { method: "PUT", body: JSON.stringify(payload) });
        showToast("Material atualizado!", "success");
      } else {
        await apiRequest("/materiais", { method: "POST", body: JSON.stringify(payload) });
        showToast("Material cadastrado!", "success");
      }
      e.target.reset();
      if ($("#mat-edit-id")) $("#mat-edit-id").value = "";
      await carregarTudo();
    } catch (err) {
      showToast(`Erro ao salvar material: ${err.message}`, "error");
    }
  });

  // Cadastro / Edição de Fornecedor
  $("#form-fornecedor")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = ($("#forn-edit-id")?.value || "").trim();
    const payload = {
      razao_social: ($("#forn-razao")?.value || "").trim(),
      nome_fantasia: ($("#forn-fantasia")?.value || "").trim() || null,
      cnpj: ($("#forn-cnpj")?.value || "").trim() || null,
      contato: ($("#forn-contato")?.value || "").trim() || null,
      email: ($("#forn-email")?.value || "").trim() || null,
      telefone: ($("#forn-telefone")?.value || "").trim() || null,
      observacoes: ($("#forn-obs")?.value || "").trim() || null
    };

    try {
      if (editId) {
        await apiRequest(`/fornecedores/${editId}`, { method: "PUT", body: JSON.stringify(payload) });
        showToast("Fornecedor atualizado!", "success");
      } else {
        await apiRequest("/fornecedores", { method: "POST", body: JSON.stringify(payload) });
        showToast("Fornecedor cadastrado!", "success");
      }
      e.target.reset();
      if ($("#forn-edit-id")) $("#forn-edit-id").value = "";
      await carregarTudo();
    } catch (err) {
      showToast(`Erro ao salvar fornecedor: ${err.message}`, "error");
    }
  });

  // Vínculo Material <-> Fornecedor
  $("#form-vinculo")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const matId = Number($("#vinc-mat")?.value || 0);
    const fornId = Number($("#vinc-forn")?.value || 0);
    if (!matId || !fornId) {
      showToast("Selecione o material e o fornecedor.", "error");
      return;
    }
    try {
      await apiRequest("/vinculos", {
        method: "POST",
        body: JSON.stringify({
          material_id: matId,
          fornecedor_id: fornId,
          tipo_relacao: ($("#vinc-tipo")?.value || "Fornecedor").trim(),
          fabricante_ofertado: ($("#vinc-fab")?.value || "").trim() || null
        })
      });
      e.target.reset();
      showToast("Vínculo criado com sucesso!", "success");
      await carregarTudo();
    } catch (err) {
      showToast(`Erro ao vincular: ${err.message}`, "error");
    }
  });

  // Upload automático de arquivo (PDF ou Planilha de Cotação)
  $("#arq-cotacao")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.name.toLowerCase().endsWith(".pdf")) {
      try {
        await processarPreviewPdf(file);
      } catch (err) {
        setFeedback("#import-cot-feedback", `Erro ao ler PDF: ${escapeHtml(err.message)}`, "error");
        showToast(`Erro ao ler PDF: ${err.message}`, "error");
      }
    } else {
      try {
        setFeedback("#import-cot-feedback", `Lendo planilha "${escapeHtml(file.name)}"...`, "info", true);
        const nomeAba = ($("#nome-aba-cotacao")?.value || "").trim();
        const itensRaw = await lerArquivoCotacaoTabela(file, nomeAba);
        if (!itensRaw.length) {
          setFeedback("#import-cot-feedback", "Nenhum item válido encontrado na planilha.", "error");
          return;
        }
        abrirPainelConferenciaItens({
          nomeArquivo: file.name,
          metodoExtracao: "planilha_inteligente",
          cabecalho: {
            fornecedor: ($("#forn-padrao-cotacao")?.value || "").trim(),
            numero: ($("#proc-import-cotacao")?.value || "").trim(),
            data_emissao: ($("#data-import-cotacao")?.value || "").trim(),
            frete: ""
          },
          itens: itensRaw
        });
        setFeedback(
          "#import-cot-feedback",
          `Planilha lida: <strong>${itensRaw.length}</strong> item(ns) prontos para conferência na tabela abaixo.`,
          "success"
        );
      } catch (err) {
        setFeedback("#import-cot-feedback", `Erro ao ler planilha: ${escapeHtml(err.message)}`, "error");
        showToast(`Erro ao ler planilha: ${err.message}`, "error");
      }
    }
  });

  $("#form-import-cotacao")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("#arq-cotacao")?.files?.[0];
    if (!file) {
      setFeedback("#import-cot-feedback", "Selecione um arquivo PDF, XLSX ou CSV antes de continuar.", "error");
      return;
    }

    if (file.name.toLowerCase().endsWith(".pdf")) {
      try {
        await processarPreviewPdf(file);
      } catch (err) {
        setFeedback("#import-cot-feedback", `Erro ao ler PDF: ${escapeHtml(err.message)}`, "error");
        showToast(`Erro ao ler PDF: ${err.message}`, "error");
      }
      return;
    }

    if (state.pdfPreview && state.pdfPreview.nome_arquivo === file.name && !$("#pdf-preview-panel")?.classList.contains("hidden")) {
      $("#pdf-preview-panel")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      showToast("Confira os itens na tabela abaixo e clique em 'Confirmar Importação'.", "info");
      return;
    }

    const nomeAba = ($("#nome-aba-cotacao")?.value || "").trim();
    try {
      setFeedback("#import-cot-feedback", "A ler planilha para pré-visualização...", "info", true);
      const itensRaw = await lerArquivoCotacaoTabela(file, nomeAba);
      if (!itensRaw.length) {
        setFeedback("#import-cot-feedback", "Nenhum item válido encontrado no arquivo.", "error");
        return;
      }

      abrirPainelConferenciaItens({
        nomeArquivo: file.name,
        metodoExtracao: "planilha_inteligente",
        cabecalho: {
          fornecedor: ($("#forn-padrao-cotacao")?.value || "").trim(),
          numero: ($("#proc-import-cotacao")?.value || "").trim(),
          data_emissao: ($("#data-import-cotacao")?.value || "").trim(),
          frete: ""
        },
        itens: itensRaw
      });

      setFeedback(
        "#import-cot-feedback",
        `Pré-leitura concluída: <strong>${itensRaw.length}</strong> item(ns) encontrados. Confira e clique em Confirmar.`,
        "success"
      );
    } catch (err) {
      setFeedback("#import-cot-feedback", `Erro ao ler planilha: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao ler planilha: ${err.message}`, "error");
    }
  });

  $("#btn-confirmar-pdf")?.addEventListener("click", async () => {
    if (!state.pdfPreview) return;
    const itensSelecionados = (state.pdfPreview.itens || []).filter((it) => it.selecionado);
    if (!itensSelecionados.length) {
      showToast("Selecione pelo menos um item para importar.", "error");
      return;
    }

    const payload = {
      cabecalho: {
        fornecedor: ($("#prev-fornecedor")?.value || "").trim() || "Fornecedor não informado",
        numero: ($("#prev-numero")?.value || "").trim(),
        data_emissao: ($("#prev-data")?.value || "").trim(),
        frete: ($("#prev-frete")?.value || "").trim(),
        observacoes: ""
      },
      hash_arquivo: state.pdfPreview.hash_arquivo || null,
      nome_arquivo: state.pdfPreview.nome_arquivo || null,
      permitir_duplicado: true,
      itens: itensSelecionados.map((it) => ({
        material_id: it.material_id || null,
        criar_novo_material: !it.material_id,
        descricao: it.descricao,
        fabricante: it.fabricante || null,
        modelo: it.modelo || null,
        tag: it.tag || null,
        dn: it.dn || null,
        de: it.de || null,
        pn: it.pn || null,
        quantidade: Number(it.quantidade || 1) || 1,
        unidade: it.unidade || "UN",
        valor_unitario: Number(it.valor_unitario || 0),
        valor_total: Number(it.valor_total || 0),
        prazo_entrega: it.prazo_entrega || null
      }))
    };

    try {
      setFeedback("#import-cot-feedback", "Gravando cotação e itens...", "info", true);
      const res = await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify(payload)
      });
      $("#pdf-preview-panel")?.classList.add("hidden");
      state.pdfPreview = null;
      setFeedback(
        "#import-cot-feedback",
        `Cotação importada com sucesso! <strong>${res.itens_importados ?? itensSelecionados.length}</strong> item(ns) gravados · Total: <strong>${formatCurrency(res.valor_total || 0)}</strong>.`,
        "success"
      );
      await carregarTudo();
      showToast("Itens da cotação importados com sucesso!", "success");
    } catch (err) {
      setFeedback("#import-cot-feedback", `Erro ao gravar itens: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao gravar itens: ${err.message}`, "error");
    }
  });

  $("#btn-cancelar-pdf")?.addEventListener("click", () => {
    $("#pdf-preview-panel")?.classList.add("hidden");
    state.pdfPreview = null;
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindNavegacao();
  bindEventos();
  carregarTudo();
});