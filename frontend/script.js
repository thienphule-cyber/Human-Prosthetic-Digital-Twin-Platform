'use strict';
/*
 * script.js - Human-Prosthetic Digital Twin frontend (no external libraries).
 * Talks to the FastAPI backend (main.py):
 *   GET /api/health, GET /api/defaults, POST /api/preview, POST /api/simulate, POST /api/compare
 * Charts are plain SVG. All numbers shown come from the backend models; many model constants
 * are placeholders (see the Evidence tab).
 */

/* ============================== configuration ============================== */
const API_BASE = location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '';
const PALETTE = ['#2f6fed', '#e8590c', '#2b9348', '#9c36b5', '#c2255c'];
const GUIDELINE_KPA = 100;                 // 100 kPa guideline (literature, Bruton UCT thesis)
const SHEAR_MAX_KPA = 52;                  // highest reported interface shear (PMC8671271)
const CAPILLARY_KPA = 32 * 0.133322;       // ~32 mmHg capillary closing pressure (background value, unverified)

const CAT_SHORT = {
  tissue_damage: 'Tissue', fit_stability: 'Fit', skin_friction: 'Friction',
  thermal_comfort: 'Thermal', volume_stability: 'Volume', bone_health: 'Bone',
};
const RISK_LABELS = {
  ischemia: 'Ischemia', deep_tissue_injury: 'Deep tissue injury', pressure_ulcer: 'Pressure ulcer (combined)',
  friction_blister: 'Friction blister', thermal_discomfort: 'Thermal discomfort', bone_loss: 'Bone loss',
};
const SYS_CARDS = [
  ['arm_mass_kg', 'Arm mass', 'kg', 2], ['arm_com_from_socket_cm', 'Centre of mass from socket', 'cm', 1],
  ['design_pull_n', 'Static hanging pull', 'N', 1], ['static_moment_horizontal_nm', 'Moment, arm horizontal', 'N·m', 2],
  ['interference_mm', 'Interference', 'mm', 1], ['liner_stack_thickness_mm', 'Liner + socks', 'mm', 1],
  ['suspension_share', 'Suspension share', '', 2], ['socket_load_share', 'Load via soft tissue', '', 2],
  ['rh_max', 'Max socket humidity (RH)', '', 2],
];
const LIMB_CARDS = [
  ['outer_radius_mm', 'Outer radius', 'mm', 1], ['interface_area_cm2', 'Interface area', 'cm²', 0],
  ['total_volume_ml', 'Total volume', 'ml', 0], ['soft_tissue_volume_ml', 'Soft-tissue volume', 'ml', 0],
  ['mass_kg', 'Limb mass', 'kg', 2], ['effective_radial_modulus_kpa', 'Effective radial modulus', 'kPa', 1],
  ['radial_thermal_resistance_k_per_w', 'Radial thermal resistance', 'K/W', 3], ['bone_modulus_gpa', 'Bone modulus', 'GPa', 1],
];
const LOAD_CARDS = [
  ['peak_axial_pull_n', 'Peak pull-off force', 'N', 1], ['peak_compression_n', 'Peak compression', 'N', 1],
  ['peak_moment_nm', 'Peak bending moment', 'N·m', 2], ['peak_angular_velocity_rad_s', 'Peak angular velocity', 'rad/s', 2],
  ['peak_angular_acceleration_rad_s2', 'Peak angular acceleration', 'rad/s²', 1],
];

const ARM_FIELDS = [
  { key: 'name', type: 'text', label: 'Name', maxlength: 40 },
  { key: 'mass_kg', type: 'number', label: 'Mass (kg)', min: 0.01, max: 20, step: 0.01 },
  { key: 'position_m', type: 'number', label: 'Pos. (m)', min: -0.5, max: 1, step: 0.01 },
  { key: 'inertia_cm_kgm2', type: 'number', label: 'Inertia (kg·m²)', min: 0, max: 5, step: 0.0001 },
];
const HOTSPOT_FIELDS = [
  { key: 'theta_deg', type: 'number', label: 'θ (°)', min: -360, max: 360, step: 5 },
  { key: 'z_frac', type: 'number', label: 'z (−1..1)', min: -1, max: 1, step: 0.05 },
  { key: 'factor', type: 'number', label: 'Factor', min: 0.1, max: 10, step: 0.1 },
  { key: 'width_theta_deg', type: 'number', label: 'Width θ (°)', min: 2, max: 180, step: 1 },
  { key: 'width_z_frac', type: 'number', label: 'Width z', min: 0.05, max: 2, step: 0.05 },
];
const SEGMENT_FIELDS = [
  { key: 'duration_s', type: 'number', label: 'Duration (s)', min: 0.5, max: 86400, step: 1 },
  { key: 'angle_deg', type: 'number', label: 'Angle (°)', min: -90, max: 180, step: 1 },
  { key: 'payload_kg', type: 'number', label: 'Payload (kg)', min: 0, max: 20, step: 0.1 },
];

const state = { defaults: null, controller: null, timer: null, editors: {} };
let uid = 0;

/* ============================== helpers ============================== */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function fmt(v, d = 2) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  if (v !== 0 && Math.abs(v) < 0.01) return v.toExponential(1);
  if (Math.abs(v) >= 1e5) return v.toExponential(2);
  return v.toFixed(d);
}
const fmtPct = (v, d = 0) => (typeof v === 'number' && Number.isFinite(v) ? (v * 100).toFixed(d) + '%' : '—');
const fmtTick = (t) => String(Number.parseFloat(t.toPrecision(4)));
function fmtDuration(s) {
  if (s < 120) return `${s.toFixed(0)} s`;
  if (s < 7200) return `${(s / 60).toFixed(1)} min`;
  return `${(s / 3600).toFixed(2)} h`;
}
const card = (k, v, u = '') =>
  `<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}<span class="u"> ${esc(u)}</span></div></div>`;
const cardsFrom = (spec, obj) => spec.map(([k, l, u, d]) => card(l, fmt(obj && obj[k], d), u)).join('');
const timeScale = (maxS) => (maxS > 7200 ? { div: 3600, unit: 'h' } : maxS > 600 ? { div: 60, unit: 'min' } : { div: 1, unit: 's' });

function niceTicks(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) { const d = Math.abs(min) || 1; min -= d * 0.5; max += d * 0.5; }
  const step0 = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const norm = step0 / mag;
  const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
  const start = Math.floor(min / step) * step, end = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = start; v <= end + step * 1e-9; v += step) ticks.push(+v.toFixed(12));
  return ticks;
}
function nearestIndex(xs, v) {
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < v) lo = mid; else hi = mid; }
  return Math.abs(xs[lo] - v) <= Math.abs(xs[hi] - v) ? lo : hi;
}

