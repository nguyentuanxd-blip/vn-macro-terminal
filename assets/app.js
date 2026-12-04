/* VN Macro Terminal V2.5 — Client-Side Engine & Interactive Dashboard */

const PILLARS = [
  { id: "all", label: "Tất cả" },
  { id: "monetary", label: "Tiền tệ & Lãi suất" },
  { id: "fx", label: "Tỷ giá & Ngoại hối" },
  { id: "real_macro", label: "Vĩ mô thực" },
  { id: "policy", label: "Chính sách" },
  { id: "commodity", label: "Hàng hóa" },
  { id: "global", label: "Quốc tế" }
];
const PILLAR_LABELS = Object.fromEntries(PILLARS.map(p => [p.id, p.label]));

const FREQUENCIES = [
  { id: "all", label: "Mọi tần suất" },
  { id: "daily", label: "Ngày" },
  { id: "weekly", label: "Tuần" },
  { id: "monthly", label: "Tháng" },
  { id: "quarterly", label: "Quý" }
];

const CHANNEL_LABELS = {
  revenue_demand: "Doanh thu / Cầu",
  margin_spread: "Biên lợi nhuận / Spread",
  wacc_fx: "Chi phí vốn / Tỷ giá",
  valuation_flow: "Định giá / Dòng tiền"
};

const QUICK_SCENARIOS = [
  {
    name: "Nới lỏng & Tăng trưởng",
    sliders: { slider_vn_monetary: -1.8, slider_fx_usd: -1.2, slider_oil_brent: -0.8, slider_china_hrc: 1.2, slider_public_inv: 1.8, slider_us_tariff: -1.0 }
  },
  {
    name: "Cú sốc Tỷ giá & Lãi suất",
    sliders: { slider_vn_monetary: 1.8, slider_fx_usd: 2.0, slider_oil_brent: 0.8, slider_china_hrc: -0.8, slider_public_inv: 0.0, slider_us_tariff: 1.0 }
  },
  {
    name: "Cú sốc Giá dầu & Lạm phát",
    sliders: { slider_vn_monetary: 1.0, slider_fx_usd: 1.0, slider_oil_brent: 2.0, slider_china_hrc: 0.0, slider_public_inv: 0.0, slider_us_tariff: 0.5 }
  },
  {
    name: "Thuế quan Mỹ căng thẳng",
    sliders: { slider_vn_monetary: 0.5, slider_fx_usd: 1.8, slider_oil_brent: -0.8, slider_china_hrc: -1.5, slider_public_inv: 1.0, slider_us_tariff: 2.0 }
  },
  {
    name: "Trung Quốc kích thích & ĐTC",
    sliders: { slider_vn_monetary: -0.8, slider_fx_usd: -0.8, slider_oil_brent: 0.8, slider_china_hrc: 2.0, slider_public_inv: 2.0, slider_us_tariff: -0.5 }
  }
];

const CYCLE_META = {
  recovery: { title: "Pha 1 — Phục hồi (Recovery)", short: "PHỤC HỒI", color: "#38bdf8", leaders: "Chứng khoán, Ngân hàng, Bất động sản, Xây dựng/ĐTC, Bán lẻ" },
  expansion: { title: "Pha 2 — Mở rộng (Expansion)", short: "MỞ RỘNG", color: "#10b981", leaders: "Ngân hàng, Thép, CNTT, Cảng biển/Logistics, Bán lẻ, Xuất khẩu" },
  slowdown: { title: "Pha 3 — Giảm tốc (Slowdown)", short: "GIẢM TỐC", color: "#f59e0b", leaders: "Dầu khí, Phân bón/Hóa chất, Bảo hiểm, Điện/Nước, Vàng" },
  contraction: { title: "Pha 4 — Thu hẹp (Contraction)", short: "THU HẸP", color: "#ef4444", leaders: "Điện/Nước, Bảo hiểm, Tiền gửi, TPCP, Vàng" },
  unknown: { title: "Chưa đủ dữ liệu định vị (Unknown)", short: "TRUNG LẬP", color: "#94a3b8", leaders: "Cần bổ sung tối thiểu 3/6 trục vĩ mô có dữ liệu" }
};

const NEWS_CATS = [
  { id: "all", label: "Tất cả chủ đề" },
  { id: "monetary", label: "Tiền tệ" },
  { id: "fx", label: "Tỷ giá" },
  { id: "policy", label: "Chính sách" },
  { id: "commodity", label: "Hàng hóa" },
  { id: "geopolitics", label: "Địa chính trị" }
];
const NEWS_CAT_LABELS = Object.fromEntries(NEWS_CATS.map(c => [c.id, c.label]));

// App State
let snapshot = null;
let factorsCfg = null;
let matrixCfg = null;

let activePillar = "all";
let activeFreq = "all";
let searchQuery = "";
let activeNewsCat = "all";
let activeNewsImpact = "all";
let activeNewsSector = "all";
let compareDelta = true;

let quickSlidersState = {};
let scenarioFactorScores = {};
let sectorChart = null;
let miniCharts = {};
let currentScenarioSectors = [];
let currentScenarioAssets = [];
let valuationData = null;
let valuationHistoryRows = [];
let valuationMonthlyRows = [];
let valHistoryChart = null;
let valSimWired = false;
let valChartMode = "daily";       // "daily" | "monthly" | "snapshot"
let valTimeframe = "3Y";          // for daily mode
let valMonthlyTimeframe = "ALL";  // "5Y" | "ALL" for monthly mode
let valChartControlsWired = false;

// =========================================================================
// BOOT & DATA LOADING
// =========================================================================
async function loadAllData() {
  const btn = document.getElementById("refreshBtn");
  btn.disabled = true;
  btn.textContent = "Đang tải...";

  try {
    const bust = `t=${Date.now()}`;
    const [snapRes, fRes, mRes, valRes, valCsvRes, valMonthlyRes] = await Promise.all([
      fetch(`./data/macro_latest.json?${bust}`, { cache: "no-store" }),
      fetch(`./config/factors.json?${bust}`, { cache: "no-store" }),
      fetch(`./config/transmission_matrix.json?${bust}`, { cache: "no-store" }),
      fetch(`./data/market_valuation_latest.json?${bust}`, { cache: "no-store" }).catch(() => null),
      fetch(`./data/history/valuation_history.csv?${bust}`, { cache: "no-store" }).catch(() => null),
      fetch(`./data/history/reference/valuation_monthly_average_2018_2026.csv?${bust}`, { cache: "no-store" }).catch(() => null)
    ]);
    if (!snapRes.ok) throw new Error(`Snapshot HTTP ${snapRes.status}`);
    snapshot = await snapRes.json();
    factorsCfg = fRes.ok ? await fRes.json() : { quick_sliders: [], factors: [] };
    matrixCfg = mRes.ok ? await mRes.json() : { sectors: [], asset_channels: [] };
    valuationData = snapshot.market_valuation || (valRes && valRes.ok ? await valRes.json() : null);
    valuationHistoryRows = (valCsvRes && valCsvRes.ok) ? parseValuationCsv(await valCsvRes.text()) : [];
    valuationMonthlyRows = (valMonthlyRes && valMonthlyRes.ok) ? parseValuationCsv(await valMonthlyRes.text()) : [];

    resetScenarioToObserved();
    renderAll();
  } catch (err) {
    console.error("Lỗi tải dữ liệu:", err);
    document.getElementById("updatedAtText").textContent = "Lỗi tải dữ liệu";
  } finally {
    btn.disabled = false;
    btn.textContent = "↻ Làm mới";
  }
}

function resetScenarioToObserved() {
  quickSlidersState = { ...(snapshot.transmission?.quick_slider_defaults || {}) };
  scenarioFactorScores = {};
  const obsFactors = snapshot.transmission?.factors || {};
  Object.keys(obsFactors).forEach(fid => {
    scenarioFactorScores[fid] = obsFactors[fid].observed_score;
  });
}

// =========================================================================
// CLIENT-SIDE TRANSMISSION ENGINE (EXACT PARITY WITH PYTHON)
// =========================================================================
function evaluateClientSectors(factorScores) {
  const obsFactors = snapshot.transmission?.factors || {};
  const sectors = matrixCfg?.sectors || [];
  const results = [];

  for (const sector of sectors) {
    const rels = sector.relations || [];
    const totalWAll = rels.reduce((acc, r) => acc + Math.abs(Number(r.weight)), 0);
    let totalWValid = 0;
    let sumImpact = 0;
    const chRaw = { revenue_demand: 0, margin_spread: 0, wacc_fx: 0, valuation_flow: 0 };
    const drivers = [];

    for (const r of rels) {
      const fscore = factorScores[r.factor_id];
      const fmeta = obsFactors[r.factor_id] || {};
      const w = Number(r.weight);
      const dir = Number(r.direction);

      if (fscore === null || fscore === undefined) {
        drivers.push({
          ...r,
          factor_name: fmeta.name || r.factor_id,
          factor_score: null,
          source_value: fmeta.source_value,
          source_unit: fmeta.source_unit || "",
          freshness_status: fmeta.freshness_status || "UNAVAILABLE",
          contribution: null
        });
        continue;
      }

      const rawContrib = w * dir * Number(fscore);
      totalWValid += Math.abs(w);
      sumImpact += rawContrib;
      if (r.channel in chRaw) chRaw[r.channel] += rawContrib;

      drivers.push({
        ...r,
        factor_name: fmeta.name || r.factor_id,
        factor_score: Number(Number(fscore).toFixed(2)),
        source_value: fmeta.source_value,
        source_unit: fmeta.source_unit || "",
        freshness_status: fmeta.freshness_status || "FRESH",
        rawContrib
      });
    }

    const coverage = totalWAll > 0 ? totalWValid / totalWAll : 0;
    const lowCoverage = coverage < 0.35;
    let macroScore = null;
    const chScores = { revenue_demand: 0, margin_spread: 0, wacc_fx: 0, valuation_flow: 0 };

    if (totalWValid > 0) {
      macroScore = Math.max(-5, Math.min(5, Number((2.5 * sumImpact / totalWValid).toFixed(2))));
      Object.keys(chRaw).forEach(k => {
        chScores[k] = Number((2.5 * chRaw[k] / totalWValid).toFixed(2));
      });
      drivers.forEach(d => {
        if ("rawContrib" in d) {
          d.contribution = Number((2.5 * d.rawContrib / totalWValid).toFixed(2));
          delete d.rawContrib;
        }
      });
    }

    drivers.sort((a, b) => Math.abs(b.contribution ?? -1) - Math.abs(a.contribution ?? -1));

    results.push({
      id: sector.id,
      name: sector.name,
      tickers: sector.tickers || [],
      macro_score: macroScore,
      weighted_coverage: Number(coverage.toFixed(4)),
      coverage_pct: Number((coverage * 100).toFixed(1)),
      low_coverage: lowCoverage,
      channel_scores: chScores,
      top_drivers: drivers
    });
  }

  results.sort((a, b) => (b.macro_score ?? -999) - (a.macro_score ?? -999));
  return results;
}

