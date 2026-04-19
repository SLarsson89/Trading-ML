// Trading-ML web UI — vanilla JS, SSE for live updates.

let CONFIG = null;
let INDICATORS = [];
let SYMBOLS = [];
let CURRENT_RUN = null;
let SSE = null;
let RUN_DETAILS = null;
const STATUS_CLASS_PREFIX = "is-";
const LIVE_TOP_REFRESH_MS = 5000;
const EVENT_LOG_LIMIT = 120;
let lastTopRenderAt = 0;
let eventLogLines = [];

// ---- utils -------------------------------------------------------------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);
const fmtPct = (n) => (n === null || n === undefined) ? "—" : (n * 100).toFixed(2) + "%";
const fmtNum = (n, d = 2) => (n === null || n === undefined) ? "—" : Number(n).toFixed(d);
const fmtEta = (s) => {
  if (s === null || s === undefined) return "—";
  const totalSeconds = Math.max(0, Math.round(s));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}h ${minutes}m ${seconds}s`;
  if (minutes > 0) return `${minutes}m ${seconds}s`;
  return `${seconds}s`;
};
const fmtEstimateCount = (n) => (n === null || n === undefined) ? "—" : Number(n).toLocaleString("sv-SE");
const fmtDate = (s) => s ? String(s).slice(0, 10) : "—";
const fmtTime = (s) => s && String(s).length >= 19 ? String(s).slice(11, 19) : "—";

function humanizeModelName(name) {
  return String(name || "")
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function strategyLabel(result) {
  if (result?.strategy_label) return result.strategy_label;
  const setup = result?.setup || {};
  if (setup.strategy_label) return setup.strategy_label;
  const model = setup?.indicators_used?.model || result?.params?.model;
  if (String(result?.strategy || "").startsWith("ml_")) {
    return `ML-WF ${humanizeModelName(model || String(result.strategy).replace(/^ml_/, ""))}`;
  }
  return result?.strategy || "—";
}

function parseList(str, { allowNull = true, numeric = true } = {}) {
  if (!str) return [];
  return str.split(",").map((x) => {
    const t = x.trim();
    if (!t) return null;
    if (allowNull && (t.toLowerCase() === "null" || t === "")) return null;
    if (numeric) {
      const v = Number(t);
      return Number.isNaN(v) ? t : v;
    }
    return t;
  }).filter((x, i, arr) => !(x === null && !allowNull));
}

function joinList(arr) {
  return (arr || []).map((x) => x === null ? "null" : x).join(", ");
}

function parseDynamicTrailingList(str) {
  if (!str || !str.trim()) return [];
  return str
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [basePart, rulesPart = ""] = line.split("|");
      const base = Number(basePart.trim());
      if (Number.isNaN(base)) return null;
      const rules = rulesPart
        .split(",")
        .map((chunk) => chunk.trim())
        .filter(Boolean)
        .map((chunk) => {
          const [profitPart, trailPart] = chunk.split("->").map((x) => x.trim());
          const profit = Number(profitPart);
          const trail = Number(trailPart);
          if (Number.isNaN(profit) || Number.isNaN(trail)) return null;
          return { profit_pct: profit, trail_pct: trail };
        })
        .filter(Boolean);
      return { base_trail_pct: base, rules };
    })
    .filter(Boolean);
}

function joinDynamicTrailingList(items) {
  return (items || [])
    .filter(Boolean)
    .map((item) => {
      const rules = (item.rules || [])
        .map((rule) => `${rule.profit_pct}->${rule.trail_pct}`)
        .join(", ");
      return rules ? `${item.base_trail_pct}|${rules}` : `${item.base_trail_pct}`;
    })
    .join("\n");
}

function setRunStatus(status) {
  const node = $("#run-status");
  if (!node) return;
  node.textContent = status || "—";
  node.className = "status-pill";
  if (status) {
    node.classList.add(`${STATUS_CLASS_PREFIX}${String(status).replace(/[^a-z0-9_-]/gi, "_")}`);
  }
}

function humanizePhase(phase) {
  const labels = {
    fetching_data: "Hämtar marknadsdata",
    building_combinations: "Bygger strategikombinationer",
    backtesting: "Kör backtests",
  };
  return labels[phase] || phase || "—";
}

function refreshHero(winRows = [], returnRows = [], drawdownRows = [], status = null) {
  const bestReturn = returnRows[0];
  const bestWinrate = winRows[0];
  const bestDrawdown = drawdownRows[0];

  $("#hero-best-return").textContent = bestReturn ? fmtPct(bestReturn.aggregate_metrics.total_return) : "—";
  $("#hero-best-return-meta").textContent = bestReturn
    ? `${strategyLabel(bestReturn)} • snitt ${fmtPct(bestReturn.aggregate_metrics.average_return)}`
    : "Ingen kvalificerad strategi ännu";

  $("#hero-best-winrate").textContent = bestWinrate ? fmtPct(bestWinrate.aggregate_metrics.win_rate) : "—";
  $("#hero-best-winrate-meta").textContent = bestWinrate
    ? `${strategyLabel(bestWinrate)} • golv ${fmtPct(bestWinrate.aggregate_metrics.min_symbol_return)}`
    : "Ingen kvalificerad strategi ännu";

  const currentStatus = status || $("#run-status").textContent || "standby";
  $("#hero-status-label").textContent = currentStatus;
  $("#hero-status-meta").textContent =
    `${$("#p-qualified").textContent} kvalificerade strategier • ${humanizePhase($("#p-phase").textContent)}`;
  $("#terminal-summary").textContent =
    bestReturn || bestWinrate || bestDrawdown
      ? "Topplistorna visar nu vinnare på return, winrate och lägsta drawdown för hela symbolkorgen."
      : "Körningen analyserar kandidatstrategier och lyfter bara setups som klarar samtliga valda symboler.";
}

function renderEstimate(data) {
  const sourceLabel = {
    exact: "liknande läge + ML-profil",
    mode: "liknande strategiläge",
    ml: "liknande ML-profil",
    all: "alla tidigare körningar",
    fallback: "fallback-estimat",
  }[data?.estimate_source] || "tidigare körningar";

  $("#estimate-combos").textContent = fmtEstimateCount(data?.combos);
  $("#estimate-combos-meta").textContent =
    data ? `${fmtEstimateCount(data.rule_combos)} regelbaserade + ${fmtEstimateCount(data.ml_combos)} ML` : "Väntar på estimering";
  $("#estimate-tasks").textContent = fmtEstimateCount(data?.tasks);
  $("#estimate-tasks-meta").textContent =
    data ? `${fmtEstimateCount(data.symbols)} symboler × ${fmtEstimateCount(data.combos)} strategikombinationer` : "Symboler × strategikombinationer";
  $("#estimate-duration").textContent = data ? fmtEta(data.estimated_duration_s) : "—";
  $("#estimate-duration-meta").textContent =
    data ? `Källa: ${sourceLabel}` : "Bygger på tidigare körhastighet";
  $("#estimate-rate").textContent = data ? `${fmtNum(data.estimated_rate_per_s, 1)}/s` : "—";
  $("#estimate-rate-meta").textContent =
    data ? `${data.strategy_combo_mode === "mixed" ? "Mixade" : "Enskilda"} strategier • faktor ${fmtNum(data.complexity_factor, 2)}` : "Tasks per sekund";
}

let estimateTimer = null;

async function updateEstimate() {
  try {
    const cfg = collectConfig();
    if (!cfg.symbols.length) {
      renderEstimate(null);
      return;
    }
    const res = await fetch("/api/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    });
    if (!res.ok) return;
    const data = await res.json();
    renderEstimate(data);
  } catch {
    // Ignore transient invalid intermediate UI states while editing.
  }
}

function queueEstimate() {
  if (estimateTimer) clearTimeout(estimateTimer);
  estimateTimer = setTimeout(updateEstimate, 180);
}

function renderDataIntegrity(info) {
  const banner = $("#data-warning-banner");
  if (!banner) return;
  const incomplete = info?.incomplete_symbols || [];
  const warnings = info?.warnings || [];
  if (info && info.is_full_coverage === false) {
    const symbols = incomplete.length ? `Ofullständig datatäckning för: ${incomplete.join(", ")}.` : "Ofullständig datatäckning upptäckt.";
    const detail = warnings.length ? ` ${warnings[0]}` : " Resultatet är inte baserat på full period för alla symboler.";
    banner.textContent = `${symbols}${detail}`;
    banner.hidden = false;
    return;
  }
  banner.hidden = true;
  banner.textContent = "";
}

function dataIntegrityBadge(info) {
  if (info && info.is_full_coverage === false) {
    const incomplete = (info.incomplete_symbols || []).length;
    return `<span class="history-badge bad">Ofullständig data${incomplete ? ` (${incomplete})` : ""}</span>`;
  }
  if (info && info.is_full_coverage === true) {
    return `<span class="history-badge good">Full data</span>`;
  }
  return `<span class="history-badge">Okänd datakälla</span>`;
}

function appendEventLog(ev) {
  const log = $("#event-log");
  if (!log) return;
  if (ev.type === "heartbeat" || ev.type === "_terminal") return;

  let summary = ev;
  if (ev.type === "top") {
    summary = {
      type: "top",
      qualified_count: ev.qualified_count ?? 0,
      top_by_score: (ev.top_by_score || []).map((row) => row.combo_key),
      top_by_return: (ev.top_by_return || []).map((row) => row.combo_key),
      top_by_win_rate: (ev.top_by_win_rate || []).map((row) => row.combo_key),
      top_by_drawdown: (ev.top_by_drawdown || []).map((row) => row.combo_key),
    };
  }

  eventLogLines.push(JSON.stringify(summary));
  if (eventLogLines.length > EVENT_LOG_LIMIT) {
    eventLogLines = eventLogLines.slice(-EVENT_LOG_LIMIT);
  }
  log.textContent = eventLogLines.join("\n") + "\n";
  log.scrollTop = log.scrollHeight;
}

// ---- tabs --------------------------------------------------------------
$$(".tab").forEach((t) => {
  t.onclick = () => {
    $$(".tab").forEach((x) => x.classList.remove("active"));
    $$(".panel").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $(`#tab-${t.dataset.tab}`).classList.add("active");
    if (t.dataset.tab === "history") loadHistory();
  };
});