/* ============================== API ============================== */
class ApiError extends Error {}
function formatDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).filter((x) => x !== 'body').join('.')}: ${d.msg}`).join('; ');
  }
  return 'Request failed';
}
async function api(path, { method = 'GET', body, signal } = {}) {
  let res;
  try {
    res = await fetch(API_BASE + path, {
      method, signal,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError('Cannot reach the server. Is "uvicorn main:app" running?');
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON body */ }
  if (!res.ok) throw new ApiError(`${res.status}: ${formatDetail(data && data.detail)}`);
  return data;
}

/* ============================== charts (SVG) ============================== */
const colorOf = (s, k) => s.color || PALETTE[k % PALETTE.length];

function lineChart(host, o) {
  const W = 680, H = 280, m = { l: 60, r: 16, t: 10, b: 44 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const xdiv = o.xDiv || 1;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const s of o.series) {
    for (let i = 0; i < s.x.length; i++) {
      const xv = s.x[i], yv = s.y[i];
      if (xv == null || yv == null || !Number.isFinite(yv)) continue;
      x0 = Math.min(x0, xv / xdiv); x1 = Math.max(x1, xv / xdiv);
      y0 = Math.min(y0, yv); y1 = Math.max(y1, yv);
    }
  }
  if (!Number.isFinite(x0)) {
    host.innerHTML = `<figure class="chart"><figcaption>${esc(o.title)}</figcaption><div class="empty">No data</div></figure>`;
    return;
  }
  const hlines = o.hlines || [];
  for (const h of hlines) if (h.y >= y0 && h.y <= Math.max(Math.abs(y1), 1e-9) * 2.5) y1 = Math.max(y1, h.y);
  const yTicks = niceTicks(o.yMin ?? y0, o.yMax ?? y1, 5);
  const lo = o.yMin ?? yTicks[0], hi = o.yMax ?? yTicks[yTicks.length - 1];
  const xTicks = niceTicks(x0, x1, 6);
  const xlo = xTicks[0], xhi = xTicks[xTicks.length - 1];
  const sx = (v) => m.l + ((v - xlo) / (xhi - xlo || 1)) * pw;
  const sy = (v) => m.t + (1 - (v - lo) / (hi - lo || 1)) * ph;

  const grid = yTicks.map((t) =>
    `<line class="gl" x1="${m.l}" x2="${W - m.r}" y1="${sy(t).toFixed(1)}" y2="${sy(t).toFixed(1)}"/>` +
    `<text class="tx" x="${m.l - 6}" y="${(sy(t) + 4).toFixed(1)}" text-anchor="end">${esc(fmtTick(t))}</text>`).join('');
  const xlabels = xTicks.map((t) =>
    `<text class="tx" x="${sx(t).toFixed(1)}" y="${H - m.b + 16}" text-anchor="middle">${esc(fmtTick(t))}</text>`).join('');
  const hls = hlines.filter((h) => h.y >= lo && h.y <= hi).map((h) =>
    `<line class="hl" x1="${m.l}" x2="${W - m.r}" y1="${sy(h.y).toFixed(1)}" y2="${sy(h.y).toFixed(1)}" stroke="${h.color || '#c1121f'}"/>` +
    `<text class="tx" x="${W - m.r - 4}" y="${(sy(h.y) - 4).toFixed(1)}" text-anchor="end">${esc(h.label)}</text>`).join('');
  const paths = o.series.map((s, k) => {
    let d = '', pen = false;
    for (let i = 0; i < s.x.length; i++) {
      const yv = s.y[i];
      if (s.x[i] == null || yv == null || !Number.isFinite(yv)) { pen = false; continue; }
      d += `${pen ? 'L' : 'M'}${sx(s.x[i] / xdiv).toFixed(1)} ${sy(yv).toFixed(1)}`;
      pen = true;
    }
    return `<path d="${d}" fill="none" stroke="${colorOf(s, k)}" stroke-width="2" stroke-linejoin="round"${s.dash ? ` stroke-dasharray="${s.dash}"` : ''}/>`;
  }).join('');
  const legend = o.series.map((s, k) => `<span><i class="sw" style="background:${colorOf(s, k)}"></i>${esc(s.name)}</span>`).join('');
  const xTitle = `${o.xLabel || 'Time'}${o.xUnit ? ` (${o.xUnit})` : ''}`;
  const yTitle = `${o.yLabel || ''}${o.yUnit ? ` (${o.yUnit})` : ''}`;

  host.innerHTML = `<figure class="chart"><figcaption>${esc(o.title)}</figcaption>
    <div class="chart-wrap">
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.title)}">
        ${grid}<line class="ax" x1="${m.l}" x2="${W - m.r}" y1="${m.t + ph}" y2="${m.t + ph}"/>${xlabels}${hls}${paths}
        <line class="cursor" y1="${m.t}" y2="${m.t + ph}" x1="0" x2="0" style="display:none"/>
        <text class="tx" x="${m.l + pw / 2}" y="${H - 6}" text-anchor="middle">${esc(xTitle)}</text>
        <text class="tx" transform="translate(13 ${m.t + ph / 2}) rotate(-90)" text-anchor="middle">${esc(yTitle)}</text>
      </svg>
      <div class="tip" hidden></div>
    </div>
    <div class="legend">${legend}</div></figure>`;

  const svg = host.querySelector('svg'), tip = host.querySelector('.tip');
  const cur = host.querySelector('.cursor'), wrap = host.querySelector('.chart-wrap');
  const hide = () => { tip.hidden = true; cur.style.display = 'none'; };
  svg.addEventListener('mouseleave', hide);
  svg.addEventListener('mousemove', (e) => {
    const r = svg.getBoundingClientRect();
    const vx = (e.clientX - r.left) * (W / r.width);
    if (vx < m.l || vx > W - m.r) { hide(); return; }
    const target = (xlo + ((vx - m.l) / pw) * (xhi - xlo)) * xdiv;
    let head = '';
    const rows = o.series.map((s, k) => {
      const i = nearestIndex(s.x, target);
      if (k === 0) {
        head = `${esc(o.xLabel || 'Time')}: ${esc(fmtTick(s.x[i] / xdiv))} ${esc(o.xUnit || '')}`;
        cur.setAttribute('x1', sx(s.x[i] / xdiv)); cur.setAttribute('x2', sx(s.x[i] / xdiv));
      }
      return `<div><i class="sw" style="background:${colorOf(s, k)}"></i>${esc(s.name)}: <strong>${esc(fmt(s.y[i], 3))}</strong> ${esc(o.yUnit || '')}</div>`;
    }).join('');
    cur.style.display = '';
    tip.innerHTML = `<div>${head}</div>${rows}`;
    tip.hidden = false;
    const wr = wrap.getBoundingClientRect();
    tip.style.left = Math.max(0, Math.min(e.clientX - wr.left + 14, wr.width - tip.offsetWidth - 4)) + 'px';
    tip.style.top = Math.max(0, e.clientY - wr.top + 10) + 'px';
  });
}

const HEAT_STOPS = [[29, 53, 87], [42, 157, 143], [233, 196, 106], [244, 162, 97], [193, 18, 31]];
function heatColor(t) {
  const x = Math.min(Math.max(t, 0), 1) * (HEAT_STOPS.length - 1);
  const i = Math.min(Math.floor(x), HEAT_STOPS.length - 2), f = x - i;
  const c = HEAT_STOPS[i].map((a, k) => Math.round(a + (HEAT_STOPS[i + 1][k] - a) * f));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

function heatmap(host, o) {
  const rows = o.matrix ? o.matrix.length : 0, cols = rows ? o.matrix[0].length : 0;
  const flat = rows ? o.matrix.flat().filter(Number.isFinite) : [];
  if (!rows || !cols || !flat.length) {
    host.innerHTML = `<figure class="chart"><figcaption>${esc(o.title)}</figcaption><div class="empty">No data</div></figure>`;
    return;
  }
  let vmin = o.vmin ?? Math.min(...flat), vmax = o.vmax ?? Math.max(...flat);
  if (!(vmax - vmin > 1e-12)) vmax = vmin + 1;
  const W = 680, m = { l: 52, r: 96, t: 10, b: 44 };
  const cellH = 10, pw = W - m.l - m.r, ph = rows * cellH, cellW = pw / cols, H = m.t + ph + m.b;
  const gid = `grad${++uid}`;

  let cells = '';
  for (let i = 0; i < rows; i++) {
    for (let j = 0; j < cols; j++) {
      const v = o.matrix[i][j];
      const fill = Number.isFinite(v) ? heatColor((v - vmin) / (vmax - vmin)) : 'transparent';
      cells += `<rect x="${(m.l + j * cellW).toFixed(1)}" y="${m.t + i * cellH}" width="${cellW.toFixed(1)}" height="${cellH}" fill="${fill}">` +
        `<title>θ ${esc(fmt(o.rowLabels[i], 0))}°, z ${esc(fmt(o.colLabels[j], 1))} mm: ${esc(fmt(v, 2))} ${esc(o.unit || '')}</title></rect>`;
    }
  }
  const yTicks = [0, 1, 2, 3, 4].map((k) =>
    `<text class="tx" x="${m.l - 6}" y="${m.t + (k * rows / 4) * cellH + 4}" text-anchor="end">${k * 90}°</text>`).join('');
  const step = cols <= 9 ? 1 : Math.ceil(cols / 5);
  let xTicks = '';
  for (let j = 0; j < cols; j += step) {
    xTicks += `<text class="tx" x="${(m.l + (j + 0.5) * cellW).toFixed(1)}" y="${m.t + ph + 15}" text-anchor="middle">${esc(fmt(o.colLabels[j], 0))}</text>`;
  }
  const stops = [0, 0.25, 0.5, 0.75, 1].map((t) => `<stop offset="${t * 100}%" stop-color="${heatColor(t)}"/>`).join('');
  const bx = W - m.r + 26;
  host.innerHTML = `<figure class="chart heat"><figcaption>${esc(o.title)}</figcaption>
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.title)}">
      <defs><linearGradient id="${gid}" x1="0" y1="1" x2="0" y2="0">${stops}</linearGradient></defs>
      ${cells}${yTicks}${xTicks}
      <text class="tx" x="${m.l + pw / 2}" y="${H - 6}" text-anchor="middle">z (mm): negative = distal, positive = proximal</text>
      <text class="tx" transform="translate(12 ${m.t + ph / 2}) rotate(-90)" text-anchor="middle">θ around the limb</text>
      <rect x="${bx}" y="${m.t}" width="14" height="${ph}" fill="url(#${gid})"/>
      <text class="tx" x="${bx + 20}" y="${m.t + 10}">${esc(fmt(vmax, 1))}</text>
      <text class="tx" x="${bx + 20}" y="${m.t + ph}">${esc(fmt(vmin, 1))}</text>
      <text class="tx" x="${bx}" y="${m.t + ph + 15}">${esc(o.unit || '')}</text>
    </svg>${o.note ? `<div class="hint">${esc(o.note)}</div>` : ''}</figure>`;
}

/* ============================== renderers ============================== */
const levelScore = (s) => (s >= 70 ? 'lvl-good' : s >= 50 ? 'lvl-mid' : 'lvl-bad');
const levelRisk = (r) => (r < 0.3 ? 'lvl-good' : r < 0.6 ? 'lvl-mid' : 'lvl-bad');

function renderOverview(d) {
  const c = d.compatibility, bm = d.biomechanics.summary, bio = d.biological.summary;
  const C = 2 * Math.PI * 52;
  const cats = Object.keys(c.category_scores).sort((a, b) => c.category_scores[a] - c.category_scores[b]);
  const label = (k) => c.category_labels[k] || k;
  const peak = bm.peak_site || {};
  const confClass = c.confidence === 'low' ? 'high' : c.confidence === 'moderate' ? 'medium' : 'ok';

  $('tab-overview').innerHTML = `
    <div class="block">
      <div class="score-wrap grade-${esc(c.grade)}">
        <svg width="140" height="140" viewBox="0 0 140 140" role="img" aria-label="Compatibility score ${fmt(c.score, 0)} of 100">
          <circle class="ring-bg" cx="70" cy="70" r="52" fill="none" stroke-width="12"/>
          <circle class="ring-fg" cx="70" cy="70" r="52" fill="none" stroke-width="12" stroke-linecap="round"
                  transform="rotate(-90 70 70)" stroke-dasharray="${(c.score / 100 * C).toFixed(1)} ${C.toFixed(1)}"/>
          <text class="ring-num" x="70" y="72" text-anchor="middle">${fmt(c.score, 0)}</text>
          <text class="ring-sub" x="70" y="92" text-anchor="middle">/ 100</text>
        </svg>
        <div class="score-meta">
          <h3>Grade ${esc(c.grade)} · ${esc(c.rating)}</h3>
          <p>Limiting factor: <strong>${esc(label(c.limiting_factor))}</strong></p>
          <p><span class="badge ${confClass}">evidence confidence: ${esc(c.confidence)}</span>
             <span class="hint">${fmt(c.assumed_parameter_fraction * 100, 0)}% of model constants are placeholders</span></p>
          ${c.critical_cap_applied ? '<p><span class="badge high">score capped: a category is critical</span></p>' : ''}
        </div>
      </div>
    </div>

    <div class="block"><h2>Category scores (higher is better)</h2>
      ${cats.map((k) => `<div class="cat">
        <div class="cat-head"><span>${esc(label(k))}</span><span><strong>${fmt(c.category_scores[k], 0)}</strong>/100</span></div>
        <div class="bar ${levelScore(c.category_scores[k])}"><i style="width:${Math.max(2, c.category_scores[k])}%"></i></div>
        <div class="hint">weight ${fmtPct(c.weights[k])} · share of aggregate risk ${fmtPct(c.contribution_share[k])}</div></div>`).join('')}
    </div>

    <div class="block"><h2>Key results</h2><div class="cards">
      ${card('Peak contact pressure', fmt(bm.peak_pressure_kpa, 1), 'kPa')}
      ${card('Peak interface shear', fmt(bm.peak_shear_kpa, 1), 'kPa')}
      ${card('Max slip ratio', fmt(bm.max_slip_ratio, 3))}
      ${card('Max contact loss', fmtPct(bm.max_contact_loss_fraction))}
      ${card('Peak muscle strain', fmt(bm.peak_muscle_strain, 3))}
      ${card('Skin temperature rise', fmt(bio.skin_temp_rise_c, 1), '°C')}
      ${card('Volume change (end)', fmt(bio.volume_change_final_pct, 2), '%')}
      ${card('Shear cycles', fmt(bio.blister_cycles, 0))}
      ${bio.bone_density_loss_pct !== undefined ? card('Bone density loss', fmt(bio.bone_density_loss_pct, 2), '%') : ''}
    </div>
    <p class="hint">Highest-pressure site: θ ${fmt(peak.theta_deg, 0)}°, z ${fmt(peak.z_mm, 0)} mm (${fmt(peak.pressure_kpa, 1)} kPa).</p></div>

    <div class="block"><h2>Biological risk indices (0 = none, 1 = severe)</h2>
      ${Object.entries(bio.risk_scores).map(([k, v]) => `<div class="cat">
        <div class="cat-head"><span>${esc(RISK_LABELS[k] || k)}</span><span><strong>${fmt(v, 2)}</strong></span></div>
        <div class="bar ${levelRisk(v)}"><i style="width:${Math.max(1, v * 100)}%"></i></div></div>`).join('')}
    </div>

    <div class="block"><h2>Design recommendations</h2>
      ${c.recommendations.map((r) => `<div class="rec ${esc(r.priority)}">
        <div><span class="badge ${esc(r.priority)}">${esc(r.priority)}</span> <strong>${esc(label(r.category))}</strong></div>
        <div>${esc(r.action)}</div><div class="basis">Basis: ${esc(r.basis)}</div></div>`).join('')}
    </div>

    ${c.warnings.length ? `<div class="block"><h2>Warnings</h2><ul class="warnlist">${c.warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
    <div class="block"><h2>Notes</h2><ul class="warnlist">${c.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul></div>`;
}

