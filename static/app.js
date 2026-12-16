const state = {
  currentJob: null,
  activeTab: "qualified",
  eventSource: null,
  serverConfig: null,
  sheetsConfig: {
    mode: localStorage.getItem("clp_export_mode") || "webhook",
    webhookUrl: localStorage.getItem("clp_webhook_url") || "",
    spreadsheetId: localStorage.getItem("clp_spreadsheet_id") || "",
    sheetName: localStorage.getItem("clp_sheet_name") || "Leads",
  },
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatMoney(val) {
  if (val === null || val === undefined) return "—";
  return new Intl.NumberFormat("ru-RU").format(Math.round(val)) + " MDL";
}

async function loadConfig() {
  try {
    const res = await fetch("/api/config");
    const cfg = await res.json();
    state.serverConfig = cfg;
    $("appsScriptCode").textContent = cfg.apps_script_template || "";
    if (!state.sheetsConfig.spreadsheetId && cfg.default_spreadsheet_id) {
      state.sheetsConfig.spreadsheetId = cfg.default_spreadsheet_id;
    }
    if (cfg.has_gsheets_cli && !state.sheetsConfig.webhookUrl && !localStorage.getItem("clp_export_mode")) {
      state.sheetsConfig.mode = "gsheets_cli";
    }
    syncSheetsModalInputs();
  } catch (e) {
    console.error("Failed to load config:", e);
  }
}

function syncSheetsModalInputs() {
  $("exportModeSelect").value = state.sheetsConfig.mode;
  $("webhookUrlInput").value = state.sheetsConfig.webhookUrl;
  $("spreadsheetIdInput").value = state.sheetsConfig.spreadsheetId;
  $("sheetNameInput").value = state.sheetsConfig.sheetName;
  toggleSheetsModeFields();
}

function toggleSheetsModeFields() {
  const mode = $("exportModeSelect").value;
  if (mode === "webhook") {
    $("webhookFields").classList.remove("hidden");
    $("spreadsheetIdFields").classList.add("hidden");
  } else {
    $("webhookFields").classList.add("hidden");
    $("spreadsheetIdFields").classList.remove("hidden");
  }
}

function appendLog(line) {
  const box = $("logBox");
  const div = document.createElement("div");
  div.textContent = line;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

function updateProgress(progress, stage, status) {
  $("progressBar").style.width = `${progress}%`;
  $("progressPct").textContent = `${progress}%`;
  $("stageText").textContent = stage || "";

  const dot = $("statusDot");
  dot.className = "w-2.5 h-2.5 rounded-full ";
  if (status === "completed") {
    dot.className += "bg-emerald-400";
  } else if (status === "failed") {
    dot.className += "bg-rose-500";
  } else {
    dot.className += "bg-emerald-400 animate-pulse";
  }
}

function renderJobResults(job) {
  state.currentJob = job;
  const s = job.stats || {};
  $("statsSection").classList.remove("hidden");
  $("resultsSection").classList.remove("hidden");

  $("statRaw").textContent = s.total_raw ?? 0;
  $("statQualified").textContent = s.qualified ?? job.leads.length;
  $("statRegistry").textContent = s.registry_matched ?? 0;
  $("statWebsite").textContent = s.rejected_has_website ?? 0;
  $("statEmployees").textContent = s.rejected_too_many_employees ?? 0;
  $("statTurnover").textContent = s.rejected_turnover_too_high ?? 0;

  $("tabQualifiedCount").textContent = job.leads.length;
  $("tabRejectedCount").textContent = job.rejected.length;
  $("downloadCsvBtn").href = `/api/jobs/${job.id}/export.csv?include_rejected=${state.activeTab === "rejected"}`;

  if (job.export_result) {
    showExportBanner(job.export_result);
  }
  renderTable();
}

function showExportBanner(result) {
  const banner = $("exportBanner");
  banner.classList.remove("hidden");
  if (result.ok) {
    banner.className =
      "px-5 py-3 text-sm border-b border-emerald-500/30 bg-emerald-950/40 text-emerald-300 flex items-center justify-between gap-3";
    const link = result.spreadsheet_url
      ? `<a href="${escapeHtml(result.spreadsheet_url)}" target="_blank" class="underline font-medium hover:text-white">Открыть Google Таблицу ↗</a>`
      : "";
    banner.innerHTML = `<span>✅ ${escapeHtml(result.message)}</span>${link}`;
  } else {
    banner.className =
      "px-5 py-3 text-sm border-b border-rose-500/30 bg-rose-950/40 text-rose-300";
    banner.textContent = `⚠️ ${result.message}`;
  }
}

function renderTable() {
  const job = state.currentJob;
  if (!job) return;

  const list = state.activeTab === "qualified" ? job.leads : job.rejected;
  const query = ($("tableFilterInput").value || "").trim().toLowerCase();

  const filtered = query
    ? list.filter((l) =>
        [l.name, l.legal_name, l.phone, l.address, l.idno, l.source]
          .join(" ")
          .toLowerCase()
          .includes(query)
      )
    : list;

  const tbody = $("leadsTableBody");
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="py-10 text-center text-slate-500">Нет записей в этой вкладке.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((lead) => {
      const nameBlock = `
        <div class="font-medium text-white">
          ${lead.source_url ? `<a href="${escapeHtml(lead.source_url)}" target="_blank" class="hover:text-emerald-400 transition">${escapeHtml(lead.name)}</a>` : escapeHtml(lead.name)}
        </div>
        ${lead.legal_name && lead.legal_name !== lead.name ? `<div class="text-xs text-slate-400 mt-0.5">${escapeHtml(lead.legal_name)}</div>` : ""}
        ${lead.director ? `<div class="text-[11px] text-slate-500">Дир: ${escapeHtml(lead.director)}</div>` : ""}
      `;

      const idnoBlock = lead.idno
        ? `<a href="${escapeHtml(lead.registry_url || "#")}" target="_blank" class="font-mono text-xs text-sky-400 hover:underline">${escapeHtml(lead.idno)}</a>`
        : `<span class="text-slate-600">—</span>`;

      const empBlock =
        lead.employees !== null && lead.employees !== undefined
          ? `<span class="font-mono ${lead.employees > 9 ? "text-rose-400 font-semibold" : "text-emerald-400"}">${lead.employees}</span>`
          : `<span class="text-slate-500 text-xs">${lead.company_size ? escapeHtml(lead.company_size) : "—"}</span>`;

      const turnoverBlock =
        lead.turnover_mdl !== null && lead.turnover_mdl !== undefined
          ? `<div class="font-mono text-xs ${lead.turnover_mdl > 18000000 ? "text-rose-400 font-semibold" : "text-slate-200"}">${formatMoney(lead.turnover_mdl)}</div>
             ${lead.financial_year ? `<div class="text-[10px] text-slate-500">${lead.financial_year} г.</div>` : ""}`
          : `<span class="text-slate-600">—</span>`;

      const socialsHtml = (lead.social_links || [])
        .slice(0, 2)
        .map(
          (u) =>
            `<a href="${escapeHtml(u)}" target="_blank" class="inline-block text-[11px] px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 hover:bg-slate-700 mr-1 mb-1">соцсеть ↗</a>`
        )
        .join("");

      const webBlock = lead.has_website
        ? `<a href="${escapeHtml(lead.website)}" target="_blank" class="text-xs text-amber-400 hover:underline break-all">${escapeHtml(lead.website)}</a>`
        : `<span class="text-xs px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/25">Нет сайта</span>
           <div class="mt-1">${socialsHtml}</div>`;

      const statusBlock = lead.qualified
        ? `<span class="text-xs px-2 py-1 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 whitespace-nowrap">✓ Подходит</span>`
        : `<div class="space-y-1">${(lead.rejection_reasons || [])
            .map(
              (r) =>
                `<div class="text-[11px] px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/25">${escapeHtml(r)}</div>`
            )
            .join("")}</div>`;

      return `
        <tr class="hover:bg-slate-800/40 transition align-top">
          <td class="py-3 px-4 max-w-xs">${nameBlock}</td>
          <td class="py-3 px-4 whitespace-nowrap"><span class="text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-300">${escapeHtml(lead.source)}</span></td>
          <td class="py-3 px-4 whitespace-nowrap font-mono text-xs text-slate-200">${escapeHtml(lead.phone || "—")}</td>
          <td class="py-3 px-4 text-xs text-slate-400 max-w-[200px]">${escapeHtml(lead.address || "—")}</td>
          <td class="py-3 px-4 whitespace-nowrap">${idnoBlock}</td>
          <td class="py-3 px-4 whitespace-nowrap">${empBlock}</td>
          <td class="py-3 px-4 whitespace-nowrap">${turnoverBlock}</td>
          <td class="py-3 px-4 max-w-[180px]">${webBlock}</td>
          <td class="py-3 px-4">${statusBlock}</td>
        </tr>
      `;
    })
    .join("");
}

function setActiveTab(tab) {
  state.activeTab = tab;
  if (tab === "qualified") {
    $("tabQualified").className =
      "px-3.5 py-2 rounded-lg text-sm font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
    $("tabRejected").className =
      "px-3.5 py-2 rounded-lg text-sm font-medium bg-slate-800/70 text-slate-400 border border-slate-700 hover:text-slate-200";
  } else {
    $("tabRejected").className =
      "px-3.5 py-2 rounded-lg text-sm font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30";
    $("tabQualified").className =
      "px-3.5 py-2 rounded-lg text-sm font-medium bg-slate-800/70 text-slate-400 border border-slate-700 hover:text-slate-200";
  }
  if (state.currentJob) {
    $("downloadCsvBtn").href = `/api/jobs/${state.currentJob.id}/export.csv?include_rejected=${tab === "rejected"}`;
  }
  renderTable();
}

async function startParsing(e) {
  e.preventDefault();
  const keyword = $("keywordInput").value.trim();
  if (!keyword) return;

  const sources = Array.from(document.querySelectorAll('input[name="source"]:checked')).map(
    (el) => el.value
  );
  if (!sources.length) {
    alert("Выберите хотя бы один источник парсинга.");
    return;
  }

  const autoExport = $("autoExport").checked;
  if (autoExport && state.sheetsConfig.mode === "webhook" && !state.sheetsConfig.webhookUrl) {
    $("sheetsModal").classList.remove("hidden");
    return;
  }

  const payload = {
    keyword,
    city: "Кишинёв",
    sources,
    max_per_source: parseInt($("maxPerSource").value, 10) || 12,
    require_no_website: $("requireNoWebsite").checked,
    ignore_social_as_website: $("ignoreSocial").checked,
    max_employees: parseInt($("maxEmployees").value, 10) || 9,
    max_turnover_mdl: (parseFloat($("maxTurnover").value) || 18) * 1_000_000,
    enrich_via_registry: $("enrichRegistry").checked,
    auto_export: autoExport,
    export_mode: state.sheetsConfig.mode,
    webhook_url: state.sheetsConfig.webhookUrl,
    spreadsheet_id: state.sheetsConfig.spreadsheetId,
    sheet_name: state.sheetsConfig.sheetName,
  };

  if (state.eventSource) {
    state.eventSource.close();
  }

  $("startBtn").disabled = true;
  $("startBtn").textContent = "Парсинг идёт...";
  $("progressSection").classList.remove("hidden");
  $("exportBanner").classList.add("hidden");
  $("logBox").innerHTML = "";
  updateProgress(3, "Создаю задачу парсинга...", "running");

  try {
    const res = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Ошибка запуска");
    }
    const job = await res.json();
    subscribeToJob(job.id);
  } catch (err) {
    appendLog(`Ошибка: ${err.message}`);
    updateProgress(0, `Ошибка: ${err.message}`, "failed");
    $("startBtn").disabled = false;
    $("startBtn").textContent = "Запустить парсинг";
  }
}

function subscribeToJob(jobId) {
  const es = new EventSource(`/api/jobs/${jobId}/stream`);
  state.eventSource = es;

  es.onmessage = (evt) => {
    const data = JSON.parse(evt.data);
    if (data.type === "snapshot" && data.job) {
      updateProgress(data.job.progress, data.job.stage, data.job.status);
      (data.job.logs || []).forEach(appendLog);
      if (data.job.status === "completed" || data.job.status === "failed") {
        renderJobResults(data.job);
        es.close();
        $("startBtn").disabled = false;
        $("startBtn").textContent = "Запустить парсинг";
      }
    } else if (data.type === "log") {
      appendLog(data.line);
      updateProgress(data.progress, data.stage, "running");
    } else if (data.type === "done" && data.job) {
      updateProgress(data.job.progress, data.job.stage, data.job.status);
      renderJobResults(data.job);
      es.close();
      $("startBtn").disabled = false;
      $("startBtn").textContent = "Запустить парсинг";
    }
  };

  es.onerror = () => {
    es.close();
    $("startBtn").disabled = false;
    $("startBtn").textContent = "Запустить парсинг";
  };
}

async function handleExportSheets() {
  if (!state.currentJob) return;

  if (state.sheetsConfig.mode === "webhook" && !state.sheetsConfig.webhookUrl) {
    $("sheetsModal").classList.remove("hidden");
    return;
  }
  if (state.sheetsConfig.mode !== "webhook" && !state.sheetsConfig.spreadsheetId) {
    $("sheetsModal").classList.remove("hidden");
    return;
  }

  const btn = $("exportSheetsBtn");
  btn.disabled = true;
  btn.textContent = "Отправляю...";

  try {
    const res = await fetch("/api/export/sheets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        job_id: state.currentJob.id,
        mode: state.sheetsConfig.mode,
        webhook_url: state.sheetsConfig.webhookUrl,
        spreadsheet_id: state.sheetsConfig.spreadsheetId,
        sheet_name: state.sheetsConfig.sheetName,
        include_rejected: false,
      }),
    });
    const result = await res.json();
    showExportBanner(result);
  } catch (err) {
    showExportBanner({ ok: false, message: `Ошибка сети: ${err.message}` });
  } finally {
    btn.disabled = false;
    btn.innerHTML = "<span>📊</span><span>Отправить в Google Sheets</span>";
  }
}

