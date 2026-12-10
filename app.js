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
  comparativoItens: [],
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
  if (val === null || val === undefined || val === "") return 0;
  const s = String(val)
    .trim()
    .replace(/R\$\s*/gi, "")
    .replace(/[^\d.,-]/g, "");
  if (!s) return 0;
  if (s.includes(",") && s.includes(".")) {
    const lastComma = s.lastIndexOf(",");
    const lastDot = s.lastIndexOf(".");
    if (lastComma > lastDot) {
      const n = Number(s.replace(/\./g, "").replace(",", "."));
      return Number.isFinite(n) ? n : 0;
    }
    const n = Number(s.replace(/,/g, ""));
    return Number.isFinite(n) ? n : 0;
  }
  if (s.includes(",")) {
    const n = Number(s.replace(",", "."));
    return Number.isFinite(n) ? n : 0;
  }
  const n = Number(s);
  return Number.isFinite(n) ? n : 0;
}

/**
 * Normaliza texto de cabeçalho (remove acentos, espaços extras e caracteres especiais)
 */
function normalizarCabecalho(txt) {
  return String(txt || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/**
 * Detecta automaticamente qual linha da matriz contém o cabeçalho real da planilha,
 * ignorando logotipos, títulos de empresa e linhas em branco no topo.
 */
function encontrarLinhaCabecalho(matriz, keywords) {
  let melhorIdx = 0;
  let maiorScore = 0;
  const limite = Math.min(matriz.length, 25);

  for (let i = 0; i < limite; i++) {
    const row = matriz[i] || [];
    let score = 0;
    for (const cell of row) {
      const norm = normalizarCabecalho(cell);
      if (!norm) continue;
      if (keywords.some((kw) => norm === kw || norm.includes(kw))) {
        score += 1;
      }
    }
    if (score > maiorScore) {
      maiorScore = score;
      melhorIdx = i;
    }
  }
  return maiorScore >= 1 ? melhorIdx : 0;
}

/**
 * Mapeia índices de colunas com base em sinônimos flexíveis
 */
function mapearColunas(headerRow, mapaSinonimos) {
  const indices = {};
  const headersNorm = headerRow.map(normalizarCabecalho);

  for (const [campo, sinonimos] of Object.entries(mapaSinonimos)) {
    // 1. Tentativa por correspondência exata
    let idx = headersNorm.findIndex((h) => h && sinonimos.includes(h));
    // 2. Tentativa por substring
    if (idx === -1) {
      idx = headersNorm.findIndex((h) => h && sinonimos.some((s) => h.includes(s)));
    }
    indices[campo] = idx;
  }
  return indices;
}

function parseCsvLinha(linha, sep) {
  const cols = [];
  let atual = "";
  let emAspas = false;
  for (let i = 0; i < linha.length; i++) {
    const ch = linha[i];
    if (ch === '"') {
      if (emAspas && linha[i + 1] === '"') {
        atual += '"';
        i++;
      } else {
        emAspas = !emAspas;
      }
    } else if (ch === sep && !emAspas) {
      cols.push(atual.trim());
      atual = "";
    } else {
      atual += ch;
    }
  }
  cols.push(atual.trim());
  return cols;
}

function detectarAplicacaoMaterial(mat) {
  const texto = [
    mat.aplicacao || "",
    mat.categoria || "",
    mat.grupo_tecnico || "",
    mat.nome || "",
    mat.descricao || "",
    mat.especificacao || "",
    mat.descricao_tecnica || ""
  ]
    .join(" ")
    .toLowerCase();

  const tags = [];
  if (/\besgoto\b|rede coletora|\bjei\b|série normal|serie normal/i.test(texto)) tags.push("Esgoto");
  if (/\bdrenagem\b|água pluvial|agua pluvial|águas pluviais|aguas pluviais|galeria/i.test(texto)) tags.push("Drenagem");
  if (/\bágua\b|\bagua\b|adutora|potável|potavel|reservatório|reservatorio/i.test(texto)) tags.push("Água");
  if (/\bincêndio\b|\bincendio\b|hidrante/i.test(texto)) tags.push("Incêndio");
  return tags;
}

function showToast(msg, type = "info") {
  const el = $("#toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast ${type}`;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.add("hidden");
  }, 3500);
}

function setFeedback(selector, htmlOrText, type = "info", loading = false) {
  const box = $(selector);
  if (!box) return;
  box.className = `import-feedback ${type}`;
  box.classList.remove("hidden");
  const spin = loading ? `<span class="spinner"></span>` : "";
  box.innerHTML = `${spin}<div>${htmlOrText}</div>`;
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
  const aplicacoes = ["Água Bruta", "Água Tratada", "Esgoto", "Drenagem", "Utilidades / Ar", "Químicos", "Geral"];
  const relacoes = ["Fornecedor Homologado", "Cotou Recentemente", "Fabricante", "Distribuidor", "Alternativo"];

  const fill = (id, list, placeholder = "") => {
    const sel = $(id);
    if (!sel) return;
    const prev = sel.value;
    const head = placeholder ? `<option value="">${escapeHtml(placeholder)}</option>` : "";
    sel.innerHTML = head + list.map((x) => `<option value="${escapeHtml(x)}">${escapeHtml(x)}</option>`).join("");
    if (prev && Array.from(sel.options).some((opt) => opt.value === prev)) {
      sel.value = prev;
    }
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

  const hoje = new Date().toISOString().slice(0, 10);
  if ($("#vinc-data-input") && !$("#vinc-data-input").value) $("#vinc-data-input").value = hoje;
  if ($("#cot-man-data") && !$("#cot-man-data").value) $("#cot-man-data").value = hoje;
  if ($("#data-import-cotacao") && !$("#data-import-cotacao").value) $("#data-import-cotacao").value = hoje;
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
  setTxt("#kpi-ax", vincs.length);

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
    const resultados = await Promise.allSettled([
      apiRequest("/materiais"),
      apiRequest("/fornecedores"),
      apiRequest("/cotacoes"),
      apiRequest("/vinculos"),
      apiRequest("/comparativo")
    ]);

    const [matsRes, fornsRes, cotsRes, vincsRes, compRes] = resultados;

    if (matsRes.status === "fulfilled") {
      state.materiais = Array.isArray(matsRes.value) ? matsRes.value : matsRes.value?.itens || [];
    }
    if (fornsRes.status === "fulfilled") {
      state.fornecedores = Array.isArray(fornsRes.value) ? fornsRes.value : fornsRes.value?.itens || [];
    }
    if (cotsRes.status === "fulfilled") {
      state.cotacoes = Array.isArray(cotsRes.value) ? cotsRes.value : cotsRes.value?.itens || [];
    }
    if (vincsRes.status === "fulfilled") {
      state.vinculos = Array.isArray(vincsRes.value) ? vincsRes.value : vincsRes.value?.itens || [];
    }
    if (compRes.status === "fulfilled") {
      state.comparativoItens = Array.isArray(compRes.value) ? compRes.value : [];
    }

    if (state.materialSelecionado) {
      state.materialSelecionado =
        state.materiais.find((m) => String(m.id) === String(state.materialSelecionado.id)) || null;
      renderDetalheMaterial(state.materialSelecionado);
      renderFormEdicaoMaterial(state.materialSelecionado);
    }

    if (state.fornecedorSelecionado) {
      state.fornecedorSelecionado =
        state.fornecedores.find((f) => String(f.id) === String(state.fornecedorSelecionado.id)) || null;
      renderFormEdicaoFornecedor(state.fornecedorSelecionado);
    }

    if (state.cotacaoSelecionada) {
      const stillExists = state.cotacoes.find((c) => String(c.id) === String(state.cotacaoSelecionada.id));
      if (!stillExists) {
        state.cotacaoSelecionada = null;
        renderDetalheCotacao(null);
      }
    }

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

function resumoPrecoMaterial(matId) {
  const itens = state.comparativoItens.filter(
    (it) => it.material_id !== null && it.material_id !== undefined && String(it.material_id) === String(matId)
  );
  const vincs = state.vinculos.filter((v) => String(v.material_id) === String(matId)).length;
  if (!itens.length) {
    return { menorPreco: null, melhorFornecedor: "—", qtdCots: 0, qtdVincs: vincs };
  }
  let melhor = itens[0];
  for (const it of itens) {
    const vAtual = Number(it.valor_unitario ?? it.preco_unitario ?? 0);
    const vMelhor = Number(melhor.valor_unitario ?? melhor.preco_unitario ?? 0);
    if (vAtual > 0 && (vMelhor <= 0 || vAtual < vMelhor)) {
      melhor = it;
    }
  }
  const precoNum = Number(melhor.valor_unitario ?? melhor.preco_unitario ?? 0);
  return {
    menorPreco: precoNum > 0 ? precoNum : null,
    melhorFornecedor: melhor.fornecedor_nome || "—",
    qtdCots: itens.length,
    qtdVincs: vincs
  };
}

function getMateriaisFiltrados() {
  const busca = ($("#filtro-busca")?.value || "").trim().toLowerCase();
  const cat = ($("#filtro-categoria")?.value || "").trim().toLowerCase();
  const matFab = ($("#filtro-material")?.value || "").trim().toLowerCase();
  const status = ($("#filtro-status")?.value || "").trim().toLowerCase();
  const ordem = $("#filtro-ordem")?.value || "codigo";

  const lista = state.materiais.filter((m) => {
    const desc = (m.nome || m.descricao || "").toLowerCase();
    const cod = (m.codigo || "").toLowerCase();
    const spec = (m.especificacao || m.material_fabricacao || m.descricao_tecnica || "").toLowerCase();
    const aplic = (m.aplicacao || "").toLowerCase();
    const dn = String(m.dn || "").toLowerCase();
    const fab = (m.fabricante || "").toLowerCase();
    const mCat = (m.categoria || m.grupo_tecnico || "").toLowerCase();
    const mSt = (m.status || "em revisão").toLowerCase();

    if (busca && !`${cod} ${desc} ${spec} ${aplic} ${dn} ${fab}`.includes(busca)) return false;
    if (cat && !mCat.includes(cat)) return false;
    if (matFab && !`${spec} ${desc} ${aplic}`.includes(matFab)) return false;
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
  const vincsMat = state.vinculos.filter((v) => String(v.material_id) === String(mat.id));
  const itensCotMat = state.comparativoItens.filter((it) => String(it.material_id) === String(mat.id));
  const resPreco = resumoPrecoMaterial(mat.id);
  const aplicacoes = detectarAplicacaoMaterial(mat);

  box.innerHTML = `
    <div class="detail-header">
      <div>
        <span class="code-tag">${escapeHtml(mat.codigo || `#${mat.id}`)}</span>
        <h3 style="margin-top:0.25rem;">${escapeHtml(desc)}</h3>
      </div>
      <span class="pill">${escapeHtml(mat.status || "Em revisão")}</span>
    </div>

    <div class="pills">
      <span class="pill">Unidade: ${escapeHtml(mat.unidade || "UN")}</span>
      ${aplicacoes.map((a) => `<span class="pill">${escapeHtml(a)}</span>`).join("")}
      ${mat.categoria || mat.grupo_tecnico ? `<span class="pill">${escapeHtml(mat.categoria || mat.grupo_tecnico)}</span>` : ""}
      ${mat.dn ? `<span class="pill">DN ${escapeHtml(mat.dn)}</span>` : ""}
      ${mat.pn ? `<span class="pill">PN ${escapeHtml(mat.pn)}</span>` : ""}
    </div>

    <div class="detail-kpis">
      <div class="mini-kpi">
        <span>Menor Preço Unit.</span>
        <strong>${resPreco.menorPreco !== null ? formatCurrency(resPreco.menorPreco) : "—"}</strong>
      </div>
      <div class="mini-kpi">
        <span>Cotações / Vínculos</span>
        <strong>${resPreco.qtdCots} / ${vincsMat.length}</strong>
      </div>
    </div>

    <p class="muted-text" style="margin-bottom:0.75rem; white-space:normal; word-break:break-word;">
      <strong>Especificação:</strong> ${escapeHtml(mat.especificacao || mat.descricao_tecnica || "Não informada")}
    </p>

    ${
      itensCotMat.length
        ? `
      <div class="table-container" style="max-height:240px;">
        <table>
          <thead>
            <tr><th>Fornecedor</th><th>Cotação</th><th>Unit.</th><th>Total</th></tr>
          </thead>
          <tbody>
            ${itensCotMat
              .map(
                (it) => `
              <tr>
                <td>${escapeHtml(it.fornecedor_nome || "-")}</td>
                <td>${escapeHtml(it.cotacao_numero || `#${it.cotacao_id}`)}</td>
                <td>${formatCurrency(it.valor_unitario ?? it.preco_unitario ?? 0)}</td>
                <td>${formatCurrency(it.valor_total || 0)}</td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `
        : `<p class="muted-text">Nenhuma cotação registrada para este material ainda.</p>`
    }
  `;
}

function renderCatalogo() {
  const filtrados = getMateriaisFiltrados();
  const porPagina = Math.max(1, Number($("#filtro-tamanho")?.value || 50));
  const totalPaginas = Math.max(1, Math.ceil(filtrados.length / porPagina));
  if (state.paginaAtual > totalPaginas) state.paginaAtual = 1;

  const inicio = (state.paginaAtual - 1) * porPagina;
  const paginaItens = filtrados.slice(inicio, inicio + porPagina);

  if ($("#contador-resultados")) {
    $("#contador-resultados").textContent = `${filtrados.length} material(is) encontrado(s)`;
  }
  if ($("#info-pagina")) {
    $("#info-pagina").textContent = `Página ${state.paginaAtual} de ${totalPaginas}`;
  }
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
          .map((m) => {
            const p = resumoPrecoMaterial(m.id);
            const aplicacoes = detectarAplicacaoMaterial(m);
            const selected = String(state.materialSelecionado?.id) === String(m.id) ? "selected" : "";
            return `
              <tr class="${selected}" data-mat-id="${escapeHtml(m.id)}">
                <td><span class="code-tag">${escapeHtml(m.codigo || m.id)}</span></td>
                <td>${escapeHtml(m.nome || m.descricao || "-")}</td>
                <td>${escapeHtml([...aplicacoes, m.material_fabricacao || m.especificacao || m.grupo_tecnico].filter(Boolean).join(" · ") || "-")}</td>
                <td>${p.menorPreco !== null ? formatCurrency(p.menorPreco) : "—"}</td>
                <td>${escapeHtml(p.melhorFornecedor)}</td>
                <td>${p.qtdCots}</td>
                <td>${escapeHtml(m.status || "Em revisão")}</td>
              </tr>
            `;
          })
          .join("");
      }
    }
  } else {
    tabelaWrap?.classList.add("hidden");
    cardsEl?.classList.remove("hidden");
    if (cardsEl) {
      if (!paginaItens.length) {
        cardsEl.innerHTML = `<div class="mat-card"><div class="mat-card-meta">Nenhum material encontrado com os filtros atuais.</div></div>`;
      } else {
        cardsEl.innerHTML = paginaItens
          .map((m) => {
            const p = resumoPrecoMaterial(m.id);
            const aplicacoes = detectarAplicacaoMaterial(m);
            const detalhes = [
              ...aplicacoes,
              m.categoria || m.grupo_tecnico || "Geral",
              m.dn ? `DN ${m.dn}` : "",
              m.pn ? `PN ${m.pn}` : "",
              `Un: ${m.unidade || "UN"}`,
              `${p.qtdCots} cot. · ${p.qtdVincs} vínc.`
            ].filter(Boolean);
            const selected = String(state.materialSelecionado?.id) === String(m.id) ? "selected" : "";
            return `
              <div class="mat-card ${selected}" data-mat-id="${escapeHtml(m.id)}">
                <div class="mat-card-top">
                  <span><span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span> · ${escapeHtml(m.nome || m.descricao || "Sem descrição")}</span>
                  <span class="price-tag">${p.menorPreco !== null ? formatCurrency(p.menorPreco) : m.status || "Em revisão"}</span>
                </div>
                <div class="mat-card-meta">${escapeHtml(detalhes.join(" · "))}</div>
              </div>
            `;
          })
          .join("");
      }
    }
  }
}

function renderFormEdicaoMaterial(mat) {
  const container = $("#form-edicao-mat-container");
  if (!container) return;
  if (!mat) {
    container.innerHTML = `<p class="muted-text">Selecione um material na lista para editar.</p>`;
    return;
  }

  container.innerHTML = `
    <h3>Editar Material</h3>
    <form id="form-editar-material" class="form-grid">
      <input type="hidden" name="id" value="${escapeHtml(mat.id)}" />
      <label class="span-2">Descrição *
        <input type="text" name="nome" value="${escapeHtml(mat.nome || mat.descricao || "")}" required />
      </label>
      <label>Código CAJ
        <input type="text" name="codigo" value="${escapeHtml(mat.codigo || "")}" />
      </label>
      <label>Unidade
        <input type="text" name="unidade" value="${escapeHtml(mat.unidade || "UN")}" />
      </label>
      <label>Categoria / Grupo
        <input type="text" name="grupo_tecnico" value="${escapeHtml(mat.grupo_tecnico || mat.categoria || "")}" />
      </label>
      <label>Status
        <select name="status">
          <option value="Em revisão" ${(mat.status || "Em revisão") === "Em revisão" ? "selected" : ""}>Em revisão</option>
          <option value="Validado" ${mat.status === "Validado" ? "selected" : ""}>Validado</option>
          <option value="Inativo" ${mat.status === "Inativo" ? "selected" : ""}>Inativo</option>
        </select>
      </label>
      <label class="span-2">Especificação técnica
        <textarea name="especificacao" rows="3">${escapeHtml(mat.especificacao || mat.descricao_tecnica || "")}</textarea>
      </label>
      <button type="submit" class="btn-primary span-2">💾 Salvar alterações</button>
    </form>
    <div class="danger-zone">
      <button type="button" class="btn-danger btn-excluir-mat" data-del-mat-id="${escapeHtml(mat.id)}">🗑️ Excluir material</button>
    </div>
  `;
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
    listaEl.innerHTML = `<div class="mat-card"><div class="mat-card-meta">Nenhum material na gestão.</div></div>`;
    return;
  }

  listaEl.innerHTML = filtrados
    .map((m) => {
      const p = resumoPrecoMaterial(m.id);
      const aplicacoes = detectarAplicacaoMaterial(m);
      const meta = [
        ...aplicacoes,
        m.categoria || m.grupo_tecnico || "",
        m.dn ? `DN ${m.dn}` : "",
        m.pn ? `PN ${m.pn}` : "",
        `Un: ${m.unidade || "UN"}`,
        `${p.qtdCots} cot. · ${p.qtdVincs} vínc.`
      ].filter(Boolean);
      const selected = String(state.materialSelecionado?.id) === String(m.id) ? "selected" : "";
      return `
        <div class="mat-card ${selected}" data-edit-mat-id="${escapeHtml(m.id)}">
          <div class="mat-card-top">
            <span><span class="code-tag">${escapeHtml(m.codigo || `#${m.id}`)}</span> · ${escapeHtml(m.nome || m.descricao || "")}</span>
            <span class="price-tag">${escapeHtml(m.status || "Em revisão")}</span>
          </div>
          <div class="mat-card-meta">${escapeHtml(meta.join(" · "))}</div>
        </div>
      `;
    })
    .join("");
}

function renderFormEdicaoFornecedor(forn) {
  const container = $("#form-edicao-forn-container");
  if (!container) return;
  if (!forn) {
    container.innerHTML = `<p class="muted-text">Selecione um fornecedor para editar.</p>`;
    return;
  }

  container.innerHTML = `
    <h3>Editar Fornecedor</h3>
    <form id="form-editar-fornecedor" class="form-grid">
      <input type="hidden" name="id" value="${escapeHtml(forn.id)}" />
      <label class="span-2">Razão social / Nome *
        <input type="text" name="razao_social" value="${escapeHtml(forn.razao_social || forn.nome || "")}" required />
      </label>
      <label>Nome fantasia
        <input type="text" name="nome_fantasia" value="${escapeHtml(forn.nome_fantasia || "")}" />
      </label>
      <label>CNPJ
        <input type="text" name="cnpj" value="${escapeHtml(forn.cnpj || "")}" />
      </label>
      <label>E-mail
        <input type="email" name="email" value="${escapeHtml(forn.email || "")}" />
      </label>
      <label>Telefone
        <input type="text" name="telefone" value="${escapeHtml(forn.telefone || "")}" />
      </label>
      <button type="submit" class="btn-primary span-2">💾 Salvar alterações</button>
    </form>
    <div class="danger-zone">
      <button type="button" class="btn-danger btn-excluir-forn" data-del-forn-id="${escapeHtml(forn.id)}">🗑️ Excluir fornecedor</button>
    </div>
  `;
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
    listaEl.innerHTML = `<div class="mat-card"><div class="mat-card-meta">Nenhum fornecedor cadastrado.</div></div>`;
    return;
  }

  listaEl.innerHTML = filtrados
    .map((f) => {
      const selected = String(state.fornecedorSelecionado?.id) === String(f.id) ? "selected" : "";
      return `
        <div class="mat-card ${selected}" data-edit-forn-id="${escapeHtml(f.id)}">
          <div class="mat-card-top">
            <span>${escapeHtml(f.razao_social || f.nome || "Sem nome")}</span>
            <span class="price-tag">${escapeHtml(f.cnpj || "CNPJ —")}</span>
          </div>
          <div class="mat-card-meta">${escapeHtml(f.email || "Sem e-mail")} · ${escapeHtml(f.telefone || "Sem telefone")}</div>
        </div>
      `;
    })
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
        <td>${escapeHtml(v.material_nome || `Material #${v.material_id}`)}</td>
        <td>${escapeHtml(v.fornecedor_nome || `Fornecedor #${v.fornecedor_id}`)}</td>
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
          <td><button type="button" class="btn-link-danger btn-remover-draft" data-idx="${idx}">Remover</button></td>
        </tr>
      `;
    })
    .join("");

  if (totalEl) totalEl.textContent = `Total da Cotação: ${formatCurrency(total)}`;
}

function renderDetalheCotacao(detalhe) {
  const box = $("#detalhe-cotacao-container");
  if (!box) return;
  if (!detalhe || !detalhe.cotacao) {
    box.innerHTML = `<p class="muted-text">Selecione uma cotação na lista para ver os itens lançados.</p>`;
    return;
  }

  const cot = detalhe.cotacao;
  const itens = detalhe.itens || [];
  box.innerHTML = `
    <div class="detail-header">
      <div>
        <span class="code-tag">${escapeHtml(cot.numero || cot.processo || `Cotação #${cot.id}`)}</span>
        <h3>${escapeHtml(cot.fornecedor_nome || "Fornecedor não informado")}</h3>
      </div>
      <strong>${formatCurrency(cot.valor_total || 0)}</strong>
    </div>
    <p class="muted-text" style="margin:0.4rem 0 0.8rem;">
      Data: ${escapeHtml(cot.data_emissao || cot.data_cotacao || "-")} · Frete: ${escapeHtml(cot.frete || "Não informado")} · Status: ${escapeHtml(cot.status || "Importada")}
    </p>
    ${cot.observacoes ? `<p style="margin-bottom:0.8rem;">${escapeHtml(cot.observacoes)}</p>` : ""}
    <div class="table-container" style="max-height:280px;">
      <table>
        <thead>
          <tr><th>Item</th><th>Qtd</th><th>Un</th><th>V. Unit.</th><th>Total</th></tr>
        </thead>
        <tbody>
          ${
            itens.length
              ? itens
                  .map(
                    (it) => `
              <tr>
                <td>${escapeHtml(it.descricao || "-")}</td>
                <td>${escapeHtml(it.quantidade ?? 1)}</td>
                <td>${escapeHtml(it.unidade || "UN")}</td>
                <td>${formatCurrency(it.valor_unitario ?? it.preco_unitario ?? 0)}</td>
                <td>${formatCurrency(it.valor_total || 0)}</td>
              </tr>
            `
                  )
                  .join("")
              : `<tr><td colspan="5" class="muted-text">Sem itens lançados.</td></tr>`
          }
        </tbody>
      </table>
    </div>
    <div class="danger-zone">
      <button type="button" class="btn-danger btn-excluir-cot" data-del-cot-id="${escapeHtml(cot.id)}">🗑️ Excluir cotação</button>
    </div>
  `;
}

function renderHistoricoCotacoes() {
  const lista = $("#lista-cotacoes");
  if (!lista) return;
  const busca = ($("#busca-cotacoes")?.value || "").trim().toLowerCase();

  const filtradas = state.cotacoes.filter((c) => {
    const txt = `${c.numero || ""} ${c.processo || ""} ${c.fornecedor_nome || ""} ${c.data_emissao || c.data_cotacao || ""} ${c.frete || ""} ${c.observacoes || ""}`.toLowerCase();
    return !busca || txt.includes(busca);
  });

  if (!filtradas.length) {
    lista.innerHTML = `<div class="mat-card"><div class="mat-card-meta">Nenhuma cotação encontrada.</div></div>`;
    return;
  }

  lista.innerHTML = filtradas
    .map((c) => {
      const selected = String(state.cotacaoSelecionada?.id) === String(c.id) ? "selected" : "";
      return `
        <div class="mat-card ${selected}" data-cot-id="${escapeHtml(c.id)}">
          <div class="mat-card-top">
            <span><span class="code-tag">${escapeHtml(c.numero || c.processo || `Cotação #${c.id}`)}</span> · ${escapeHtml(c.fornecedor_nome || "Fornecedor não informado")}</span>
            <span class="price-tag">${formatCurrency(c.valor_total || 0)}</span>
          </div>
          <div class="mat-card-meta">Data: ${escapeHtml(c.data_emissao || c.data_cotacao || "-")} · Frete: ${escapeHtml(c.frete || "Não informado")} · ${escapeHtml(c.status || "Importada")}</div>
        </div>
      `;
    })
    .join("");
}

function garantirPainelBackup() {
  const painelPlaceholder = $("#view-placeholder .placeholder-card");
  if (!painelPlaceholder) return;
  if ($("#painel-backup-funcional")) return;

  painelPlaceholder.innerHTML = `
    <div id="painel-backup-funcional">
      <h3 style="margin-bottom:0.4rem;">📎 Anexos & Backup da Base</h3>
      <p class="muted-text" style="margin-bottom:1rem;">
        Exporte um backup completo em JSON (materiais, fornecedores, vínculos, cotações e itens) ou restaure um arquivo de backup.
      </p>
      <div style="display:flex; gap:0.75rem; flex-wrap:wrap; margin-bottom:1rem;">
        <button type="button" id="btn-exportar-backup" class="btn-primary">⬇️ Baixar Backup JSON</button>
        <label class="btn-secondary" style="cursor:pointer; display:inline-flex; align-items:center; gap:0.4rem;">
          ⬆️ Restaurar Backup JSON
          <input type="file" id="input-restaurar-backup" accept=".json,application/json" style="display:none;" />
        </label>
        <label style="display:inline-flex; align-items:center; gap:0.4rem; font-size:0.9rem;">
          <input type="checkbox" id="chk-substituir-backup" />
          Substituir registros atuais antes de restaurar
        </label>
      </div>
      <div id="backup-feedback" class="import-feedback hidden"></div>
    </div>
  `;

  $("#btn-exportar-backup")?.addEventListener("click", async () => {
    try {
      setFeedback("#backup-feedback", "Gerando arquivo de backup...", "info", true);
      const data = await apiRequest("/backup/exportar");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `backup_central_${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setFeedback("#backup-feedback", "Backup exportado com sucesso.", "success");
      showToast("Backup exportado com sucesso!", "success");
    } catch (err) {
      setFeedback("#backup-feedback", `Erro ao exportar backup: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao exportar backup: ${err.message}`, "error");
    }
  });

  $("#input-restaurar-backup")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      setFeedback("#backup-feedback", `Restaurando "${escapeHtml(file.name)}"...`, "info", true);
      const txt = await file.text();
      const parsed = JSON.parse(txt);
      const substituir = Boolean($("#chk-substituir-backup")?.checked);
      const res = await apiRequest("/backup/restaurar", {
        method: "POST",
        body: JSON.stringify({
          materiais: parsed.materiais || [],
          fornecedores: parsed.fornecedores || [],
          vinculos: parsed.vinculos || [],
          cotacoes: parsed.cotacoes || [],
          cotacao_itens: parsed.cotacao_itens || [],
          substituir_existentes: substituir
        })
      });
      await carregarTudo();
      setFeedback(
        "#backup-feedback",
        `Backup restaurado: <strong>${res.materiais ?? 0}</strong> materiais, <strong>${res.fornecedores ?? 0}</strong> fornecedores, <strong>${res.cotacoes ?? 0}</strong> cotações.`,
        "success"
      );
      showToast("Backup restaurado com sucesso!", "success");
    } catch (err) {
      setFeedback("#backup-feedback", `Erro ao restaurar backup: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao restaurar backup: ${err.message}`, "error");
    } finally {
      e.target.value = "";
    }
  });
}

