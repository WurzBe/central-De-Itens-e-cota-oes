const API_BASE = (() => {
  if (window.location.port === "8000") {
    return "/api";
  }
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
  pdfPreview: null
};

function $(sel, root = document) {
  return root.querySelector(sel);
}

function $$(sel, root = document) {
  return Array.from(root.querySelectorAll(sel));
}

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatCurrency(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return "R$ 0,00";
  return num.toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
}

function parseNumberBR(val) {
  if (typeof val === "number") return Number.isFinite(val) ? val : 0;
  if (!val) return 0;
  const limpo = String(val)
    .trim()
    .replace(/R\$\s*/gi, "")
    .replace(/\s+/g, "");
  if (!limpo) return 0;

  if (limpo.includes(",") && limpo.includes(".")) {
    const semMilhar = limpo.replace(/\./g, "").replace(",", ".");
    const n = Number(semMilhar);
    return Number.isFinite(n) ? n : 0;
  }
  if (limpo.includes(",")) {
    const n = Number(limpo.replace(",", "."));
    return Number.isFinite(n) ? n : 0;
  }
  const n = Number(limpo);
  return Number.isFinite(n) ? n : 0;
}

function setStatus(msg, type = "info") {
  const box = $("#status-banner") || $("#status-msg") || $(".status-banner");
  if (!box) {
    console.log(`[${type.toUpperCase()}] ${msg}`);
    return;
  }
  box.textContent = msg;
  box.dataset.type = type;
  box.classList.remove("hidden", "is-error", "is-success", "is-warning", "is-info");
  box.classList.add(`is-${type}`);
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
  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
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

async function carregarTudo() {
  try {
    setStatus("A carregar dados da Central de Cotações...", "info");
    const [mats, forns, cots] = await Promise.all([
      apiRequest("/materiais"),
      apiRequest("/fornecedores"),
      apiRequest("/cotacoes")
    ]);
    state.materiais = Array.isArray(mats) ? mats : (mats?.itens || []);
    state.fornecedores = Array.isArray(forns) ? forns : (forns?.itens || []);
    state.cotacoes = Array.isArray(cots) ? cots : (cots?.itens || []);

    renderMateriais();
    renderFornecedores();
    renderCotacoes();
    atualizarSelectsMateriais();
    setStatus("Dados carregados com sucesso.", "success");
  } catch (err) {
    setStatus(`Falha ao carregar dados: ${err.message}`, "error");
  }
}

function renderMateriais() {
  const tbody = $("#tbody-materiais") || $("#tabela-materiais tbody");
  if (!tbody) return;
  const filtro = ($("#filtro-materiais")?.value || "").trim().toLowerCase();

  const filtrados = filtro
    ? state.materiais.filter((m) =>
        `${m.codigo || ""} ${m.nome || m.descricao || ""} ${m.unidade || ""} ${m.especificacao || ""}`
          .toLowerCase()
          .includes(filtro)
      )
    : state.materiais;

  if (!filtrados.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">Nenhum material encontrado.</td></tr>`;
    return;
  }

  const frag = document.createDocumentFragment();
  for (const m of filtrados) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${escapeHtml(m.codigo || m.id || "-")}</td>
      <td>${escapeHtml(m.nome || m.descricao || "-")}</td>
      <td>${escapeHtml(m.unidade || "UN")}</td>
      <td>${escapeHtml(m.grupo_tecnico || m.grupo || "-")}</td>
      <td>${escapeHtml(m.especificacao || "-")}</td>
      <td><button type="button" class="btn-excluir-mat" data-id="${escapeHtml(m.id)}">Excluir</button></td>
    `;
    frag.appendChild(tr);
  }
  tbody.replaceChildren(frag);
}

function renderFornecedores() {
  const tbody = $("#tbody-fornecedores") || $("#tabela-fornecedores tbody");
  if (!tbody) return;
  const filtro = ($("#filtro-fornecedores")?.value || "").trim().toLowerCase();

  const filtrados = filtro
    ? state.fornecedores.filter((f) =>
        `${f.nome || ""} ${f.cnpj || ""} ${f.email || ""} ${f.telefone || ""}`
          .toLowerCase()
          .includes(filtro)
      )
    : state.fornecedores;

  if (!filtrados.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">Nenhum fornecedor encontrado.</td></tr>`;
    return;
  }

  const frag = document.createDocumentFragment();
  for (const f of filtrados) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${escapeHtml(f.nome || "-")}</td>
      <td>${escapeHtml(f.cnpj || "-")}</td>
      <td>${escapeHtml(f.email || "-")}</td>
      <td>${escapeHtml(f.telefone || "-")}</td>
      <td><button type="button" class="btn-excluir-forn" data-id="${escapeHtml(f.id)}">Excluir</button></td>
    `;
    frag.appendChild(tr);
  }
  tbody.replaceChildren(frag);
}

function renderCotacoes() {
  const tbody = $("#tbody-cotacoes") || $("#tabela-cotacoes tbody");
  if (!tbody) return;
  const filtro = ($("#filtro-cotacoes")?.value || "").trim().toLowerCase();

  const filtradas = filtro
    ? state.cotacoes.filter((c) =>
        `${c.numero || ""} ${c.fornecedor_nome || c.fornecedor || ""} ${c.status || ""} ${c.observacoes || ""}`
          .toLowerCase()
          .includes(filtro)
      )
    : state.cotacoes;

  if (!filtradas.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">Nenhuma cotação registada.</td></tr>`;
    return;
  }

  const frag = document.createDocumentFragment();
  for (const c of filtradas) {
    const total = c.valor_total ?? c.total ?? 0;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${escapeHtml(c.numero || `#${c.id}`)}</td>
      <td>${escapeHtml(c.fornecedor_nome || c.fornecedor || "-")}</td>
      <td>${escapeHtml(c.data_emissao || c.data || "-")}</td>
      <td>${escapeHtml(c.status || "Aberta")}</td>
      <td>${formatCurrency(total)}</td>
      <td>
        <button type="button" class="btn-ver-cotacao" data-id="${escapeHtml(c.id)}">Detalhes</button>
        <button type="button" class="btn-excluir-cotacao" data-id="${escapeHtml(c.id)}">Excluir</button>
      </td>
    `;
    frag.appendChild(tr);
  }
  tbody.replaceChildren(frag);
}

function atualizarSelectsMateriais() {
  const selects = $$("select.select-material-associado, #select-item-material");
  if (!selects.length) return;

  const optsHtml = [
    `<option value="">-- Selecionar material existente --</option>`,
    ...state.materiais.map((m) => {
      const label = `${m.codigo ? `[${m.codigo}] ` : ""}${m.nome || m.descricao || ""} (${m.unidade || "UN"})`;
      return `<option value="${escapeHtml(m.id)}">${escapeHtml(label)}</option>`;
    })
  ].join("");

  for (const sel of selects) {
    const atual = sel.value;
    sel.innerHTML = optsHtml;
    if (atual) sel.value = atual;
  }
}

function construirOpcoesMaterialHtml(selectedId = "") {
  const selStr = String(selectedId || "");
  const parts = [`<option value="">-- Sem vínculo --</option>`];
  for (const m of state.materiais) {
    const idStr = String(m.id);
    const label = `${m.codigo ? `[${m.codigo}] ` : ""}${m.nome || m.descricao || ""} (${m.unidade || "UN"})`;
    parts.push(
      `<option value="${escapeHtml(idStr)}" ${idStr === selStr ? "selected" : ""}>${escapeHtml(label)}</option>`
    );
  }
  return parts.join("");
}

function avaliarEstadoItemPreview(item) {
  const qtd = Number(item.quantidade) || 0;
  const vUnit = Number(item.valor_unitario) || 0;
  const vTotal = Number(item.valor_total) || 0;
  const bloqueadoTecnico = Boolean(item.bloqueio_tecnico || item.incompativel_grupo);
  const aprovado = Boolean(item.aprovado_revisado);
  const semValor = vTotal <= 0 && vUnit <= 0;
  const alerta = Boolean(item.alerta) || qtd <= 0 || semValor || (bloqueadoTecnico && !aprovado);

  return {
    qtd,
    vUnit,
    vTotal,
    bloqueadoTecnico,
    aprovado,
    semValor,
    alerta,
    bloqueiaConfirmacao: semValor || (bloqueadoTecnico && !aprovado)
  };
}

function atualizarResumoPreviewDom() {
  const preview = state.pdfPreview;
  if (!preview) return;

  const itens = Array.isArray(preview.itens) ? preview.itens : [];
  let totalEstimado = 0;
  let possuiBloqueio = false;
  let qtdAlertas = 0;

  for (const item of itens) {
    const st = avaliarEstadoItemPreview(item);
    totalEstimado += st.vTotal;
    if (st.bloqueiaConfirmacao) possuiBloqueio = true;
    if (st.alerta) qtdAlertas += 1;
  }

  preview.valor_total_estimado = totalEstimado;

  const totalEl = $("#pdf-total-estimado");
  if (totalEl) totalEl.textContent = formatCurrency(totalEstimado);

  const alertaEl = $("#pdf-contador-alertas");
  if (alertaEl) alertaEl.textContent = String(qtdAlertas);

  const chkDup = $("#chk-permitir-duplicado");
  const dupBloqueado = Boolean(preview.duplicada_existente) && !(chkDup && chkDup.checked);

  const btnConfirmar = $("#btn-confirmar-importacao-pdf");
  if (btnConfirmar) {
    btnConfirmar.disabled = itens.length === 0 || possuiBloqueio || dupBloqueado;
    btnConfirmar.title = dupBloqueado
      ? "Cotação possivelmente duplicada. Marque 'Permitir duplicado' para prosseguir."
      : possuiBloqueio
        ? "Existem itens sem valor ou com bloqueio técnico não revisto."
        : "";
  }
}

function sincronizarLinhaPreviewDom(index) {
  const preview = state.pdfPreview;
  if (!preview || !Array.isArray(preview.itens)) return;
  const item = preview.itens[index];
  if (!item) return;

  const st = avaliarEstadoItemPreview(item);
  const tr = $(`#tbody-pdf-preview tr[data-index="${index}"]`);
  if (tr) {
    const inpTotal = $(".inp-item-vtotal", tr);
    if (inpTotal && document.activeElement !== inpTotal) {
      inpTotal.value = st.vTotal.toFixed(2);
    }
    const cellTotalFmt = $(".cell-vtotal-fmt", tr);
    if (cellTotalFmt) {
      cellTotalFmt.textContent = formatCurrency(st.vTotal);
    }
    tr.classList.toggle("row-alerta", st.alerta);
    tr.classList.toggle("row-bloqueio", st.bloqueiaConfirmacao);

    const badge = $(".badge-status-item", tr);
    if (badge) {
      if (st.bloqueadoTecnico && !st.aprovado) {
        badge.textContent = "Bloqueio Técnico";
        badge.className = "badge-status-item badge-erro";
      } else if (st.semValor) {
        badge.textContent = "Sem Valor";
        badge.className = "badge-status-item badge-alerta";
      } else if (st.alerta) {
        badge.textContent = "Rever";
        badge.className = "badge-status-item badge-alerta";
      } else {
        badge.textContent = "OK";
        badge.className = "badge-status-item badge-ok";
      }
    }
  }

  atualizarResumoPreviewDom();
}

function recalcularTotaisPreview(indexAlterado = null) {
  const preview = state.pdfPreview;
  if (!preview || !Array.isArray(preview.itens)) return;

  preview.itens.forEach((item, idx) => {
    const qtd = parseNumberBR(item.quantidade);
    const vUnit = parseNumberBR(item.valor_unitario);
    item.quantidade = qtd;
    item.valor_unitario = vUnit;

    if (indexAlterado === null || indexAlterado === idx) {
      if (qtd > 0 && vUnit > 0) {
        item.valor_total = Number((qtd * vUnit).toFixed(4));
      } else {
        item.valor_total = parseNumberBR(item.valor_total);
      }
    }
  });

  if (indexAlterado !== null) {
    sincronizarLinhaPreviewDom(indexAlterado);
  } else {
    atualizarResumoPreviewDom();
  }
}

function renderPdfPreview() {
  const container = $("#pdf-preview-container") || $("#secao-pdf-preview");
  const tbody = $("#tbody-pdf-preview");
  const preview = state.pdfPreview;

  if (!container) return;
  if (!preview) {
    container.classList.add("hidden");
    if (tbody) tbody.innerHTML = "";
    return;
  }

  container.classList.remove("hidden");

  const cab = preview.cabecalho || {};
  if ($("#pdf-fornecedor")) $("#pdf-fornecedor").value = cab.fornecedor || preview.fornecedor || "";
  if ($("#pdf-numero")) $("#pdf-numero").value = cab.numero || preview.numero || "";
  if ($("#pdf-data")) $("#pdf-data").value = cab.data_emissao || cab.data || "";
  if ($("#pdf-obs")) $("#pdf-obs").value = cab.observacoes || "";

  const dupBox = $("#pdf-duplicado-box");
  const chkDup = $("#chk-permitir-duplicado");
  if (dupBox) {
    if (preview.duplicada_existente) {
      dupBox.classList.remove("hidden");
      const infoDup = $("#pdf-duplicado-info");
      if (infoDup) {
        infoDup.textContent =
          preview.duplicada_mensagem ||
          "Foi encontrada uma cotação semelhante já registada no sistema.";
      }
    } else {
      dupBox.classList.add("hidden");
    }
  }
  if (chkDup && !preview.duplicada_existente) {
    chkDup.checked = false;
  }

  if (!tbody) {
    atualizarResumoPreviewDom();
    return;
  }

  const itens = Array.isArray(preview.itens) ? preview.itens : [];
  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="12" class="empty-cell">Nenhum item extraído do PDF.</td></tr>`;
    atualizarResumoPreviewDom();
    return;
  }

  const frag = document.createDocumentFragment();
  itens.forEach((item, idx) => {
    const st = avaliarEstadoItemPreview(item);
    const tr = document.createElement("tr");
    tr.dataset.index = String(idx);
    if (st.alerta) tr.classList.add("row-alerta");
    if (st.bloqueiaConfirmacao) tr.classList.add("row-bloqueio");

    tr.innerHTML = `
      <td>${idx + 1}</td>
      <td><input type="text" class="inp-item-desc" value="${escapeHtml(item.descricao || "")}" /></td>
      <td><input type="text" class="inp-item-fab" value="${escapeHtml(item.fabricante || "")}" /></td>
      <td><input type="text" class="inp-item-mod" value="${escapeHtml(item.modelo || "")}" /></td>
      <td><input type="text" class="inp-item-tag" value="${escapeHtml(item.tag || "")}" /></td>
      <td><input type="text" class="inp-item-dn" value="${escapeHtml(item.dn || "")}" /></td>
      <td><input type="text" class="inp-item-pn" value="${escapeHtml(item.pn || "")}" /></td>
      <td><input type="number" step="any" class="inp-item-qtd" value="${escapeHtml(st.qtd)}" /></td>
      <td><input type="text" class="inp-item-unid" value="${escapeHtml(item.unidade || "UN")}" /></td>
      <td><input type="number" step="0.01" class="inp-item-vunit" value="${escapeHtml(st.vUnit)}" /></td>
      <td>
        <input type="number" step="0.01" class="inp-item-vtotal" value="${escapeHtml(st.vTotal.toFixed(2))}" />
        <span class="cell-vtotal-fmt">${formatCurrency(st.vTotal)}</span>
      </td>
      <td>
        <select class="sel-item-material">${construirOpcoesMaterialHtml(item.material_id)}</select>
        <label class="lbl-criar-novo">
          <input type="checkbox" class="chk-criar-novo" ${item.criar_novo_material ? "checked" : ""} />
          Criar novo
        </label>
        <label class="lbl-aprovado-revisado">
          <input type="checkbox" class="chk-aprovado-revisado" ${item.aprovado_revisado ? "checked" : ""} />
          Aprovado/Revisto
        </label>
        <span class="badge-status-item ${st.bloqueadoTecnico && !st.aprovado ? "badge-erro" : st.alerta ? "badge-alerta" : "badge-ok"}">
          ${st.bloqueadoTecnico && !st.aprovado ? "Bloqueio Técnico" : st.alerta ? "Rever" : "OK"}
        </span>
      </td>
    `;
    frag.appendChild(tr);
  });

  tbody.replaceChildren(frag);
  atualizarResumoPreviewDom();
}

function bindPreviewEvents() {
  const tbody = $("#tbody-pdf-preview");
  if (tbody) {
    tbody.addEventListener("input", (ev) => {
      const target = ev.target;
      const tr = target.closest("tr[data-index]");
      if (!tr || !state.pdfPreview) return;
      const idx = Number(tr.dataset.index);
      const item = state.pdfPreview.itens[idx];
      if (!item) return;

      if (target.classList.contains("inp-item-desc")) {
        item.descricao = target.value;
      } else if (target.classList.contains("inp-item-fab")) {
        item.fabricante = target.value;
      } else if (target.classList.contains("inp-item-mod")) {
        item.modelo = target.value;
      } else if (target.classList.contains("inp-item-tag")) {
        item.tag = target.value;
      } else if (target.classList.contains("inp-item-dn")) {
        item.dn = target.value;
      } else if (target.classList.contains("inp-item-pn")) {
        item.pn = target.value;
      } else if (target.classList.contains("inp-item-unid")) {
        item.unidade = target.value.trim().toUpperCase() || "UN";
      } else if (target.classList.contains("inp-item-qtd")) {
        item.quantidade = parseNumberBR(target.value);
        recalcularTotaisPreview(idx);
      } else if (target.classList.contains("inp-item-vunit")) {
        item.valor_unitario = parseNumberBR(target.value);
        recalcularTotaisPreview(idx);
      } else if (target.classList.contains("inp-item-vtotal")) {
        item.valor_total = parseNumberBR(target.value);
        sincronizarLinhaPreviewDom(idx);
      }
    });

    tbody.addEventListener("change", (ev) => {
      const target = ev.target;
      const tr = target.closest("tr[data-index]");
      if (!tr || !state.pdfPreview) return;
      const idx = Number(tr.dataset.index);
      const item = state.pdfPreview.itens[idx];
      if (!item) return;

      if (target.classList.contains("sel-item-material")) {
        item.material_id = target.value || null;
        if (target.value) {
          item.criar_novo_material = false;
          const chkNovo = $(".chk-criar-novo", tr);
          if (chkNovo) chkNovo.checked = false;
        }
        sincronizarLinhaPreviewDom(idx);
      } else if (target.classList.contains("chk-criar-novo")) {
        item.criar_novo_material = target.checked;
        if (target.checked) {
          item.material_id = null;
          const selMat = $(".sel-item-material", tr);
          if (selMat) selMat.value = "";
        }
        sincronizarLinhaPreviewDom(idx);
      } else if (target.classList.contains("chk-aprovado-revisado")) {
        item.aprovado_revisado = target.checked;
        sincronizarLinhaPreviewDom(idx);
      }
    });
  }

  const chkDup = $("#chk-permitir-duplicado");
  if (chkDup) {
    chkDup.addEventListener("change", () => atualizarResumoPreviewDom());
  }

  const btnConfirmar = $("#btn-confirmar-importacao-pdf");
  if (btnConfirmar) {
    btnConfirmar.addEventListener("click", confirmarImportacaoPdf);
  }
}

async function enviarPdfPreview(file) {
  if (!file) {
    setStatus("Selecione um ficheiro PDF antes de enviar.", "warning");
    return;
  }

  try {
    setStatus("A processar PDF e a extrair itens...", "info");
    const formData = new FormData();
    formData.append("file", file);

    const res = await apiRequest("/cotacoes/pdf/preview", {
      method: "POST",
      body: formData
    });

    state.pdfPreview = {
      ...res,
      itens: Array.isArray(res?.itens) ? res.itens : []
    };
    recalcularTotaisPreview(null);
    renderPdfPreview();
    setStatus("Pré-visualização gerada. Reveja os itens antes de confirmar.", "success");
  } catch (err) {
    setStatus(`Erro ao ler PDF: ${err.message}`, "error");
  }
}

async function confirmarImportacaoPdf() {
  const preview = state.pdfPreview;
  if (!preview) return;

  const chkDup = $("#chk-permitir-duplicado");
  const permitirDuplicado = Boolean(chkDup && chkDup.checked);

  if (preview.duplicada_existente && !permitirDuplicado) {
    setStatus("Cotação possivelmente duplicada. Marque 'Permitir duplicado' para importar.", "warning");
    atualizarResumoPreviewDom();
    return;
  }

  for (const item of preview.itens || []) {
    const st = avaliarEstadoItemPreview(item);
    if (st.bloqueiaConfirmacao) {
      setStatus("Corrija itens sem valor ou marque 'Aprovado/Revisto' nos bloqueios técnicos.", "warning");
      return;
    }
  }

  const payload = {
    cabecalho: {
      fornecedor: ($("#pdf-fornecedor")?.value || "").trim(),
      numero: ($("#pdf-numero")?.value || "").trim(),
      data_emissao: ($("#pdf-data")?.value || "").trim(),
      observacoes: ($("#pdf-obs")?.value || "").trim()
    },
    hash_arquivo: preview.hash_arquivo || preview.sha256 || null,
    nome_arquivo: preview.nome_arquivo || null,
    permitir_duplicado: permitirDuplicado,
    itens: preview.itens
  };

  try {
    setStatus("A importar cotação...", "info");
    await apiRequest("/cotacoes/importar-json", {
      method: "POST",
      body: JSON.stringify(payload)
    });

    state.pdfPreview = null;
    renderPdfPreview();
    await carregarTudo();
    setStatus("Cotação importada com sucesso!", "success");
  } catch (err) {
    if (err.status === 409) {
      if (state.pdfPreview) {
        state.pdfPreview.duplicada_existente = true;
        state.pdfPreview.duplicada_mensagem = err.message;
        renderPdfPreview();
      }
      setStatus(`Possível duplicidade: ${err.message}`, "warning");
      return;
    }
    setStatus(`Erro ao confirmar importação: ${err.message}`, "error");
  }
}

function debounce(fn, delay = 150) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  };
}

function bindNavegacaoAbas() {
  const gatilhos = Array.from(
    document.querySelectorAll(
      "nav a, nav button, aside a, aside button, [data-tab], [data-section], [data-target], .tab-btn, .nav-item, .menu-item"
    )
  );

  const paineis = Array.from(
    document.querySelectorAll("[data-tab-content], [data-panel], .tab-panel, .tab-content, .page-section, section[id]")
  );

  function ativarAlvo(alvoId, gatilhoClicado) {
    if (!alvoId && !gatilhoClicado) return;

    if (gatilhoClicado) {
      const grupo = gatilhoClicado.closest("nav, aside, .tabs, .tab-list, .nav-tabs, .sub-tabs") || document;
      grupo.querySelectorAll("a, button, [data-tab], [data-section], [data-target]").forEach((el) => {
        el.classList.remove("active", "is-active", "selected", "current");
      });
      gatilhoClicado.classList.add("active", "is-active");
    }

    if (alvoId) {
      const limpo = alvoId.replace(/^#/, "");
      const alvoEl =
        document.getElementById(limpo) ||
        document.querySelector(`[data-panel="${limpo}"], [data-tab-content="${limpo}"]`);

      if (alvoEl) {
        const contentores = paineis.length ? paineis : Array.from(alvoEl.parentElement?.children || []);
        contentores.forEach((p) => {
          if (p === alvoEl || p.contains(alvoEl)) {
            p.classList.remove("hidden", "d-none");
            p.style.display = "";
          } else if (p.matches("[data-tab-content], [data-panel], .tab-panel, .tab-content, .page-section")) {
            p.classList.add("hidden");
            p.style.display = "none";
          }
        });
      }
    }
  }

  document.addEventListener("click", (e) => {
    const el = e.target.closest(
      "nav a, nav button, aside a, aside button, [data-tab], [data-section], [data-target], .tab-btn, .nav-item, .menu-item"
    );
    if (!el) return;

    const href = el.getAttribute("href") || "";
    if (href.startsWith("#") && href.length > 1) {
      e.preventDefault();
      ativarAlvo(href.slice(1), el);
      return;
    }

    const alvo = el.dataset.tab || el.dataset.section || el.dataset.target || el.getAttribute("aria-controls");
    if (alvo) {
      if (el.tagName === "A") e.preventDefault();
      ativarAlvo(alvo, el);
    }
  });

  if (gatilhos.length && paineis.length) {
    const primeiroAtivo = gatilhos.find((g) => g.classList.contains("active") || g.classList.contains("is-active"));
    if (primeiroAtivo) {
      const alvoInicial = primeiroAtivo.dataset.tab || primeiroAtivo.dataset.section || primeiroAtivo.dataset.target;
      if (alvoInicial) ativarAlvo(alvoInicial, primeiroAtivo);
    }
  }
}

function bindCadastros() {
  const formMat = $("#form-material");
  if (formMat) {
    formMat.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(formMat);
      const body = Object.fromEntries(fd.entries());
      try {
        await apiRequest("/materiais", { method: "POST", body: JSON.stringify(body) });
        formMat.reset();
        await carregarTudo();
        setStatus("Material registado.", "success");
      } catch (err) {
        setStatus(`Erro ao registar material: ${err.message}`, "error");
      }
    });
  }

  const formForn = $("#form-fornecedor");
  if (formForn) {
    formForn.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(formForn);
      const body = Object.fromEntries(fd.entries());
      try {
        await apiRequest("/fornecedores", { method: "POST", body: JSON.stringify(body) });
        formForn.reset();
        await carregarTudo();
        setStatus("Fornecedor registado.", "success");
      } catch (err) {
        setStatus(`Erro ao registar fornecedor: ${err.message}`, "error");
      }
    });
  }

  const inputPdf = $("#input-pdf-cotacao") || $('input[type="file"][accept*="pdf"]');
  if (inputPdf) {
    inputPdf.addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (file) enviarPdfPreview(file);
    });
  }

  const btnEnviarPdf = $("#btn-enviar-pdf");
  if (btnEnviarPdf && inputPdf) {
    btnEnviarPdf.addEventListener("click", () => {
      const file = inputPdf.files?.[0];
      enviarPdfPreview(file);
    });
  }

  const filtroMat = $("#filtro-materiais");
  if (filtroMat) filtroMat.addEventListener("input", debounce(renderMateriais, 120));

  const filtroForn = $("#filtro-fornecedores");
  if (filtroForn) filtroForn.addEventListener("input", debounce(renderFornecedores, 120));

  const filtroCot = $("#filtro-cotacoes");
  if (filtroCot) filtroCot.addEventListener("input", debounce(renderCotacoes, 120));

  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const id = btn.dataset.id;
    if (!id) return;

    try {
      if (btn.classList.contains("btn-excluir-mat")) {
        await apiRequest(`/materiais/${id}`, { method: "DELETE" });
        await carregarTudo();
        setStatus("Material excluído.", "success");
      } else if (btn.classList.contains("btn-excluir-forn")) {
        await apiRequest(`/fornecedores/${id}`, { method: "DELETE" });
        await carregarTudo();
        setStatus("Fornecedor excluído.", "success");
      } else if (btn.classList.contains("btn-excluir-cotacao")) {
        await apiRequest(`/cotacoes/${id}`, { method: "DELETE" });
        await carregarTudo();
        setStatus("Cotação excluída.", "success");
      }
    } catch (err) {
      setStatus(`Erro na operação: ${err.message}`, "error");
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindNavegacaoAbas();
  bindPreviewEvents();
  bindCadastros();
  carregarTudo();
});