function evaluateClientAssets(factorScores) {
  const assets = matrixCfg?.asset_channels || [];
  return assets.map(a => {
    const weights = a.weights || {};
    let totalValid = 0;
    let sum = 0;
    Object.entries(weights).forEach(([fid, w]) => {
      const fscore = factorScores[fid];
      if (fscore !== null && fscore !== undefined) {
        totalValid += Math.abs(Number(w));
        sum += Number(w) * Number(fscore);
      }
    });
    const score = totalValid > 0 ? Math.max(-5, Math.min(5, Number((2.5 * sum / totalValid).toFixed(2)))) : null;
    let stance = "Thiếu dữ liệu", signal = "unknown";
    if (score !== null) {
      if (score >= 1.2) { stance = "Tích cực / Tăng tỷ trọng"; signal = "positive"; }
      else if (score <= -1.2) { stance = "Thận trọng / Giảm tỷ trọng"; signal = "negative"; }
      else { stance = "Trung tính / Chọn lọc"; signal = "neutral"; }
    }
    return { ...a, score, stance, signal };
  });
}

// =========================================================================
// RENDER ALL
// =========================================================================
function renderAll() {
  renderHeader();
  renderDailyBrief();
  renderPillarStrip();
  renderFreqFilters();
  renderIndicators();
  renderScenarios();
  renderQuickSliders();
  renderAll18Factors();
  recomputeAndRenderMatrix();
  renderCycleTab();
  renderNewsControls();
  renderNewsGrid();
  renderMarketValuation();
}

function renderHeader() {
  const indMap = Object.fromEntries((snapshot.indicators || []).map(i => [i.id, i]));
  const meta = snapshot.meta || {};
  document.getElementById("updatedAtText").textContent = snapshot.updated_at || "N/A";
  document.getElementById("snapshotIdBadge").textContent = `Snapshot: ${snapshot.snapshot_id || "—"}`;

  // Client-side 24h STALE warning check
  const agePill = document.getElementById("snapshotAgePill");
  if (snapshot.generated_at_iso) {
    const ageHours = (Date.now() - Date.parse(snapshot.generated_at_iso)) / 3600000;
    if (ageHours > 24) {
      agePill.classList.add("stale-warn");
      document.getElementById("updatedAtText").textContent = `⚠ STALE (${Math.floor(ageHours)}h trước) — ${snapshot.updated_at}`;
    } else {
      agePill.classList.remove("stale-warn");
    }
  }

  const healthPill = document.getElementById("dataHealthPill");
  const reasonLabels = {
    yfinance: "Yahoo Finance", vietcombank: "Vietcombank", fred: "FRED", treasury: "U.S. Treasury",
    eia: "EIA", fed_h10: "Fed H.10", rss: "RSS", valuation: "Định giá"
  };
  healthPill.hidden = meta.data_status !== "DEGRADED";
  const reasons = (meta.degraded_reasons || []).map(key => reasonLabels[key] || key.replace(/^indicator:/, ""));
  healthPill.textContent = healthPill.hidden ? "" : `DEGRADED · ${reasons.join(", ")}`;

  // AI Status Pill
  const aiMap = {
    PRIMARY: "Primary AI",
    FALLBACK: "Fallback AI",
    CACHED: "Cached AI",
    RULE_BASED_FALLBACK: "Rule-Based"
  };
  document.getElementById("aiStatusPill").innerHTML = `AI: <strong>${escapeHtml(aiMap[meta.ai_status] || meta.ai_status || "—")}</strong>`;

  const cPhase = snapshot.cycle?.cycle_phase || "unknown";
  document.getElementById("kpiCycle").textContent = CYCLE_META[cPhase]?.short || "—";
  const kpiVn = document.getElementById("kpiVnindex");
  if (kpiVn) kpiVn.textContent = valuationData?.vnindex != null ? Number(valuationData.vnindex).toLocaleString("en-US", { maximumFractionDigits: 2 }) : "—";
  const kpiDs = document.getElementById("kpiDepSpread");
  if (kpiDs) kpiDs.textContent = valuationData?.deposit_spread_pp != null ? `${valuationData.deposit_spread_pp >= 0 ? "+" : ""}${Number(valuationData.deposit_spread_pp).toFixed(2)} pp` : "—";
  document.getElementById("kpiOnRate").textContent = indMap.vn_interbank_on?.value != null ? `${indMap.vn_interbank_on.value}%` : "—";
  document.getElementById("kpiUsdVnd").textContent = indMap.usd_vnd_sell?.value != null ? `${Number(indMap.usd_vnd_sell.value).toLocaleString("en-US")}` : "—";
  document.getElementById("kpiDxy").textContent = indMap.dxy?.value != null ? `${indMap.dxy.value}` : "—";
  document.getElementById("kpiBrent").textContent = indMap.brent?.value != null ? `$${indMap.brent.value}` : "—";
  const fcov = meta.factor_coverage || {};
  document.getElementById("kpiCoverage").textContent = `${fcov.valid ?? 0}/${fcov.total ?? 18} (${fcov.pct ?? 0}%)`;
}

function renderDailyBrief() {
  const ul = document.getElementById("dailyBriefList");
  const items = snapshot.daily_brief || [];
  ul.innerHTML = items.length
    ? items.map(b => `<li>${escapeHtml(b)}</li>`).join("")
    : `<li>Chưa có tóm tắt điều hành.</li>`;

  const commBox = document.getElementById("aiCommentaryBox");
  if (snapshot.ai_commentary) {
    commBox.style.display = "block";
    commBox.innerHTML = `<strong>Nhận định bổ trợ:</strong> ${escapeHtml(snapshot.ai_commentary)}`;
  } else {
    commBox.style.display = "none";
  }
}

function renderPillarStrip() {
  const strip = document.getElementById("pillarSummaryStrip");
  const all = snapshot.indicators || [];
  strip.innerHTML = PILLARS.map(p => {
    const list = p.id === "all" ? all : all.filter(i => i.pillar === p.id);
    const pos = list.filter(i => i.signal === "positive").length;
    const neg = list.filter(i => i.signal === "negative").length;
    return `
      <div class="pillar-stat ${activePillar === p.id ? "active" : ""}" data-pillar="${p.id}">
        <div class="pillar-stat-name">${p.label}</div>
        <div class="pillar-stat-nums">
          <span>${list.length} chỉ báo</span>
          <span style="color:#34d399;font-size:11.5px">▲${pos}</span>
          <span style="color:#f87171;font-size:11.5px">▼${neg}</span>
        </div>
      </div>
    `;
  }).join("");

  strip.querySelectorAll(".pillar-stat").forEach(el => {
    el.addEventListener("click", () => {
      activePillar = el.dataset.pillar;
      renderPillarStrip();
      renderIndicators();
    });
  });
}

function renderFreqFilters() {
  const bar = document.getElementById("freqFilters");
  bar.innerHTML = FREQUENCIES.map(f => `
    <button class="chip ${activeFreq === f.id ? "active" : ""}" data-freq="${f.id}" type="button">${f.label}</button>
  `).join("");
  bar.querySelectorAll(".chip").forEach(btn => {
    btn.addEventListener("click", () => {
      activeFreq = btn.dataset.freq;
      renderFreqFilters();
      renderIndicators();
    });
  });
}

function renderIndicators() {
  const grid = document.getElementById("indicatorGrid");
  Object.values(miniCharts).forEach(ch => ch.destroy());
  miniCharts = {};

  const q = searchQuery.trim().toLowerCase();
  const list = (snapshot.indicators || []).filter(ind => {
    if (activePillar !== "all" && ind.pillar !== activePillar) return false;
    if (activeFreq !== "all" && ind.frequency !== activeFreq) return false;
    if (q && !(`${ind.name} ${ind.id} ${ind.source_name}`.toLowerCase().includes(q))) return false;
    return true;
  });

  if (!list.length) {
    grid.innerHTML = `<div class="empty-state">Không tìm thấy chỉ báo khớp bộ lọc.</div>`;
    return;
  }

  const sigLabels = { positive: "Tích cực", neutral: "Trung tính", negative: "Áp lực", unknown: "Chưa rõ" };
  const histSeries = snapshot.history_series || {};

  grid.innerHTML = list.map(ind => {
    const valText = ind.value !== null && ind.value !== undefined
      ? (Math.abs(ind.value) >= 1000 ? Number(ind.value).toLocaleString("en-US") : String(ind.value))
      : "N/A";
    const chgText = ind.change !== null && ind.change !== undefined
      ? `${ind.change > 0 ? "+" : ""}${ind.change}${ind.change_unit === "%" ? "%" : " " + (ind.change_unit || "")}`
      : "—";
    const freshness = ind.observation_status || ind.freshness_status || "UNAVAILABLE";
    const origin = { MANUAL: "MANUAL", LAST_KNOWN_GOOD: "LKG" }[ind.fetch_status];
    const hasHist = Array.isArray(histSeries[ind.id]) && histSeries[ind.id].length >= 1;

    return `
      <article class="ind-card" data-ind-id="${escapeAttr(ind.id)}">
        <div>
          <div class="ind-top">
            <div>
              <div class="ind-meta-line">
                <span>${escapeHtml(PILLAR_LABELS[ind.pillar] || ind.pillar)}</span>
                <span>•</span>
                <span>${escapeHtml(ind.frequency || "")}</span>
              </div>
              <div class="ind-name">${escapeHtml(ind.name)}</div>
            </div>
            <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-end">
              <span class="badge sig-${escapeAttr(ind.signal || "unknown")}">${sigLabels[ind.signal] || "Chưa rõ"}</span>
              <span class="badge fresh-${escapeAttr(freshness)}">${escapeHtml(freshness)}${origin && origin !== freshness ? ` · ${origin}` : ""}</span>
            </div>
          </div>

          <div class="ind-val-row" style="margin-top:8px">
            <div>
              <span class="ind-value">${escapeHtml(valText)}</span>
              <span class="ind-unit">${escapeHtml(ind.unit || "")}</span>
            </div>
            <span class="badge sig-neutral">${escapeHtml(chgText)}</span>
          </div>

          <div class="ind-meta-line" style="margin-top:6px">
            <span>Ngày số liệu: <strong>${escapeHtml(ind.observation_date || "N/A")}</strong></span>
            ${hasHist ? `<span style="color:var(--accent)">• 📈 Xem lịch sử</span>` : ""}
          </div>

          <div class="ind-mini-chart-wrap" id="hist-wrap-${escapeAttr(ind.id)}">
            <canvas id="hist-canvas-${escapeAttr(ind.id)}"></canvas>
          </div>
        </div>

        <div class="ind-footer">
          <span>${escapeHtml(ind.source_name || "")}</span>
          <a class="src-link" href="${safeUrl(ind.source_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Nguồn ↗</a>
        </div>
      </article>
    `;
  }).join("");

  grid.querySelectorAll(".ind-card").forEach(card => {
    card.addEventListener("click", () => {
      const iid = card.dataset.indId;
      const wrap = document.getElementById(`hist-wrap-${iid}`);
      if (!wrap) return;
      const pts = (snapshot.history_series || {})[iid] || [];
      if (!pts.length) return;
      const opening = !wrap.classList.contains("open");
      wrap.classList.toggle("open", opening);
      if (opening && !miniCharts[iid]) {
        const ctx = document.getElementById(`hist-canvas-${iid}`).getContext("2d");
        miniCharts[iid] = new Chart(ctx, {
          type: "line",
          data: {
            labels: pts.map(p => p.date),
            datasets: [{
              data: pts.map(p => p.value),
              borderColor: "#38bdf8",
              backgroundColor: "rgba(56,189,248,0.14)",
              fill: true,
              tension: 0.25,
              pointRadius: pts.length <= 10 ? 3 : 1
            }]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
              x: { ticks: { color: "#64748b", maxTicksLimit: 4, font: { size: 10 } }, grid: { display: false } },
              y: { ticks: { color: "#94a3b8", font: { size: 10 } }, grid: { color: "rgba(148,163,184,0.1)" } }
            }
          }
        });
      }
    });
  });
}