// ---- config load / render --------------------------------------------
async function loadConfig() {
  const res = await fetch("/api/config");
  CONFIG = await res.json();

  const indRes = await fetch("/api/indicators");
  INDICATORS = (await indRes.json()).indicators;

  applyConfigToUI();
}

function applyConfigToUI() {
  SYMBOLS = [...CONFIG.symbols];
  renderChips();

  $("#provider").value = CONFIG.provider || "yfinance";
  toggleAlpacaFields();

  $("#start").value = CONFIG.period.start;
  $("#end").value = CONFIG.period.end;
  $("#interval").value = CONFIG.interval;

  $("#initial_capital").value = CONFIG.initial_capital;
  $("#commission_pct").value = CONFIG.commission_pct;
  $("#slippage_pct").value = CONFIG.slippage_pct;

  $("#sl").value = joinList(CONFIG.exits.stop_loss_pct);
  $("#tp").value = joinList(CONFIG.exits.take_profit_pct);
  $("#ts").value = joinList(CONFIG.exits.trailing_stop_pct);
  $("#dts").value = joinDynamicTrailingList(CONFIG.exits.dynamic_trailing_stop);

  $("#ml_enabled").checked = !!(CONFIG.ml && CONFIG.ml.enabled);
  const mlModels = (CONFIG.ml && CONFIG.ml.models) || [];
  [...$("#ml_models").options].forEach((o) => o.selected = mlModels.includes(o.value));
  $("#ml_train").value = (CONFIG.ml && CONFIG.ml.train_fraction) ?? 0.7;
  $("#ml_horizon").value = (CONFIG.ml && CONFIG.ml.label_horizon_bars) ?? 5;
  $("#ml_threshold").value = (CONFIG.ml && CONFIG.ml.label_threshold_pct) ?? 0.01;
  $("#ml_retrain_every").value = (CONFIG.ml && CONFIG.ml.walk_forward_retrain_every_bars) ?? 5;
  $("#ml_min_train").value = (CONFIG.ml && CONFIG.ml.walk_forward_min_train_bars) ?? 60;

  $("#w_return").value = CONFIG.ranking_weights.total_return;
  $("#w_winrate").value = CONFIG.ranking_weights.win_rate;
  $("#w_pf").value = CONFIG.ranking_weights.profit_factor;
  $("#w_dd").value = CONFIG.ranking_weights.max_drawdown;
  $("#w_sharpe").value = CONFIG.ranking_weights.sharpe;

  $("#max_combos").value = CONFIG.max_combinations;
  $("#strategy_mode").value = CONFIG.strategy_combo_mode || "single";
  $("#min_mix_size").value = CONFIG.min_mix_size ?? 2;
  $("#max_mix_size").value = CONFIG.max_mix_size ?? 2;
  $("#top_n").value = CONFIG.top_n_results;
  $("#rl_rpm").value = CONFIG.rate_limit.requests_per_minute;
  $("#rl_init").value = CONFIG.rate_limit.initial_backoff_seconds;
  $("#rl_max").value = CONFIG.rate_limit.max_backoff_seconds;
  $("#rl_retries").value = CONFIG.rate_limit.max_retries;

  renderIndicators();
  updateProviderWarning();
  toggleMixFields();
  queueEstimate();
}