// Event bindings
$("parseForm").addEventListener("submit", startParsing);
$("tabQualified").addEventListener("click", () => setActiveTab("qualified"));
$("tabRejected").addEventListener("click", () => setActiveTab("rejected"));
$("tableFilterInput").addEventListener("input", renderTable);
$("exportSheetsBtn").addEventListener("click", handleExportSheets);

document.querySelectorAll(".niche-chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    $("keywordInput").value = btn.dataset.niche;
    $("keywordInput").focus();
  });
});

$("openSheetsConfigBtn").addEventListener("click", () => {
  syncSheetsModalInputs();
  $("sheetsModal").classList.remove("hidden");
});
$("closeSheetsModalBtn").addEventListener("click", () => {
  $("sheetsModal").classList.add("hidden");
});
$("exportModeSelect").addEventListener("change", toggleSheetsModeFields);

$("saveSheetsConfigBtn").addEventListener("click", () => {
  state.sheetsConfig.mode = $("exportModeSelect").value;
  state.sheetsConfig.webhookUrl = $("webhookUrlInput").value.trim();
  state.sheetsConfig.spreadsheetId = $("spreadsheetIdInput").value.trim();
  state.sheetsConfig.sheetName = $("sheetNameInput").value.trim() || "Leads";

  localStorage.setItem("clp_export_mode", state.sheetsConfig.mode);
  localStorage.setItem("clp_webhook_url", state.sheetsConfig.webhookUrl);
  localStorage.setItem("clp_spreadsheet_id", state.sheetsConfig.spreadsheetId);
  localStorage.setItem("clp_sheet_name", state.sheetsConfig.sheetName);

  $("sheetsModal").classList.add("hidden");
});

$("copyScriptBtn").addEventListener("click", async () => {
  const code = $("appsScriptCode").textContent;
  await navigator.clipboard.writeText(code);
  $("copyScriptBtn").textContent = "Скопировано ✓";
  setTimeout(() => ($("copyScriptBtn").textContent = "Скопировать код"), 1800);
});

loadConfig();