// =========================================================================
// TAB 2: MATRIX & SIMULATION
// =========================================================================
function renderScenarios() {
  const bar = document.getElementById("scenarioBar");
  bar.innerHTML = QUICK_SCENARIOS.map((sc, idx) => `
    <button class="chip" data-sc="${idx}" type="button">${escapeHtml(sc.name)}</button>
  `).join("");
  bar.querySelectorAll(".chip").forEach(btn => {
    btn.addEventListener("click", () => {
      const sc = QUICK_SCENARIOS[Number(btn.dataset.sc)];
      quickSlidersState = { ...sc.sliders };
      applyQuickSlidersTo18Factors();
      renderQuickSliders();
      renderAll18Factors();
      recomputeAndRenderMatrix();
    });
  });
}

function applyQuickSlidersTo18Factors() {
  const obsFactors = snapshot.transmission?.factors || {};
  Object.keys(obsFactors).forEach(fid => {
    scenarioFactorScores[fid] = obsFactors[fid].observed_score;
  });
  for (const sdef of (factorsCfg?.quick_sliders || [])) {
    const sval = quickSlidersState[sdef.id];
    if (sval === undefined || sval === null) continue;
    for (const m of (sdef.maps_to || [])) {
      scenarioFactorScores[m.factor_id] = Math.max(-2, Math.min(2, Number((Number(sval) * Number(m.scale)).toFixed(2))));
    }
  }
}

function renderQuickSliders() {
  const wrap = document.getElementById("quickSlidersContainer");
  wrap.innerHTML = (factorsCfg?.quick_sliders || []).map(s => {
    const val = Number(quickSlidersState[s.id] ?? 0);
    const badgeColor = val > 0 ? "sig-negative" : (val < 0 ? "sig-positive" : "sig-neutral");
    return `
      <div class="slider-item">
        <div class="slider-head">
          <span class="slider-label">${escapeHtml(s.label)}</span>
          <span class="slider-val badge ${badgeColor}" id="qval-${s.id}">${val > 0 ? "+" : ""}${val.toFixed(1)}</span>
        </div>
        <input type="range" min="-2" max="2" step="0.5" value="${val}" data-qslider="${s.id}" />
        <div class="slider-desc"><span>${escapeHtml(s.left_label)}</span><span>${escapeHtml(s.right_label)}</span></div>
      </div>
    `;
  }).join("");

  wrap.querySelectorAll("input[data-qslider]").forEach(inp => {
    inp.addEventListener("input", e => {
      const sid = e.target.dataset.qslider;
      quickSlidersState[sid] = Number(e.target.value);
      applyQuickSlidersTo18Factors();
      renderQuickSliders();
      renderAll18Factors();
      recomputeAndRenderMatrix();
    });
  });
}

function renderAll18Factors() {
  const grid = document.getElementById("all18FactorsGrid");
  const obsFactors = snapshot.transmission?.factors || {};
  grid.innerHTML = (factorsCfg?.factors || []).map(f => {
    const obsVal = obsFactors[f.id]?.observed_score;
    const scVal = scenarioFactorScores[f.id];
    const displayVal = scVal !== null && scVal !== undefined ? Number(scVal) : 0;
    const isNull = scVal === null || scVal === undefined;
    return `
      <div class="slider-item" style="margin-bottom:0">
        <div class="slider-head">
          <span class="slider-label" style="font-size:11.5px">${escapeHtml(f.name)}</span>
          <span class="badge sig-neutral" id="fval-${f.id}">${isNull ? "N/A" : (displayVal > 0 ? "+" : "") + displayVal.toFixed(1)}</span>
        </div>
        <input type="range" min="-2" max="2" step="0.5" value="${displayVal}" data-fslider="${f.id}" />
        <div class="slider-desc">
          <span>${escapeHtml(f.group)}</span>
          <span>Thực tế: ${obsVal !== null && obsVal !== undefined ? (obsVal > 0 ? "+" : "") + obsVal : "N/A"}</span>
        </div>
      </div>
    `;
  }).join("");

  grid.querySelectorAll("input[data-fslider]").forEach(inp => {
    inp.addEventListener("input", e => {
      const fid = e.target.dataset.fslider;
      const val = Number(e.target.value);
      scenarioFactorScores[fid] = val;
      const el = document.getElementById(`fval-${fid}`);
      if (el) el.textContent = `${val > 0 ? "+" : ""}${val.toFixed(1)}`;
      recomputeAndRenderMatrix();
    });
  });
}

function recomputeAndRenderMatrix() {
  const obsSectors = snapshot.transmission?.observed?.sectors || [];
  const obsById = Object.fromEntries(obsSectors.map(s => [s.id, s]));
  currentScenarioSectors = evaluateClientSectors(scenarioFactorScores);
  currentScenarioAssets = evaluateClientAssets(scenarioFactorScores);

  const labels = currentScenarioSectors.map(s =>
    `${s.name} (${s.coverage_pct}%${s.low_coverage ? " ⚠" : ""})`
  );
  const scData = currentScenarioSectors.map(s => s.macro_score ?? 0);
  const obsData = currentScenarioSectors.map(s => obsById[s.id]?.macro_score ?? 0);
  const scColors = scData.map(v => v >= 1.2 ? "#10b981" : (v > 0 ? "#38bdf8" : (v <= -1.2 ? "#ef4444" : "#f59e0b")));

  const datasets = compareDelta
    ? [
        { label: "Thực tế (Observed)", data: obsData, backgroundColor: "rgba(148, 163, 184, 0.42)", borderRadius: 4, barThickness: 10 },
        { label: "Giả lập (Scenario)", data: scData, backgroundColor: scColors, borderRadius: 4, barThickness: 12 }
      ]
    : [
        { label: "Macro Score", data: scData, backgroundColor: scColors, borderRadius: 5, barThickness: 17 }
      ];

  const ctx = document.getElementById("sectorChart").getContext("2d");
  if (sectorChart) {
    sectorChart.data.labels = labels;
    sectorChart.data.datasets = datasets;
    sectorChart.update();
  } else {
    sectorChart = new Chart(ctx, {
      type: "bar",
      data: { labels, datasets },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        onClick: (_, elements) => {
          if (elements && elements.length > 0) {
            const sec = currentScenarioSectors[elements[0].index];
            if (sec) openSectorDrawer(sec);
          }
        },
        plugins: {
          legend: { display: true, labels: { color: "#cbd5e1", font: { size: 11.5 } } },
          tooltip: {
            backgroundColor: "#0f172a",
            borderColor: "#334155",
            borderWidth: 1,
            callbacks: {
              afterBody: items => {
                const idx = items[0].dataIndex;
                const s = currentScenarioSectors[idx];
                const obs = obsById[s.id]?.macro_score;
                const delta = (s.macro_score != null && obs != null) ? (s.macro_score - obs).toFixed(2) : "N/A";
                return `Delta: ${delta > 0 ? "+" : ""}${delta} | Độ phủ: ${s.coverage_pct}% (Bấm để xem chi tiết)`;
              }
            }
          }
        },
        scales: {
          x: { min: -5, max: 5, grid: { color: "rgba(148,163,184,0.12)" }, ticks: { color: "#94a3b8" } },
          y: { grid: { display: false }, ticks: { color: "#e2e8f0", font: { size: 11.5, weight: "600" } } }
        }
      }
    });
  }

  // Clickable sector drill-down pills
  const pillsWrap = document.getElementById("sectorDrillPills");
  pillsWrap.innerHTML = currentScenarioSectors.map(s => {
    const obs = obsById[s.id]?.macro_score;
    const delta = (s.macro_score != null && obs != null) ? Number((s.macro_score - obs).toFixed(2)) : 0;
    const deltaStr = compareDelta && Math.abs(delta) >= 0.05 ? ` (${delta > 0 ? "+" : ""}${delta})` : "";
    return `
      <button class="sector-drill-btn" data-sec-id="${s.id}" type="button">
        <span>${escapeHtml(s.name)}</span>
        <strong style="color:${(s.macro_score ?? 0) >= 0 ? "#34d399" : "#f87171"}">${s.macro_score != null ? (s.macro_score > 0 ? "+" : "") + s.macro_score : "N/A"}${deltaStr}</strong>
      </button>
    `;
  }).join("");

  pillsWrap.querySelectorAll(".sector-drill-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const sec = currentScenarioSectors.find(s => s.id === btn.dataset.secId);
      if (sec) openSectorDrawer(sec);
    });
  });

  // Render 5 Asset Channels
  const obsAssets = Object.fromEntries((snapshot.transmission?.observed?.assets || []).map(a => [a.id, a]));
  const tbody = document.getElementById("assetChannelsBody");
  tbody.innerHTML = currentScenarioAssets.map(a => {
    const oScore = obsAssets[a.id]?.score;
    const d = a.dimensions || {};
    const sub = a.sub_notes
      ? `<div class="sub-notes">
           <div>• <strong>Tiền gửi:</strong> ${escapeHtml(a.sub_notes.deposit)}</div>
           <div>• <strong>TPCP:</strong> ${escapeHtml(a.sub_notes.gov_bond)}</div>
           <div>• <strong>TPDN:</strong> ${escapeHtml(a.sub_notes.corp_bond)}</div>
         </div>`
      : "";
    return `
      <tr>
        <td><strong>${escapeHtml(a.name)}</strong></td>
        <td>
          <div>Thực tế: <strong>${oScore != null ? (oScore > 0 ? "+" : "") + oScore : "N/A"}</strong></div>
          <div>Giả lập: <strong style="color:${(a.score ?? 0) >= 0 ? "#34d399" : "#f87171"}">${a.score != null ? (a.score > 0 ? "+" : "") + a.score : "N/A"}</strong></div>
        </td>
        <td><span class="badge sig-${a.signal}">${escapeHtml(a.stance)}</span></td>
        <td style="font-size:12.5px;color:var(--text-muted)">
          <div><strong>Lãi suất:</strong> ${escapeHtml(d.interest_rate || "")}</div>
          <div><strong>Lạm phát:</strong> ${escapeHtml(d.inflation || "")}</div>
          <div><strong>Thanh khoản:</strong> ${escapeHtml(d.liquidity || "")}</div>
          <div><strong>Tỷ giá:</strong> ${escapeHtml(d.fx_risk || "")}</div>
          ${sub}
        </td>
      </tr>
    `;
  }).join("");
}