function renderLoads(d) {
  const sys = d.system, L = d.loads, ts = timeScale(L.time_s[L.time_s.length - 1]);
  $('tab-loads').innerHTML = `
    <div class="block"><h2>Prosthetic system · ${esc(sys.attachment)}</h2>
      <div class="cards">${cardsFrom(SYS_CARDS, sys)}</div></div>
    <div class="block"><h2>Residual limb</h2><div class="cards">${cardsFrom(LIMB_CARDS, d.limb.summary)}</div></div>
    <div class="block"><h2>Loads on the limb</h2><div class="cards">${cardsFrom(LOAD_CARDS, L.summary)}</div>
      <div class="chart-grid"><div id="c-angle"></div><div id="c-payload"></div><div id="c-axial"></div><div id="c-moment"></div></div>
      <p class="hint">Pull-off force is tension (negative = compression). Moment includes inertial terms from arm motion.</p></div>`;
  const base = { xLabel: 'Time', xUnit: ts.unit, xDiv: ts.div };
  lineChart($('c-angle'), { ...base, title: 'Limb angle', yUnit: '°', series: [{ name: 'Angle', x: L.time_s, y: L.angle_deg }] });
  lineChart($('c-payload'), { ...base, title: 'Payload in hand', yUnit: 'kg', yMin: 0, series: [{ name: 'Payload', x: L.time_s, y: L.payload_kg }] });
  lineChart($('c-axial'), { ...base, title: 'Axial pull-off force', yUnit: 'N', series: [{ name: 'Axial force', x: L.time_s, y: L.axial_pull_n }] });
  lineChart($('c-moment'), { ...base, title: 'Bending moment at the socket', yUnit: 'N·m', series: [{ name: 'Moment', x: L.time_s, y: L.moment_nm }] });
}