function renderChips() {
  const box = $("#symbol-chips");
  box.innerHTML = "";
  SYMBOLS.forEach((s) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = `${s} <button data-s="${s}">×</button>`;
    box.appendChild(chip);
  });
  box.querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      SYMBOLS = SYMBOLS.filter((x) => x !== b.dataset.s);
      renderChips();
      queueEstimate();
    };
  });
}

$("#symbol-add").onclick = () => {
  const v = $("#symbol-input").value.trim();
  if (v && !SYMBOLS.includes(v)) {
    SYMBOLS.push(v);
    renderChips();
    $("#symbol-input").value = "";
    queueEstimate();
  }
};
$("#symbol-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("#symbol-add").click(); }
});

// ---- provider ---------------------------------------------------------
$("#provider").onchange = () => {
  toggleAlpacaFields();
  updateProviderWarning();
  queueEstimate();
};
$("#strategy_mode").onchange = () => {
  toggleMixFields();
  queueEstimate();
};
function toggleAlpacaFields() {
  $("#alpaca-secrets").hidden = $("#provider").value !== "alpaca";
}
function toggleMixFields() {
  const mixed = $("#strategy_mode").value === "mixed";
  $("#min_mix_size").closest("label").hidden = !mixed;
  $("#max_mix_size").closest("label").hidden = !mixed;
}
$("#save-alpaca").onclick = async () => {
  const body = {
    api_key: $("#alpaca-key").value.trim(),
    api_secret: $("#alpaca-secret").value.trim(),
  };
  if (!body.api_key || !body.api_secret) { alert("Båda fälten krävs."); return; }
  await fetch("/api/secrets/alpaca", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  alert("Alpaca-nycklar sparade.");
};

function updateProviderWarning() {
  const p = $("#provider").value;
  const ivl = $("#interval").value;
  const start = new Date($("#start").value);
  const end = new Date($("#end").value);
  const days = (end - start) / 86400000;
  const w = $("#provider-warning");
  w.hidden = true;
  if (p === "yfinance") {
    if (ivl === "1m" && days > 30) {
      w.textContent = "⚠ yfinance: 1m-data bara senaste 30 dagarna. Använd Alpaca för hela 2025.";
      w.hidden = false;
    } else if (["5m", "15m", "30m"].includes(ivl) && days > 60) {
      w.textContent = "⚠ yfinance: 5–30m bara senaste 60 dagarna. Använd Alpaca för hela 2025.";
      w.hidden = false;
    } else if (ivl === "1h" && days > 730) {
      w.textContent = "⚠ yfinance: 1h bara senaste 730 dagarna.";
      w.hidden = false;
    }
  }
}
["#interval", "#start", "#end"].forEach((id) => $(id).addEventListener("change", updateProviderWarning));

// ---- date presets -----------------------------------------------------
$$('button[data-range]').forEach((b) => {
  b.onclick = () => {
    const now = new Date();
    let start, end;
    if (b.dataset.range === "2025") {
      start = "2025-01-01"; end = "2025-12-31";
    } else if (b.dataset.range === "ytd") {
      start = `${now.getFullYear()}-01-01`;
      end = now.toISOString().slice(0, 10);
    } else if (b.dataset.range === "12m") {
      const a = new Date(now); a.setFullYear(a.getFullYear() - 1);
      start = a.toISOString().slice(0, 10);
      end = now.toISOString().slice(0, 10);
    }
    $("#start").value = start; $("#end").value = end;
    updateProviderWarning();
    queueEstimate();
  };
});

// ---- indicators editor ------------------------------------------------
function renderIndicators() {
  const box = $("#indicator-grid");
  box.innerHTML = "";
  const grid = CONFIG.indicator_param_grid || {};
  Object.entries(grid).forEach(([name, params]) => {
    const row = document.createElement("div");
    row.className = "indicator-row";
    const left = document.createElement("div");
    left.innerHTML = `<strong>${name}</strong>`;
    const right = document.createElement("div");
    right.className = "indicator-params";
    Object.entries(params).forEach(([pname, pvalues]) => {
      const label = document.createElement("label");
      label.innerHTML = `${pname}<input data-ind="${name}" data-p="${pname}" value="${joinList(pvalues)}" />`;
      right.appendChild(label);
    });
    row.appendChild(left); row.appendChild(right);
    box.appendChild(row);
  });
  $$('#indicator-grid input[data-ind]').forEach((i) => {
    i.addEventListener("input", queueEstimate);
  });
}

// ---- collect config from UI ------------------------------------------
function collectConfig() {
  const cfg = JSON.parse(JSON.stringify(CONFIG));
  cfg.symbols = [...SYMBOLS];
  cfg.provider = $("#provider").value;
  cfg.period = { start: $("#start").value, end: $("#end").value };
  cfg.interval = $("#interval").value;
  cfg.initial_capital = Number($("#initial_capital").value);
  cfg.commission_pct = Number($("#commission_pct").value);
  cfg.slippage_pct = Number($("#slippage_pct").value);

  cfg.exits = {
    stop_loss_pct: parseList($("#sl").value),
    take_profit_pct: parseList($("#tp").value),
    trailing_stop_pct: parseList($("#ts").value),
    dynamic_trailing_stop: parseDynamicTrailingList($("#dts").value),
  };
  if (!cfg.exits.dynamic_trailing_stop.length) cfg.exits.dynamic_trailing_stop = [null];

  cfg.ml = cfg.ml || {};
  cfg.ml.enabled = $("#ml_enabled").checked;
  cfg.ml.models = [...$("#ml_models").selectedOptions].map((o) => o.value);
  cfg.ml.train_fraction = Number($("#ml_train").value);
  cfg.ml.label_horizon_bars = Number($("#ml_horizon").value);
  cfg.ml.label_threshold_pct = Number($("#ml_threshold").value);
  cfg.ml.walk_forward_retrain_every_bars = Number($("#ml_retrain_every").value);
  cfg.ml.walk_forward_min_train_bars = Number($("#ml_min_train").value);

  cfg.ranking_weights = {
    total_return: Number($("#w_return").value),
    win_rate: Number($("#w_winrate").value),
    profit_factor: Number($("#w_pf").value),
    max_drawdown: Number($("#w_dd").value),
    sharpe: Number($("#w_sharpe").value),
  };

  cfg.max_combinations = Number($("#max_combos").value);
  cfg.strategy_combo_mode = $("#strategy_mode").value;
  cfg.min_mix_size = Number($("#min_mix_size").value);
  cfg.max_mix_size = Number($("#max_mix_size").value);
  cfg.top_n_results = Number($("#top_n").value);
  cfg.rate_limit = {
    requests_per_minute: Number($("#rl_rpm").value),
    initial_backoff_seconds: Number($("#rl_init").value),
    max_backoff_seconds: Number($("#rl_max").value),
    max_retries: Number($("#rl_retries").value),
  };

  // collect indicator grid edits
  const newGrid = {};
  $$('#indicator-grid input[data-ind]').forEach((i) => {
    const name = i.dataset.ind, p = i.dataset.p;
    newGrid[name] = newGrid[name] || {};
    newGrid[name][p] = parseList(i.value, { allowNull: false, numeric: true });
  });
  cfg.indicator_param_grid = newGrid;

  return cfg;
}

[
  "#start", "#end", "#interval", "#initial_capital", "#commission_pct", "#slippage_pct",
  "#sl", "#tp", "#ts", "#dts", "#ml_enabled", "#ml_models", "#ml_train", "#ml_horizon",
  "#ml_threshold", "#ml_retrain_every", "#ml_min_train", "#w_return", "#w_winrate", "#w_pf", "#w_dd", "#w_sharpe",
  "#max_combos", "#min_mix_size", "#max_mix_size", "#top_n", "#rl_rpm", "#rl_init",
  "#rl_max", "#rl_retries",
].forEach((sel) => {
  const node = $(sel);
  if (!node) return;
  const evName = node.tagName === "SELECT" ? "change" : "input";
  node.addEventListener(evName, queueEstimate);
});

// ---- config actions ---------------------------------------------------
$("#btn-save-default").onclick = async () => {
  const cfg = collectConfig();
  await fetch("/api/config", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cfg) });
  CONFIG = cfg;
  alert("Sparat som default.");
};