// =========================================================================
// SECTOR DRILL-DOWN DRAWER
// =========================================================================
function openSectorDrawer(sector) {
  document.getElementById("drawerSectorName").textContent = `${sector.name} (${(sector.tickers || []).join(", ")})`;
  document.getElementById("drawerSectorMeta").innerHTML =
    `Macro Score: <strong style="color:${(sector.macro_score ?? 0) >= 0 ? "#34d399" : "#f87171"}">${sector.macro_score != null ? (sector.macro_score > 0 ? "+" : "") + sector.macro_score : "N/A"} / 5.0</strong> • Độ phủ trọng số: <strong>${sector.coverage_pct}%</strong> ${sector.low_coverage ? '<span class="badge fresh-STALE">LOW_COVERAGE</span>' : ""}`;

  // 4-channel attribution bars
  const chBars = document.getElementById("drawerChannelBars");
  chBars.innerHTML = Object.entries(CHANNEL_LABELS).map(([key, label]) => {
    const val = Number(sector.channel_scores?.[key] ?? 0);
    const pct = Math.min(100, Math.abs(val) / 5 * 100);
    const color = val >= 0 ? "#10b981" : "#ef4444";
    return `
      <div class="ch-row">
        <span style="color:#e2e8f0;font-weight:600">${label}</span>
        <div class="ch-track"><div class="ch-fill" style="width:${pct}%;background:${color}"></div></div>
        <strong style="text-align:right;color:${color}">${val > 0 ? "+" : ""}${val.toFixed(2)}</strong>
      </div>
    `;
  }).join("");

  // Detailed factor drivers table
  const dBody = document.getElementById("drawerDriversBody");
  dBody.innerHTML = (sector.top_drivers || []).map(d => {
    const cVal = d.contribution;
    const cColor = cVal == null ? "#94a3b8" : (cVal >= 0 ? "#34d399" : "#f87171");
    return `
      <tr>
        <td>
          <strong>${escapeHtml(d.factor_name)}</strong>
          <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px">
            Giá trị: ${d.source_value != null ? escapeHtml(String(d.source_value) + " " + (d.source_unit || "")) : "N/A"} | Điểm: ${d.factor_score != null ? (d.factor_score > 0 ? "+" : "") + d.factor_score : "N/A"}
          </div>
          <div style="margin-top:4px">
            <span class="badge sig-neutral">${escapeHtml(CHANNEL_LABELS[d.channel] || d.channel)}</span>
            <span class="badge fresh-${escapeAttr(d.freshness_status || "UNAVAILABLE")}">${escapeHtml(d.freshness_status || "N/A")}</span>
          </div>
        </td>
        <td style="white-space:nowrap">
          <strong style="font-size:14px;color:${cColor}">${cVal != null ? (cVal > 0 ? "+" : "") + cVal : "N/A"}</strong>
          <div style="font-size:11px;color:var(--text-dim)">w=${d.weight} (${d.direction > 0 ? "Cùng chiều" : "Ngược chiều"})</div>
        </td>
        <td style="font-size:12.5px">
          <div style="color:#e2e8f0">${escapeHtml(d.mechanism)}</div>
          <div style="color:var(--accent);font-size:11.5px;margin-top:4px">
            ⏱ Giá CP: ${escapeHtml(d.lag_market)} • BCTC: ${escapeHtml(d.lag_earnings)}
          </div>
        </td>
        <td style="font-size:12px;color:var(--text-muted)">
          <div><strong style="color:#fbbf24">Ngược chiều:</strong> ${escapeHtml(d.counter_effect)}</div>
          <div style="margin-top:4px"><strong style="color:#f87171">Bác bỏ khi:</strong> ${escapeHtml(d.invalidation)}</div>
        </td>
      </tr>
    `;
  }).join("");

  // Related news
  const related = (snapshot.news || []).filter(n =>
    (n.beneficiaries || []).includes(sector.name) || (n.pressured_sectors || []).includes(sector.name)
  );
  const newsWrap = document.getElementById("drawerNewsList");
  newsWrap.innerHTML = related.length
    ? related.map(n => `
        <div style="background:var(--bg-card);border:1px solid var(--border);border-radius:10px;padding:11px">
          <div style="display:flex;justify-content:space-between;gap:8px;align-items:center">
            <strong style="font-size:13px">${escapeHtml(n.title)}</strong>
            <a class="src-link" href="${safeUrl(n.link)}" target="_blank" rel="noopener noreferrer">Đọc ↗</a>
          </div>
          <div style="font-size:12px;color:var(--text-muted);margin-top:4px">${escapeHtml(n.transmission_mechanism || n.event_summary)}</div>
        </div>
      `).join("")
    : `<div style="font-size:12.5px;color:var(--text-dim)">Chưa có tin vĩ mô mới gắn trực tiếp với ngành ${escapeHtml(sector.name)} trong phiên này.</div>`;

  document.getElementById("sectorDrawerBackdrop").classList.add("open");
}

// =========================================================================
// TAB 3: CYCLE & COMMODITIES
// =========================================================================
function renderCycleTab() {
  const cyc = snapshot.cycle || { cycle_phase: "unknown", axes: [] };
  const phase = cyc.cycle_phase || "unknown";
  const info = CYCLE_META[phase] || CYCLE_META.unknown;

  ["recovery", "expansion", "slowdown", "contraction"].forEach(p => {
    const g = document.getElementById(`quad-${p}`);
    if (!g) return;
    const path = g.querySelector("path");
    const active = p === phase;
    path.setAttribute("fill-opacity", phase === "unknown" ? "0.12" : (active ? "0.52" : "0.14"));
    path.setAttribute("stroke-width", active ? "3.5" : "1.5");
  });
  document.getElementById("clockCenterLabel").textContent = info.short;

  document.getElementById("phaseSummaryBox").innerHTML = `
    <span class="badge" style="background:rgba(56,189,248,0.16);color:${info.color};font-size:12.5px;padding:4px 10px">${info.title}</span>
    <span class="badge sig-neutral" style="margin-left:6px">${cyc.valid_axes_count ?? 0}/6 trục có dữ liệu</span>
    <p style="margin-top:10px;font-size:13.5px;color:#e2e8f0">${escapeHtml(cyc.cycle_reason || "")}</p>
    <p style="margin-top:8px;font-size:12.5px;color:var(--text-muted)"><strong>Nhóm ngành thường dẫn dắt:</strong> ${escapeHtml(info.leaders)}</p>
  `;

  document.getElementById("confirmingList").innerHTML = (cyc.confirming_evidence || []).length
    ? cyc.confirming_evidence.map(e => `<li>${escapeHtml(e)}</li>`).join("")
    : `<li>Chưa có bằng chứng xác nhận.</li>`;

  const conflictItems = [...(cyc.conflicting_evidence || []), ...(cyc.next_watch || []).map(w => `Theo dõi: ${w}`)];
  document.getElementById("conflictingList").innerHTML = conflictItems.length
    ? conflictItems.map(e => `<li>${escapeHtml(e)}</li>`).join("")
    : `<li>Không có tín hiệu trái chiều đáng kể.</li>`;

  document.getElementById("axesTableBody").innerHTML = (cyc.axes || []).map(ax => `
    <tr>
      <td><strong>${escapeHtml(ax.name)}</strong></td>
      <td><strong>${ax.score != null ? (ax.score > 0 ? "+" : "") + ax.score : "N/A"}</strong></td>
      <td><span class="badge ${ax.score == null ? "sig-unknown" : (ax.score >= 0.4 ? "sig-positive" : (ax.score <= -0.4 ? "sig-negative" : "sig-neutral"))}">${escapeHtml(ax.status)}</span></td>
      <td>${Math.round((ax.coverage || 0) * 100)}%</td>
      <td style="color:var(--text-muted)">${escapeHtml((ax.evidence || []).join(" • ") || "Thiếu dữ liệu")}</td>
    </tr>
  `).join("");

  const cBody = document.getElementById("commoditiesTableBody");
  cBody.innerHTML = (snapshot.commodities_cycle || []).map(c => `
    <tr>
      <td><strong>${escapeHtml(c.group)}</strong></td>
      <td><span class="badge ${c.trend === "up" ? "sig-positive" : (c.trend === "down" ? "sig-negative" : "sig-neutral")}">${escapeHtml(c.momentum)}</span></td>
      <td style="color:#e2e8f0">${escapeHtml(c.spread_structure)}</td>
      <td><span class="badge fresh-STALE">${escapeHtml(c.confidence_label || "PRICE_TREND_ONLY")}</span></td>
      <td style="color:#7dd3fc;font-weight:600">${escapeHtml(c.sensitive_stocks)}</td>
      <td style="color:var(--text-muted);font-size:12.5px">${escapeHtml(c.reversal_condition)}</td>
    </tr>
  `).join("");
}