function renderInterface(d) {
  const bm = d.biomechanics, s = bm.summary, ts = timeScale(bm.time_s[bm.time_s.length - 1]);
  const ps = s.peak_site || {};
  $('tab-interface').innerHTML = `
    <div class="block"><h2>Interface summary</h2><div class="cards">
      ${card('Peak pressure', fmt(s.peak_pressure_kpa, 1), 'kPa')}
      ${card('Mean pressure (max)', fmt(s.mean_pressure_kpa_max, 1), 'kPa')}
      ${card('Preload at start', fmt(s.preload_start_kpa, 1), 'kPa')}
      ${card('Preload at end', fmt(s.preload_end_kpa, 1), 'kPa')}
      ${card('Peak shear', fmt(s.peak_shear_kpa, 1), 'kPa')}
      ${card('Max slip ratio', fmt(s.max_slip_ratio, 3))}
      ${card('Max contact loss', fmtPct(s.max_contact_loss_fraction))}
      ${card('Peak muscle strain', fmt(s.peak_muscle_strain, 3))}
      ${card('Peak strain rate', fmt(s.peak_strain_rate_per_s, 4), '1/s')}
      ${card('Peak shear strain', fmt(s.peak_shear_strain, 3))}
      ${card('Shear cycles', fmt(s.shear_cycles, 0))}
      ${card('Time above capillary closing', fmt(s.max_time_above_capillary_min, 1), 'min')}
    </div>
    <p class="hint">Highest-pressure site: θ ${fmt(ps.theta_deg, 0)}°, z ${fmt(ps.z_mm, 0)} mm.</p>
    <div class="chart-grid"><div id="c-press"></div><div id="c-shear"></div><div id="c-fit"></div><div id="c-strain"></div><div id="c-fric"></div></div></div>
    <div class="block"><h2>Spatial maps</h2>
      <div class="chart-grid"><div id="h-peak"></div><div id="h-cap"></div></div></div>`;
  const base = { xLabel: 'Time', xUnit: ts.unit, xDiv: ts.div, yUnit: '' };
  lineChart($('c-press'), { ...base, title: 'Contact pressure', yUnit: 'kPa', yMin: 0,
    series: [{ name: 'Preload (viscoelastic)', x: bm.time_s, y: bm.preload_pressure_kpa },
             { name: 'Mean pressure', x: bm.time_s, y: bm.pressure_mean_kpa },
             { name: 'Peak pressure', x: bm.time_s, y: bm.pressure_peak_kpa }],
    hlines: [{ y: GUIDELINE_KPA, label: '100 kPa guideline' }, { y: CAPILLARY_KPA, label: '≈32 mmHg capillary closing (unverified)', color: '#c77700' }] });
  lineChart($('c-shear'), { ...base, title: 'Interface shear', yUnit: 'kPa', yMin: 0,
    series: [{ name: 'Mean shear', x: bm.time_s, y: bm.shear_mean_kpa }, { name: 'Peak shear', x: bm.time_s, y: bm.shear_peak_kpa }],
    hlines: [{ y: SHEAR_MAX_KPA, label: '52 kPa highest reported' }] });
  lineChart($('c-fit'), { ...base, title: 'Fit stability', yMin: 0, yMax: 1,
    series: [{ name: 'Slip ratio (pistoning)', x: bm.time_s, y: bm.slip_ratio }, { name: 'Contact loss fraction', x: bm.time_s, y: bm.contact_loss_fraction }] });
  lineChart($('c-strain'), { ...base, title: 'Tissue strain (quasi-static estimate)', yMin: 0,
    series: [{ name: 'Muscle strain (peak)', x: bm.time_s, y: bm.muscle_strain_peak }, { name: 'Shear strain (peak)', x: bm.time_s, y: bm.shear_strain_peak }] });
  lineChart($('c-fric'), { ...base, title: 'Skin friction coefficient (humidity effect)', yMin: 0,
    series: [{ name: 'μ', x: bm.time_s, y: bm.friction_coefficient }] });
  heatmap($('h-peak'), { title: 'Peak pressure over the interface', matrix: bm.peak_pressure_map_kpa, rowLabels: bm.theta_deg, colLabels: bm.z_mm, unit: 'kPa', vmin: 0 });
  heatmap($('h-cap'), { title: 'Time above capillary closing pressure', matrix: bm.time_above_capillary_s, rowLabels: bm.theta_deg, colLabels: bm.z_mm, unit: 's', vmin: 0,
    note: 'Capillary closing pressure is a background value (≈32 mmHg) pending verification.' });
}

function renderBiology(d) {
  const b = d.biological, s = b.summary;
  const ts = timeScale(b.time_s[b.time_s.length - 1]);
  const tt = timeScale(b.thermal_time_s[b.thermal_time_s.length - 1]);
  const site = s.ischemia_peak_site || {};
  $('tab-biology').innerHTML = `
    <div class="block"><h2>Biological summary</h2><div class="cards">
      ${card('Bare skin temperature', fmt(s.skin_temp_bare_c, 1), '°C')}
      ${card('Peak skin temperature', fmt(s.skin_temp_peak_c, 1), '°C')}
      ${card('Skin temperature rise', fmt(s.skin_temp_rise_c, 1), '°C')}
      ${card('Time above skin warning', fmt(s.time_above_skin_warning_min, 1), 'min')}
      ${card('Shear cycles', fmt(s.blister_cycles, 0))}
      ${card('Shear range per cycle', fmt(s.blister_shear_range_kpa, 1), 'kPa')}
      ${card('Volume change (end)', fmt(s.volume_change_final_pct, 2), '%')}
      ${card('Volume change (min)', fmt(s.volume_change_min_pct, 2), '%')}
      ${s.bone_density_loss_pct !== undefined ? card('Bone density loss', fmt(s.bone_density_loss_pct, 2), '%') : ''}
      ${s.bone_initial_shielding !== undefined ? card('Initial stress shielding', fmt(s.bone_initial_shielding, 2)) : ''}
    </div>
    <p class="hint">Highest ischemia-risk site: θ ${fmt(site.theta_deg, 0)}°, z ${fmt(site.z_mm, 0)} mm (index ${fmt(site.index, 2)}).</p>
    <div class="chart-grid"><div id="b-risk"></div><div id="b-thermal"></div><div id="b-volume"></div>
      ${b.bone_days ? '<div id="b-bone"></div><div id="b-stim"></div>' : ''}</div></div>
    <div class="block"><h2>Ischemia risk map</h2><div class="chart-grid"><div id="h-isch"></div></div></div>`;
  lineChart($('b-risk'), { title: 'Tissue damage risk over wear time', xLabel: 'Time', xUnit: ts.unit, xDiv: ts.div, yMin: 0, yMax: 1,
    series: [{ name: 'Ischemia', x: b.time_s, y: b.ischemia_risk_series }, { name: 'Deep tissue injury', x: b.time_s, y: b.dti_risk_series }] });
  lineChart($('b-thermal'), { title: 'Temperatures in and around the limb', xLabel: 'Time', xUnit: tt.unit, xDiv: tt.div, yUnit: '°C',
    series: [{ name: 'Skin', x: b.thermal_time_s, y: b.skin_temp_c }, { name: 'Muscle', x: b.thermal_time_s, y: b.muscle_temp_c },
             { name: 'Liner (inner)', x: b.thermal_time_s, y: b.liner_temp_c }],
    hlines: [{ y: s.skin_temp_bare_c, label: 'bare skin (steady)', color: '#2b9348' }] });
  lineChart($('b-volume'), { title: 'Residual limb volume change', xLabel: 'Time', xUnit: ts.unit, xDiv: ts.div, yUnit: '%',
    series: [{ name: 'Soft-tissue volume change', x: b.time_s, y: b.volume_change_pct }] });
  if (b.bone_days) {
    lineChart($('b-bone'), { title: 'Bone apparent density', xLabel: 'Time', xUnit: 'days', yUnit: 'g/cm³',
      series: [{ name: 'Density', x: b.bone_days, y: b.bone_density }] });
    lineChart($('b-stim'), { title: 'Bone stimulus relative to homeostasis', xLabel: 'Time', xUnit: 'days',
      series: [{ name: 'U / U_ref', x: b.bone_days, y: b.bone_stimulus_ratio }], hlines: [{ y: 1, label: 'homeostasis', color: '#2b9348' }] });
  }
  heatmap($('h-isch'), { title: 'Ischemia site index', matrix: b.ischemia_site_map, rowLabels: b.theta_deg, colLabels: b.z_mm, unit: 'index', vmin: 0, vmax: 1 });
}