$("#btn-reset").onclick = async () => {
  await loadConfig();
};

$("#btn-export").onclick = () => {
  const cfg = collectConfig();
  const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "trading-ml-config.json";
  a.click();
};

$("#btn-import").onchange = (e) => {
  const f = e.target.files[0];
  if (!f) return;
  const r = new FileReader();
  r.onload = () => {
    try {
      CONFIG = JSON.parse(r.result);
      applyConfigToUI();
    } catch { alert("Ogiltig JSON."); }
  };
  r.readAsText(f);
};

// ---- start run --------------------------------------------------------
$("#btn-start").onclick = async () => {
  const cfg = collectConfig();
  if (!cfg.symbols.length) { alert("Välj minst en symbol."); return; }
  const res = await fetch("/api/runs", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cfg)
  });
  const j = await res.json();
  CURRENT_RUN = j.run_id;
  openRunPanel(j.run_id);
  $$('.tab').forEach((x) => x.classList.remove("active"));
  $('.tab[data-tab="run"]').classList.add("active");
  $$(".panel").forEach((x) => x.classList.remove("active"));
  $("#tab-run").classList.add("active");
};

$("#btn-stop").onclick = async () => {
  if (!CURRENT_RUN) return;
  await fetch(`/api/runs/${CURRENT_RUN}/stop`, { method: "POST" });
};