// =========================================================================
// TAB 4: NEWS & POLICY
// =========================================================================
function renderNewsControls() {
  const catBar = document.getElementById("newsCatFilters");
  catBar.innerHTML = NEWS_CATS.map(c => `
    <button class="chip ${activeNewsCat === c.id ? "active" : ""}" data-ncat="${c.id}" type="button">${c.label}</button>
  `).join("");
  catBar.querySelectorAll(".chip").forEach(btn => {
    btn.addEventListener("click", () => {
      activeNewsCat = btn.dataset.ncat;
      renderNewsControls();
      renderNewsGrid();
    });
  });

  const impBar = document.getElementById("newsImpactFilters");
  impBar.innerHTML = [
    { id: "all", label: "Mọi tác động" },
    { id: "high", label: "Cao" },
    { id: "medium", label: "Trung bình" }
  ].map(i => `
    <button class="chip ${activeNewsImpact === i.id ? "active" : ""}" data-nimp="${i.id}" type="button">${i.label}</button>
  `).join("");
  impBar.querySelectorAll(".chip").forEach(btn => {
    btn.addEventListener("click", () => {
      activeNewsImpact = btn.dataset.nimp;
      renderNewsControls();
      renderNewsGrid();
    });
  });

  const sel = document.getElementById("newsSectorFilter");
  if (sel.options.length <= 1 && matrixCfg?.sectors) {
    matrixCfg.sectors.forEach(s => {
      const opt = document.createElement("option");
      opt.value = s.name;
      opt.textContent = s.name;
      sel.appendChild(opt);
    });
  }
}

function renderNewsGrid() {
  const grid = document.getElementById("newsGrid");
  const list = (snapshot.news || []).filter(n => {
    if (activeNewsCat !== "all" && n.category !== activeNewsCat) return false;
    if (activeNewsImpact !== "all" && n.impact !== activeNewsImpact) return false;
    if (activeNewsSector !== "all") {
      const allSecs = [...(n.beneficiaries || []), ...(n.pressured_sectors || [])];
      if (!allSecs.includes(activeNewsSector)) return false;
    }
    return true;
  });

  if (!list.length) {
    grid.innerHTML = `<div class="empty-state">Không có tin tức khớp bộ lọc hiện tại.</div>`;
    return;
  }

  grid.innerHTML = list.map(n => `
    <article class="news-card">
      <div>
        <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <span class="badge ${n.impact === "high" ? "sig-negative" : "fresh-STALE"}">${n.impact === "high" ? "Tác động Cao" : "Trung bình"}</span>
            <span class="badge fresh-MANUAL">${escapeHtml(NEWS_CAT_LABELS[n.category] || n.category)}</span>
          </div>
          <span style="font-size:11.5px;color:var(--text-dim)">${escapeHtml(n.source || "")}</span>
        </div>

        <h3 class="news-title">${escapeHtml(n.title)}</h3>

        <div class="news-chain" style="margin-top:10px">
          <div><strong>Sự kiện:</strong> ${escapeHtml(n.event_summary)}</div>
          <div><strong>Cơ chế truyền dẫn:</strong> ${escapeHtml(n.transmission_mechanism)}</div>
          <div>
            <strong>Hưởng lợi:</strong>
            ${(n.beneficiaries || []).length ? n.beneficiaries.map(s => `<span class="badge sig-positive">${escapeHtml(s)}</span>`).join(" ") : "—"}
          </div>
          <div>
            <strong>Chịu áp lực:</strong>
            ${(n.pressured_sectors || []).length ? n.pressured_sectors.map(s => `<span class="badge sig-negative">${escapeHtml(s)}</span>`).join(" ") : "—"}
          </div>
          <div><strong>Độ trễ:</strong> ${escapeHtml(n.expected_lag || "—")} • <strong>Theo dõi tiếp:</strong> ${escapeHtml(n.watch_confirmation || "—")}</div>
        </div>
      </div>

      <div class="ind-footer">
        <span>${escapeHtml((n.published_at || "").slice(0, 26))}</span>
        <a class="src-link" href="${safeUrl(n.link)}" target="_blank" rel="noopener noreferrer">Đọc bài gốc ↗</a>
      </div>
    </article>
  `).join("");
}

// =========================================================================
// XSS-SAFE ESCAPING & EVENTS
// =========================================================================
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escapeAttr(str) {
  return escapeHtml(str);
}

function safeUrl(url) {
  const s = String(url ?? "").trim();
  return (s.startsWith("https://") || s.startsWith("http://")) ? escapeHtml(s) : "#";
}

// Wire UI listeners
document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "tab-matrix" && sectorChart) sectorChart.resize();
    if (btn.dataset.tab === "tab-valuation" && valHistoryChart) valHistoryChart.resize();
  });
});

document.getElementById("indicatorSearch").addEventListener("input", e => {
  searchQuery = e.target.value;
  renderIndicators();
});

document.getElementById("compareDeltaToggle").addEventListener("change", e => {
  compareDelta = e.target.checked;
  recomputeAndRenderMatrix();
});

document.getElementById("resetObservedBtn").addEventListener("click", () => {
  resetScenarioToObserved();
  renderQuickSliders();
  renderAll18Factors();
  recomputeAndRenderMatrix();
});

document.getElementById("toggleAllFactorsBtn").addEventListener("click", () => {
  const panel = document.getElementById("all18FactorsPanel");
  const open = panel.style.display === "none";
  panel.style.display = open ? "block" : "none";
  document.getElementById("toggleAllFactorsBtn").textContent = open
    ? "▲ Thu gọn bảng 18 Factor"
    : "▼ Mở rộng chỉnh chi tiết cả 18 Factor";
});

document.getElementById("newsSectorFilter").addEventListener("change", e => {
  activeNewsSector = e.target.value;
  renderNewsGrid();
});

document.getElementById("closeDrawerBtn").addEventListener("click", () => {
  document.getElementById("sectorDrawerBackdrop").classList.remove("open");
});

document.getElementById("sectorDrawerBackdrop").addEventListener("click", e => {
  if (e.target.id === "sectorDrawerBackdrop") {
    document.getElementById("sectorDrawerBackdrop").classList.remove("open");
  }
});

document.getElementById("refreshBtn").addEventListener("click", loadAllData);

// =========================================================================
// TAB 5: MARKET VALUATION & RISK PREMIUM (V1.0)
// =========================================================================
const VAL_REGIME_STYLE = {
  DEFENSIVE: { label: "DEFENSIVE (< 0 pp)", bg: "rgba(239,68,68,0.2)", color: "#fca5a5", border: "#ef4444" },
  CAUTIOUS: { label: "CAUTIOUS (0 – 1 pp)", bg: "rgba(245,158,11,0.2)", color: "#fde68a", border: "#f59e0b" },
  SELECTIVE_ACCUMULATION: { label: "SELECTIVE ACCUMULATION (1 – 2 pp)", bg: "rgba(56,189,248,0.2)", color: "#7dd3fc", border: "#38bdf8" },
  CONSTRUCTIVE: { label: "CONSTRUCTIVE (2 – 3 pp)", bg: "rgba(16,185,129,0.2)", color: "#6ee7b7", border: "#10b981" },
  ATTRACTIVE: { label: "ATTRACTIVE (3 – 4 pp)", bg: "rgba(34,197,94,0.22)", color: "#86efac", border: "#22c55e" },
  HIGH_ATTRACTIVENESS: { label: "HIGH ATTRACTIVENESS (≥ 4 pp)", bg: "rgba(6,182,212,0.24)", color: "#67e8f9", border: "#06b6d4" },
  SIGNAL_SUSPENDED_STALE_DATA: { label: "⚠ SIGNAL SUSPENDED (STALE / MISSING DATA)", bg: "rgba(239,68,68,0.28)", color: "#fecaca", border: "#ef4444" }
};

function parseCsvLine(line) {
  const out = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') { cur += '"'; i++; }
      else inQuotes = !inQuotes;
    } else if (ch === "," && !inQuotes) {
      out.push(cur);
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur);
  return out;
}

function parseValuationCsv(text) {
  const lines = String(text || "").split(/\r?\n/).filter(l => l.trim().length > 0);
  if (lines.length < 2) return [];
  const headers = parseCsvLine(lines[0]).map(h => h.trim());
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    const cols = parseCsvLine(lines[i]);
    const obj = {};
    headers.forEach((h, idx) => { obj[h] = (cols[idx] ?? "").trim(); });
    if (obj.date) {
      const toNum = v => { const n = parseFloat(v); return Number.isFinite(n) ? n : null; };
      rows.push({
        date: obj.date,
        vnindex: toNum(obj.vnindex),
        pe_ttm: toNum(obj.pe_ttm),
        pb: toNum(obj.pb),
        deposit_rate_12m_pct: toNum(obj.deposit_rate_12m_pct),
        big4_deposit_rate_12m_pct: toNum(obj.big4_deposit_rate_12m_pct),
        government_bond_10y_pct: toNum(obj.government_bond_10y_pct)
      });
    }
  }
  return rows;
}

function qualityBadgeHtml(status) {
  const s = String(status || "MISSING").toUpperCase();
  const clsMap = {
    FRESH: "fresh-FRESH",
    FALLBACK: "fresh-MANUAL",
    STALE: "fresh-STALE",
    MISSING: "fresh-UNAVAILABLE"
  };
  return `<span class="badge ${clsMap[s] || "fresh-UNAVAILABLE"}">${escapeHtml(s)}</span>`;
}

function fmtNum(v, dec = 2, suffix = "", signed = false) {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return "N/A";
  const n = Number(v);
  const sign = signed && n > 0 ? "+" : "";
  return `${sign}${n.toFixed(dec)}${suffix}`;
}