function renderEvidence(d) {
  const c = d.compatibility, ev = c.evidence;
  const statusText = { ok: 'within', caution: 'caution', exceeds: 'exceeds' };
  const pct = (k) => (ev.fractions[k] * 100).toFixed(1);
  const list = (title, items) => `<details class="plain"><summary>${esc(title)} (${items.length})</summary>
    <ul class="param-list">${items.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></details>`;
  $('tab-evidence').innerHTML = `
    <div class="block"><h2>Checks against published ranges and tolerances</h2>
      <div class="table-scroll"><table class="data"><thead><tr>
        <th>Check</th><th>Value</th><th>OK limit</th><th>Caution limit</th><th>Status</th><th>Basis</th></tr></thead><tbody>
        ${c.checks.map((k) => `<tr>
          <td>${esc(k.name)}</td><td class="num">${fmt(k.value, 2)} ${esc(k.unit)}</td>
          <td class="num">${fmt(k.ok_limit, 2)}</td><td class="num">${fmt(k.caution_limit, 2)}</td>
          <td><span class="badge ${esc(k.status)}">${esc(statusText[k.status] || k.status)}</span></td>
          <td>${esc(k.source)} <span class="badge">${esc(k.limit_basis)}</span></td></tr>`).join('')}
      </tbody></table></div></div>
    <div class="block"><h2>Evidence behind the model constants</h2>
      <p>${ev.n_parameters} constants in total.</p>
      <div class="stack" role="img" aria-label="Share of literature, background and assumed constants">
        <div class="seg-lit" style="width:${pct('literature')}%"></div>
        <div class="seg-bg" style="width:${pct('background')}%"></div>
        <div class="seg-asm" style="width:${pct('assumed')}%"></div></div>
      <div class="legend">
        <span><i class="sw" style="background:var(--ok)"></i>Literature: ${ev.counts.literature} (${pct('literature')}%)</span>
        <span><i class="sw" style="background:var(--accent)"></i>Background, verify: ${ev.counts.background} (${pct('background')}%)</span>
        <span><i class="sw" style="background:var(--warn)"></i>Assumed placeholder: ${ev.counts.assumed} (${pct('assumed')}%)</span></div>
      ${list('Literature constants', ev.literature)}${list('Background constants (verify)', ev.background)}${list('Assumed placeholders (calibrate)', ev.assumed)}
    </div>`;
}

function renderCompare(data) {
  const cats = [...new Set(data.ranking.flatMap((r) => Object.keys(r.category_risks)))];
  const level = (r) => (r < 0.3 ? 'good' : r < 0.6 ? 'medium' : 'high');
  $('compare-results').innerHTML = `
    <div class="block"><h2>Ranking (best first)</h2>
      <div class="table-scroll"><table class="data"><thead><tr><th>#</th><th>Method</th><th>Score</th><th>Grade</th><th>Limiting factor</th>
        ${cats.map((k) => `<th>${esc(CAT_SHORT[k] || k)} risk</th>`).join('')}</tr></thead><tbody>
        ${data.ranking.map((r, i) => `<tr><td>${i + 1}</td><td><strong>${esc(r.name)}</strong></td>
          <td style="min-width:130px"><div class="bar ${levelScore(r.score)}"><i style="width:${Math.max(2, r.score)}%"></i></div>${fmt(r.score, 1)}</td>
          <td>${esc(r.grade)}</td><td>${esc(CAT_SHORT[r.limiting_factor] || r.limiting_factor)}</td>
          ${cats.map((k) => { const v = r.category_risks[k]; return `<td>${v === undefined ? '—' : `<span class="badge ${level(v)}">${fmt(v, 2)}</span>`}</td>`; }).join('')}</tr>`).join('')}
      </tbody></table></div>
      <ul class="warnlist">${data.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>
      <p class="hint">${data.meta.methods.length} methods, ${data.meta.n_samples} samples, ${data.meta.elapsed_s} s.</p></div>`;
}

/* ============================== editors (dynamic tables) ============================== */
function makeEditor(host, fields, { min = 1, max = 50 } = {}) {
  host.innerHTML = '';
  const table = document.createElement('table');
  table.className = 'editor';
  table.innerHTML = `<thead><tr>${fields.map((f) => `<th scope="col">${esc(f.label)}</th>`).join('')}<th><span class="sr">Remove</span></th></tr></thead>`;
  const tbody = document.createElement('tbody');
  table.appendChild(tbody);
  const add = document.createElement('button');
  add.type = 'button'; add.className = 'btn small ghost'; add.textContent = '+ Add row';
  host.append(table, add);
  const notify = () => host.dispatchEvent(new Event('input', { bubbles: true }));

  const readRows = () => [...tbody.rows].map((tr) => {
    const o = {};
    fields.forEach((f) => {
      const el = tr.querySelector(`[data-key="${f.key}"]`);
      o[f.key] = f.type === 'number' ? parseFloat(el.value) : el.value.trim();
    });
    return o;
  });
  function addRow(values = {}) {
    if (tbody.rows.length >= max) return;
    const tr = tbody.insertRow();
    fields.forEach((f) => {
      const inp = document.createElement('input');
      inp.type = f.type; inp.dataset.key = f.key; inp.required = true;
      inp.setAttribute('aria-label', f.label);
      if (f.type === 'number') { inp.min = f.min; inp.max = f.max; inp.step = f.step; } else { inp.maxLength = f.maxlength; }
      inp.value = values[f.key] ?? '';
      tr.insertCell().appendChild(inp);
    });
    const rm = document.createElement('button');
    rm.type = 'button'; rm.className = 'btn icon'; rm.textContent = '×'; rm.title = 'Remove row'; rm.setAttribute('aria-label', 'Remove row');
    rm.addEventListener('click', () => { if (tbody.rows.length > min) { tr.remove(); notify(); } });
    tr.insertCell().appendChild(rm);
  }
  add.addEventListener('click', () => {
    const rows = readRows();
    addRow(rows.length ? rows[rows.length - 1] : {});
    notify();
  });
  return {
    getRows: readRows,
    setRows(list) { tbody.innerHTML = ''; list.forEach((v) => addRow(v)); },
  };
}

function setVisible(wrapId, visible) {
  const wrap = $(wrapId);
  wrap.hidden = !visible;
  wrap.querySelectorAll('input').forEach((i) => { i.disabled = !visible; });
}

/* ============================== form logic ============================== */
const round = (v, d = 3) => +v.toFixed(d);