function openRunPanel(runId) {
  $("#run-empty").hidden = true;
  $("#run-active").hidden = false;
  $("#run-id").textContent = runId;
  setRunStatus("running");
  $("#progress-bar").style.width = "0%";
  $("#p-qualified").textContent = "0";
  $("#top-score tbody").innerHTML = "";
  $("#top-winrate tbody").innerHTML = "";
  $("#top-return tbody").innerHTML = "";
  $("#result-detail").hidden = true;
  $("#event-log").textContent = "";
  RUN_DETAILS = null;
  $("#p-phase").textContent = "—";
  $("#top-drawdown tbody").innerHTML = "";
  renderDataIntegrity(null);
  lastTopRenderAt = 0;
  eventLogLines = [];
  refreshHero([], [], [], "running");
  subscribe(runId);
  loadRunDetails(runId);
}

function subscribe(runId) {
  if (SSE) { SSE.close(); SSE = null; }
  SSE = new EventSource(`/api/runs/${runId}/events`);
  SSE.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    handleEvent(ev);
  };
  SSE.onerror = () => { /* browser will auto-reconnect */ };
}

const TERMINAL_STATUSES = new Set(["completed", "stopped", "error"]);

function closeSse() {
  if (SSE) { SSE.close(); SSE = null; }
}