function renderMarketValuation() {
  const mv = valuationData;
  const bannerEl = document.getElementById("valRegimeBanner");
  if (!bannerEl) return;

  if (!mv) {
    bannerEl.innerHTML = `<div class="val-regime-banner regime-suspended">Chưa có dữ liệu <code>market_valuation</code> trong snapshot hiện tại.</div>`;
    return;
  }

  document.getElementById("valAsOfBadge").textContent = `Cập nhật: ${mv.as_of || "—"}`;

  // C. Regime Panel
  const regKey = mv.valuation_regime || "SIGNAL_SUSPENDED_STALE_DATA";
  const regSt = VAL_REGIME_STYLE[regKey] || VAL_REGIME_STYLE.SIGNAL_SUSPENDED_STALE_DATA;
  const suspended = regKey === "SIGNAL_SUSPENDED_STALE_DATA";
  bannerEl.innerHTML = `
    <div class="val-regime-banner ${suspended ? "regime-suspended" : ""}">
      <div>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:6px">Trạng thái theo <code>deposit_spread_pp</code> (chưa backtest)</div>
        <span class="val-regime-badge" style="background:${regSt.bg};color:${regSt.color};border:1px solid ${regSt.border}">
          ${escapeHtml(regSt.label)}
        </span>
      </div>
      <div style="text-align:right">
        <div style="font-size:12px;color:var(--text-muted)">Deposit Spread hiện tại</div>
        <div style="font-size:24px;font-weight:800;color:${regSt.color}">
          ${fmtNum(mv.deposit_spread_pp, 2, " pp", true)}
        </div>
      </div>
    </div>
  `;

  const tr = mv.spread_trend || {};
  const dq = mv.data_quality || {};
  const hs = mv.historical_stats || {};
  const pe3y = hs.pe_3y_daily || {};
  const pe5m = hs.pe_5y_monthly_ref || {};
  const pePctLabel = mv.pe_percentile != null
    ? `3Y Daily: ${Number(mv.pe_percentile).toFixed(1)}% (Z: ${mv.pe_zscore != null ? (mv.pe_zscore >= 0 ? "+" : "") + Number(mv.pe_zscore).toFixed(2) : "—"}, ${dq.valid_pe_sessions ?? 0} phiên)`
    : `INSUFFICIENT_HISTORY (${dq.valid_pe_sessions ?? 0}/250 phiên)`;
  const pe5yLabel = pe5m.status === "READY"
    ? `5Y Monthly Ref: ${Number(pe5m.percentile).toFixed(1)}% (Z: ${pe5m.zscore != null ? (pe5m.zscore >= 0 ? "+" : "") + Number(pe5m.zscore).toFixed(2) : "—"}, ${pe5m.n_obs} tháng)`
    : `5Y Daily: ${hs.pe_5y_daily?.n_obs ?? 0}/750 phiên`;

  document.getElementById("valRegimeMetaGrid").innerHTML = `
    <div class="val-meta-box">
      <div class="val-meta-label">Thay đổi Deposit Spread (20 / 60 phiên)</div>
      <div class="val-meta-val">${fmtNum(tr.deposit_spread_chg_20d_pp, 2, " pp", true)} / ${fmtNum(tr.deposit_spread_chg_60d_pp, 2, " pp", true)}</div>
    </div>
    <div class="val-meta-box">
      <div class="val-meta-label">Thay đổi Bond Spread (20 / 60 phiên)</div>
      <div class="val-meta-val">${fmtNum(tr.bond_spread_chg_20d_pp, 2, " pp", true)} / ${fmtNum(tr.bond_spread_chg_60d_pp, 2, " pp", true)}</div>
    </div>
    <div class="val-meta-box">
      <div class="val-meta-label">Phân vị &amp; Z-Score P/E (3Y Daily)</div>
      <div class="val-meta-val">${escapeHtml(pePctLabel)}</div>
    </div>
    <div class="val-meta-box">
      <div class="val-meta-label">Tham chiếu 5Y &amp; Xu hướng lãi suất</div>
      <div class="val-meta-val">${escapeHtml(pe5yLabel)} • LS: ${escapeHtml(tr.interest_rate_trend || "INSUFFICIENT_HISTORY")}</div>
    </div>
  `;

  // A. KPI Cards
  const src = mv.sources || {};
  const wpeRef = src.pe_reference_worldperatio;
  const peSubParts = [`P/B: <strong>${fmtNum(mv.pb, 2, "x")}</strong>`];
  if (wpeRef && wpeRef.value != null) {
    peSubParts.push(`Tham khảo WorldPERatio: ${Number(wpeRef.value).toFixed(2)}x (${escapeHtml(wpeRef.observed_date || "—")})`);
  }
  const depMeanRef = src.deposit_rate_12m_pct?.mean_10b_pct_reference;
  const depSub = `Big 4 (Trung vị): <strong>${fmtNum(mv.big4_deposit_rate_12m_pct, 2, "%")}</strong>` +
    (depMeanRef != null ? ` • TB 10 NH (tham khảo): ${Number(depMeanRef).toFixed(2)}%` : "");

  const cards = [
    {
      title: "VN-Index (Đóng cửa)",
      val: mv.vnindex != null ? Number(mv.vnindex).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "N/A",
      sub: "Đơn vị: điểm (HOSE)",
      meta: src.vnindex
    },
    {
      title: "P/E TTM VN-Index",
      val: fmtNum(mv.pe_ttm, 2, "x"),
      sub: peSubParts.join(" • "),
      meta: src.pe_ttm
    },
    {
      title: "Earnings Yield (E/P)",
      val: fmtNum(mv.earnings_yield_pct, 2, "%"),
      sub: "Công thức thuần Python: 100 / P/E TTM",
      meta: src.pe_ttm
    },
    {
      title: "Lãi suất Huy động 12M (Trung vị 10 NH)",
      val: fmtNum(mv.deposit_rate_12m_pct, 2, "%"),
      sub: depSub,
      meta: src.deposit_rate_12m_pct
    },
    {
      title: "Lợi suất TPCP Việt Nam 10Y",
      val: fmtNum(mv.government_bond_10y_pct, 2, "%"),
      sub: "Lợi suất trái phiếu chính phủ kỳ hạn 10 năm",
      meta: src.government_bond_10y_pct
    },
    {
      title: "Deposit Spread (E/P − LS 12M)",
      val: fmtNum(mv.deposit_spread_pp, 2, " pp", true),
      sub: "Chênh lệch suất sinh lời cổ phiếu so với tiền gửi 12M",
      meta: {
        source: "Derived (E/P − Median 10 NH)",
        observed_date: src.pe_ttm?.observed_date || src.deposit_rate_12m_pct?.observed_date,
        quality_status: suspended ? "STALE" : (src.pe_ttm?.quality_status || "FRESH")
      }
    },
    {
      title: "Bond Spread (E/P − TPCP 10Y)",
      val: fmtNum(mv.bond_spread_pp, 2, " pp", true),
      sub: "Chênh lệch suất sinh lời cổ phiếu so với TPCP 10Y",
      meta: {
        source: "Derived (E/P − VN10Y)",
        observed_date: src.government_bond_10y_pct?.observed_date || src.pe_ttm?.observed_date,
        quality_status: src.government_bond_10y_pct?.quality_status || "MISSING"
      }
    }
  ];

  document.getElementById("valKpiGrid").innerHTML = cards.map(c => `
    <div class="val-kpi-card">
      <div>
        <div class="val-kpi-top">
          <div class="val-kpi-title">${escapeHtml(c.title)}</div>
          ${qualityBadgeHtml(c.meta?.quality_status)}
        </div>
        <div class="val-kpi-num">${escapeHtml(c.val)}</div>
        <div class="val-kpi-sub">${c.sub}</div>
      </div>
      <div class="val-kpi-foot">
        <span>${escapeHtml((c.meta?.source || "—").slice(0, 38))}</span>
        <span>${escapeHtml(c.meta?.observed_date || "N/A")}</span>
      </div>
    </div>
  `).join("");

  // B. Chart (History or Cold-Start)
  renderValuationChart(mv);

  // D. Interactive Sensitivity Simulator
  initValuationSimulator(mv);

  // Limitations
  document.getElementById("valLimitationsList").innerHTML = (mv.limitations || [])
    .map(l => `<li>${escapeHtml(l)}</li>`)
    .join("");
}

function filterValuationRowsByTimeframe(rows, tf) {
  if (!rows.length || tf === "ALL") return rows;
  const lastDateStr = rows[rows.length - 1].date;
  const lastMs = Date.parse(lastDateStr);
  if (!Number.isFinite(lastMs)) return rows;
  const daysMap = { "6M": 183, "1Y": 366, "3Y": 1096, "5Y": 1827 };
  const cutoffMs = lastMs - (daysMap[tf] || 366) * 86400000;
  return rows.filter(r => {
    const ms = Date.parse(r.date);
    return Number.isFinite(ms) && ms >= cutoffMs;
  });
}

function syncValuationChartButtons() {
  document.querySelectorAll("[data-val-mode]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.valMode === valChartMode);
  });
  const tfBar = document.getElementById("valTimeframeBar");
  if (!tfBar) return;
  if (valChartMode === "snapshot") {
    tfBar.style.display = "none";
    return;
  }
  tfBar.style.display = "flex";
  const activeTf = valChartMode === "monthly" ? valMonthlyTimeframe : valTimeframe;
  document.querySelectorAll("[data-val-tf]").forEach(btn => {
    const tf = btn.dataset.valTf;
    if (valChartMode === "monthly") {
      const allowed = (tf === "5Y" || tf === "ALL");
      btn.style.display = allowed ? "inline-flex" : "none";
      btn.textContent = tf === "ALL" ? "ALL (2018–2026)" : tf;
    } else {
      btn.style.display = "inline-flex";
      btn.textContent = tf;
    }
    btn.classList.toggle("active", tf === activeTf);
  });
}

function wireValuationChartControls() {
  if (valChartControlsWired) return;
  valChartControlsWired = true;
  document.querySelectorAll("[data-val-mode]").forEach(btn => {
    btn.addEventListener("click", () => {
      valChartMode = btn.dataset.valMode;
      syncValuationChartButtons();
      if (valuationData) renderValuationChart(valuationData);
    });
  });
  document.querySelectorAll("[data-val-tf]").forEach(btn => {
    btn.addEventListener("click", () => {
      if (valChartMode === "monthly") {
        valMonthlyTimeframe = btn.dataset.valTf;
      } else {
        valTimeframe = btn.dataset.valTf;
      }
      syncValuationChartButtons();
      if (valuationData) renderValuationChart(valuationData);
    });
  });
}