function populateForm(d) {
  const L = d.limb;
  $('limb-length').value = round(L.length_m * 1000);
  $('limb-bone').value = round(L.bone_radius_m * 1000);
  $('limb-muscle').value = round(L.muscle_thickness_m * 1000);
  $('limb-fat').value = round(L.fat_thickness_m * 1000);
  $('limb-skin').value = round(L.skin_thickness_m * 1000);
  $('limb-density').value = L.bone_apparent_density_g_cm3;

  $('arm-mode').value = 'default';
  state.editors.arm.setRows(d.arm_components);

  const att = $('attachment');
  att.innerHTML = d.attachments.map((a) => `<option value="${esc(a.value)}">${esc(a.value.replace(/_/g, ' '))}</option>`).join('');
  att.value = d.attachments.some((a) => a.value === 'pin_lock') ? 'pin_lock' : d.attachments[0].value;
  $('liner').innerHTML = d.liners.map((l) => `<option value="${esc(l.name)}">${esc(l.name)}</option>`).join('');
  $('liner').value = d.liners.some((l) => l.name === 'silicone') ? 'silicone' : d.liners[0].name;
  $('sock-plies').value = 0;
  ['interference', 'implant-radius', 'pivot-offset'].forEach((id) => { $(id).value = ''; });
  $('hotspot-mode').value = 'default';
  state.editors.hotspot.setRows(d.hotspots);

  state.editors.segment.setRows(d.motion.segments);
  $('repeat').value = d.motion.repeat;
  $('dt').value = d.motion.dt_s;
  $('ramp').value = d.motion.ramp_s;

  const e = d.environment;
  $('ambient').value = e.ambient_c;
  $('activity').value = e.activity_multiplier;
  $('dt-thermal').value = e.dt_thermal_s;
  $('bone-days').value = e.bone_days;
  $('couple-volume').checked = !!e.couple_volume;
  $('include-bone').checked = !!e.include_bone;
  syncForm();

  ANTHRO_FIELDS.forEach((f) => { $(`an-${f.key}`).value = ''; });
}

function syncForm() {
  setVisible('arm-wrap', $('arm-mode').value === 'custom');
  setVisible('hotspot-wrap', $('hotspot-mode').value === 'custom');
  const a = state.defaults.attachments.find((x) => x.value === $('attachment').value);
  const bone = a && a.value === 'osseointegrated';
  $('implant-radius').disabled = !bone;
  if (!bone) $('implant-radius').value = '';
  if (a) {
    $('attachment-info').innerHTML = `${esc(a.description)}. Defaults: interference ${fmt(a.interference_mm, 1)} mm, mechanical share ${fmt(a.mechanical_share, 2)}, ` +
      `vacuum ${fmt(a.vacuum_kpa, 0)} kPa, load via tissue ${fmt(a.socket_load_share, 2)}, RH max ${fmt(a.rh_max, 2)}. ` +
      `<span class="badge ${a.status === 'assumed' ? 'medium' : 'ok'}">${a.status === 'assumed' ? 'placeholder values' : esc(a.status)}</span>`;
  }
  updateMotionInfo();
}

function motionStats() {
  const rows = state.editors.segment.getRows();
  const rep = parseInt($('repeat').value, 10) || 1, dt = parseFloat($('dt').value) || 1;
  const total = rows.reduce((a, r) => a + (Number.isFinite(r.duration_s) ? r.duration_s : 0), 0) * rep;
  return { total, n: Math.floor(total / dt) + 1 };
}
function updateMotionInfo() {
  if (!state.defaults) return;
  const { total, n } = motionStats(), lim = state.defaults.limits;
  const over = n > lim.max_samples_compare;
  $('motion-info').innerHTML = `Duration ${esc(fmtDuration(total))} · ${n} samples (limit ${lim.max_samples}; compare ${lim.max_samples_compare})` +
    (n > lim.max_samples ? ' <span class="badge high">too many samples</span>' : over ? ' <span class="badge medium">too many for compare</span>' : '');
}

function buildPayload() {
  const num = (id) => parseFloat($(id).value);
  const opt = (id, scale = 1) => { const el = $(id); return el.disabled || el.value.trim() === '' ? null : parseFloat(el.value) * scale; };
  const hs = $('hotspot-mode').value;
  return {
    limb: {
      length_m: num('limb-length') / 1000, bone_radius_m: num('limb-bone') / 1000,
      muscle_thickness_m: num('limb-muscle') / 1000, fat_thickness_m: num('limb-fat') / 1000,
      skin_thickness_m: num('limb-skin') / 1000, bone_apparent_density_g_cm3: num('limb-density'),
    },
    arm: $('arm-mode').value === 'custom' ? { components: state.editors.arm.getRows() } : null,
    system: {
      attachment: $('attachment').value, liner: $('liner').value,
      sock_plies: parseInt($('sock-plies').value, 10),
      interference_mm: opt('interference'), implant_radius_mm: opt('implant-radius'), pivot_offset_m: opt('pivot-offset', 0.001),
      hotspots: hs === 'default' ? null : hs === 'none' ? [] : state.editors.hotspot.getRows(),
    },
    motion: {
      segments: state.editors.segment.getRows(), repeat: parseInt($('repeat').value, 10), dt_s: num('dt'), ramp_s: num('ramp'),
    },
    environment: {
      ambient_c: num('ambient'), activity_multiplier: num('activity'), couple_volume: $('couple-volume').checked,
      include_bone: $('include-bone').checked, dt_thermal_s: num('dt-thermal'), bone_days: num('bone-days'),
    },
  };
}

function validateForm(kind) {
  const form = $('sim-form');
  if (!form.checkValidity()) {
    form.querySelectorAll('details').forEach((d) => { d.open = true; });
    form.reportValidity();
    setStatus('error', 'Please fix the highlighted inputs.');
    return false;
  }
  if (parseFloat($('ramp').value) < parseFloat($('dt').value)) {
    setStatus('error', 'The transition ramp must be at least as long as the time step.');
    return false;
  }
  const lim = state.defaults.limits, limit = kind === 'compare' ? lim.max_samples_compare : lim.max_samples;
  const { n } = motionStats();
  if (n > limit) {
    setStatus('error', `The motion has ${n} samples; the limit is ${limit}. Increase the time step or shorten the motion.`);
    return false;
  }
  return true;
}

/* ============================== status, tabs, requests ============================== */
function setStatus(kind, html) {
  const s = $('status');
  s.className = `status ${kind}`;
  s.innerHTML = html;
}
function setBusy(busy) {
  ['btn-run', 'btn-preview', 'btn-compare', 'btn-reset', 'btn-export', 'btn-exp-preview',
  'btn-dl-zip', 'btn-dl-json', 'btn-dl-csv', 'btn-dl-md'].forEach((id) => { $(id).disabled = busy; });
  $('btn-cancel').hidden = !busy;
}
function showTab(name) {
  document.querySelectorAll('[role="tab"]').forEach((b) => {
    const on = b.dataset.tab === name;
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  });
  document.querySelectorAll('[role="tabpanel"]').forEach((p) => { p.hidden = p.id !== `tab-${name}`; });
}

async function withRequest(label, fn) {
  if (state.controller) return;
  state.controller = new AbortController();
  const t0 = performance.now();
  setBusy(true);
  const tick = () => setStatus('busy', `<span class="spin"></span>${esc(label)} ${((performance.now() - t0) / 1000).toFixed(0)} s`);
  tick();
  state.timer = setInterval(tick, 500);
  try {
    await fn(state.controller.signal);
  } catch (e) {
    if (e.name === 'AbortError') setStatus('', 'Cancelled. The server may still finish the calculation.');
    else setStatus('error', esc(e.message || String(e)));
  } finally {
    clearInterval(state.timer);
    state.controller = null;
    setBusy(false);
  }
}

async function runSimulation() {
  if (!validateForm('simulate')) return;
  const payload = buildPayload();
  await withRequest('Running simulation…', async (signal) => {
    const d = await api('/api/simulate', { method: 'POST', body: payload, signal });
    renderOverview(d); renderLoads(d); renderInterface(d); renderBiology(d); renderEvidence(d);
    showTab('overview');
    setStatus('ok', `Done in ${d.meta.elapsed_s} s · ${d.meta.n_samples} samples · ${fmtDuration(d.meta.duration_s)} simulated`);
  });
}

async function runPreview() {
  if (!validateForm('simulate')) return;
  const payload = buildPayload();
  await withRequest('Computing loads…', async (signal) => {
    const d = await api('/api/preview', { method: 'POST', body: payload, signal });
    renderLoads(d);
    showTab('loads');
    setStatus('ok', `Preview ready · ${d.meta.n_samples} samples. Press "Run simulation" for the biological response.`);
  });
}