/**
 * Leitura inteligente de tabelas de cotação (.xlsx, .xls, .csv, .txt):
 * - Detecta cabeçalho mesmo após linhas de título/logotipo
 * - Mapeia sinônimos (Descrição/Produto/Especificação, Qtd/Qtde, Un/Unid, Vl Unit/Preço, etc.)
 * - Se não houver cabeçalho explícito, infere colunas pela estrutura dos dados
 */
async function lerArquivoCotacaoTabela(file, nomeAba) {
  const lower = file.name.toLowerCase();
  let matriz = [];

  if (lower.endsWith(".csv") || lower.endsWith(".txt")) {
    const txt = await file.text();
    const linhas = txt
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (!linhas.length) return [];

    // Detecta separador mais frequente na amostra inicial
    const amostra = linhas.slice(0, 10).join("\n");
    const countSemi = (amostra.match(/;/g) || []).length;
    const countComma = (amostra.match(/,/g) || []).length;
    const countTab = (amostra.match(/\t/g) || []).length;
    let sep = ";";
    if (countTab > countSemi && countTab > countComma) sep = "\t";
    else if (countComma > countSemi) sep = ",";

    matriz = linhas.map((ln) => parseCsvLinha(ln, sep));
  } else {
    if (typeof XLSX === "undefined") {
      throw new Error("Biblioteca XLSX não carregada para ler planilha.");
    }
    const buffer = await file.arrayBuffer();
    const wb = XLSX.read(buffer, { type: "array" });

    // Busca aba informada (case-insensitive) ou escolhe a primeira aba com dados
    let sheetName = wb.SheetNames[0];
    if (nomeAba) {
      const alvoNorm = normalizarCabecalho(nomeAba);
      const encontrada = wb.SheetNames.find((n) => normalizarCabecalho(n) === alvoNorm || normalizarCabecalho(n).includes(alvoNorm));
      if (encontrada) sheetName = encontrada;
    } else {
      for (const name of wb.SheetNames) {
        const rowsTest = XLSX.utils.sheet_to_json(wb.Sheets[name], { header: 1, defval: "" });
        if (rowsTest.filter((r) => r.some((c) => String(c).trim() !== "")).length >= 2) {
          sheetName = name;
          break;
        }
      }
    }

    const ws = wb.Sheets[sheetName];
    matriz = XLSX.utils.sheet_to_json(ws, { header: 1, defval: "" });
  }

  matriz = matriz.filter((row) => Array.isArray(row) && row.some((c) => String(c ?? "").trim() !== ""));
  if (!matriz.length) return [];

  const sinonimosCotacao = {
    codigo: ["codigo", "cod", "caj", "tag", "ref", "referencia", "part number", "sku"],
    descricao: [
      "descricao",
      "material",
      "produto",
      "item",
      "especificacao",
      "nome",
      "discriminacao",
      "objeto",
      "servico",
      "equipamento",
      "denominacao"
    ],
    quantidade: ["quantidade", "qtd", "qtde", "quant", "qde", "volume"],
    unidade: ["unidade", "un", "und", "unid", "u m", "um", "medida"],
    valor_unitario: [
      "valor unitario",
      "preco unitario",
      "vl unitario",
      "vl unit",
      "v unit",
      "p unit",
      "unitario",
      "preco",
      "valor",
      "custo unitario",
      "vlr unit"
    ],
    valor_total: [
      "valor total",
      "preco total",
      "vl total",
      "v total",
      "total",
      "subtotal",
      "sub total",
      "vlr total",
      "montante"
    ],
    prazo_entrega: ["prazo", "entrega", "prazo entrega", "lead time"],
    fabricante: ["fabricante", "marca", "fab"]
  };

  const todasKeywords = Object.values(sinonimosCotacao).flat();
  const headerIdx = encontrarLinhaCabecalho(matriz, todasKeywords);
  const headerRow = matriz[headerIdx] || [];
  const cols = mapearColunas(headerRow, sinonimosCotacao);

  // Verifica se realmente encontrou um cabeçalho válido; caso contrário, inicia da linha 0
  const temCabecalhoValido = cols.descricao !== -1 || cols.valor_unitario !== -1 || cols.valor_total !== -1;
  const startRow = temCabecalhoValido ? headerIdx + 1 : 0;

  const itens = [];
  for (let i = startRow; i < matriz.length; i++) {
    const row = matriz[i];
    if (!row || !row.length) continue;

    const linhaTexto = row.map((c) => String(c ?? "").trim()).join(" ").toLowerCase();
    if (/^(total|subtotal|sub-total|valor total|observa|condic|frete|imposto)/i.test(linhaTexto.trim())) {
      continue;
    }

    let descricao = cols.descricao !== -1 ? String(row[cols.descricao] ?? "").trim() : "";
    const codigo = cols.codigo !== -1 ? String(row[cols.codigo] ?? "").trim() : "";

    // Fallback inteligente se a coluna de descrição não foi detectada pelo nome
    if (!descricao) {
      const textosCandidatos = row
        .map((c) => String(c ?? "").trim())
        .filter((s) => s.length >= 3 && !/^[\d.,R$\s%-]+$/.test(s) && !/^(un|und|pc|pç|m|kg|cx|cj|jg)$/i.test(s));
      if (textosCandidatos.length) {
        descricao = textosCandidatos.reduce((a, b) => (b.length > a.length ? b : a), "");
      }
    }

    if (!descricao || descricao.length < 2) continue;

    let quantidade = cols.quantidade !== -1 ? parseNumberBR(row[cols.quantidade]) : 0;
    let unidade = cols.unidade !== -1 ? String(row[cols.unidade] ?? "").trim() : "";
    let valor_unitario = cols.valor_unitario !== -1 ? parseNumberBR(row[cols.valor_unitario]) : 0;
    let valor_total = cols.valor_total !== -1 ? parseNumberBR(row[cols.valor_total]) : 0;
    const prazo_entrega = cols.prazo_entrega !== -1 ? String(row[cols.prazo_entrega] ?? "").trim() || null : null;
    const fabricante = cols.fabricante !== -1 ? String(row[cols.fabricante] ?? "").trim() || null : null;

    // Fallback para números quando colunas de preço/qtd não tinham cabeçalho padrão
    if (valor_unitario <= 0 && valor_total <= 0) {
      const nums = row
        .map((c, idx) => (idx === cols.codigo ? 0 : parseNumberBR(c)))
        .filter((n) => n > 0);

      if (nums.length >= 3) {
        // Ex: [qtd, unit, total]
        if (quantidade <= 0) quantidade = nums[0];
        valor_unitario = nums[nums.length - 2];
        valor_total = nums[nums.length - 1];
      } else if (nums.length === 2) {
        if (quantidade > 0) {
          valor_unitario = nums[0];
          valor_total = nums[1];
        } else {
          quantidade = nums[0];
          valor_unitario = nums[1];
        }
      } else if (nums.length === 1) {
        valor_unitario = nums[0];
      }
    }

    if (quantidade <= 0) quantidade = 1;
    if (!unidade) {
      const unCand = row
        .map((c) => String(c ?? "").trim())
        .find((s) => /^(un|und|unid|pc|pç|m|mt|mts|kg|l|lt|cx|cj|jg|rl|tb|br|par)$/i.test(s));
      unidade = unCand ? unCand.toUpperCase() : "UN";
    }

    if (valor_total <= 0 && valor_unitario > 0) {
      valor_total = Number((quantidade * valor_unitario).toFixed(4));
    } else if (valor_unitario <= 0 && valor_total > 0 && quantidade > 0) {
      valor_unitario = Number((valor_total / quantidade).toFixed(4));
    }

    itens.push({
      tag: codigo || null,
      descricao,
      quantidade,
      unidade,
      valor_unitario,
      preco_unitario: valor_unitario,
      valor_total,
      prazo_entrega,
      fabricante
    });
  }

  return itens;
}