function handleEvent(ev) {
  appendEventLog(ev);
  if (ev.type === "progress") {
    const pct = ev.total ? (ev.done / ev.total) * 100 : 0;
    $("#progress-bar").style.width = pct + "%";
    $("#p-progress").textContent = `${ev.done} / ${ev.total}`;
    $("#p-eta").textContent = fmtEta(ev.eta_s);
    $("#p-rate").textContent = fmtNum(ev.rate_per_s, 1) + "/s";
  } else if (ev.type === "top") {
    const now = Date.now();
    if (now - lastTopRenderAt >= LIVE_TOP_REFRESH_MS) {
      $("#p-qualified").textContent = ev.qualified_count ?? "0";
      renderTopTables(
        ev.top_by_score || [],
        ev.top_by_win_rate || [],
        ev.top_by_return || [],
        ev.top_by_drawdown || [],
      );
      refreshHero(ev.top_by_win_rate || [], ev.top_by_return || [], ev.top_by_drawdown || []);
      lastTopRenderAt = now;
    }
  } else if (ev.type === "status") {
    setRunStatus(ev.status);
    refreshHero([], [], [], ev.status);
    if (TERMINAL_STATUSES.has(ev.status)) {
      loadRunDetails(CURRENT_RUN);
      closeSse();
    }
  } else if (ev.type === "phase") {
    $("#p-phase").textContent = humanizePhase(ev.phase);
    refreshHero([], [], [], $("#run-status").textContent);
  } else if (ev.type === "data_integrity") {
    renderDataIntegrity(ev.data_integrity || null);
  } else if (ev.type === "_terminal") {
    closeSse();
  }
}

function renderTopTables(scoreRows, winRows, returnRows, drawdownRows) {
  renderRankTable("#top-score tbody", scoreRows);
  renderRankTable("#top-winrate tbody", winRows);
  renderRankTable("#top-return tbody", returnRows);
  renderRankTable("#top-drawdown tbody", drawdownRows, { showDrawdown: true });
}