async function runCompare() {
  showTab('compare');
  const methods = [...document.querySelectorAll('#compare-methods input:checked')].map((i) => i.value);
  if (!methods.length) { setStatus('error', 'Select at least one attachment method to compare.'); return; }
  if (!validateForm('compare')) return;
  const p = buildPayload();
  const body = {
    limb: p.limb, arm: p.arm, liner: p.system.liner, sock_plies: p.system.sock_plies, hotspots: p.system.hotspots,
    methods, motion: p.motion, environment: { ...p.environment, couple_volume: $('compare-volume').checked },
  };
  await withRequest('Comparing attachment methods…', async (signal) => {
    const data = await api('/api/compare', { method: 'POST', body, signal });
    renderCompare(data);
    setStatus('ok', `Compared ${data.meta.methods.length} methods in ${data.meta.elapsed_s} s.`);
  });
}

/* ============================== init ============================== */
async function init() {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  tabs.forEach((b, i) => {
    b.addEventListener('click', () => showTab(b.dataset.tab));
    b.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      const next = tabs[(i + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length];
      showTab(next.dataset.tab); next.focus();
    });
  });
  showTab('overview');

  state.editors.arm = makeEditor($('arm-editor'), ARM_FIELDS, { min: 1, max: 20 });
  state.editors.hotspot = makeEditor($('hotspot-editor'), HOTSPOT_FIELDS, { min: 1, max: 10 });
  state.editors.segment = makeEditor($('segment-editor'), SEGMENT_FIELDS, { min: 1, max: 50 });

  buildAnthroInputs();
  $('btn-export').addEventListener('click', () => { showTab('export'); runExportPreview(); });
  $('btn-exp-preview').addEventListener('click', runExportPreview);
  ['zip', 'json', 'csv', 'md'].forEach((f) => $(`btn-dl-${f}`).addEventListener('click', () => downloadExport(f)));

  $('sim-form').addEventListener('submit', (e) => { e.preventDefault(); runSimulation(); });
  $('sim-form').addEventListener('input', () => { if (state.defaults) updateMotionInfo(); });
  $('sim-form').addEventListener('change', () => { if (state.defaults) syncForm(); });
  $('btn-preview').addEventListener('click', runPreview);
  $('btn-compare').addEventListener('click', runCompare);
  $('btn-reset').addEventListener('click', () => { if (state.defaults) { populateForm(state.defaults); setStatus('', 'Inputs reset to defaults.'); } });
  $('btn-cancel').addEventListener('click', () => { if (state.controller) state.controller.abort(); });

  try {
    const h = await api('/api/health');
    $('server-badge').textContent = `server ok · v${h.version}`;
    $('server-badge').className = 'badge ok';
    state.defaults = await api('/api/defaults');
    $('compare-methods').innerHTML = state.defaults.attachments.map((a) =>
      `<label><input type="checkbox" value="${esc(a.value)}" checked> ${esc(a.value.replace(/_/g, ' '))}</label>`).join('');
    populateForm(state.defaults);
    await loadPreset();
  } catch (e) {
    $('server-badge').textContent = 'server unreachable';
    $('server-badge').className = 'badge exceeds';
    setStatus('error', esc(e.message || String(e)));
  }
}

/* ============================== Phase 2 export ============================== */
// div = divisor from the unit shown in the form to SI. min/max are input sanity bounds (same as the server).
const ANTHRO_FIELDS = [
  { key: 'upper_arm_length_m', label: 'Upper arm length', unit: 'mm', div: 1000, min: 150, max: 500 },
  { key: 'upper_arm_diameter_m', label: 'Upper arm diameter', unit: 'mm', div: 1000, min: 40, max: 200 },
  { key: 'forearm_length_m', label: 'Forearm length', unit: 'mm', div: 1000, min: 150, max: 450 },
  { key: 'forearm_diameter_m', label: 'Forearm diameter', unit: 'mm', div: 1000, min: 30, max: 150 },
  { key: 'wrist_diameter_m', label: 'Wrist diameter', unit: 'mm', div: 1000, min: 30, max: 90 },
  { key: 'hand_length_m', label: 'Hand length', unit: 'mm', div: 1000, min: 120, max: 260 },
  { key: 'hand_breadth_m', label: 'Hand breadth', unit: 'mm', div: 1000, min: 60, max: 130 },
  { key: 'middle_finger_length_m', label: 'Middle finger length', unit: 'mm', div: 1000, min: 50, max: 120 },
  { key: 'shoulder_flexion_max_deg', label: 'Shoulder flexion, max', unit: '°', div: 1, min: 0, max: 220 },
  { key: 'shoulder_abduction_max_deg', label: 'Shoulder abduction, max', unit: '°', div: 1, min: 0, max: 220 },
  { key: 'elbow_flexion_max_deg', label: 'Elbow flexion, max', unit: '°', div: 1, min: 0, max: 180 },
  { key: 'forearm_pronation_max_deg', label: 'Forearm pronation, max', unit: '°', div: 1, min: 0, max: 120 },
  { key: 'forearm_supination_max_deg', label: 'Forearm supination, max', unit: '°', div: 1, min: 0, max: 120 },
  { key: 'wrist_flexion_max_deg', label: 'Wrist flexion, max', unit: '°', div: 1, min: 0, max: 100 },
  { key: 'wrist_extension_max_deg', label: 'Wrist extension, max', unit: '°', div: 1, min: 0, max: 100 },
  { key: 'wrist_radial_deviation_max_deg', label: 'Wrist radial deviation, max', unit: '°', div: 1, min: 0, max: 60 },
  { key: 'wrist_ulnar_deviation_max_deg', label: 'Wrist ulnar deviation, max', unit: '°', div: 1, min: 0, max: 80 },
];
const STATUS_BADGE = { literature: 'ok', user_supplied: 'ok', background: 'medium', assumed: 'medium',
                       missing: 'high', computed: 'info', scenario: 'info', simulated: 'info' };

function buildAnthroInputs() {
  $('anthro-fields').innerHTML = ANTHRO_FIELDS.map((f) =>
    `<label>${esc(f.label)} (${esc(f.unit)})<input id="an-${f.key}" type="number" min="${f.min}" max="${f.max}" step="any"></label>`).join('');
}
function collectAnthro() {
  const out = {};
  ANTHRO_FIELDS.forEach((f) => {
    const el = $(`an-${f.key}`);
    if (el && el.value.trim() !== '') out[f.key] = parseFloat(el.value) / f.div;
  });
  return out;
}
function exportBody(format) {
  const body = buildPayload();
  const kpa = $('exp-pressure').value.trim();
  body.anthropometry = collectAnthro();
  body.budget = {
    dynamic_factor: parseFloat($('exp-dynamic').value) || 1,
    mass_cap_kg: parseFloat($('exp-masscap').value) || 10,
    pressure_limit_kpa: kpa === '' ? null : parseFloat(kpa),
  };
  body.include_simulation = $('exp-sim').checked;
  if (format) body.format = format;
  return body;
}

function budgetText(b, unit, d = 3) {
  if (!b) return '—';
  const why = esc((b.limiting || []).join(', '));
  if (b.status === 'infeasible_at_zero') return `0 ${unit} (the unloaded fit already violates: ${why})`;
  if (b.status === 'capped') return `≥ ${fmt(b.value, d)} ${unit} (search cap, not limiting)`;
  return `${fmt(b.value, d)} ${unit} (limited by ${why})`;
}