/**
 * Leitura inteligente da Base de Itens (.xlsx, .xls, .csv):
 * - Funciona com qualquer nome de aba ou cabeçalho em qualquer linha superior
 * - Aceita planilhas simples com apenas uma coluna de descrição/material
 */
async function lerXlsxBaseItens(file, nomeAba) {
  const lower = file.name.toLowerCase();
  let matriz = [];

  if (lower.endsWith(".csv") || lower.endsWith(".txt")) {
    const txt = await file.text();
    const linhas = txt
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (!linhas.length) return [];
    const sep = linhas[0].includes(";") ? ";" : linhas[0].includes("\t") ? "\t" : ",";
    matriz = linhas.map((ln) => parseCsvLinha(ln, sep));
  } else {
    if (typeof XLSX === "undefined") {
      throw new Error("Biblioteca XLSX não carregada na página.");
    }
    const buffer = await file.arrayBuffer();
    const wb = XLSX.read(buffer, { type: "array" });

    let sheetName = wb.SheetNames[0];
    if (nomeAba) {
      const alvoNorm = normalizarCabecalho(nomeAba);
      const encontrada = wb.SheetNames.find(
        (n) => normalizarCabecalho(n) === alvoNorm || normalizarCabecalho(n).includes(alvoNorm)
      );
      if (encontrada) {
        sheetName = encontrada;
      } else {
        const baseFallback = wb.SheetNames.find((n) => normalizarCabecalho(n).includes("base"));
        if (baseFallback) sheetName = baseFallback;
      }
    }

    const ws = wb.Sheets[sheetName];
    matriz = XLSX.utils.sheet_to_json(ws, { header: 1, defval: "" });
  }

  matriz = matriz.filter((row) => Array.isArray(row) && row.some((c) => String(c ?? "").trim() !== ""));
  if (!matriz.length) return [];

  const sinonimosBase = {
    codigo: ["codigo", "cod", "caj", "id", "sku", "ref", "referencia", "item"],
    nome: [
      "nome",
      "descricao",
      "material",
      "produto",
      "especificacao",
      "discriminacao",
      "denominacao",
      "objeto",
      "titulo"
    ],
    unidade: ["unidade", "un", "und", "unid", "u m", "um", "medida"],
    especificacao: [
      "especificacao",
      "especificacao tecnica",
      "detalhes",
      "observacoes",
      "obs",
      "complemento",
      "norma",
      "caracteristicas"
    ],
    grupo_tecnico: ["grupo tecnico", "grupo", "categoria", "familia", "classe", "tipo", "subcategoria"],
    dn: ["dn", "diametro", "bitola"],
    pn: ["pn", "pressao", "classe pressao"],
    fabricante: ["fabricante", "marca"]
  };

  const todasKeywords = Object.values(sinonimosBase).flat();
  const headerIdx = encontrarLinhaCabecalho(matriz, todasKeywords);
  const headerRow = matriz[headerIdx] || [];
  const cols = mapearColunas(headerRow, sinonimosBase);

  const temCabecalhoValido = cols.nome !== -1 || cols.codigo !== -1;
  const startRow = temCabecalhoValido ? headerIdx + 1 : 0;

  const itens = [];
  for (let i = startRow; i < matriz.length; i++) {
    const row = matriz[i];
    if (!row || !row.length) continue;

    let codigo = cols.codigo !== -1 ? String(row[cols.codigo] ?? "").trim() : "";
    let nome = cols.nome !== -1 ? String(row[cols.nome] ?? "").trim() : "";

    // Se a planilha tiver apenas colunas sem cabeçalho conhecido, pega a coluna de texto mais longa como nome
    if (!nome) {
      const textos = row
        .map((c, idx) => ({ val: String(c ?? "").trim(), idx }))
        .filter((x) => x.idx !== cols.codigo && x.val.length >= 2 && !/^[\d.,\s-]+$/.test(x.val));
      if (textos.length) {
        nome = textos.reduce((a, b) => (b.val.length > a.val.length ? b : a)).val;
      }
    }

    if (!nome) continue;

    const unidade =
      (cols.unidade !== -1 ? String(row[cols.unidade] ?? "").trim() : "") || "UN";
    const especificacao =
      cols.especificacao !== -1 && cols.especificacao !== cols.nome
        ? String(row[cols.especificacao] ?? "").trim()
        : "";
    const grupo_tecnico =
      cols.grupo_tecnico !== -1 ? String(row[cols.grupo_tecnico] ?? "").trim() : "";
    const dn = cols.dn !== -1 ? String(row[cols.dn] ?? "").trim() : "";
    const pn = cols.pn !== -1 ? String(row[cols.pn] ?? "").trim() : "";
    const fabricante = cols.fabricante !== -1 ? String(row[cols.fabricante] ?? "").trim() : "";

    itens.push({
      codigo,
      nome,
      descricao: nome,
      unidade,
      especificacao,
      grupo_tecnico,
      dn,
      pn,
      fabricante
    });
  }

  return itens;
}