function renderRankTable(sel, rows, opts = {}) {
  const tbody = $(sel);
  if (!tbody) return;
  tbody.innerHTML = "";
  rows.forEach((r) => {
    const m = r.aggregate_metrics;
    const floorClass = m.min_symbol_return >= 0 ? "good-chip" : "bad-chip";
    const trailingCol = opts.showDrawdown
      ? `<td><span class="metric-chip">${fmtPct(m.max_drawdown)}</span></td>`
      : `<td><span class="metric-chip ${floorClass}">${fmtPct(m.min_symbol_return)}</span></td>`;
    const tr = document.createElement("tr");
    tr.className = "clickable-row";
    tr.innerHTML = `
      <td><span class="rank-badge">${r.rank}</span></td>
      <td>
        <div class="strategy-cell">
          <div class="strategy-main">${strategyLabel(r)}</div>
          <div class="strategy-sub">${r.symbol_count} symboler • ${r.combo_key}</div>
        </div>
      </td>
      <td class="${m.total_return >= 0 ? "good" : "bad"}">${fmtPct(m.total_return)}</td>
      <td class="${m.average_return >= 0 ? "good" : "bad"}">${fmtPct(m.average_return)}</td>
      <td>${fmtPct(m.win_rate)}</td>
      ${trailingCol}
      <td>${m.trade_count}</td>
      <td>${m.tested_days ?? 0}</td>
      <td><strong>${fmtNum(r.score, 3)}</strong></td>
    `;
    tr.onclick = () => loadCandidateDetail(CURRENT_RUN, r.combo_key);
    tbody.appendChild(tr);
  });
}

function showResultDetail(result) {
  RUN_DETAILS = result;
  $("#result-detail").hidden = false;
  $("#detail-title").textContent = `${strategyLabel(result)} (${result.combo_key})`;
  $("#detail-subtitle").textContent =
    `Kvalificerad på ${result.symbol_count} symboler. Total return ${fmtPct(result.aggregate_metrics.total_return)}, snitt return ${fmtPct(result.aggregate_metrics.average_return)}, snitt winrate ${fmtPct(result.aggregate_metrics.win_rate)}, test-dagar ${result.aggregate_metrics.tested_days ?? 0}.`;
  $("#detail-badge-symbols").textContent = `${result.symbol_count} symboler`;
  $("#detail-setup").textContent = JSON.stringify(result.setup, null, 2);
  $("#detail-trades-panel").hidden = true;
  $("#detail-trades-title").textContent = "Trades";
  $("#detail-trades-subtitle").textContent = "Klicka på en symbolrad för att se alla trades.";

  const tbody = $("#detail-symbols tbody");
  tbody.innerHTML = "";
  (result.per_symbol || []).forEach((row) => {
    const m = row.metrics || {};
    const tr = document.createElement("tr");
    tr.className = "clickable-symbol-row";
    tr.innerHTML = `
      <td>${row.symbol}</td>
      <td class="${m.total_return >= 0 ? "good" : "bad"}">${fmtPct(m.total_return)}</td>
      <td>${fmtPct(m.win_rate)}</td>
      <td>${fmtNum(m.profit_factor)}</td>
      <td class="bad">${fmtPct(m.max_drawdown)}</td>
      <td>${fmtNum(m.sharpe)}</td>
      <td>${m.trade_count ?? 0}</td>
      <td>${m.tested_days ?? 0}</td>
    `;
    tr.onclick = () => showTradesForSymbol(row);
    tbody.appendChild(tr);
  });
}

async function loadCandidateDetail(runId, comboKey) {
  if (!runId || !comboKey) return;
  try {
    const res = await fetch(`/api/runs/${runId}/candidates/${comboKey}`);
    if (!res.ok) return;
    const data = await res.json();
    RUN_DETAILS = data;
    showResultDetail(data);
  } catch {
    // Best-effort detail loading.
  }
}

function showTradesForSymbol(row) {
  $("#detail-trades-panel").hidden = false;
  $("#detail-trades-title").textContent = `Trades för ${row.symbol}`;
  $("#detail-trades-subtitle").textContent =
    `${row.trades?.length || 0} trades • return ${fmtPct(row.metrics?.total_return)}`;

  const tbody = $("#detail-trades-table tbody");
  tbody.innerHTML = "";
  (row.trades || []).forEach((trade) => {
    const tr = document.createElement("tr");
    const pnlClass = trade.return_pct >= 0 ? "good" : "bad";
    tr.innerHTML = `
      <td>${fmtDate(trade.entry_time)}</td>
      <td>${fmtTime(trade.entry_time)}</td>
      <td>${fmtDate(trade.exit_time)}</td>
      <td>${fmtTime(trade.exit_time)}</td>
      <td>${trade.entry_reason || "signal_on"}</td>
      <td>${trade.reason || "—"}</td>
      <td>${fmtNum(trade.entry_price, 4)}</td>
      <td>${fmtNum(trade.exit_price, 4)}</td>
      <td class="${pnlClass}">${fmtPct(trade.return_pct)}</td>
    `;
    tbody.appendChild(tr);
  });
}