function renderExport(r) {
  const b = r.load_budget, h = b.heat;
  const covB = (s) => `<span class="badge ${s === 'ready' ? 'ok' : s === 'partial' ? 'medium' : 'high'}">${esc(s)}</span>`;
  const sevB = (s) => `<span class="badge ${s === 'high' ? 'high' : s === 'medium' ? 'medium' : 'info'}">${esc(s)}</span>`;
  const stB = (s) => `<span class="badge ${STATUS_BADGE[s] || ''}">${esc(s)}</span>`;
  const val = (v) => (typeof v === 'number' ? fmt(v, 4) : v === null || v === undefined ? '—' : esc(String(v)));
  const heatTxt = h.status === 'unbounded' ? 'no finite limit in this model'
    : h.status === 'infeasible_at_zero' ? '0 W (skin already at or above the limit)' : `${fmt(h.max_heat_w, 2)} W`;
  const massRows = b.mass_by_com.map((m) => `<tr><td class="num">${fmt(m.com_distance_m * 1000, 0)}</td>
    <td>${budgetText(m, 'kg', 3)}</td><td class="num">${fmt(m.worst_angle_deg, 0)}</td></tr>`).join('');
  const ev = r.evidence;

  $('export-results').innerHTML = `
    <div class="block"><h2>Coverage of Phase 2 inputs</h2><div class="table-scroll"><table class="data">
      <thead><tr><th>Category</th><th>Status</th><th>Items with value</th><th>Caveat</th></tr></thead><tbody>
      ${r.coverage.map((c) => `<tr><td>${esc(c.title)}</td><td>${covB(c.status)}</td>
        <td class="num">${c.n_with_value}/${c.n_items}</td><td>${esc(c.caveat)}</td></tr>`).join('')}
      </tbody></table></div>
      <p class="hint">"ready" = every item has a literature or user-supplied value. "partial" = placeholders, unverified or computed values. "missing" = nothing available. ${ev.counts.assumed} of ${ev.n_parameters} model constants are placeholders.</p></div>

    <div class="block"><h2>Gaps</h2>${r.gaps.map((g) => `<div class="rec ${esc(g.severity)}">
      <div>${sevB(g.severity)} ${esc(g.text)}</div></div>`).join('')}</div>

    <div class="block"><h2>Load and heat budgets</h2><div class="table-scroll"><table class="data">
      <thead><tr><th>Quantity</th><th>Result</th></tr></thead><tbody>
      <tr><td>Max pull-off force (arm side)</td><td>${budgetText(b.max_pull_force_n, 'N')}</td></tr>
      <tr><td>Max bending moment (arm side)</td><td>${budgetText(b.max_moment_nm, 'N·m')}</td></tr>
      <tr><td>Reference arm alone within budget</td><td>${b.reference_arm.arm_alone_within_budget ? 'yes' : '<span class="badge high">no</span>'}</td></tr>
      <tr><td>Max payload, reference arm</td><td>${budgetText(b.reference_arm.max_payload_kg, 'kg')}</td></tr>
      <tr><td>Steady skin temperature, no socket / in socket</td><td>${fmt(h.skin_temp_bare_c, 2)} / ${fmt(h.skin_temp_in_socket_steady_c, 2)} °C (limit ${fmt(h.skin_limit_c, 1)})</td></tr>
      <tr><td>Max heat dissipated in the socket wall</td><td>${heatTxt}</td></tr></tbody></table></div>
      <h2 style="margin-top:14px">Max total distal mass by centre-of-mass distance</h2>
      <div class="table-scroll"><table class="data"><thead><tr><th>CoM from socket centre (mm)</th><th>Max mass</th><th>Worst limb angle (°)</th></tr></thead>
      <tbody>${massRows}</tbody></table></div>
      <ul class="warnlist">${b.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>
      <p class="hint">${b.n_evaluations} model evaluations.</p></div>

    <div class="block"><details class="plain"><summary>All parameters (${r.parameters.length})</summary>
      <div class="table-scroll"><table class="data"><thead><tr><th>ID</th><th>Name</th><th>Value</th><th>Unit</th><th>Status</th><th>Used by</th></tr></thead><tbody>
      ${r.parameters.map((p) => `<tr><td>${esc(p.id)}</td><td>${esc(p.name)}</td><td class="num">${val(p.value)}</td>
        <td>${esc(p.unit)}</td><td>${stB(p.status)}</td><td>${esc((p.used_by || []).join(', '))}</td></tr>`).join('')}
      </tbody></table></div></details></div>`;
}

async function runExportPreview() {
  if (!validateForm('simulate')) return;
  const body = exportBody();
  await withRequest('Building Phase 2 report…', async (signal) => {
    const r = await api('/api/constraints', { method: 'POST', body, signal });
    renderExport(r);
    const missing = r.coverage.filter((c) => c.status === 'missing').length;
    setStatus('ok', `Phase 2 report ready · ${r.parameters.length} parameters · ${r.gaps.length} gaps · ${missing} input categories still missing`);
  });
}

async function downloadExport(format) {
  if (!validateForm('simulate')) return;
  const body = exportBody(format);
  await withRequest('Building Phase 2 export…', async (signal) => {
    let res;
    try {
      res = await fetch(API_BASE + '/api/export', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (e) {
      if (e.name === 'AbortError') throw e;
      throw new ApiError('Cannot reach the server. Is "uvicorn main:app" running?');
    }
    if (!res.ok) {
      let d = null;
      try { d = await res.json(); } catch (_) { /* non-JSON error body */ }
      throw new ApiError(`${res.status}: ${formatDetail(d && d.detail)}`);
    }
    const blob = await res.blob();
    const m = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '');
    const name = m ? m[1] : `phase1_report.${format}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    setStatus('ok', `Downloaded ${esc(name)}`);
  });
}

/* ============================== preset from data.json ============================== */
function applyPreset(d) {
  const setNum = (id, v, scale = 1) => {
    if (typeof v === 'number' && Number.isFinite(v)) $(id).value = round(v * scale, 6);
  };
  const L = d.limb || {};
  setNum('limb-length', L.length_m, 1000);
  setNum('limb-bone', L.bone_radius_m, 1000);
  setNum('limb-muscle', L.muscle_thickness_m, 1000);
  setNum('limb-fat', L.fat_thickness_m, 1000);
  setNum('limb-skin', L.skin_thickness_m, 1000);
  setNum('limb-density', L.bone_apparent_density_g_cm3);

  if (d.arm && Array.isArray(d.arm.components) && d.arm.components.length) {
    $('arm-mode').value = 'custom';
    state.editors.arm.setRows(d.arm.components);
  }
  const s = d.system || {};
  if (s.attachment && [...$('attachment').options].some((o) => o.value === s.attachment)) $('attachment').value = s.attachment;
  if (s.liner && [...$('liner').options].some((o) => o.value === s.liner)) $('liner').value = s.liner;
  setNum('sock-plies', s.sock_plies);
  setNum('interference', s.interference_mm);
  setNum('implant-radius', s.implant_radius_mm);
  setNum('pivot-offset', s.pivot_offset_m, 1000);
  if (Array.isArray(s.hotspots)) {
    if (s.hotspots.length) { $('hotspot-mode').value = 'custom'; state.editors.hotspot.setRows(s.hotspots); }
    else $('hotspot-mode').value = 'none';
  }

  const m = d.motion || {};
  if (Array.isArray(m.segments) && m.segments.length) state.editors.segment.setRows(m.segments);
  setNum('repeat', m.repeat);
  setNum('dt', m.dt_s);
  setNum('ramp', m.ramp_s);

  const e = d.environment || {};
  setNum('ambient', e.ambient_c);
  setNum('activity', e.activity_multiplier);
  setNum('dt-thermal', e.dt_thermal_s);
  setNum('bone-days', e.bone_days);
  if (typeof e.couple_volume === 'boolean') $('couple-volume').checked = e.couple_volume;
  if (typeof e.include_bone === 'boolean') $('include-bone').checked = e.include_bone;

  const a = d.anthropometry || {};
  ANTHRO_FIELDS.forEach((f) => setNum(`an-${f.key}`, a[f.key], f.div));   // SI -> displayed unit

  const b = d.budget || {};
  setNum('exp-dynamic', b.dynamic_factor);
  setNum('exp-masscap', b.mass_cap_kg);
  setNum('exp-pressure', b.pressure_limit_kpa);
  if (typeof d.include_simulation === 'boolean') $('exp-sim').checked = d.include_simulation;
  syncForm();
}

async function loadPreset() {
  try {
    const p = await api('/api/preset');
    if (!p.data) { setStatus('', 'Ready. No data.json found: using defaults.'); return; }
    applyPreset(p.data);
    setStatus('ok', `Inputs loaded from ${esc(p.file)}. Review them, then press "Run simulation" or open the Phase 2 export tab.`);
  } catch (e) {
    setStatus('error', `Could not load the preset: ${esc(e.message || String(e))}. Using defaults.`);
  }
}

document.addEventListener('DOMContentLoaded', init);