function renderValuationMonthlyChart(mv, canvas, coldBanner, modeBadge) {
  const mRows = valuationMonthlyRows || [];
  const dRows = valuationHistoryRows || [];

  // Build month-end lookup maps from daily valuation_history.csv (same homogeneous WGB bond source & real Big4 deposit)
  const bondEomByYm = {};
  const big4EomByYm = {};
  for (const r of dRows) {
    const ym = String(r.date || "").slice(0, 7);
    if (!ym) continue;
    if (r.government_bond_10y_pct != null) bondEomByYm[ym] = r.government_bond_10y_pct;
    if (r.big4_deposit_rate_12m_pct != null) big4EomByYm[ym] = r.big4_deposit_rate_12m_pct;
  }

  let seriesRows = mRows.map(r => {
    const ym = String(r.date || "").slice(0, 7);
    const pe = (r.pe_ttm != null && r.pe_ttm > 0) ? r.pe_ttm : null;
    const ey = pe != null ? Number((100 / pe).toFixed(4)) : null;
    const bond = bondEomByYm[ym] ?? null;
    const big4 = big4EomByYm[ym] ?? null;
    const bondSpread = (ey != null && bond != null) ? Number((ey - bond).toFixed(4)) : null;
    return { ym, pe, ey, bond, big4, bondSpread };
  }).filter(r => r.ym);

  if (valMonthlyTimeframe === "5Y" && seriesRows.length > 60) {
    seriesRows = seriesRows.slice(-60);
  }

  coldBanner.style.display = "block";
  coldBanner.innerHTML = `🗓️ <strong>Chu kỳ dài hạn theo tháng:</strong> Dữ liệu bình quân tháng (DuLieuKinhTe 2018–2026) kết hợp TPCP 10Y cuối tháng (WGB) — tách riêng khỏi chuỗi đóng cửa theo ngày.`;
  const rangeTxt = seriesRows.length ? `${seriesRows[0].ym} → ${seriesRows[seriesRows.length - 1].ym}` : "—";
  modeBadge.textContent = `Tháng (${seriesRows.length} tháng • ${rangeTxt})`;

  const labels = seriesRows.map(r => r.ym);
  const peData = seriesRows.map(r => r.pe);
  const eyData = seriesRows.map(r => r.ey);
  const bondData = seriesRows.map(r => r.bond);
  const big4Data = seriesRows.map(r => r.big4);
  const bondSpreadData = seriesRows.map(r => r.bondSpread);

  const spreadPool = bondSpreadData.filter(v => v != null);
  const pePool = peData.filter(v => v != null);
  const minVal = spreadPool.length ? Math.min(...spreadPool, -2) : -2;
  const maxVal = pePool.length ? Math.max(...pePool) + 2 : 22;
  const yMin = Math.floor(minVal / 2) * 2;
  const yMax = Math.ceil(maxVal / 2) * 2;

  const datasets = [
    {
      label: "P/E VN-Index (Bình quân tháng)",
      data: peData,
      borderColor: "#15803d",
      backgroundColor: "#15803d",
      borderWidth: 2,
      tension: 0.18,
      pointRadius: 1.5,
      spanGaps: true,
      fill: false,
      unit: "x"
    },
    {
      label: "Lợi suất thị trường (E/P tháng %)",
      data: eyData,
      borderColor: "#ea580c",
      backgroundColor: "#ea580c",
      borderWidth: 2,
      tension: 0.18,
      pointRadius: 1.5,
      spanGaps: true,
      fill: false,
      unit: "%"
    },
    {
      label: "TPCP 10Y cuối tháng (WGB %)",
      data: bondData,
      borderColor: "rgba(167, 139, 250, 0.85)",
      backgroundColor: "rgba(167, 139, 250, 0.85)",
      borderWidth: 1.5,
      borderDash: [5, 4],
      tension: 0.18,
      pointRadius: 0,
      spanGaps: true,
      fill: false,
      unit: "%"
    }
  ];

  // Optional real Big4 12M deposit segment (only actual non-null months; spanGaps=false so zero fake bridge!)
  if (big4Data.some(v => v != null)) {
    datasets.push({
      label: "LS Big4 12M cuối tháng (AriStock %)",
      data: big4Data,
      borderColor: "#3b82f6",
      backgroundColor: "#3b82f6",
      borderWidth: 1.8,
      tension: 0.15,
      pointRadius: 2,
      spanGaps: false,
      fill: false,
      unit: "%"
    });
  }

  datasets.push({
    label: "Bond Spread (E/P − TPCP 10Y)",
    data: bondSpreadData,
    borderColor: "rgba(34, 197, 94, 0.85)",
    borderWidth: 1.6,
    tension: 0.18,
    pointRadius: 0,
    spanGaps: true,
    fill: {
      target: "origin",
      above: "rgba(34, 197, 94, 0.28)",
      below: "rgba(239, 68, 68, 0.28)"
    },
    unit: "pp"
  });

  valHistoryChart = new Chart(canvas.getContext("2d"), {
    type: "line",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: "#cbd5e1", boxWidth: 14, font: { size: 11.5 } } },
        tooltip: {
          callbacks: {
            title: items => (items.length ? `Tháng ${items[0].label}` : ""),
            label: ctx => {
              const v = ctx.parsed.y;
              if (v === null || v === undefined) return null;
              const u = ctx.dataset.unit || "";
              const sign = (u === "pp" && v > 0) ? "+" : "";
              return `${ctx.dataset.label}: ${sign}${v.toFixed(2)} ${u}`;
            }
          }
        }
      },
      scales: {
        x: {
          ticks: { color: "#94a3b8", maxTicksLimit: 12 },
          grid: { color: "rgba(148,163,184,0.08)" }
        },
        y: {
          type: "linear",
          position: "right",
          min: yMin,
          max: yMax,
          ticks: {
            stepSize: 2,
            color: "#cbd5e1",
            callback: v => `${v}`
          },
          grid: {
            color: ctx => (ctx.tick?.value === 0 ? "rgba(226, 232, 240, 0.78)" : "rgba(148,163,184,0.12)"),
            lineWidth: ctx => (ctx.tick?.value === 0 ? 1.8 : 1)
          }
        }
      }
    }
  });
}

