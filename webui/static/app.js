// Trading-ML web UI — vanilla JS, SSE for live updates.

let CONFIG = null;
let INDICATORS = [];
let SYMBOLS = [];
let CURRENT_RUN = null;
let SSE = null;

// ---- utils -------------------------------------------------------------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);
const fmtPct = (n) => (n === null || n === undefined) ? "—" : (n * 100).toFixed(2) + "%";
const fmtNum = (n, d = 2) => (n === null || n === undefined) ? "—" : Number(n).toFixed(d);
const fmtEta = (s) => {
  if (s === null || s === undefined) return "—";
  if (s < 60) return `${s.toFixed(0)}s`;
  if (s < 3600) return `${(s / 60).toFixed(1)}m`;
  return `${(s / 3600).toFixed(1)}h`;
};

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

  $("#ml_enabled").checked = !!(CONFIG.ml && CONFIG.ml.enabled);
  const mlModels = (CONFIG.ml && CONFIG.ml.models) || [];
  [...$("#ml_models").options].forEach((o) => o.selected = mlModels.includes(o.value));
  $("#ml_train").value = (CONFIG.ml && CONFIG.ml.train_fraction) ?? 0.7;
  $("#ml_horizon").value = (CONFIG.ml && CONFIG.ml.label_horizon_bars) ?? 5;
  $("#ml_threshold").value = (CONFIG.ml && CONFIG.ml.label_threshold_pct) ?? 0.01;

  $("#w_return").value = CONFIG.ranking_weights.total_return;
  $("#w_winrate").value = CONFIG.ranking_weights.win_rate;
  $("#w_pf").value = CONFIG.ranking_weights.profit_factor;
  $("#w_dd").value = CONFIG.ranking_weights.max_drawdown;
  $("#w_sharpe").value = CONFIG.ranking_weights.sharpe;

  $("#max_combos").value = CONFIG.max_combinations;
  $("#top_n").value = CONFIG.top_n_results;
  $("#rl_rpm").value = CONFIG.rate_limit.requests_per_minute;
  $("#rl_init").value = CONFIG.rate_limit.initial_backoff_seconds;
  $("#rl_max").value = CONFIG.rate_limit.max_backoff_seconds;
  $("#rl_retries").value = CONFIG.rate_limit.max_retries;

  renderIndicators();
  updateProviderWarning();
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
    };
  });
}

$("#symbol-add").onclick = () => {
  const v = $("#symbol-input").value.trim();
  if (v && !SYMBOLS.includes(v)) {
    SYMBOLS.push(v);
    renderChips();
    $("#symbol-input").value = "";
  }
};
$("#symbol-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("#symbol-add").click(); }
});

// ---- provider ---------------------------------------------------------
$("#provider").onchange = () => {
  toggleAlpacaFields();
  updateProviderWarning();
};
function toggleAlpacaFields() {
  $("#alpaca-secrets").hidden = $("#provider").value !== "alpaca";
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
  };

  cfg.ml = cfg.ml || {};
  cfg.ml.enabled = $("#ml_enabled").checked;
  cfg.ml.models = [...$("#ml_models").selectedOptions].map((o) => o.value);
  cfg.ml.train_fraction = Number($("#ml_train").value);
  cfg.ml.label_horizon_bars = Number($("#ml_horizon").value);
  cfg.ml.label_threshold_pct = Number($("#ml_threshold").value);

  cfg.ranking_weights = {
    total_return: Number($("#w_return").value),
    win_rate: Number($("#w_winrate").value),
    profit_factor: Number($("#w_pf").value),
    max_drawdown: Number($("#w_dd").value),
    sharpe: Number($("#w_sharpe").value),
  };

  cfg.max_combinations = Number($("#max_combos").value);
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
  $("#run-status").textContent = "running";
  $("#progress-bar").style.width = "0%";
  $("#live-top tbody").innerHTML = "";
  $("#event-log").textContent = "";
  subscribe(runId);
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
  const log = $("#event-log");
  if (ev.type !== "heartbeat" && ev.type !== "_terminal") {
    log.textContent += JSON.stringify(ev) + "\n";
    log.scrollTop = log.scrollHeight;
  }
  if (ev.type === "progress") {
    const pct = ev.total ? (ev.done / ev.total) * 100 : 0;
    $("#progress-bar").style.width = pct + "%";
    $("#p-progress").textContent = `${ev.done} / ${ev.total}`;
    $("#p-eta").textContent = fmtEta(ev.eta_s);
    $("#p-rate").textContent = fmtNum(ev.rate_per_s, 1) + "/s";
  } else if (ev.type === "top") {
    renderLiveTop(ev.top);
  } else if (ev.type === "status") {
    $("#run-status").textContent = ev.status;
    if (TERMINAL_STATUSES.has(ev.status)) {
      closeSse();
    }
  } else if (ev.type === "phase") {
    $("#p-phase").textContent = ev.phase;
  } else if (ev.type === "_terminal") {
    closeSse();
  }
}

function renderLiveTop(rows) {
  const tbody = $("#live-top tbody");
  tbody.innerHTML = "";
  rows.forEach((r) => {
    const m = r.metrics;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${r.rank}</td>
      <td>${r.symbol}</td>
      <td>${r.strategy}<br><small class="muted">${JSON.stringify(r.params)}</small></td>
      <td class="${m.total_return >= 0 ? "good" : "bad"}">${fmtPct(m.total_return)}</td>
      <td>${fmtPct(m.win_rate)}</td>
      <td>${fmtNum(m.profit_factor)}</td>
      <td class="bad">${fmtPct(m.max_drawdown)}</td>
      <td>${fmtNum(m.sharpe)}</td>
      <td>${m.trade_count}</td>
      <td><strong>${fmtNum(r.score, 3)}</strong></td>
    `;
    tbody.appendChild(tr);
  });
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
    const topText = (r.top_by_score || []).map((t) => `${t.symbol}/${t.strategy}`).join(", ") || "—";
    tr.innerHTML = `
      <td><code>${r.run_id}</code></td>
      <td>${r.status || "—"}</td>
      <td>${(r.symbols || []).join(", ")}</td>
      <td>${r.interval || "—"}</td>
      <td>${r.period ? `${r.period.start} → ${r.period.end}` : "—"}</td>
      <td>${r.total_combinations_tested || 0} / ${r.total_combinations_planned || 0}</td>
      <td><small>${topText}</small></td>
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