function recalcularTotalPreviewPdf() {
  const rows = $$("#pdf-preview-rows tr");
  let soma = 0;
  rows.forEach((tr) => {
    const incluir = tr.querySelector(".pdf-include")?.checked;
    const qtd = parseNumberBR(tr.querySelector('[data-field="quantidade"]')?.value || 1) || 1;
    const vUnit = parseNumberBR(tr.querySelector('[data-field="valor_unitario"]')?.value || 0);
    const sub = qtd * vUnit;
    const totCell = tr.querySelector(".pdf-row-total");
    if (totCell) totCell.textContent = formatCurrency(sub);
    if (incluir) soma += sub;
  });
  if ($("#pdf-preview-total-calc")) {
    $("#pdf-preview-total-calc").textContent = formatCurrency(soma);
  }
}

async function processarPreviewPdf(file) {
  setFeedback("#import-cot-feedback", `Lendo PDF "${escapeHtml(file.name)}"...`, "info", true);
  const fd = new FormData();
  fd.append("file", file);
  const res = await apiRequest("/cotacoes/pdf/preview", { method: "POST", body: fd });
  state.pdfPreview = res;

  if (res.cabecalho?.data_emissao && $("#data-import-cotacao") && !$("#data-import-cotacao").value) {
    $("#data-import-cotacao").value = res.cabecalho.data_emissao;
  }
  if (res.cabecalho?.numero && $("#proc-import-cotacao") && !$("#proc-import-cotacao").value) {
    $("#proc-import-cotacao").value = res.cabecalho.numero;
  }
  if (res.cabecalho?.fornecedor && $("#forn-padrao-cotacao") && !$("#forn-padrao-cotacao").value) {
    $("#forn-padrao-cotacao").value = res.cabecalho.fornecedor;
  }

  const panel = $("#pdf-preview-panel");
  if (panel) {
    panel.classList.remove("hidden");
    if ($("#pdf-preview-summary")) {
      $("#pdf-preview-summary").textContent = `${res.itens?.length || 0} item(ns) extraído(s) via ${res.metodo_extracao || "pdf"}`;
    }
    if ($("#pdf-preview-meta")) {
      $("#pdf-preview-meta").innerHTML = `
        <span>Arquivo: <strong>${escapeHtml(res.nome_arquivo || file.name)}</strong></span>
        <span>Fornecedor: <strong>${escapeHtml(res.cabecalho?.fornecedor || "Não informado")}</strong></span>
        <span>Nº/Processo: <strong>${escapeHtml(res.cabecalho?.numero || "Não informado")}</strong></span>
        <span>Data: <strong>${escapeHtml(res.cabecalho?.data_emissao || "Não informada")}</strong></span>
        <span>Frete: <strong>${escapeHtml(res.cabecalho?.frete || "Não informado")}</strong></span>
        <span>Total: <strong id="pdf-preview-total-calc">${formatCurrency(res.valor_total_estimado || 0)}</strong></span>
      `;
    }
    if ($("#pdf-preview-rows")) {
      $("#pdf-preview-rows").innerHTML = (res.itens || [])
        .map((it, idx) => {
          const qtd = Number(it.quantidade ?? 1) || 1;
          const vUnit = Number(it.valor_unitario ?? 0) || 0;
          const vTot = Number(it.valor_total ?? qtd * vUnit) || qtd * vUnit;
          return `
            <tr data-pdf-idx="${idx}">
              <td><input type="text" data-field="tag" value="${escapeHtml(it.tag || "")}" /></td>
              <td><textarea data-field="descricao">${escapeHtml(it.descricao || "")}</textarea></td>
              <td><input type="number" step="0.01" data-field="quantidade" value="${escapeHtml(qtd)}" /></td>
              <td><input type="text" data-field="unidade" value="${escapeHtml(it.unidade || "UN")}" /></td>
              <td><input type="number" step="0.01" class="price" data-field="valor_unitario" value="${escapeHtml(vUnit)}" /></td>
              <td class="pdf-row-total">${formatCurrency(vTot)}</td>
              <td><input type="text" data-field="prazo_entrega" value="${escapeHtml(it.prazo_entrega || "")}" /></td>
              <td><input type="text" data-field="fabricante" value="${escapeHtml(it.fabricante || "")}" /></td>
              <td><span class="pdf-confidence ${it.alerta ? "baixo" : "alto"}">${it.alerta ? "Revisar" : "OK"}</span></td>
              <td><input type="checkbox" class="pdf-include" ${it.alerta ? "" : "checked"} /></td>
            </tr>
          `;
        })
        .join("");

      $$("#pdf-preview-rows input, #pdf-preview-rows textarea").forEach((el) => {
        el.addEventListener("input", recalcularTotalPreviewPdf);
        el.addEventListener("change", recalcularTotalPreviewPdf);
      });
    }
    if ($("#pdf-preview-warnings")) {
      $("#pdf-preview-warnings").textContent = res.duplicada_mensagem || "";
    }
  }

  setFeedback(
    "#import-cot-feedback",
    `Pré-leitura concluída: <strong>${res.itens?.length || 0}</strong> item(ns) encontrados. Confira data, frete, unidades e valores antes de importar.`,
    "success"
  );
}