async function loadRunDetails(runId) {
  if (!runId) return;
  try {
    const res = await fetch(`/api/runs/${runId}`);
    if (!res.ok) return;
    const data = await res.json();
    setRunStatus(data.status || $("#run-status").textContent);
    $("#p-qualified").textContent = data.qualified_strategies_count ?? "0";
    renderTopTables(
      data.top_by_score || [],
      data.top_by_win_rate || [],
      data.top_by_return || [],
      data.top_by_drawdown || [],
    );
    renderDataIntegrity(data.data_integrity || null);
    refreshHero(data.top_by_win_rate || [], data.top_by_return || [], data.top_by_drawdown || [], data.status);
  } catch {
    // Ignore best-effort refresh failures for runs that are still starting up.
  }
}

// ---- history ----------------------------------------------------------
$("#btn-refresh-history").onclick = loadHistory;
async function loadHistory() {
  const res = await fetch("/api/runs");
  const { runs } = await res.json();
  const tbody = $("#history-table tbody");
  tbody.innerHTML = "";
  runs.forEach((r) => {
    const tr = document.createElement("tr");
    const topScoreText = (r.top_by_score || []).map((t) => `${strategyLabel(t)} ${fmtNum(t.score, 3)}`).join(", ") || "—";
    const topReturnText = (r.top_by_return || []).map((t) => `${strategyLabel(t)} ${fmtPct(t.aggregate_metrics?.total_return)}`).join(", ") || "—";
    const topWinText = (r.top_by_win_rate || []).map((t) => `${strategyLabel(t)} ${fmtPct(t.aggregate_metrics?.win_rate)}`).join(", ") || "—";
    const topDdText = (r.top_by_drawdown || []).map((t) => `${strategyLabel(t)} ${fmtPct(t.aggregate_metrics?.max_drawdown)}`).join(", ") || "—";
    tr.innerHTML = `
      <td><code>${r.run_id}</code></td>
      <td>${r.status || "—"}</td>
      <td>${(r.symbols || []).join(", ")}</td>
      <td>${r.interval || "—"}</td>
      <td>${r.period ? `${r.period.start} → ${r.period.end}` : "—"}</td>
      <td>${r.total_combinations_tested || 0} / ${r.total_combinations_planned || 0}</td>
      <td>${r.qualified_strategies_count || 0}</td>
      <td><small>${dataIntegrityBadge(r.data_integrity)}<br>Score: ${topScoreText}<br>Return: ${topReturnText}<br>Winrate: ${topWinText}<br>Drawdown: ${topDdText}</small></td>
      <td>
        <button data-watch="${r.run_id}">Visa</button>
        <a href="/api/runs/${r.run_id}/download" download>Ladda ner JSON</a>
        ${r.status === "stopped" ? `<button data-resume="${r.run_id}">Resume</button>` : ""}
      </td>
    `;
    tbody.appendChild(tr);
  });
  tbody.querySelectorAll('button[data-watch]').forEach((b) => {
    b.onclick = () => {
      CURRENT_RUN = b.dataset.watch;
      openRunPanel(CURRENT_RUN);
      $$('.tab').forEach((x) => x.classList.remove("active"));
      $('.tab[data-tab="run"]').classList.add("active");
      $$(".panel").forEach((x) => x.classList.remove("active"));
      $("#tab-run").classList.add("active");
    };
  });
  tbody.querySelectorAll('button[data-resume]').forEach((b) => {
    b.onclick = async () => {
      const id = b.dataset.resume;
      await fetch(`/api/runs/${id}/resume`, { method: "POST" });
      CURRENT_RUN = id;
      openRunPanel(id);
      $$('.tab').forEach((x) => x.classList.remove("active"));
      $('.tab[data-tab="run"]').classList.add("active");
      $$(".panel").forEach((x) => x.classList.remove("active"));
      $("#tab-run").classList.add("active");
    };
  });
}

loadConfig();
