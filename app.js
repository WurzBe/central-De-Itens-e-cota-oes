(() => {
  "use strict";

  const API_URL =
    window.API_URL ||
    (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost"
      ? "http://127.0.0.1:8000/api"
      : "/api");

  const state = {
    materiais: [],
    fornecedores: [],
    cotacoes: [],
    pdfPreview: null, // guarda o payload atual da prévia
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function formatBRL(valor) {
    const num = Number(valor || 0);
    return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function notify(msg, tipo = "info") {
    const box = $("#toast-box") || $("#alert-box");
    if (box) {
      box.textContent = msg;
      box.dataset.type = tipo;
      box.classList.remove("hidden");
    }
    if (tipo === "error") {
      console.error("[Central de Cotações]", msg);
    } else {
      console.log("[Central de Cotações]", msg);
    }
  }

  async function apiFetch(path, options = {}) {
    const resp = await fetch(`${API_URL}${path}`, options);
    let data = null;
    const ct = resp.headers.get("content-type") || "";
    if (ct.includes("application/json")) {
      data = await resp.json();
    } else {
      data = { detail: await resp.text() };
    }
    if (!resp.ok) {
      throw new Error(data?.detail || `Erro HTTP ${resp.status}`);
    }
    return data;
  }

  // ==========================================================================
  // CARREGAMENTO DE DADOS BASE
  // ==========================================================================

  async function carregarDadosIniciais() {
    try {
      const [mats, forns, cots] = await Promise.all([
        apiFetch("/materiais").catch(() => []),
        apiFetch("/fornecedores").catch(() => []),
        apiFetch("/cotacoes").catch(() => []),
      ]);
      state.materiais = Array.isArray(mats) ? mats : [];
      state.fornecedores = Array.isArray(forns) ? forns : [];
      state.cotacoes = Array.isArray(cots) ? cots : [];
      renderCotacoesLista();
      preencherSelectFornecedores();
    } catch (err) {
      notify(`Falha ao carregar dados iniciais: ${err.message}`, "error");
    }
  }

  function preencherSelectFornecedores() {
    const sel = $("#pdf-fornecedor-select");
    if (!sel) return;
    const atual = sel.value;
    sel.innerHTML = `<option value="">-- Selecione ou informe o nome --</option>`;
    for (const f of state.fornecedores) {
      const opt = document.createElement("option");
      opt.value = String(f.id);
      opt.textContent = f.nome;
      sel.appendChild(opt);
    }
    if (atual) sel.value = atual;
  }

  // ==========================================================================
  // PRÉVIA INTERATIVA E SEGURA DE PDF
  // ==========================================================================

  async function handlePdfUpload(file) {
    if (!file) return;
    notify(`Extraindo e analisando "${file.name}" (texto + OCR se necessário)...`, "info");

    const formData = new FormData();
    formData.append("file", file);

    const base64 = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        const idx = res.indexOf(",");
        resolve(idx >= 0 ? res.slice(idx + 1) : res);
      };
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });

    try {
      const preview = await apiFetch("/cotacoes/pdf/preview", {
        method: "POST",
        body: formData,
      });

      const cab = preview.cabecalho || {};
      const itens = (preview.itens || []).map((it, i) => ({
        ...it,
        item_seq: it.item_seq || i + 1,
        material_id: it.match_material_id ?? null,
        criar_material: it.acao_sugerida === "CRIAR_NOVO_MATERIAL" && !it.match_bloqueado_motivo,
        confirmado_revisao: it.confianca === "ALTA" && !it.match_bloqueado_motivo,
      }));

      state.pdfPreview = {
        arquivo_nome: preview.arquivo_nome || file.name,
        arquivo_base64: base64,
        sha256: preview.sha256 || "",
        duplicada_existente: preview.duplicada_existente || null,
        permitir_duplicado: false,
        metodo_extracao: preview.metodo_extracao || "",
        ocr_usado: Boolean(preview.ocr_usado),
        numero_proposta: cab.numero_proposta || "",
        fornecedor_id: "",
        fornecedor_nome: cab.fornecedor_nome || "",
        data_cotacao: cab.data_cotacao || new Date().toISOString().slice(0, 10),
        validade: cab.validade || "",
        condicao_pagamento: cab.condicao_pagamento || "",
        prazo_entrega: cab.prazo_entrega || "",
        frete: cab.frete || "",
        impostos: cab.impostos || "",
        observacoes: cab.observacoes || "",
        texto_extraido: preview.texto_extraido || "",
        itens,
      };

      renderPdfPreview();
      notify(
        `Prévia gerada (${state.pdfPreview.metodo_extracao || "pdf"}) com ${itens.length} item(ns). Revise antes de confirmar.`,
        "info"
      );
    } catch (err) {
      notify(`Erro ao ler PDF: ${err.message}`, "error");
    }
  }

  function recalcularTotaisPreview() {
    if (!state.pdfPreview) return;
    for (const item of state.pdfPreview.itens) {
      const qtd = Number(item.quantidade || 0);
      const vUnit = Number(item.valor_unitario || 0);
      if (qtd > 0 && vUnit > 0) {
        item.valor_total = Number((qtd * vUnit).toFixed(2));
      }
    }
  }

  function renderPdfPreview() {
    const panel = $("#pdf-preview-panel");
    if (!panel) return;

    const p = state.pdfPreview;
    if (!p) {
      panel.innerHTML = `<p class="muted">Nenhum PDF carregado para pré-visualização.</p>`;
      return;
    }

    const totalGeral = p.itens.reduce((acc, it) => acc + Number(it.valor_total || 0), 0);
    const temPendenciaGrave = p.itens.some((it) => {
      const semValor = Number(it.valor_total || 0) <= 0 && Number(it.valor_unitario || 0) <= 0;
      const bloqueado = Boolean(it.match_bloqueado_motivo);
      return (semValor || bloqueado || (it.alertas && it.alertas.length > 0)) && !it.confirmado_revisao;
    });

    const dupBanner = p.duplicada_existente
      ? `
        <div class="alert-box alert-warn" style="padding:10px;border:1px solid #d97706;background:#fffbeb;margin-bottom:12px;">
          <strong>Atenção — Possível duplicidade:</strong> Este arquivo já consta na cotação #${escapeHtml(p.duplicada_existente.id)}
          (${escapeHtml(p.duplicada_existente.fornecedor_nome || "Sem fornecedor")}).
          <label style="display:block;margin-top:6px;">
            <input type="checkbox" id="pdf-permitir-duplicado" ${p.permitir_duplicado ? "checked" : ""} />
            Confirmar importação mesmo assim (evitar duplicidade acidental)
          </label>
        </div>
      `
      : "";

    const linhasHtml = p.itens
      .map((item, idx) => {
        const alertas = Array.isArray(item.alertas) ? item.alertas : [];
        const badgeClass =
          item.confianca === "ALTA" ? "badge-ok" : item.confianca === "MEDIA" ? "badge-warn" : "badge-err";

        const opcoesMaterial = [
          `<option value="" ${!item.material_id ? "selected" : ""}>-- Não vincular / Novo --</option>`,
          ...state.materiais.map(
            (m) =>
              `<option value="${m.id}" ${String(item.material_id) === String(m.id) ? "selected" : ""}>#${m.id} - ${escapeHtml(m.descricao)}</option>`
          ),
        ].join("");

        return `
          <tr data-idx="${idx}" class="pdf-item-row">
            <td>${item.item_seq}</td>
            <td>
              <input type="text" class="inp-item-desc" data-idx="${idx}" value="${escapeHtml(item.descricao)}" style="min-width:240px;" />
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;font-size:12px;">
                <input type="text" class="inp-item-fab" data-idx="${idx}" placeholder="Fabricante" value="${escapeHtml(item.fabricante || "")}" style="width:105px;" />
                <input type="text" class="inp-item-mod" data-idx="${idx}" placeholder="Modelo" value="${escapeHtml(item.modelo || "")}" style="width:115px;" />
                <input type="text" class="inp-item-tag" data-idx="${idx}" placeholder="TAG" value="${escapeHtml(item.tag || "")}" style="width:80px;" />
                <input type="text" class="inp-item-dn" data-idx="${idx}" placeholder="DN" value="${escapeHtml(item.dn || "")}" style="width:75px;" />
                <input type="text" class="inp-item-pn" data-idx="${idx}" placeholder="PN" value="${escapeHtml(item.pn || "")}" style="width:75px;" />
              </div>
              ${
                alertas.length
                  ? `<ul style="margin:6px 0 0 16px;padding:0;color:#b45309;font-size:12px;">${alertas
                      .map((a) => `<li>${escapeHtml(a)}</li>`)
                      .join("")}</ul>`
                  : ""
              }
            </td>
            <td><input type="number" step="0.01" class="inp-item-qtd" data-idx="${idx}" value="${item.quantidade}" style="width:75px;" /></td>
            <td><input type="text" class="inp-item-un" data-idx="${idx}" value="${escapeHtml(item.unidade || "UN")}" style="width:55px;" /></td>
            <td><input type="number" step="0.01" class="inp-item-vunit" data-idx="${idx}" value="${item.valor_unitario}" style="width:105px;" /></td>
            <td><input type="number" step="0.01" class="inp-item-vtot" data-idx="${idx}" value="${item.valor_total}" style="width:115px;" /></td>
            <td>
              <select class="sel-item-mat" data-idx="${idx}" style="max-width:210px;">${opcoesMaterial}</select>
              <label style="display:block;font-size:12px;margin-top:4px;">
                <input type="checkbox" class="chk-item-criar-mat" data-idx="${idx}" ${item.criar_material ? "checked" : ""} />
                Criar material no catálogo
              </label>
            </td>
            <td>
              <span class="badge ${badgeClass}">${escapeHtml(item.confianca || "MEDIA")}</span>
              <label style="display:block;font-size:12px;margin-top:6px;">
                <input type="checkbox" class="chk-item-ok" data-idx="${idx}" ${item.confirmado_revisao ? "checked" : ""} />
                Aprovado/Revisado
              </label>
            </td>
          </tr>
        `;
      })
      .join("");

    panel.innerHTML = `
      <div class="pdf-preview-box">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
          <div>
            <strong>Arquivo:</strong> ${escapeHtml(p.arquivo_nome)}
            <span style="margin-left:10px;font-size:12px;opacity:0.8;">
              Extração: ${escapeHtml(p.metodo_extracao)} ${p.ocr_usado ? "(OCR ativo)" : ""}
            </span>
          </div>
          <div><strong>Total estimado:</strong> <span id="pdf-total-estimado">${formatBRL(totalGeral)}</span></div>
        </div>

        ${dupBanner}

        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px;margin-bottom:12px;">
          <label>Nº Proposta
            <input type="text" id="pdf-num-proposta" value="${escapeHtml(p.numero_proposta)}" />
          </label>
          <label>Fornecedor (cadastrado)
            <select id="pdf-fornecedor-select"></select>
          </label>
          <label>Fornecedor (nome)
            <input type="text" id="pdf-fornecedor-nome" value="${escapeHtml(p.fornecedor_nome)}" />
          </label>
          <label>Data Cotação
            <input type="date" id="pdf-data-cotacao" value="${escapeHtml(p.data_cotacao)}" />
          </label>
          <label>Frete
            <input type="text" id="pdf-frete" value="${escapeHtml(p.frete)}" placeholder="CIF / FOB" />
          </label>
          <label>Impostos
            <input type="text" id="pdf-impostos" value="${escapeHtml(p.impostos)}" placeholder="ICMS / IPI" />
          </label>
          <label>Prazo Entrega
            <input type="text" id="pdf-prazo-entrega" value="${escapeHtml(p.prazo_entrega)}" />
          </label>
          <label>Pagamento
            <input type="text" id="pdf-cond-pagamento" value="${escapeHtml(p.condicao_pagamento)}" />
          </label>
        </div>

        <div style="overflow-x:auto;">
          <table class="data-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Descrição & Especificações</th>
                <th>Qtd</th>
                <th>Un</th>
                <th>Vl. Unit.</th>
                <th>Vl. Total</th>
                <th>Catálogo</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>${linhasHtml}</tbody>
          </table>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:12px;gap:10px;flex-wrap:wrap;">
          <span id="pdf-status-trava" style="font-size:13px;color:${temPendenciaGrave ? "#b45309" : "#15803d"};">
            ${
              temPendenciaGrave
                ? "Existem itens com alerta, valor zerado ou bloqueio técnico sem marcação de 'Aprovado/Revisado'."
                : "Todos os itens estão revisados e prontos para confirmar."
            }
          </span>
          <div style="display:flex;gap:8px;">
            <button type="button" id="btn-cancelar-pdf-preview">Cancelar</button>
            <button type="button" id="btn-confirmar-importacao-pdf" ${temPendenciaGrave ? "disabled" : ""}>
              Confirmar e Importar Cotação
            </button>
          </div>
        </div>
      </div>
    `;

    preencherSelectFornecedores();
    if (p.fornecedor_id && $("#pdf-fornecedor-select")) {
      $("#pdf-fornecedor-select").value = String(p.fornecedor_id);
    }

    bindPdfPreviewEvents();
  }

  function bindPdfPreviewEvents() {
    const p = state.pdfPreview;
    if (!p) return;

    const bindVal = (sel, fn) => {
      const el = $(sel);
      if (el) el.addEventListener("input", fn);
      if (el && el.tagName === "SELECT") el.addEventListener("change", fn);
    };

    bindVal("#pdf-num-proposta", (e) => (p.numero_proposta = e.target.value));
    bindVal("#pdf-fornecedor-nome", (e) => (p.fornecedor_nome = e.target.value));
    bindVal("#pdf-data-cotacao", (e) => (p.data_cotacao = e.target.value));
    bindVal("#pdf-frete", (e) => (p.frete = e.target.value));
    bindVal("#pdf-impostos", (e) => (p.impostos = e.target.value));
    bindVal("#pdf-prazo-entrega", (e) => (p.prazo_entrega = e.target.value));
    bindVal("#pdf-cond-pagamento", (e) => (p.condicao_pagamento = e.target.value));

    const selForn = $("#pdf-fornecedor-select");
    if (selForn) {
      selForn.addEventListener("change", (e) => {
        p.fornecedor_id = e.target.value ? Number(e.target.value) : null;
        const found = state.fornecedores.find((f) => String(f.id) === String(e.target.value));
        if (found) {
          p.fornecedor_nome = found.nome;
          const inpNome = $("#pdf-fornecedor-nome");
          if (inpNome) inpNome.value = found.nome;
        }
      });
    }

    const chkDup = $("#pdf-permitir-duplicado");
    if (chkDup) {
      chkDup.addEventListener("change", (e) => {
        p.permitir_duplicado = Boolean(e.target.checked);
      });
    }

    $$(".inp-item-desc").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].descricao = e.target.value;
      });
    });
    $$(".inp-item-fab").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].fabricante = e.target.value;
      });
    });
    $$(".inp-item-mod").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].modelo = e.target.value;
      });
    });
    $$(".inp-item-tag").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].tag = e.target.value;
      });
    });
    $$(".inp-item-dn").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].dn = e.target.value;
      });
    });
    $$(".inp-item-pn").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].pn = e.target.value;
      });
    });

    $$(".inp-item-qtd").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].quantidade = Number(e.target.value || 0);
        recalcularTotaisPreview();
        renderPdfPreview();
      });
    });

    $$(".inp-item-vunit").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].valor_unitario = Number(e.target.value || 0);
        recalcularTotaisPreview();
        renderPdfPreview();
      });
    });

    $$(".inp-item-vtot").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].valor_total = Number(e.target.value || 0);
        const totSpan = $("#pdf-total-estimado");
        if (totSpan) {
          const soma = p.itens.reduce((acc, it) => acc + Number(it.valor_total || 0), 0);
          totSpan.textContent = formatBRL(soma);
        }
      });
    });

    $$(".inp-item-un").forEach((el) => {
      el.addEventListener("input", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].unidade = (e.target.value || "UN").toUpperCase();
      });
    });

    $$(".sel-item-mat").forEach((el) => {
      el.addEventListener("change", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].material_id = e.target.value ? Number(e.target.value) : null;
        if (p.itens[idx].material_id) {
          p.itens[idx].criar_material = false;
        }
        renderPdfPreview();
      });
    });

    $$(".chk-item-criar-mat").forEach((el) => {
      el.addEventListener("change", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].criar_material = Boolean(e.target.checked);
        if (p.itens[idx].criar_material) {
          p.itens[idx].material_id = null;
        }
        renderPdfPreview();
      });
    });

    $$(".chk-item-ok").forEach((el) => {
      el.addEventListener("change", (e) => {
        const idx = Number(e.target.dataset.idx);
        p.itens[idx].confirmado_revisao = Boolean(e.target.checked);
        renderPdfPreview();
      });
    });

    const btnCancel = $("#btn-cancelar-pdf-preview");
    if (btnCancel) {
      btnCancel.addEventListener("click", () => {
        state.pdfPreview = null;
        renderPdfPreview();
      });
    }

    const btnConfirm = $("#btn-confirmar-importacao-pdf");
    if (btnConfirm) {
      btnConfirm.addEventListener("click", confirmarImportacaoPdf);
    }
  }

  async function confirmarImportacaoPdf() {
    const p = state.pdfPreview;
    if (!p) return;

    try {
      const payload = {
        numero_proposta: p.numero_proposta,
        fornecedor_id: p.fornecedor_id || null,
        fornecedor_nome: p.fornecedor_nome,
        data_cotacao: p.data_cotacao,
        validade: p.validade,
        condicao_pagamento: p.condicao_pagamento,
        prazo_entrega: p.prazo_entrega,
        frete: p.frete,
        impostos: p.impostos,
        observacoes: p.observacoes,
        arquivo_nome: p.arquivo_nome,
        arquivo_base64: p.arquivo_base64,
        permitir_duplicado: Boolean(p.permitir_duplicado),
        itens: p.itens,
      };

      const res = await apiFetch("/cotacoes/importar-json", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      notify(`Cotação #${res.cotacao_id} importada com sucesso (${formatBRL(res.valor_total)}).`, "success");
      state.pdfPreview = null;
      renderPdfPreview();
      await carregarDadosIniciais();
    } catch (err) {
      notify(`Falha ao importar cotação: ${err.message}`, "error");
    }
  }

  // ==========================================================================
  // RENDERIZAÇÃO DE COTAÇÕES
  // ==========================================================================

  function renderCotacoesLista() {
    const tbody = $("#cotacoes-tbody");
    if (!tbody) return;
    if (!state.cotacoes.length) {
      tbody.innerHTML = `<tr><td colspan="6">Nenhuma cotação cadastrada.</td></tr>`;
      return;
    }
    tbody.innerHTML = state.cotacoes
      .map(
        (c) => `
          <tr>
            <td>#${c.id}</td>
            <td>${escapeHtml(c.numero_proposta || "-")}</td>
            <td>${escapeHtml(c.fornecedor_nome || "-")}</td>
            <td>${escapeHtml(c.data_cotacao || "-")}</td>
            <td>${formatBRL(c.valor_total)}</td>
            <td>${(c.itens || []).length} item(ns)</td>
          </tr>
        `
      )
      .join("");
  }

  // ==========================================================================
  // EVENTOS GLOBAIS
  // ==========================================================================

  document.addEventListener("DOMContentLoaded", () => {
    const fileInput = $("#pdf-file-input");
    if (fileInput) {
      fileInput.addEventListener("change", (e) => {
        const f = e.target.files && e.target.files[0];
        if (f) handlePdfUpload(f);
      });
    }
    renderPdfPreview();
    carregarDadosIniciais();
  });
})();