function bindNavegacao() {
  document.addEventListener("click", (e) => {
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
        garantirPainelBackup();
      }
      return;
    }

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

    const matModeBtn = e.target.closest(".tab-btn[data-matmode]");
    if (matModeBtn) {
      const mode = matModeBtn.dataset.matmode;
      $$(".tab-btn[data-matmode]").forEach((b) => b.classList.toggle("active", b === matModeBtn));
      $("#mat-mode-edit")?.classList.toggle("hidden", mode !== "edit");
      $("#mat-mode-new")?.classList.toggle("hidden", mode !== "new");
      $("#mat-mode-import")?.classList.toggle("hidden", mode !== "import");
      return;
    }

    const fornModeBtn = e.target.closest(".tab-btn[data-fornmode]");
    if (fornModeBtn) {
      const mode = fornModeBtn.dataset.fornmode;
      $$(".tab-btn[data-fornmode]").forEach((b) => b.classList.toggle("active", b === fornModeBtn));
      $("#forn-mode-dir")?.classList.toggle("hidden", mode !== "dir");
      $("#forn-mode-new")?.classList.toggle("hidden", mode !== "new");
      return;
    }

    const cotModeBtn = e.target.closest(".cot-subtabs .tab-btn[data-cotmode]");
    if (cotModeBtn) {
      const mode = cotModeBtn.dataset.cotmode;
      $$(".cot-subtabs .tab-btn[data-cotmode]").forEach((b) => b.classList.toggle("active", b === cotModeBtn));
      $("#cot-mode-manual")?.classList.toggle("hidden", mode !== "manual");
      $("#cot-mode-import")?.classList.toggle("hidden", mode !== "import");
      $("#cot-mode-historico")?.classList.toggle("hidden", mode !== "historico");
      return;
    }

    const delMatBtn = e.target.closest(".btn-excluir-mat[data-del-mat-id]");
    if (delMatBtn) {
      e.stopPropagation();
      const id = delMatBtn.dataset.delMatId;
      apiRequest(`/materiais/${id}`, { method: "DELETE" })
        .then(async () => {
          if (String(state.materialSelecionado?.id) === String(id)) {
            state.materialSelecionado = null;
            renderDetalheMaterial(null);
            renderFormEdicaoMaterial(null);
          }
          await carregarTudo();
          showToast("Material excluído.", "success");
        })
        .catch((err) => showToast(`Erro ao excluir material: ${err.message}`, "error"));
      return;
    }

    const editMatCard = e.target.closest("[data-edit-mat-id]");
    if (editMatCard) {
      const id = String(editMatCard.dataset.editMatId);
      const found = state.materiais.find((m) => String(m.id) === id) || null;
      state.materialSelecionado = found;
      renderGestaoMateriais();
      renderFormEdicaoMaterial(found);
      return;
    }

    const delFornBtn = e.target.closest(".btn-excluir-forn[data-del-forn-id]");
    if (delFornBtn) {
      e.stopPropagation();
      const id = delFornBtn.dataset.delFornId;
      apiRequest(`/fornecedores/${id}`, { method: "DELETE" })
        .then(async () => {
          if (String(state.fornecedorSelecionado?.id) === String(id)) {
            state.fornecedorSelecionado = null;
            renderFormEdicaoFornecedor(null);
          }
          await carregarTudo();
          showToast("Fornecedor excluído.", "success");
        })
        .catch((err) => showToast(`Erro ao excluir fornecedor: ${err.message}`, "error"));
      return;
    }

    const editFornCard = e.target.closest("[data-edit-forn-id]");
    if (editFornCard) {
      const id = String(editFornCard.dataset.editFornId);
      const found = state.fornecedores.find((f) => String(f.id) === id) || null;
      state.fornecedorSelecionado = found;
      renderGestaoFornecedores();
      renderFormEdicaoFornecedor(found);
      return;
    }

    const delCotBtn = e.target.closest(".btn-excluir-cot[data-del-cot-id]");
    if (delCotBtn) {
      e.stopPropagation();
      const id = delCotBtn.dataset.delCotId;
      apiRequest(`/cotacoes/${id}`, { method: "DELETE" })
        .then(async () => {
          if (String(state.cotacaoSelecionada?.id) === String(id)) {
            state.cotacaoSelecionada = null;
            renderDetalheCotacao(null);
          }
          await carregarTudo();
          showToast("Cotação excluída.", "success");
        })
        .catch((err) => showToast(`Erro ao excluir cotação: ${err.message}`, "error"));
      return;
    }

    const cotCard = e.target.closest("[data-cot-id]");
    if (cotCard) {
      const id = String(cotCard.dataset.cotId);
      apiRequest(`/cotacoes/${id}`)
        .then((detalhe) => {
          state.cotacaoSelecionada = detalhe.cotacao || null;
          renderHistoricoCotacoes();
          renderDetalheCotacao(detalhe);
        })
        .catch((err) => showToast(`Erro ao abrir cotação: ${err.message}`, "error"));
      return;
    }

    const matCard = e.target.closest("[data-mat-id]");
    if (matCard) {
      const id = String(matCard.dataset.matId);
      const found = state.materiais.find((m) => String(m.id) === id) || null;
      state.materialSelecionado = found;
      renderDetalheMaterial(found);
      renderCatalogo();
      return;
    }

    const remDraft = e.target.closest(".btn-remover-draft");
    if (remDraft) {
      const idx = Number(remDraft.dataset.idx);
      if (Number.isInteger(idx) && idx >= 0 && idx < state.cotacaoDraftItens.length) {
        state.cotacaoDraftItens.splice(idx, 1);
        renderDraftCotacao();
      }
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

  $("#form-novo-material")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    const nome = (data.descricao || data.nome || "").trim();
    if (!nome) {
      showToast("Informe a descrição do material.", "error");
      return;
    }

    const especMontada =
      (data.especificacao || "").trim() ||
      [data.material_fabricacao, data.dn ? `DN ${data.dn}` : "", data.pn ? `PN ${data.pn}` : "", data.descricao_tecnica]
        .filter(Boolean)
        .join(" | ") ||
      null;

    try {
      await apiRequest("/materiais", {
        method: "POST",
        body: JSON.stringify({
          codigo: (data.codigo || "").trim() || null,
          nome,
          descricao: nome,
          unidade: "UN",
          categoria: (data.categoria || "").trim() || null,
          grupo_tecnico: (data.categoria || "").trim() || null,
          especificacao: especMontada,
          dn: (data.dn || "").trim() || null,
          pn: (data.pn || "").trim() || null,
          fabricante: (data.fabricante || "").trim() || null,
          modelo: (data.modelo || "").trim() || null,
          material_fabricacao: (data.material_fabricacao || "").trim() || null,
          tipo_conexao: (data.tipo_conexao || "").trim() || null,
          acionamento: (data.acionamento || "").trim() || null,
          aplicacao: (data.aplicacao || "").trim() || null,
          descricao_tecnica: (data.descricao_tecnica || "").trim() || null,
          status: (data.status || "Em revisão").trim() || "Em revisão"
        })
      });
      e.target.reset();
      popularSelectsEstaticos();
      await carregarTudo();
      showToast("Material salvo no catálogo!", "success");
    } catch (err) {
      showToast(`Erro ao salvar material: ${err.message}`, "error");
    }
  });

  document.addEventListener("submit", async (e) => {
    if (e.target.id === "form-editar-material") {
      e.preventDefault();
      const data = Object.fromEntries(new FormData(e.target).entries());
      const id = data.id || state.materialSelecionado?.id;
      const nome = (data.nome || data.descricao || "").trim();
      if (!id || !nome) {
        showToast("Informe a descrição do material para salvar.", "error");
        return;
      }

      try {
        await apiRequest(`/materiais/${id}`, {
          method: "PUT",
          body: JSON.stringify({
            codigo: (data.codigo || "").trim() || null,
            nome,
            descricao: nome,
            unidade: (data.unidade || "UN").trim() || "UN",
            categoria: (data.grupo_tecnico || "").trim() || null,
            grupo_tecnico: (data.grupo_tecnico || "").trim() || null,
            especificacao: (data.especificacao || "").trim() || null,
            status: (data.status || "Em revisão").trim() || "Em revisão"
          })
        });
        await carregarTudo();
        showToast("Material atualizado com sucesso!", "success");
      } catch (err) {
        showToast(`Erro ao atualizar material: ${err.message}`, "error");
      }
    }

    if (e.target.id === "form-editar-fornecedor") {
      e.preventDefault();
      const data = Object.fromEntries(new FormData(e.target).entries());
      const id = data.id || state.fornecedorSelecionado?.id;
      const razao = (data.razao_social || data.nome || "").trim();
      if (!id || !razao) {
        showToast("Informe a razão social do fornecedor.", "error");
        return;
      }

      try {
        await apiRequest(`/fornecedores/${id}`, {
          method: "PUT",
          body: JSON.stringify({
            nome: razao,
            razao_social: razao,
            nome_fantasia: (data.nome_fantasia || "").trim() || null,
            cnpj: (data.cnpj || "").trim() || null,
            email: (data.email || "").trim() || null,
            telefone: (data.telefone || "").trim() || null
          })
        });
        await carregarTudo();
        showToast("Fornecedor atualizado com sucesso!", "success");
      } catch (err) {
        showToast(`Erro ao atualizar fornecedor: ${err.message}`, "error");
      }
    }
  });

  $("#form-import-base")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("#arq-base-itens")?.files?.[0];
    if (!file) {
      setFeedback("#import-base-feedback", "Selecione um arquivo .xlsx ou .csv antes de importar.", "error");
      return;
    }

    const nomeAba = ($("#nome-aba-base")?.value || "").trim();
    const atualizarExistentes = Boolean($("#sobrescrever-base")?.checked);

    try {
      setFeedback("#import-base-feedback", "A ler planilha e enviar itens...", "info", true);
      const itens = await lerXlsxBaseItens(file, nomeAba);
      if (!itens.length) {
        setFeedback("#import-base-feedback", "Nenhum item válido encontrado na planilha.", "error");
        return;
      }

      const res = await apiRequest("/gestao/materiais/importar-base-json", {
        method: "POST",
        body: JSON.stringify({ itens, atualizar_existentes: atualizarExistentes })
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
      showToast(`Erro ao importar base: ${err.message}`, "error");
    }
  });

  $("#form-novo-fornecedor")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    const razaoSocial = (data.razao_social || data.nome_fantasia || "").trim();
    if (!razaoSocial) {
      showToast("Informe a razão social do fornecedor.", "error");
      return;
    }

    try {
      await apiRequest("/fornecedores", {
        method: "POST",
        body: JSON.stringify({
          nome: razaoSocial,
          razao_social: razaoSocial,
          nome_fantasia: (data.nome_fantasia || "").trim() || null,
          cnpj: (data.cnpj || "").trim() || null,
          contato: (data.contato || "").trim() || null,
          email: (data.email || "").trim() || null,
          telefone: (data.telefone || "").trim() || null,
          site: (data.site || "").trim() || null,
          observacoes: (data.observacoes || "").trim() || null
        })
      });
      e.target.reset();
      await carregarTudo();
      showToast("Fornecedor salvo com sucesso!", "success");
    } catch (err) {
      showToast(`Erro ao salvar fornecedor: ${err.message}`, "error");
    }
  });

  $("#form-novo-vinculo")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    if (!data.material_id || !data.fornecedor_id) {
      showToast("Selecione um material e um fornecedor.", "error");
      return;
    }

    try {
      await apiRequest("/vinculos", {
        method: "POST",
        body: JSON.stringify({
          material_id: Number(data.material_id),
          fornecedor_id: Number(data.fornecedor_id),
          tipo_relacao: (data.tipo_relacao || "").trim() || null,
          fabricante_ofertado: (data.fabricante_ofertado || "").trim() || null,
          data_interacao: (data.data_interacao || "").trim() || null
        })
      });
      e.target.reset();
      popularSelectsEstaticos();
      await carregarTudo();
      showToast("Vínculo salvo no banco!", "success");
    } catch (err) {
      showToast(`Erro ao salvar vínculo: ${err.message}`, "error");
    }
  });

  $("#btn-add-cot-item")?.addEventListener("click", () => {
    const matSel = $("#cot-item-mat");
    const matId = matSel?.value;
    const matObj = state.materiais.find((m) => String(m.id) === String(matId));
    const descricao = matObj ? matObj.nome || matObj.descricao : matSel?.selectedOptions?.[0]?.textContent || "";
    const quantidade = parseNumberBR($("#cot-item-qtd")?.value) || 1;
    const unidade = ($("#cot-item-unid")?.value || matObj?.unidade || "UN").trim();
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
      preco_unitario: valor_unitario,
      valor_total: Number((quantidade * valor_unitario).toFixed(4)),
      prazo,
      prazo_entrega: prazo || null
    });
    renderDraftCotacao();
    if ($("#cot-item-preco")) $("#cot-item-preco").value = "";
  });

  $("#btn-salvar-cotacao-manual")?.addEventListener("click", async () => {
    const processo = ($("#cot-man-processo")?.value || "").trim();
    const data_emissao = ($("#cot-man-data")?.value || "").trim();
    const fornNovo = ($("#cot-man-forn-novo")?.value || "").trim();
    const fornSelVal = $("#cot-man-forn-select")?.value || "";
    const fornSelText = fornSelVal ? $("#cot-man-forn-select")?.selectedOptions?.[0]?.textContent?.trim() : "";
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
            processo,
            fornecedor,
            data_emissao,
            data_cotacao: data_emissao,
            observacoes
          },
          permitir_duplicado: true,
          itens: state.cotacaoDraftItens.map((it) => ({
            ...it,
            fornecedor_id: fornSelVal ? Number(fornSelVal) : null
          }))
        })
      });

      state.cotacaoDraftItens = [];
      renderDraftCotacao();
      $("#form-cotacao-manual")?.reset();
      popularSelectsEstaticos();
      await carregarTudo();
      setFeedback("#cot-manual-feedback", "Cotação salva com sucesso!", "success");
      showToast("Cotação salva com sucesso!", "success");
    } catch (err) {
      setFeedback("#cot-manual-feedback", `Erro ao salvar cotação: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao salvar cotação: ${err.message}`, "error");
    }
  });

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

    const nomeAba = ($("#nome-aba-cotacao")?.value || "").trim();
    const processo = ($("#proc-import-cotacao")?.value || "").trim();
    const data_emissao = ($("#data-import-cotacao")?.value || "").trim();
    const fornecedor = ($("#forn-padrao-cotacao")?.value || "").trim() || "Fornecedor Planilha";
    const criarFaltantes = Boolean($("#criar-mat-faltantes")?.checked);

    try {
      setFeedback("#import-cot-feedback", "A ler arquivo e importar itens...", "info", true);
      const itensRaw = await lerArquivoCotacaoTabela(file, nomeAba);
      if (!itensRaw.length) {
        setFeedback("#import-cot-feedback", "Nenhum item válido encontrado no arquivo.", "error");
        return;
      }

      const itensPayload = itensRaw.map((it) => {
        const match = state.materiais.find(
          (m) => (m.nome || m.descricao || "").trim().toLowerCase() === it.descricao.trim().toLowerCase()
        );
        return {
          ...it,
          material_id: match ? Number(match.id) : null,
          criar_novo_material: !match && criarFaltantes
        };
      });

      const res = await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: {
            numero: processo,
            processo,
            fornecedor,
            data_emissao,
            data_cotacao: data_emissao,
            observacoes: `Importado de ${file.name}`
          },
          nome_arquivo: file.name,
          permitir_duplicado: true,
          itens: itensPayload
        })
      });

      setFeedback(
        "#import-cot-feedback",
        `Cotação importada com sucesso! <strong>${res.itens_importados ?? itensPayload.length}</strong> item(ns) · Total: <strong>${formatCurrency(res.valor_total || 0)}</strong>.`,
        "success"
      );
      await carregarTudo();
      showToast("Cotação importada com sucesso!", "success");
    } catch (err) {
      setFeedback("#import-cot-feedback", `Erro ao importar: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao importar: ${err.message}`, "error");
    }
  });

  $("#btn-cancelar-preview")?.addEventListener("click", () => {
    state.pdfPreview = null;
    $("#pdf-preview-panel")?.classList.add("hidden");
  });

  $("#btn-confirmar-preview")?.addEventListener("click", async () => {
    if (!state.pdfPreview) return;
    const rows = $$("#pdf-preview-rows tr");
    const criarFaltantes = Boolean($("#criar-mat-faltantes")?.checked);
    const itensSelecionados = [];

    rows.forEach((tr, idx) => {
      const incluir = tr.querySelector(".pdf-include")?.checked;
      if (!incluir) return;
      const baseItem = (state.pdfPreview.itens || [])[idx] || {};
      const tag = (tr.querySelector('[data-field="tag"]')?.value || baseItem.tag || "").trim();
      const descricao = (tr.querySelector('[data-field="descricao"]')?.value || baseItem.descricao || "").trim();
      const quantidade = parseNumberBR(tr.querySelector('[data-field="quantidade"]')?.value ?? baseItem.quantidade ?? 1) || 1;
      const unidade = (tr.querySelector('[data-field="unidade"]')?.value || baseItem.unidade || "UN").trim() || "UN";
      const valor_unitario = parseNumberBR(tr.querySelector('[data-field="valor_unitario"]')?.value ?? baseItem.valor_unitario ?? 0);
      const prazo_entrega = (tr.querySelector('[data-field="prazo_entrega"]')?.value || "").trim() || null;
      const fabricante = (tr.querySelector('[data-field="fabricante"]')?.value || baseItem.fabricante || "").trim() || null;

      if (!descricao) return;
      const valor_total = Number((quantidade * valor_unitario).toFixed(4));
      const match = state.materiais.find(
        (m) => (m.nome || m.descricao || "").trim().toLowerCase() === descricao.toLowerCase()
      );

      itensSelecionados.push({
        ...baseItem,
        tag: tag || null,
        descricao,
        quantidade,
        unidade,
        valor_unitario,
        preco_unitario: valor_unitario,
        valor_total: valor_total > 0 ? valor_total : Number(baseItem.valor_total || 0),
        prazo_entrega,
        fabricante,
        material_id: match ? Number(match.id) : baseItem.material_id || null,
        criar_novo_material: !match && !baseItem.material_id && criarFaltantes
      });
    });

    if (!itensSelecionados.length) {
      showToast("Marque ao menos um item com descrição para importar.", "error");
      return;
    }

    try {
      const numero = ($("#proc-import-cotacao")?.value || state.pdfPreview.cabecalho?.numero || "").trim();
      const data_emissao = ($("#data-import-cotacao")?.value || state.pdfPreview.cabecalho?.data_emissao || "").trim();
      const frete = state.pdfPreview.cabecalho?.frete || "";
      const fornecedor =
        ($("#forn-padrao-cotacao")?.value || state.pdfPreview.cabecalho?.fornecedor || "Fornecedor PDF").trim();

      const res = await apiRequest("/cotacoes/importar-json", {
        method: "POST",
        body: JSON.stringify({
          cabecalho: {
            numero,
            processo: numero,
            fornecedor,
            data_emissao,
            data_cotacao: data_emissao,
            frete,
            observacoes: `PDF conferido: ${state.pdfPreview.nome_arquivo || ""} · Frete: ${frete || "Não informado"}`
          },
          hash_arquivo: state.pdfPreview.hash_arquivo || null,
          nome_arquivo: state.pdfPreview.nome_arquivo || null,
          permitir_duplicado: true,
          itens: itensSelecionados
        })
      });

      state.pdfPreview = null;
      $("#pdf-preview-panel")?.classList.add("hidden");
      setFeedback(
        "#import-cot-feedback",
        `PDF importado com sucesso! <strong>${res.itens_importados ?? itensSelecionados.length}</strong> item(ns) gravados · Total: <strong>${formatCurrency(res.valor_total || 0)}</strong>.`,
        "success"
      );
      await carregarTudo();
      showToast("Itens do PDF importados com sucesso!", "success");
    } catch (err) {
      setFeedback("#import-cot-feedback", `Erro ao gravar itens do PDF: ${escapeHtml(err.message)}`, "error");
      showToast(`Erro ao gravar itens do PDF: ${err.message}`, "error");
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  popularSelectsEstaticos();
  bindNavegacao();
  bindAcoes();
  garantirPainelBackup();
  carregarTudo();
});