function renderValuationChart(mv) {
  wireValuationChartControls();
  syncValuationChartButtons();
  const canvas = document.getElementById("valHistoryChart");
  if (!canvas || typeof Chart === "undefined") return;
  if (valHistoryChart) {
    valHistoryChart.destroy();
    valHistoryChart = null;
  }

  const coldBanner = document.getElementById("valColdStartBanner");
  const modeBadge = document.getElementById("valChartModeBadge");

  if (valChartMode === "monthly") {
    renderValuationMonthlyChart(mv, canvas, coldBanner, modeBadge);
    return;
  }

  const allRows = valuationHistoryRows || [];
  const cntVn = allRows.filter(r => r.vnindex != null).length;
  const cntPe = allRows.filter(r => r.pe_ttm != null).length;
  const cntDep10 = allRows.filter(r => r.deposit_rate_12m_pct != null).length;
  const cntBig4 = allRows.filter(r => r.big4_deposit_rate_12m_pct != null).length;
  const cntBond = allRows.filter(r => r.government_bond_10y_pct != null).length;
  const cntDepSpread10 = allRows.filter(r => r.pe_ttm != null && r.pe_ttm > 0 && r.deposit_rate_12m_pct != null).length;
  const cntDepSpreadBig4 = allRows.filter(r => r.pe_ttm != null && r.pe_ttm > 0 && r.big4_deposit_rate_12m_pct != null).length;

  // Use Snapshot comparison bar chart if user selected Snapshot mode OR if fewer than 2 rows have any valuation/bond history
  if (valChartMode === "snapshot" || (cntPe < 2 && cntBond < 2)) {
    coldBanner.style.display = "block";
    coldBanner.innerHTML = `📊 <strong>Chế độ Snapshot hiện tại:</strong> Lịch sử đang có — VN-Index: <strong>${cntVn}</strong> phiên • P/E TTM: <strong>${cntPe}</strong> phiên • TPCP 10Y (WGB): <strong>${cntBond}</strong> phiên • LS Big4 12M: <strong>${cntBig4}</strong> phiên • LS 10 NH: <strong>${cntDep10}</strong> phiên.`;
    modeBadge.textContent = `Snapshot Hiện tại`;

    const labels = ["Earnings Yield (E/P)", "LS Huy động 12M", "TPCP 10Y", "Deposit Spread", "Bond Spread"];
    const dataVals = [
      mv.earnings_yield_pct ?? 0,
      mv.deposit_rate_12m_pct ?? 0,
      mv.government_bond_10y_pct ?? 0,
      mv.deposit_spread_pp ?? 0,
      mv.bond_spread_pp ?? 0
    ];
    const colors = [
      "rgba(234, 88, 12, 0.85)",
      "rgba(59, 130, 246, 0.85)",
      "rgba(167, 139, 250, 0.85)",
      (mv.deposit_spread_pp ?? 0) >= 0 ? "rgba(34, 197, 94, 0.85)" : "rgba(239, 68, 68, 0.85)",
      (mv.bond_spread_pp ?? 0) >= 0 ? "rgba(6, 182, 212, 0.85)" : "rgba(239, 68, 68, 0.85)"
    ];

    valHistoryChart = new Chart(canvas.getContext("2d"), {
      type: "bar",
      data: {
        labels,
        datasets: [{
          label: "Giá trị hiện tại (% / pp)",
          data: dataVals,
          backgroundColor: colors,
          borderRadius: 6
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: ctx => `${ctx.parsed.y.toFixed(2)} ${ctx.dataIndex >= 3 ? "pp" : "%"}`
            }
          }
        },
        scales: {
          x: { ticks: { color: "#cbd5e1", font: { size: 11.5 } }, grid: { display: false } },
          y: {
            position: "right",
            ticks: { color: "#94a3b8", callback: v => `${v}%` },
            grid: { color: ctx => (ctx.tick?.value === 0 ? "#94a3b8" : "rgba(148,163,184,0.12)") }
          }
        }
      }
    });
    return;
  }

  // 3-Tier Unified-Right-Axis Historical Chart
  const filtered = filterValuationRowsByTimeframe(allRows, valTimeframe);
  const chartRows = filtered.filter(
    r => r.pe_ttm != null || r.deposit_rate_12m_pct != null || r.big4_deposit_rate_12m_pct != null || r.government_bond_10y_pct != null
  );

  // Use 10-bank Deposit Spread if >= 10 paired sessions; else Big4 Deposit Spread if >= 2 paired sessions; else Bond Spread
  const useDep10Spread = cntDepSpread10 >= 10;
  const useBig4Spread = !useDep10Spread && cntDepSpreadBig4 >= 2;
  coldBanner.style.display = "block";
  coldBanner.innerHTML = `✅ <strong>Độ phủ lịch sử thật (${valTimeframe}):</strong> VN-Index <strong>${cntVn}</strong> phiên • TPCP 10Y (WGB) <strong>${cntBond}</strong> phiên • P/E TTM <strong>${cntPe}</strong> phiên • LS Big4 12M (AriStock) <strong>${cntBig4}</strong> phiên • LS 10 NH (CafeF) <strong>${cntDep10}</strong> phiên.`;
  modeBadge.textContent = `3 Tầng • ${valTimeframe} (${chartRows.length} phiên)`;

  const labels = chartRows.map(r => r.date);
  const peData = chartRows.map(r => r.pe_ttm);
  const eyData = chartRows.map(r => (r.pe_ttm != null && r.pe_ttm > 0) ? Number((100 / r.pe_ttm).toFixed(4)) : null);
  const depLineData = chartRows.map(r => useDep10Spread ? r.deposit_rate_12m_pct : (r.big4_deposit_rate_12m_pct ?? r.deposit_rate_12m_pct));
  const bondData = chartRows.map(r => r.government_bond_10y_pct);
  const spreadData = chartRows.map(r => {
    if (r.pe_ttm == null || r.pe_ttm <= 0) return null;
    const ey = 100 / r.pe_ttm;
    if (useDep10Spread) return r.deposit_rate_12m_pct != null ? Number((ey - r.deposit_rate_12m_pct).toFixed(4)) : null;
    if (useBig4Spread) {
      const dr = r.big4_deposit_rate_12m_pct ?? r.deposit_rate_12m_pct;
      return dr != null ? Number((ey - dr).toFixed(4)) : null;
    }
    return r.government_bond_10y_pct != null ? Number((ey - r.government_bond_10y_pct).toFixed(4)) : null;
  });
  const spreadLabel = useDep10Spread
    ? "Deposit Spread (E/P − LS 12M)"
    : (useBig4Spread ? "Deposit Spread (E/P − LS Big4 12M)" : "Bond Spread (E/P − TPCP 10Y)");
  const depLineLabel = useDep10Spread ? "Lãi suất huy động 12M (%)" : "LS huy động Big4 12M (%)";

  // Unified right Y-axis bounds: [min(spread, -2), max(pe) + 2], step 2
  const spreadPool = spreadData.filter(v => v != null);
  const pePool = peData.filter(v => v != null);
  const minVal = spreadPool.length ? Math.min(...spreadPool, -2) : -2;
  const maxVal = pePool.length ? Math.max(...pePool) + 2 : 18;
  const yMin = Math.floor(minVal / 2) * 2;
  const yMax = Math.ceil(maxVal / 2) * 2;

  const datasets = [
    {
      label: "VN-Index P/E (TTM)",
      data: peData,
      borderColor: "#15803d",
      backgroundColor: "#15803d",
      borderWidth: 2,
      tension: 0.15,
      pointRadius: pePool.length <= 40 ? 2.5 : 0,
      spanGaps: true,
      fill: false,
      unit: "x"
    },
    {
      label: "Lợi suất thị trường (E/P %)",
      data: eyData,
      borderColor: "#ea580c",
      backgroundColor: "#ea580c",
      borderWidth: 2,
      tension: 0.15,
      pointRadius: pePool.length <= 40 ? 2 : 0,
      spanGaps: true,
      fill: false,
      unit: "%"
    },
    {
      label: depLineLabel,
      data: depLineData,
      borderColor: "#3b82f6",
      backgroundColor: "#3b82f6",
      borderWidth: 2,
      tension: 0.15,
      pointRadius: cntBig4 <= 5 ? 4 : 0,
      spanGaps: true,
      fill: false,
      unit: "%"
    },
    {
      label: "TPCP 10Y (WGB %)",
      data: bondData,
      borderColor: "rgba(167, 139, 250, 0.72)",
      backgroundColor: "rgba(167, 139, 250, 0.72)",
      borderWidth: 1.5,
      borderDash: [5, 4],
      tension: 0.15,
      pointRadius: 0,
      spanGaps: true,
      fill: false,
      unit: "%"
    },
    {
      label: spreadLabel,
      data: spreadData,
      borderColor: "rgba(34, 197, 94, 0.85)",
      borderWidth: 1.6,
      tension: 0.15,
      pointRadius: 0,
      spanGaps: true,
      fill: {
        target: "origin",
        above: "rgba(34, 197, 94, 0.28)",
        below: "rgba(239, 68, 68, 0.28)"
      },
      unit: "pp"
    }
  ];

  valHistoryChart = new Chart(canvas.getContext("2d"), {
    type: "line",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: "#cbd5e1", boxWidth: 14, font: { size: 11.5 } } },
        tooltip: {
          callbacks: {
            label: ctx => {
              const v = ctx.parsed.y;
              if (v === null || v === undefined) return null;
              const u = ctx.dataset.unit || "";
              const sign = (u === "pp" && v > 0) ? "+" : "";
              return `${ctx.dataset.label}: ${sign}${v.toFixed(2)} ${u}`;
            }
          }
        }
      },
      scales: {
        x: {
          ticks: { color: "#94a3b8", maxTicksLimit: 10 },
          grid: { color: "rgba(148,163,184,0.08)" }
        },
        y: {
          type: "linear",
          position: "right",
          min: yMin,
          max: yMax,
          ticks: {
            stepSize: 2,
            color: "#cbd5e1",
            callback: v => `${v}`
          },
          grid: {
            color: ctx => (ctx.tick?.value === 0 ? "rgba(226, 232, 240, 0.75)" : "rgba(148,163,184,0.12)"),
            lineWidth: ctx => (ctx.tick?.value === 0 ? 1.8 : 1)
          }
        }
      }
    }
  });
}

function setSimulatorValues(depRate, reqSpread, epsGrowth) {
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const d = clamp(Number(depRate), 3.0, 12.0);
  const s = clamp(Number(reqSpread), -2.0, 8.0);
  const e = clamp(Number(epsGrowth), -30, 40);

  document.getElementById("simDepositRange").value = d.toFixed(1);
  document.getElementById("simDepositInput").value = d.toFixed(1);
  document.getElementById("simSpreadRange").value = s.toFixed(1);
  document.getElementById("simSpreadInput").value = s.toFixed(1);
  document.getElementById("simEpsRange").value = String(Math.round(e));
  document.getElementById("simEpsInput").value = String(Math.round(e));
  computeAndRenderValuationSim();
}

function computeAndRenderValuationSim() {
  const mv = valuationData;
  const curIdx = Number(mv?.vnindex);
  const curPe = Number(mv?.pe_ttm);
  const depRate = parseFloat(document.getElementById("simDepositInput").value);
  const reqSpread = parseFloat(document.getElementById("simSpreadInput").value);
  const epsGrowth = parseFloat(document.getElementById("simEpsInput").value);

  const warnEl = document.getElementById("valSimClampWarn");
  const outEy = document.getElementById("simOutReqEy");
  const outPe = document.getElementById("simOutTargetPe");
  const outIdx = document.getElementById("simOutTargetIdx");
  const outUp = document.getElementById("simOutUpside");

  if (!Number.isFinite(depRate) || !Number.isFinite(reqSpread) || !Number.isFinite(epsGrowth)) {
    outEy.textContent = outPe.textContent = outIdx.textContent = outUp.textContent = "—";
    return;
  }

  const rawReqEy = depRate + reqSpread;
  let reqEy = rawReqEy;
  if (rawReqEy < 1.0) {
    reqEy = 1.0;
    warnEl.style.display = "block";
    warnEl.textContent = `⚠ Chặn biên an toàn: deposit_rate + required_spread = ${rawReqEy.toFixed(2)}% < 1.0% → tự động kẹp về tối thiểu 1.0% để tránh chia cho 0/âm.`;
  } else {
    warnEl.style.display = "none";
  }

  const targetPe = 100.0 / reqEy;
  outEy.textContent = `${reqEy.toFixed(2)}%`;
  outPe.textContent = `${targetPe.toFixed(2)}x`;

  if (Number.isFinite(curIdx) && curIdx > 0 && Number.isFinite(curPe) && curPe > 0) {
    const targetIdx = curIdx * (targetPe / curPe) * (1.0 + epsGrowth / 100.0);
    const upside = (targetIdx / curIdx - 1.0) * 100.0;
    outIdx.textContent = targetIdx.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    outUp.textContent = `${upside >= 0 ? "+" : ""}${upside.toFixed(2)}%`;
    outUp.style.color = upside >= 0 ? "var(--sig-pos)" : "var(--sig-neg)";
  } else {
    outIdx.textContent = "N/A";
    outUp.textContent = "N/A";
    outUp.style.color = "var(--text-muted)";
  }
}

function initValuationSimulator(mv) {
  const defaultDep = mv?.deposit_rate_12m_pct ?? 5.4;
  const defaultSpread = mv?.deposit_spread_pp ?? 1.6;

  if (!valSimWired) {
    valSimWired = true;
    const pairs = [
      ["simDepositRange", "simDepositInput"],
      ["simSpreadRange", "simSpreadInput"],
      ["simEpsRange", "simEpsInput"]
    ];
    pairs.forEach(([rId, nId]) => {
      const rEl = document.getElementById(rId);
      const nEl = document.getElementById(nId);
      rEl.addEventListener("input", () => {
        nEl.value = rEl.value;
        computeAndRenderValuationSim();
      });
      nEl.addEventListener("input", () => {
        rEl.value = nEl.value;
        computeAndRenderValuationSim();
      });
    });

    document.querySelectorAll("[data-val-scenario]").forEach(btn => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.valScenario);
        const sc = (valuationData?.scenarios || [])[idx];
        if (sc) {
          setSimulatorValues(
            sc.deposit_rate_12m_pct ?? defaultDep,
            sc.required_spread_pp,
            sc.eps_growth_assumption_pct
          );
        }
      });
    });

    document.getElementById("valSimResetBtn").addEventListener("click", () => {
      setSimulatorValues(
        valuationData?.deposit_rate_12m_pct ?? 5.4,
        valuationData?.deposit_spread_pp ?? 1.6,
        0
      );
    });
  }

  setSimulatorValues(defaultDep, defaultSpread, 0);
}

loadAllData();
