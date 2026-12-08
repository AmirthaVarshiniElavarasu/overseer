"use strict";
// Everything from documents and models is shown as text, never as markup.
const $ = (id) => document.getElementById(id);

// ── DOM BUILDERS ────────────────────────────────────────────────────────────

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on"))                node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== false)    node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function svg(tag, attrs, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

// ── STATE ────────────────────────────────────────────────────────────────────

let job = null, day = null, timer = null, lastView = "";
let actFilter = { type: "", text: "" };
let currentUser = { username: "demo", role: "admin", user_id: null };
const IDLE_MS = 4000;

// ── API ──────────────────────────────────────────────────────────────────────

async function call(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Overseer": "1" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (res.status === 401 && path !== "/api/login") showLogin();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

// ── LOGIN / APP SHOW ─────────────────────────────────────────────────────────

function showLogin() {
  clearTimeout(timer);
  $("app").hidden = true;
  $("setup-wrap").hidden = true;
  $("login-wrap").hidden = false;
}

function showSetup() {
  clearTimeout(timer);
  $("app").hidden = true;
  $("login-wrap").hidden = true;
  $("setup-wrap").hidden = false;
}

function applyRole(role) {
  const isAdmin    = role === "admin";
  const isManager  = role === "manager";
  const isJunior   = role === "junior";
  const canApprove = isAdmin || isManager;
  const canEdit    = isAdmin || isManager;  // juniors are read-only

  if ($("nav-admin"))         $("nav-admin").hidden         = !isAdmin;
  if ($("nav-projects"))      $("nav-projects").hidden      = false;   // all roles see projects
  if ($("admin-section-hdr")) $("admin-section-hdr").hidden = !isAdmin;
  if ($("admin-divider"))     $("admin-divider").hidden     = !isAdmin;
  if ($("nav-approvals"))     $("nav-approvals").hidden     = !canApprove;
  if ($("new-project-btn"))   $("new-project-btn").hidden   = !canEdit;
  if ($("project-actions"))   $("project-actions").hidden   = true;    // shown after selection

  // Disable start button for juniors (read-only)
  if ($("start")) {
    $("start").disabled = isJunior;
    $("start").title    = isJunior ? "Juniors cannot start jobs — ask your manager" : "";
  }
}

async function showApp() {
  // Try to get current user info
  try {
    const me = await call("/api/me");
    currentUser = me;
    if ($("user-display-name")) $("user-display-name").textContent = me.username || "User";
    if ($("user-role-badge"))   $("user-role-badge").textContent   = me.role || "admin";
    if ($("user-avatar"))       $("user-avatar").textContent = (me.username || "U")[0].toUpperCase();
    applyRole(me.role || "admin");
  } catch (_) {}

  $("login-wrap").hidden = true;
  $("setup-wrap").hidden = true;
  $("app").hidden = false;
  startClock();

  // Load projects first so selector is populated
  await loadProjects();

  // Load users for member assignment (admin: all users, manager: their own juniors)
  if (currentUser.role === "admin" || currentUser.role === "manager") {
    try { const u = await call("/api/users"); allUsers = u.users || []; } catch (_) {}
  }

  const data = await call("/api/jobs");
  if ($("mode")) $("mode").textContent = data.mode;
  fillJobs(data.jobs);
  if (!job && data.jobs.length) job = data.jobs[0].id;
  if (job) { $("job").value = job; $("name").value = ""; }
  refresh();
}

function startClock() {
  function tick() {
    const el = $("topnav-clock");
    if (!el) return;
    const now = new Date();
    el.textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })
      + "  " + now.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  }
  tick();
  setInterval(tick, 30000);
}

function fillJobs(jobs) {
  const names = jobs.map((j) => j.id);
  if (job && !names.includes(job)) names.unshift(job);
  if (names.join() === [...$("job").options].map((o) => o.value).join()) return;
  $("job").replaceChildren(...names.map((n) => el("option", { value: n }, n)));
  if (job) $("job").value = job;
}

// ── TOAST ────────────────────────────────────────────────────────────────────

function toast(text, kind = "ok") {
  const t = el("div", { class: "toast " + kind }, text);
  $("toasts").append(t);
  setTimeout(() => t.remove(), 3200);
}

// ── REUSABLE COMPONENTS ──────────────────────────────────────────────────────

const tag = (text, kind) => el("span", { class: "tag " + kind }, text);
const money = (n) => n === null ? "needs a date first" : "INR " + Number(n).toLocaleString("en-IN");

function statTile(label, value, kind = "", onclick = null, headline = "") {
  const valEl = el("div", { class: "stat-value" }, "0");
  animateCount(valEl, value);
  return el("div", { class: "stat-tile " + kind + (onclick ? " clickable" : ""), onclick },
    el("div", { class: "stat-accent" }),
    valEl,
    el("div", { class: "stat-label" }, label),
    headline ? el("div", { class: "stat-head" }, headline) : null,
    onclick ? el("div", { class: "stat-more" }, "Open ranked list \u2192") : null);
}

function animateCount(el, target) {
  const n = Number(target);
  if (isNaN(n) || n <= 0) { el.textContent = String(target); return; }
  const dur = Math.min(600, 80 + n * 20);
  const start = performance.now();
  const prev = Number(el.textContent) || 0;
  function step(now) {
    const p = Math.min((now - start) / dur, 1);
    const ease = 1 - Math.pow(1 - p, 3);
    el.textContent = String(Math.round(prev + (n - prev) * ease));
    if (p < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function emptyMsg(text) {
  return el("p", { class: "dim small" }, text);
}

function dataTable(headings, rows) {
  if (!rows.length) return emptyMsg("Nothing yet.");
  return el("div", { class: "scroll" },
    el("table", {},
      el("thead", {}, el("tr", {}, ...headings.map((h) => el("th", {}, h)))),
      el("tbody", {}, ...rows.map((cells) =>
        el("tr", {}, ...cells.map((c) => el("td", {}, c)))))));
}

// ── GANTT CHART ───────────────────────────────────────────────────────────────

function ganttChart(forecasts, energizationStr, todayStr) {
  const pd = (s) => s ? new Date(s + "T00:00:00") : null;
  const E = pd(energizationStr), T = pd(todayStr);
  const withDates = forecasts.filter((f) => f.quoted_date || f.adjusted_date);
  if (!withDates.length) return emptyMsg("No delivery dates yet.");

  const allDates = [...withDates.flatMap((f) => [pd(f.quoted_date), pd(f.adjusted_date)]).filter(Boolean), E];
  const minD = new Date(Math.min(...allDates.map((d) => d.getTime())));
  minD.setDate(1); minD.setMonth(minD.getMonth() - 1);
  const maxD = new Date(Math.max(...allDates.map((d) => d.getTime())));
  maxD.setDate(1); maxD.setMonth(maxD.getMonth() + 2);

  const ROW = 36, PL = 54, PR = 24, PT = 32, PB = 38;
  const W = 740, chartW = W - PL - PR;
  const H = PT + forecasts.length * ROW + PB;

  const toX = (d) => PL + (d - minD) / (maxD - minD) * chartW;
  const rowY = (i) => PT + i * ROW + ROW / 2;

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "gantt-chart",
    role: "img", "aria-label": "Delivery timeline Gantt chart" });

  // Alternating row stripes
  forecasts.forEach((_, i) => {
    if (i % 2 === 0)
      root.append(svg("rect", { x: 0, y: PT + i * ROW, width: W, height: ROW, class: "g-stripe" }));
  });

  // Month grid lines + labels
  const cur = new Date(minD);
  while (cur <= maxD) {
    const x = toX(cur);
    if (x >= PL && x <= W - PR) {
      root.append(svg("line", { x1: x, y1: PT, x2: x, y2: H - PB, class: "g-tick" }));
      const lbl = cur.toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
      root.append(svg("text", { x, y: H - PB + 16, "text-anchor": "middle", "font-size": "10" }, lbl));
    }
    cur.setMonth(cur.getMonth() + 1);
  }

  // Axis baseline
  root.append(svg("line", { x1: PL, y1: H - PB, x2: W - PR, y2: H - PB, class: "g-axis" }));

  // Today line
  if (T && T >= minD && T <= maxD) {
    const x = toX(T);
    root.append(svg("line", { x1: x, y1: PT - 12, x2: x, y2: H - PB, class: "g-today" }));
    root.append(svg("text", { x, y: PT - 15, "text-anchor": "middle", "font-size": "10", class: "g-label-t" }, "Today"));
  }

  // Energization line
  const ex = toX(E);
  root.append(svg("line", { x1: ex, y1: PT - 12, x2: ex, y2: H - PB, class: "g-energ" }));
  root.append(svg("text", { x: ex, y: PT - 15, "text-anchor": "middle", "font-size": "10", class: "g-label-e" }, "Energization"));

  const riskStroke = { match: "#10b981", flag: "#f59e0b", cannot_match: "#ef4444" };
  const riskFill   = { match: "rgba(16,185,129,.18)", flag: "rgba(245,158,11,.18)", cannot_match: "rgba(239,68,68,.18)" };

  forecasts.forEach((f, i) => {
    const y = rowY(i);
    const shortName = f.vendor.replace("TEST-VENDOR-", "V-");
    root.append(svg("text", { x: PL - 10, y: y + 4, "text-anchor": "end", "font-size": "11" }, shortName));

    const q = pd(f.quoted_date), a = pd(f.adjusted_date);
    if (!q && !a) {
      root.append(svg("text", { x: PL + 10, y: y + 4, "font-size": "11", class: "g-nodate" }, "no date"));
      return;
    }

    const startX = toX(q || a), endX = toX(a || q);
    const fill = riskFill[f.status] || riskFill.match;
    const stroke = riskStroke[f.status] || riskStroke.match;

    if (Math.abs(endX - startX) > 3) {
      root.append(svg("rect", {
        x: Math.min(startX, endX), y: y - 11,
        width: Math.abs(endX - startX), height: 22,
        fill, stroke, rx: "5", ry: "5", "stroke-width": "1.5"
      }));
    }

    root.append(svg("circle", { cx: startX, cy: y, r: "5", fill: stroke, stroke: "#0b0f1a", "stroke-width": "2" }));
    if (a && q && Math.abs(endX - startX) > 3)
      root.append(svg("circle", { cx: endX, cy: y, r: "5", fill: stroke, stroke: "#0b0f1a", "stroke-width": "2" }));

    if (f.spare_days !== null) {
      const lbl = f.spare_days >= 0 ? `+${f.spare_days}d` : `${f.spare_days}d`;
      const tx = Math.max(endX, startX) + 9;
      const col = f.spare_days >= 30 ? "#10b981" : f.spare_days >= 0 ? "#f59e0b" : "#ef4444";
      if (tx < W - PR - 20)
        root.append(svg("text", { x: tx, y: y + 4, "font-size": "10", fill: col, "font-weight": "600" }, lbl));
    }
  });

  return root;
}

// ── SUPPLY MAP ────────────────────────────────────────────────────────────────

function supplyMap(links, shared) {
  if (!links.length) return emptyMsg("No sub-suppliers named yet.");
  const hot = new Set(shared.map((s) => s.sub));
  const shortV = (v) => v.replace(/^TEST-VENDOR-/, "V-");
  const wrap = el("div", { class: "xray-wrap" });

  // ① Shared-risk section — the actual point of X-Ray
  if (shared.length) {
    const sec = el("div", { class: "xray-section xray-shared" });
    sec.append(el("div", { class: "xray-section-label" }, "Shared dependencies — correlated risk"));
    for (const s of shared) {
      const row = el("div", { class: "xray-row" });
      const chips = el("div", { class: "xray-chips" });
      s.vendors.forEach((v) => chips.append(el("span", { class: "xray-chip xray-vendor" }, shortV(v))));
      chips.append(el("span", { class: "xray-arrow" }, "→"));
      chips.append(el("span", { class: "xray-chip xray-sub xray-hot" }, s.sub));
      const note = el("span", { class: "xray-note" }, `${s.vendors.length} orders delayed if this factory stops`);
      row.append(chips, note);
      sec.append(row);
    }
    wrap.append(sec);
  }

  // ② Sole-supplier section — lower risk, shown compactly
  const sole = links.filter((l) => !hot.has(l.sub));
  if (sole.length) {
    const sec = el("div", { class: "xray-section xray-sole" });
    sec.append(el("div", { class: "xray-section-label" }, "Sole suppliers — no shared risk"));
    const grid = el("div", { class: "xray-sole-grid" });
    for (const l of sole) {
      const item = el("div", { class: "xray-sole-item" });
      item.append(
        el("span", { class: "xray-chip xray-vendor" }, shortV(l.vendor)),
        el("span", { class: "xray-arrow" }, "→"),
        el("span", { class: "xray-chip xray-sub" }, l.sub)
      );
      grid.append(item);
    }
    sec.append(grid);
    wrap.append(sec);
  }

  return wrap;
}

// ── CLOCK CARDS ───────────────────────────────────────────────────────────────

const CLOCK_NAMES = {
  storage_limit:    "Storage window closes",
  extension_notice: "Notice must be sent by",
  warranty_expiry:  "Warranty expires",
  quote_validity:   "Quote expires",
};

function clockCards(clocks, today) {
  if (!clocks.length) return emptyMsg("No clocks yet.");
  const kind    = { active: "ok", fired: "bad", unverified: "unverified" };
  const tagKind = { active: "ok", fired: "bad", unverified: "warn" };
  const tagLbl  = { active: "On schedule", fired: "Action needed!", unverified: "Check dates" };

  return el("div", { class: "clocks-grid" },
    ...clocks.map((c) => {
      const k = kind[c.status] || "unverified";
      let countdown = null;
      if (today && c.due_date) {
        const d = Math.round((new Date(c.due_date + "T00:00:00") - new Date(today + "T00:00:00")) / 864e5);
        const wd = Math.abs(d) + " day" + (Math.abs(d) !== 1 ? "s" : "");
        if (c.status === "fired")  countdown = "Action needed now!";
        else if (d < 0)            countdown = wd + " overdue";
        else if (d === 0)          countdown = "Due today";
        else                       countdown = wd + " left to complete";
      }
      const dispName = CLOCK_NAMES[c.name] || c.name.replaceAll("_", " ");
      return el("div", { class: "clock-card " + k },
        el("div", { class: "clock-name" }, dispName),
        el("div", { class: "clock-date" }, c.due_date),
        countdown ? el("div", { class: "clock-countdown " + k }, countdown) : null,
        el("div", { class: "clock-vendor" }, c.vendor),
        tag(tagLbl[c.status] || "Unknown", tagKind[c.status] || "warn"),
        el("div", { class: "clock-src" }, c.source_doc));
    }));
}

// ── DEADLINE HERO ─────────────────────────────────────────────────────────────

function deadlineHero(energization, today) {
  const eDate = new Date(energization + "T00:00:00");
  const tDate = new Date(today + "T00:00:00");
  if (isNaN(eDate) || isNaN(tDate)) {
    return el("div", { class: "deadline-hero hero-ok" },
      el("div", { class: "dh-left" },
        el("div", { class: "dh-title" }, "Target Energization Date"),
        el("div", { class: "dh-date" }, "—"),
        el("div", { class: "dh-phrase" }, "Start a job to see the timeline")));
  }
  const d = Math.round((eDate - tDate) / 864e5);
  const cls = d > 60 ? "hero-ok" : d > 20 ? "hero-warn" : "hero-bad";
  const badge = d > 60 ? "On Track" : d > 20 ? "Monitor Closely" : d > 0 ? "Critical" : "Overdue";
  const wd  = Math.abs(d) + " day" + (Math.abs(d) !== 1 ? "s" : "");
  const phrase = d >= 0 ? wd + " until project energization" : "Project is " + wd + " past energization";
  return el("div", { class: "deadline-hero " + cls },
    el("div", { class: "dh-left" },
      el("div", { class: "dh-title" }, "Target Energization Date"),
      el("div", { class: "dh-date" }, energization),
      el("div", { class: "dh-phrase" }, phrase)),
    el("div", { class: "dh-right" },
      el("div", { class: "dh-count" }, Math.abs(d)),
      el("div", { class: "dh-unit" }, "days"),
      el("div", { class: "dh-badge " + cls }, badge)));
}

// ── SHARED SUPPLIER CARD ──────────────────────────────────────────────────────

function sharedCard(s) {
  return el("div", { class: "card" },
    el("div", { class: "alert-bar" },
      el("span", {}, `${s.sub} is shared by ${s.vendors.join(" and ")}. One disruption delays both orders.`)),
    s.late_days_if_disrupted !== null
      ? el("p", { class: "dim small" },
          `If it stops: ${s.late_days_if_disrupted} days late.  Value of asking: ${money(s.question_value_inr)}.`)
      : null,
    s.unforecastable.length
      ? el("p", { class: "dim small" }, "No delivery forecast for: " + s.unforecastable.join(", "))
      : null,
    el("ul", { style: "margin:8px 0 4px 16px; font-size:12px; color:var(--muted2);" },
      ...s.evidence.map((e) =>
        el("li", {}, `${e.vendor} — ${e.doc_name}: "${e.source_text}"`))),
    el("p", { class: "note" }, "Assumed: 56-day stoppage, 20% probability."));
}

// ── NEEDS ATTENTION ───────────────────────────────────────────────────────────

function attentionList(view) {
  const st = view.status, info = view.vendor_info || {};
  const nm = (c) => (info[c] || {}).name || c;
  const items = [];
  view.approvals.filter((a) => a.status === "pending").forEach((a) =>
    items.push(["bad", `Approval waiting: ${a.description}`, "approvals"]));
  st.clocks.filter((c) => c.status === "fired").forEach((c) =>
    items.push(["bad", `${CLOCK_NAMES[c.name] || c.name.replaceAll("_", " ")} — ${nm(c.vendor)} (${c.due_date})`, null]));
  st.forecasts.filter((f) => f.status === "cannot_match").forEach((f) =>
    items.push(["warn", `${nm(f.vendor)} has no firm delivery date`, "vendor:" + f.vendor]));
  st.forecasts.filter((f) => f.status === "flag").forEach((f) =>
    items.push(["warn", `${nm(f.vendor)} is at risk` + (f.spare_days !== null ? ` (${f.spare_days} days spare)` : ""), "vendor:" + f.vendor]));
  (st.shared_suppliers || []).forEach((s) =>
    items.push(["warn", `${s.sub} supplies ${s.vendors.map(nm).join(" and ")}`, null]));
  if (!items.length) return el("div", { class: "attn ok" }, "✓ Nothing needs your attention right now.");
  return el("div", { class: "attn-box" },
    el("div", { class: "attn-title" }, `Needs your attention (${items.length})`),
    ...items.slice(0, 8).map(([k, text, tab]) =>
      el("div", { class: "attn-item " + k, onclick: tab ? () => openPanel(tab) : null },
        el("span", {}, k === "bad" ? "●" : "▲"), el("span", {}, text))));
}

function summaryLine(view) {
  const st = view.status, total = st.forecasts.length;
  const soon = st.clocks.filter((c) => c.status !== "fired" && c.due_date)
    .map((c) => Math.round((new Date(c.due_date + "T00:00:00") - new Date(st.date + "T00:00:00")) / 864e5))
    .filter((d) => d >= 0).sort((a, b) => a - b)[0];
  return `${st.at_risk.length} of ${total} vendors at risk` +
    (soon !== undefined ? `. Next deadline in ${soon} day${soon !== 1 ? "s" : ""}.` : ".");
}

// ── OVERVIEW DRILL-DOWN PANELS ────────────────────────────────────────────────

let ovPanel = null;   // null | "risk" | "approvals" | "delivered" | "dups" | "vendor:<code>"

function openPanel(name) { ovPanel = name; lastView = ""; refresh(); window.scrollTo(0, 0); }

function panelShell(title, subtitle, ...content) {
  return [
    el("button", { class: "btn ghost sm back-btn", onclick: () => openPanel(null) }, "← Back to overview"),
    el("h2", { class: "section" }, title),
    subtitle ? el("p", { class: "dim small" }, subtitle) : null,
    ...content,
  ];
}

const clip = (t, n) => (t.length > n ? t.slice(0, n - 1).trimEnd() + "…" : t);
const daysBetween = (a, b) => Math.round((new Date(a + "T00:00:00") - new Date(b + "T00:00:00")) / 864e5);

// Risk score 0-100. Plain arithmetic on the forecast, shared suppliers and clocks.
function vendorRisk(f, st) {
  let score = 0;
  if (f.status === "cannot_match") score += 70;
  else if (f.status === "flag") score += 45;
  if (f.spare_days !== null && f.spare_days !== undefined) {
    if (f.spare_days < 0) score += 25;
    else if (f.spare_days < 14) score += 15;
    else if (f.spare_days < 30) score += 8;
  }
  score += Math.min(20, Math.max(0, Math.round((f.slip_ratio - 1) * 50)));
  if ((st.shared_suppliers || []).some((x) => x.vendors.includes(f.vendor))) score += 15;
  if (st.clocks.some((c) => c.vendor === f.vendor && c.status === "fired")) score += 20;
  score = Math.min(100, score);
  const level = score >= 70 ? ["Critical", "bad"] : score >= 45 ? ["High", "warn"]
              : score >= 20 ? ["Medium", "warn"] : ["Low", "ok"];
  return { score, label: level[0], kind: level[1] };
}

function rankedVendors(view) {
  const st = view.status;
  return st.forecasts.map((f) => ({ f, risk: vendorRisk(f, st) }))
    .sort((a, b) => b.risk.score - a.risk.score || (a.f.spare_days ?? -9999) - (b.f.spare_days ?? -9999));
}

function scoreBar(score, kind) {
  return el("div", { class: "score-bar" }, el("div", { class: "score-fill " + kind, style: `width:${score}%` }));
}

function riskFactors(f, st, view) {
  const out = [];
  if (f.status === "cannot_match") out.push(["bad", "No firm delivery date in any document, so it cannot be forecast"]);
  if (f.status === "flag") {
    if (f.spare_days !== null && f.spare_days < 0) out.push(["bad", `Forecast ${Math.abs(f.spare_days)} days after the energization date`]);
    else if (f.spare_days !== null) out.push(["warn", `Only ${f.spare_days} days of buffer before energization`]);
    else out.push(["warn", "Flagged by the forecast"]);
  }
  if (f.slip_ratio > 1) out.push(["warn", `History of slipping: lead time grows x${f.slip_ratio.toFixed(2)}`]);
  (st.shared_suppliers || []).filter((x) => x.vendors.includes(f.vendor)).forEach((x) =>
    out.push(["warn", `Shares ${x.sub} with ${x.vendors.filter((v) => v !== f.vendor).join(", ")}`]));
  st.clocks.filter((c) => c.vendor === f.vendor && c.status === "fired").forEach((c) =>
    out.push(["bad", `Deadline fired: ${(CLOCK_NAMES[c.name] || c.name.replaceAll("_", " ")).toLowerCase()}`]));
  return out;
}

function riskPanel(view) {
  const st = view.status, info = view.vendor_info || {};
  const all = rankedVendors(view);
  const atRisk = all.filter((r) => r.f.status !== "match" || r.risk.score >= 20);
  const ok = all.filter((r) => !atRisk.includes(r));
  const count = (lbl) => atRisk.filter((r) => r.risk.label === lbl).length;
  const card = (r, i) =>
    el("div", { class: "rank-card clickable " + r.risk.kind, onclick: () => openPanel("vendor:" + r.f.vendor) },
      el("div", { class: "rank-no" }, "#" + (i + 1)),
      el("div", { class: "rank-main" },
        el("div", { class: "vc-head" },
          el("div", {}, el("div", { class: "vc-name" }, (info[r.f.vendor] || {}).name || r.f.vendor),
                        el("div", { class: "vc-code" }, r.f.vendor)),
          el("div", { class: "rank-score " + r.risk.kind }, el("b", {}, r.risk.score), el("span", {}, r.risk.label))),
        scoreBar(r.risk.score, r.risk.kind),
        ...riskFactors(r.f, st, view).map(([k, t]) => el("div", { class: "risk-factor " + k }, "• " + t)),
        el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Delivery"),
          el("span", { class: "vc-val" }, `${r.f.quoted_date || "no date"} → ${r.f.adjusted_date || "no date"}`)),
        el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Value of asking"),
          el("span", { class: "vc-val" }, money(r.f.question_value_inr)))));
  return panelShell(`Vendor risk ranking (${all.length} vendors)`,
    "Score 0 to 100 from forecast status, buffer days, slip history, shared suppliers and fired clocks. Highest risk first.",
    el("div", { class: "rank-summary" },
      ...["Critical", "High", "Medium"].map((l) =>
        el("div", { class: "rs-pill " + (l === "Critical" ? "bad" : "warn") }, el("b", {}, count(l)), " " + l)),
      el("div", { class: "rs-pill ok" }, el("b", {}, ok.length), " On track")),
    el("h2", { class: "section" }, `At risk (${atRisk.length})`),
    ...(atRisk.length ? atRisk.map(card) : [el("div", { class: "attn ok" }, "No vendors at risk.")]),
    ok.length ? el("h2", { class: "section" }, `On track (${ok.length})`) : null,
    ...ok.map((r, i) => card(r, atRisk.length + i)));
}

function clocksPanel(view) {
  const st = view.status, info = view.vendor_info || {};
  const rows = st.clocks.filter((c) => c.due_date)
    .map((c) => ({ c, d: daysBetween(c.due_date, st.date) }))
    .sort((a, b) => a.d - b.d);
  const kindOf = (r) => r.c.status === "fired" || r.d < 0 ? "bad" : r.d <= 30 ? "warn" : "ok";
  return panelShell(`Deadlines ranked by time left (${rows.length})`,
    "Nearest deadline first. Click a row for the vendor.",
    ...(rows.length ? rows.map((r, i) =>
      el("div", { class: "rank-card clickable " + kindOf(r), onclick: () => openPanel("vendor:" + r.c.vendor) },
        el("div", { class: "rank-no" }, "#" + (i + 1)),
        el("div", { class: "rank-main" },
          el("div", { class: "vc-head" },
            el("div", {}, el("div", { class: "vc-name" }, CLOCK_NAMES[r.c.name] || r.c.name.replaceAll("_", " ")),
                          el("div", { class: "vc-code" }, ((info[r.c.vendor] || {}).name || r.c.vendor) + " \u00b7 " + r.c.due_date)),
            el("div", { class: "rank-score " + kindOf(r) },
              el("b", {}, Math.abs(r.d)), el("span", {}, r.d < 0 ? "days overdue" : "days left"))),
          scoreBar(Math.max(0, Math.min(100, 100 - r.d / 3)), kindOf(r)))))
      : [emptyMsg("No deadline clocks yet.")]));
}

function approvalsPanel(view) {
  const lvl = { "risk-high": 0, "risk-med": 1, "risk-low": 2 };
  const pend = view.approvals.filter((a) => a.status === "pending").sort((x, y) =>
    lvl[riskLevel(x.action_type, (x.payload.review || {}).warnings || []).cls]
    - lvl[riskLevel(y.action_type, (y.payload.review || {}).warnings || []).cls]);
  const cards = pend.map(approvalCard);
  keepTyped($("overview"), cards);
  const done = view.approvals.length - pend.length;
  return panelShell(`Awaiting your approval (${pend.length})`,
    "Highest risk first. Only a human can approve: enter your name, the password and type yes.",
    ...(cards.length ? cards : [el("div", { class: "attn ok" }, "✓ Nothing is waiting for approval.")]),
    done ? el("p", { class: "dim small" }, `${done} earlier decision${done !== 1 ? "s" : ""} — see the Approvals tab.`) : null);
}

function msgRows(list) {
  const statusKind = { sent: "ok", failed: "bad", pending: "warn" };
  return list.length
    ? el("div", { class: "card", style: "padding:0;overflow:hidden;" }, el("div", { class: "msg-list" },
        ...list.map((m) => el("div", { class: "msg-row" },
          el("span", { class: "msg-type" }, m.action_type.replaceAll("_", " ")),
          el("div", { class: "msg-info" }, el("div", { class: "msg-to" }, m.recipient),
            el("div", { class: "msg-text" }, m.payload.message || JSON.stringify(m.payload))),
          tag(m.status, statusKind[m.status] || "warn")))))
    : emptyMsg("No messages.");
}

function deliveredPanel(view) {
  const info = view.vendor_info || {};
  const byEmail = {};
  view.sent.forEach((m) => { byEmail[m.recipient] = (byEmail[m.recipient] || 0) + 1; });
  const rows = Object.entries(byEmail).sort((x, y) => y[1] - x[1]);
  const max = rows.length ? rows[0][1] : 1;
  const nameOf = (email) => (Object.values(info).find((v) => v.email === email) || {}).name || email;
  return panelShell(`Messages delivered (${view.integrity.delivered})`,
    "Ranked by number of messages sent to each vendor.",
    rows.length ? el("div", { class: "card" }, ...rows.map(([email, n], i) =>
      el("div", { class: "bar-row" },
        el("span", { class: "bar-rank" }, "#" + (i + 1)),
        el("span", { class: "bar-name" }, nameOf(email)),
        el("div", { class: "score-bar grow" }, el("div", { class: "score-fill ok", style: `width:${n / max * 100}%` })),
        el("span", { class: "bar-n" }, n)))) : null,
    msgRows(view.sent));
}

function dupsPanel(view) {
  const { delivered, unique } = view.integrity;
  return panelShell(`Duplicates blocked (${delivered - unique})`,
    "Each outgoing action has a unique idempotency key. A key already sent is never sent again.",
    el("div", { class: "verdict " + (delivered - unique ? "bad" : "ok") },
      el("b", {}, delivered - unique === 0 ? "0 duplicates reached a vendor" : `${delivered - unique} duplicate(s) got through`),
      el("span", {}, `${unique} unique message${unique !== 1 ? "s" : ""} delivered, exactly once each`)),
    el("div", { class: "card" },
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Messages delivered"), el("span", { class: "vc-val" }, delivered)),
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Unique keys"), el("span", { class: "vc-val" }, unique)),
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Duplicates"), el("span", { class: "vc-val" }, delivered - unique))),
    dataTable(["Idempotency key", "Action", "Recipient", "Status"],
      view.sent.map((m) => [m.idempotency_key.slice(0, 16) + "…", m.action_type.replaceAll("_", " "), m.recipient, m.status])));
}

function vendorPanel(view, code) {
  const st = view.status, info = (view.vendor_info || {})[code] || {};
  const f = st.forecasts.find((x) => x.vendor === code);
  const pend = view.approvals.filter((a) => JSON.stringify(a.payload).includes(code));
  const cards = pend.map(approvalCard);
  keepTyped($("overview"), cards);
  const facts = view.facts.filter((x) => x.vendor === code);
  return panelShell(info.name || code, `${code}${info.email ? " · " + info.email : ""}`,
    f ? el("div", { class: "card" },
      ...riskFactors(f, st, view).map(([k, t]) => el("div", { class: "risk-factor " + k }, "• " + t)),
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Quoted → adjusted"), el("span", { class: "vc-val" }, `${f.quoted_date || "—"} → ${f.adjusted_date || "—"}`)),
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Days spare"), el("span", { class: "vc-val" }, f.spare_days === null ? "—" : f.spare_days)),
      el("div", { class: "vc-row" }, el("span", { class: "vc-label" }, "Value of asking"), el("span", { class: "vc-val" }, money(f.question_value_inr))))
      : emptyMsg("No delivery forecast yet for this vendor."),
    el("h2", { class: "section" }, "Deadline clocks"),
    clockCards(st.clocks.filter((c) => c.vendor === code), st.date),
    el("h2", { class: "section" }, `Approvals (${pend.length})`),
    ...(cards.length ? cards : [emptyMsg("None.")]),
    el("h2", { class: "section" }, "Messages"),
    msgRows(view.sent.filter((m) => m.recipient === info.email)),
    el("h2", { class: "section" }, "Facts and source text"),
    facts.length ? dataTable(["Document", "Field", "Value", "Source text"],
      facts.map((x) => [x.doc_name, x.field, x.value, el("span", { class: "src-quote" }, x.source_text)]))
      : emptyMsg("No facts extracted yet."));
}

function overviewPanel(view) {
  if (ovPanel === "risk") return riskPanel(view);
  if (ovPanel === "clocks") return clocksPanel(view);
  if (ovPanel === "approvals") return approvalsPanel(view);
  if (ovPanel === "delivered") return deliveredPanel(view);
  if (ovPanel === "dups") return dupsPanel(view);
  if (ovPanel && ovPanel.startsWith("vendor:")) return vendorPanel(view, ovPanel.slice(7));
  return null;
}

// ── OVERVIEW TAB ──────────────────────────────────────────────────────────────

function overview(view) {
  const st = view.status;
  // Guard: daily_status may return a minimal error dict (no job data yet)
  if (!Array.isArray(st.shared_suppliers)) st.shared_suppliers = [];
  if (!Array.isArray(st.supply_links))     st.supply_links = [];
  if (!Array.isArray(st.forecasts))        st.forecasts = [];
  if (!Array.isArray(st.clocks))           st.clocks = [];
  if (!Array.isArray(st.at_risk))          st.at_risk = [];
  if (!Array.isArray(st.happened))         st.happened = [];
  if (!st.date)                            st.date = "—";
  if (!st.energization)                    st.energization = "—";
  const { delivered, unique } = view.integrity;
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  const dups = delivered - unique;

  const riskWord = { match: "On track", flag: "At risk", cannot_match: "No firm date" };
  const riskKind = { match: "ok", flag: "warn", cannot_match: "bad" };

  const dayPicker = el("input", {
    type: "number", min: 1, max: view.days, value: st.day || 1,
    onchange: (e) => { day = Number(e.target.value) || null; refresh(); },
  });

  const info0 = view.vendor_info || {};
  const nameOf = (c) => (info0[c] || {}).name || c;
  const topRisk = rankedVendors(view).find((r) => r.f.status !== "match" || r.risk.score >= 20);
  const lvlRank = { "risk-high": 0, "risk-med": 1, "risk-low": 2 };
  const oldestPending = view.approvals.filter((a) => a.status === "pending").sort((x, y) =>
    lvlRank[riskLevel(x.action_type, (x.payload.review || {}).warnings || []).cls]
    - lvlRank[riskLevel(y.action_type, (y.payload.review || {}).warnings || []).cls])[0];
  const soonClocks = st.clocks.filter((c) => c.due_date && st.date !== "—")
    .map((c) => ({ c, d: daysBetween(c.due_date, st.date) }))
    .filter((r) => r.d <= 30).sort((a, b) => a.d - b.d);

  const panel = overviewPanel(view);
  if (panel) { $("overview").replaceChildren(...panel.filter(Boolean)); return; }

  $("overview").replaceChildren(

    // Deadline hero
    deadlineHero(st.energization, st.date),

    el("p", { class: "summary-line" }, summaryLine(view)),
    el("div", { class: "tiles" },
      statTile("vendors at risk", st.at_risk.length, st.at_risk.length ? "warn" : "", () => openPanel("risk"),
        topRisk ? `Worst: ${nameOf(topRisk.f.vendor)} (${topRisk.risk.score})` : "None at risk"),
      statTile("awaiting approval", pending, pending ? "warn" : "", () => openPanel("approvals"),
        pending ? `Top: ${clip(oldestPending.description, 36)}` : "Nothing waiting"),
      statTile("deadlines within 30 days", soonClocks.length, soonClocks.length ? "warn" : "", () => openPanel("clocks"),
        soonClocks.length ? `${CLOCK_NAMES[soonClocks[0].c.name] || soonClocks[0].c.name.replaceAll("_", " ")}: ${soonClocks[0].d < 0 ? Math.abs(soonClocks[0].d) + "d overdue" : soonClocks[0].d === 0 ? "today" : "in " + soonClocks[0].d + "d"}` : "None soon"),
      statTile("messages delivered", delivered, "", () => openPanel("delivered"),
        delivered ? "Ranked by vendor" : "None sent yet"),
      statTile("duplicates blocked", dups, dups ? "bad" : "ok", () => openPanel("dups"),
        dups ? "Investigate now" : "Exactly-once holds")),
    attentionList(view),

    // Deadline clocks — moved to top per requirements
    el("h2", { class: "section" }, "Deadline clocks"),
    el("p", { class: "dim small" }, `Energization ${st.energization}  ·  Simulated date ${st.date}`),
    clockCards(st.clocks, st.date),

    // Daily status — also near the top
    el("h2", { class: "section" }, "Daily status"),
    el("div", { class: "day-controls" },
      el("label", { class: "dim small" }, "Day "),
      dayPicker,
      el("button", { class: "btn ghost sm", onclick: () => { day = null; refresh(); } }, "Latest")),
    el("p", { class: "dim small" }, st.answer),
    el("div", { class: "day-log" },
      ...(st.happened.length
        ? st.happened.map((line) => el("div", { class: "day-log-line" }, "· " + line))
        : [el("div", { class: "day-log-line dim" }, "Nothing logged for this day.")])),

    // X-Ray
    el("h2", { class: "section" }, "X-Ray — shared suppliers"),
    ...(st.shared_suppliers.length
      ? [...st.shared_suppliers.map(sharedCard),
         el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]
      : [el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]),

    // Delivery timeline
    el("h2", { class: "section" }, "Delivery timeline"),
    el("div", { class: "gantt-wrap" }, ganttChart(st.forecasts, st.energization, st.date)),

    el("p", { class: "note" },
      "Spare days vs original 1 Jun 2027. Delay/mitigation costs are assumed. Delivery history is synthetic."),
  );
}

// ── APPROVALS TAB ─────────────────────────────────────────────────────────────

function riskLevel(actionType, warnings) {
  if (actionType === "SEND_PO" || warnings.length >= 2) return { label: "HIGH RISK",   cls: "risk-high" };
  if (warnings.length >= 1)                             return { label: "MEDIUM RISK", cls: "risk-med"  };
  return                                                       { label: "LOW RISK",    cls: "risk-low"  };
}

function keepTyped(container, cards) {
  const typed = new Map([...container.querySelectorAll("input")]
    .map((i) => [i.dataset.key, i.value]));
  for (const card of cards)
    for (const inp of card.querySelectorAll("input"))
      inp.value = typed.get(inp.dataset.key) || "";
}

function approvalCard(a) {
    const statusKind = { pending: "warn", approved: "ok", rejected: "bad", withdrawn: "bad" };
    const review   = a.payload.review || {};
    const inner    = a.payload.payload || {};
    const warnings = review.warnings || [];
    const risk     = riskLevel(a.action_type, warnings);

    const vendorMatch = a.description.match(/TEST-VENDOR-[A-F]/);
    const vendorTag   = vendorMatch
      ? el("span", { class: "approval-vendor" }, vendorMatch[0])
      : null;

    const head = el("div", { class: "approval-head" },
      el("span", { class: "approval-type" }, a.action_type.replaceAll("_", " ")),
      vendorTag,
      el("span", { class: "approval-title" }, a.description),
      el("span", { class: "approval-risk " + risk.cls }, risk.label),
      tag(a.status, statusKind[a.status] || "warn"));

    const body = el("div", { class: "approval-body" },
      ...warnings.map((w) => el("div", { class: "alert-bar" }, el("span", {}, w))),
      inner.source_quote ? el("div", { class: "approval-quote" },
        el("div", { class: "approval-quote-label" }, "Source quote (Rule 7)"),
        el("span", {}, inner.source_quote)) : null,
      inner.message ? el("div", { class: "approval-message" }, inner.message) : null,
      review.unverified_planner_reason
        ? el("div", { class: "approval-reason" }, "Model's reason (unverified): " + review.unverified_planner_reason)
        : null);

    const card = el("div", { class: "approval-card" + (a.status === "pending" ? " card-pending" : "") },
      head, body);

    if (a.status !== "pending") return card;

    const nameIn = el("input", { placeholder: "Your name", maxlength: 60, "data-key": a.id + "n" });
    const passIn = el("input", { type: "password", placeholder: "Password", "data-key": a.id + "p" });
    const confIn = el("input", { placeholder: "Type yes to confirm", "data-key": a.id + "c" });
    const noteEl = el("p", { class: "decide-err" });

    const decide = (decision) => async () => {
      noteEl.textContent = "";
      try {
        await call("/api/approvals/" + a.id,
          { decision, name: nameIn.value, password: passIn.value, confirm: confIn.value });
        toast(decision === "approve" ? "Approved and queued." : "Rejected.", decision === "approve" ? "ok" : "warn");
        lastView = ""; refresh();
      } catch (err) { noteEl.textContent = err.message; }
    };

    card.append(el("div", { class: "approval-decide" },
      nameIn, passIn, confIn,
      el("button", { class: "btn primary sm", onclick: decide("approve") }, "Approve"),
      el("button", { class: "btn danger sm",  onclick: decide("reject")  }, "Reject"),
      noteEl));

    return card;
}

function approvals(view) {
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  $("count").hidden = !pending;
  $("count").textContent = pending;

  const cards = view.approvals.map(approvalCard);
  keepTyped($("approvals"), cards);

  const rule3Banner = el("div", { class: "rule3-banner" },
    el("div", { class: "r3b-icon" }),
    el("div", { class: "r3b-text" },
      el("strong", {}, "Rule 3 — Human approval required"),
      el("span", {}, "Every irreversible action (POs, fees, notices, commitments) must be approved by a human. The AI may only propose.")),
    el("div", { class: "r3b-cli" },
      el("span", { class: "r3b-cli-label" }, "CLI approval"),
      el("code", {}, "python -m overseer.approve")));

  $("approvals").replaceChildren(
    rule3Banner,
    ...(cards.length
      ? cards
      : [el("div", { class: "card" }, el("p", { class: "dim" }, "Nothing needs your approval."))]));
}

// ── MESSAGES TAB ──────────────────────────────────────────────────────────────

function messages(view) {
  const statusKind = { sent: "ok", failed: "bad", pending: "warn" };
  const rows = view.sent.map((m) =>
    el("div", { class: "msg-row" },
      el("span", { class: "msg-type" }, m.action_type.replaceAll("_", " ")),
      el("div", { class: "msg-info" },
        el("div", { class: "msg-to" }, m.recipient),
        el("div", { class: "msg-text" }, m.payload.message || JSON.stringify(m.payload))),
      tag(m.status, statusKind[m.status] || "warn")));

  $("messages").replaceChildren(
    el("h2", { class: "section" }, "Outbox"),
    rows.length
      ? el("div", { class: "card", style: "padding:0;overflow:hidden;" },
          el("div", { class: "msg-list" }, ...rows))
      : emptyMsg("No messages sent yet."));
}

// ── EVIDENCE TAB ──────────────────────────────────────────────────────────────

function factStatus(f) {
  if (f.superseded_by)                        return { label: "CONFLICT", cls: "fs-conflict" };
  if (!f.source_text || !f.source_text.trim()) return { label: "MISSING",  cls: "fs-missing"  };
  if (f.field.includes("sub_supplier") || f.field.includes("sub-supplier")) return { label: "X-RAY", cls: "fs-xray" };
  return { label: "MATCH", cls: "fs-match" };
}

function evidence(view) {
  const facts = view.facts || [];
  const vendors = [...new Set(facts.map((f) => f.vendor))].sort();

  let activeVendor = null;
  let showConflicts = false;

  const tableWrap = el("div", {});

  function rebuild() {
    const filtered = facts.filter((f) => {
      if (activeVendor && f.vendor !== activeVendor) return false;
      if (showConflicts && !f.superseded_by)         return false;
      return true;
    });

    const rows = filtered.map((f) => {
      const st = factStatus(f);
      return el("tr", {},
        el("td", {},
          el("span", { class: "vendor-pill" }, f.vendor.replace("TEST-VENDOR-", "V-"))),
        el("td", { class: "fact-doc" }, f.doc_name),
        el("td", { class: "fact-field" }, f.field),
        el("td", { class: "fact-value" }, f.value),
        el("td", {},
          el("div", { class: "fact-status-row" },
            el("span", { class: "fact-status " + st.cls }, st.label),
            el("span", { class: "src-quote" }, f.source_text || "—"))));
    });

    tableWrap.replaceChildren(
      rows.length
        ? el("div", { class: "scroll" },
            el("table", {},
              el("thead", {},
                el("tr", {},
                  el("th", {}, "Vendor"),
                  el("th", {}, "Document"),
                  el("th", {}, "Field"),
                  el("th", {}, "Value"),
                  el("th", {}, "Status / Source (Rule 7)"))),
              el("tbody", {}, ...rows)))
        : emptyMsg("No facts match the filter."));
  }

  function filterBtn(label, active, onclick) {
    return el("button", {
      class: "ffb" + (active ? " ffb-active" : ""),
      onclick,
    }, label);
  }

  const filterBar = el("div", { class: "facts-filter-bar" });

  function rebuildFilterBar() {
    filterBar.replaceChildren(
      filterBtn("All", !activeVendor && !showConflicts, () => { activeVendor = null; showConflicts = false; rebuildFilterBar(); rebuild(); }),
      filterBtn("Conflicts", showConflicts, () => { showConflicts = !showConflicts; activeVendor = null; rebuildFilterBar(); rebuild(); }),
      ...vendors.map((v) =>
        filterBtn(v.replace("TEST-VENDOR-", "V-"), activeVendor === v,
          () => { activeVendor = activeVendor === v ? null : v; showConflicts = false; rebuildFilterBar(); rebuild(); })));
  }

  rebuildFilterBar();
  rebuild();

  $("evidence").replaceChildren(
    el("div", { class: "facts-header" },
      el("h2", { class: "section", style: "margin:0" }, "Extracted Facts"),
      el("span", { class: "dim small" }, facts.length + " facts · every row has an exact source quote")),
    filterBar,
    tableWrap);
}

// ── ACTIVITY / AUDIT LOG TAB ──────────────────────────────────────────────────

const ACT_META = {
  proposal:      { label: "Action proposed",       who: "Overseer AI",     kind: "proposal" },
  fact:          { label: "Fact extracted",         who: "Overseer AI",     kind: "fact" },
  warning:       { label: "Risk identified",        who: "Overseer AI",     kind: "warning" },
  clock:         { label: "Deadline computed",      who: "Overseer AI",     kind: "clock" },
  xray:          { label: "Shared supplier found",  who: "Overseer AI",     kind: "xray" },
  trigger:       { label: "Clock event triggered",  who: "System",          kind: "trigger" },
  schedule:      { label: "Schedule assessed",      who: "Overseer AI",     kind: "schedule" },
  refused:       { label: "Unsafe input blocked",   who: "Security filter", kind: "refused" },
  withdrawn:     { label: "Notice withdrawn",       who: "System",          kind: "withdrawn" },
  chatbot_email: { label: "Email sent",             who: "User via chat",   kind: "chatbot_email" },
};

function activity(view) {
  const typeOpts = ["", ...Object.keys(ACT_META)];

  const typeSel = el("select", { class: "audit-filter-select" },
    ...typeOpts.map((t) => {
      const o = el("option", { value: t }, t ? (ACT_META[t]?.label || t) : "All action types");
      if (t === actFilter.type) o.setAttribute("selected", "");
      return o;
    }));
  const textIn = el("input", { class: "audit-filter-input",
    placeholder: "Search details…", value: actFilter.text });

  typeSel.addEventListener("change", () => { actFilter.type = typeSel.value; rebuild(); });
  textIn.addEventListener("input",   () => { actFilter.text = textIn.value;  rebuild(); });

  const feedEl = el("div", { class: "audit-feed" });

  function rebuild() {
    const q = actFilter.text.toLowerCase();
    const filtered = view.log.filter((r) =>
      (!actFilter.type || r.action === actFilter.type) &&
      (!q || r.detail.toLowerCase().includes(q)));
    feedEl.replaceChildren(
      ...(filtered.length ? filtered.map((r) => {
        const m = ACT_META[r.action] || { label: r.action, who: "System", kind: "default" };
        return el("div", { class: "audit-row" },
          el("div", { class: "audit-icon " + m.kind }),
          el("div", { class: "audit-day" }, r.day > 0 ? "Day " + r.day : "—"),
          el("div", { class: "audit-body" },
            el("div", { class: "audit-label" }, m.label),
            el("div", { class: "audit-detail" }, r.detail)),
          el("div", { class: "audit-who" }, m.who));
      }) : [emptyMsg("No entries match the filter.")]));
  }

  rebuild();

  $("activity").replaceChildren(
    el("h2", { class: "section" }, "Audit Log"),
    el("div", { class: "audit-filters" },
      el("span", { class: "audit-count" }, view.log.length + " entries"),
      typeSel, textIn),
    feedEl);
}

// ── CHAT TAB ─────────────────────────────────────────────────────────────────

function chatDraftCard(draft, msgList) {
  const card = el("div", { class: "chat-draft" },
    el("div", { class: "chat-draft-hdr" },
      el("span", { class: "chat-draft-pill" }, "Email Draft"),
      el("span", { class: "dim small" }, "A person approves before it is sent")),
    el("div", { class: "chat-draft-field" },
      el("span", { class: "chat-draft-key" }, "To"),
      el("span", {}, draft.to_name + " — " + (draft.to_email || "no vendor chosen"))),
    el("div", { class: "chat-draft-field" },
      el("span", { class: "chat-draft-key" }, "Subject"),
      el("span", {}, draft.subject)),
    el("pre", { class: "chat-draft-body" }, draft.body));

  const sendBtn    = el("button", { class: "btn primary sm" }, "Send for approval");
  const discardBtn = el("button", { class: "btn ghost sm" }, "Discard");
  card.append(el("div", { class: "chat-draft-btns" }, sendBtn, discardBtn));

  sendBtn.addEventListener("click", async () => {
    sendBtn.disabled = true; sendBtn.textContent = "Sending for approval…";
    try {
      const res = await call("/api/chat/email", { draft, job_id: job });
      const cls = res.ok ? "" : " chat-err-bubble";
      const result = el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble" + cls }, (res.ok ? "✓ " : "✗ ") + res.detail));
      card.closest(".chat-msg").after(result);
      card.closest(".chat-msg").remove();
      toast(res.ok ? "Sent to Approvals." : res.detail, res.ok ? "ok" : "warn");
      if (res.ok) { lastView = ""; refresh(); }
    } catch (err) {
      toast(err.message, "err");
      sendBtn.disabled = false; sendBtn.textContent = "Send for approval";
    }
  });

  discardBtn.addEventListener("click", () => {
    card.closest(".chat-msg").remove();
    msgList.append(el("div", { class: "chat-msg assistant" },
      el("div", { class: "chat-bubble" }, "Draft discarded.")));
    msgList.scrollTop = msgList.scrollHeight;
  });

  return card;
}

function initChatTab() {
  const msgList = el("div", { class: "chat-messages" });
  msgList.append(el("div", { class: "chat-msg assistant" },
    el("div", { class: "chat-bubble" },
      "Hello! I'm Overseer, your procurement AI for Project Helix.\n"
    + "Ask about deadlines, vendor facts, pending approvals,\n"
    + "or say 'send email to [vendor name]' to draft a message.\n"
    + "You can also speak your question or attach an image.")));

  const input   = el("input", { class: "chat-input",
    placeholder: "Ask about the project, or draft a vendor email…",
    autocomplete: "off" });
  const sendBtn = el("button", { class: "btn primary chat-send-btn" }, "Send");

  // ── IMAGE INPUT ──────────────────────────────────────────────────────────
  let pendingImageFile = null;

  const imageFileIn = el("input", { type: "file", accept: "image/png,image/jpeg,image/gif,image/webp",
    style: "display:none" });
  const imgPreview = el("div", { class: "chat-img-preview", hidden: true });

  function clearImage() {
    pendingImageFile = null;
    imgPreview.hidden = true;
    imgPreview.replaceChildren();
    imageFileIn.value = "";
  }

  imageFileIn.addEventListener("change", () => {
    const f = imageFileIn.files[0];
    if (!f) return;
    pendingImageFile = f;
    const url = URL.createObjectURL(f);
    const removeBtn = el("button", { class: "chat-img-remove", title: "Remove image" }, "×");
    removeBtn.addEventListener("click", () => { URL.revokeObjectURL(url); clearImage(); });
    imgPreview.replaceChildren(
      el("img", { src: url, class: "chat-img-thumb", alt: f.name }),
      el("span", { class: "chat-img-name dim small" }, f.name),
      removeBtn);
    imgPreview.hidden = false;
  });

  const imgBtn = el("button", {
    class: "chat-toolbar-btn",
    title: "Attach image — vision model will analyze it",
    type: "button",
  });
  imgBtn.innerHTML = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect x="3" y="3" width="18" height="18" rx="3" stroke="currentColor" stroke-width="1.6"/>
    <circle cx="8.5" cy="8.5" r="1.5" fill="currentColor"/>
    <path d="M3 16l4-4 3 3 3-3 5 5" stroke="currentColor" stroke-width="1.6"
      stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
  imgBtn.addEventListener("click", () => imageFileIn.click());

  async function sendImage() {
    if (!pendingImageFile) return;
    if (!job) { toast("Select a job first.", "warn"); return; }
    const userText = input.value.trim();
    const url = imgPreview.querySelector("img")?.src;
    // Show user message with thumbnail + optional text
    const userBubble = el("div", { class: "chat-bubble chat-bubble-img" });
    if (url) userBubble.append(el("img", { src: url, class: "chat-bubble-thumb", alt: pendingImageFile.name }));
    if (userText) userBubble.append(el("span", {}, "\n" + userText));
    else userBubble.append(el("span", { class: "dim small" }, pendingImageFile.name));
    msgList.append(el("div", { class: "chat-msg user" }, userBubble));

    const thinking = el("div", { class: "chat-msg assistant" },
      el("div", { class: "chat-bubble chat-thinking" }, "Analyzing image…"));
    msgList.append(thinking);
    msgList.scrollTop = msgList.scrollHeight;
    sendBtn.disabled = imgBtn.disabled = input.disabled = true;

    // Read image as base64 and send as JSON (consistent with every other API call)
    const fileRef = pendingImageFile;
    input.value = "";
    clearImage();

    let b64data;
    try {
      b64data = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload  = () => resolve(reader.result.split(",")[1]); // strip "data:...;base64,"
        reader.onerror = () => reject(new Error("Could not read image file"));
        reader.readAsDataURL(fileRef);
      });
    } catch (err) {
      thinking.remove();
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble chat-err-bubble" }, "Error: " + err.message)));
      sendBtn.disabled = imgBtn.disabled = input.disabled = false;
      return;
    }

    try {
      const res = await call("/api/chat", {
        image_b64: b64data,
        filename:  fileRef.name,
        job_id:    job  || "",
        message:   userText,
      });
      thinking.remove();
      const b = el("div", { class: "chat-bubble" });
      b.textContent = res.reply || "(no response)";
      msgList.append(el("div", { class: "chat-msg assistant" }, b));
    } catch (err) {
      thinking.remove();
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble chat-err-bubble" }, "Error: " + err.message)));
    } finally {
      sendBtn.disabled = imgBtn.disabled = input.disabled = false;
      msgList.scrollTop = msgList.scrollHeight;
      input.focus();
    }
  }

  // ── VOICE INPUT (local whisper via backend — fully offline) ─────────────
  let mediaRecorder = null, audioChunks = [], voiceRecording = false;

  const micBtn = el("button", {
    class: "chat-toolbar-btn",
    title: "Hold to record — click once to start, again to stop and transcribe",
    type: "button",
  });
  micBtn.innerHTML = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect x="9" y="2" width="6" height="12" rx="3" stroke="currentColor" stroke-width="1.6"/>
    <path d="M5 10a7 7 0 0014 0" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
    <line x1="12" y1="20" x2="12" y2="17" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
    <line x1="9"  y1="22" x2="15" y2="22" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
  </svg>`;

  function setMicRecording(on) {
    voiceRecording = on;
    micBtn.classList.toggle("chat-toolbar-btn--recording", on);
    micBtn.title = on ? "Recording… click to stop and send" : "Click to record voice — transcribed locally (no internet needed)";
    input.placeholder = on ? "Recording…  click mic to stop" : "Ask about the project, or draft a vendor email…";
  }

  async function startRecording() {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const msg = err.name === "NotAllowedError"
        ? "Microphone access denied. Click the lock icon in the address bar and allow microphone, then try again."
        : "Cannot access microphone: " + err.message;
      toast(msg, "warn"); return;
    }
    audioChunks = [];
    const mimeType = ["audio/webm;codecs=opus","audio/webm","audio/ogg","audio/mp4"]
      .find((m) => MediaRecorder.isTypeSupported(m)) || "";
    mediaRecorder = new MediaRecorder(stream, mimeType ? { mimeType } : {});
    mediaRecorder.addEventListener("dataavailable", (e) => {
      if (e.data && e.data.size > 0) audioChunks.push(e.data);
    });
    mediaRecorder.addEventListener("stop", async () => {
      stream.getTracks().forEach((t) => t.stop());
      setMicRecording(false);
      if (!audioChunks.length) return;

      const blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || "audio/webm" });
      const ext  = (mediaRecorder.mimeType || "audio/webm").split("/")[1].split(";")[0] || "webm";

      // Show thinking indicator
      const thinking = el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble chat-thinking" }, "Transcribing audio…"));
      msgList.append(thinking);
      msgList.scrollTop = msgList.scrollHeight;
      sendBtn.disabled = micBtn.disabled = input.disabled = true;

      // Encode blob to base64 using FileReader (safe for any size)
      const b64 = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload  = () => resolve(fr.result.split(",")[1]);
        fr.onerror = () => reject(new Error("Could not read audio blob"));
        fr.readAsDataURL(blob);
      });

      try {
        const res = await call("/api/chat", {
          audio_b64: b64, audio_fmt: ext, job_id: job || "", message: "",
        });
        thinking.remove();

        if (res.action === "no_speech") {
          toast("No speech detected — try again.", "warn");
        } else {
          // Show transcript as the user's message
          if (res.transcript) {
            msgList.append(el("div", { class: "chat-msg user" },
              el("div", { class: "chat-bubble" },
                el("span", { class: "voice-transcript-label" }, "Voice: "),
                res.transcript)));
          }
          if (res.reply) {
            if (res.action === "email_draft" && res.draft) {
              msgList.append(el("div", { class: "chat-msg assistant" },
                chatDraftCard(res.draft, msgList)));
            } else {
              const b = el("div", { class: "chat-bubble" });
              b.textContent = res.reply;
              msgList.append(el("div", { class: "chat-msg assistant" }, b));
            }
          }
        }
      } catch (err) {
        thinking.remove();
        const errText = err.message || String(err);
        console.error("Voice pipeline error:", errText);
        msgList.append(el("div", { class: "chat-msg assistant" },
          el("div", { class: "chat-bubble chat-err-bubble" },
            "Voice error: " + errText)));
      } finally {
        sendBtn.disabled = micBtn.disabled = input.disabled = false;
        msgList.scrollTop = msgList.scrollHeight;
        input.focus();
      }
    });

    mediaRecorder.start();
    setMicRecording(true);
  }

  function stopRecording() {
    if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
  }

  micBtn.addEventListener("click", () => {
    if (voiceRecording) stopRecording();
    else startRecording();
  });

  // ── DOCUMENT ATTACHMENT ──────────────────────────────────────────────────
  let pendingDocFile = null;

  const docFileIn = el("input", { type: "file", accept: _ACCEPT_TYPES, style: "display:none" });
  const docPreview = el("div", { class: "chat-img-preview", hidden: true });

  function clearDoc() {
    pendingDocFile = null;
    docPreview.hidden = true;
    docPreview.replaceChildren();
    docFileIn.value = "";
  }

  docFileIn.addEventListener("change", () => {
    const f = docFileIn.files[0];
    if (!f) return;
    pendingDocFile = f;
    const vendorSel = el("select", { class: "sidebar-select" },
      ...VENDORS.map((v) => el("option", { value: v }, v)));
    const removeBtn = el("button", { class: "chat-img-remove", title: "Remove" }, "×");
    removeBtn.addEventListener("click", clearDoc);
    docPreview.replaceChildren(
      el("span", { class: "chat-img-name dim small" }, "📄 " + f.name + " → "),
      vendorSel,
      removeBtn);
    docPreview.hidden = false;
    docPreview._getVendor = () => vendorSel.value;
  });

  const docBtn = el("button", {
    class: "chat-toolbar-btn",
    title: "Attach a vendor document — the AI will request manager approval before processing",
    type: "button",
  });
  docBtn.innerHTML = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13"
      stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
  docBtn.addEventListener("click", () => docFileIn.click());

  async function sendDoc() {
    if (!pendingDocFile) return;
    if (!job) { toast("Select a job first.", "warn"); return; }
    const vendor = docPreview._getVendor ? docPreview._getVendor() : VENDORS[0];
    const fileRef = pendingDocFile;
    clearDoc();

    msgList.append(el("div", { class: "chat-msg user" },
      el("div", { class: "chat-bubble" },
        "📄 Submit for processing: " + fileRef.name + " (vendor: " + vendor + ")")));
    const thinking = el("div", { class: "chat-msg assistant" },
      el("div", { class: "chat-bubble chat-thinking" }, "Sending to approval queue…"));
    msgList.append(thinking);
    msgList.scrollTop = msgList.scrollHeight;
    sendBtn.disabled = docBtn.disabled = input.disabled = true;

    try {
      const bytes = await fileRef.arrayBuffer();
      const resp = await fetch("/api/jobs/" + encodeURIComponent(job) + "/upload", {
        method: "POST",
        headers: {
          "X-Overseer": "1",
          "X-Upload-Vendor": vendor,
          "X-Upload-Filename": fileRef.name,
          "Content-Type": fileRef.type || "application/octet-stream",
        },
        body: bytes,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Upload failed");
      thinking.remove();
      const reply = data.pending_approval
        ? "Document ‘" + fileRef.name + "’ has been submitted for manager approval. "
          + "Check the Approvals tab — once approved, the AI will extract all vendor facts automatically."
        : "Document processed. " + (data.facts || []).length + " fact(s) extracted.";
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble" }, reply)));
      toast(data.pending_approval ? "Submitted for approval." : "Document processed.", "ok");
      lastView = ""; refresh();
    } catch (err) {
      thinking.remove();
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble chat-err-bubble" }, "Error: " + err.message)));
    } finally {
      sendBtn.disabled = docBtn.disabled = input.disabled = false;
      msgList.scrollTop = msgList.scrollHeight;
      input.focus();
    }
  }

  // ── TEXT SEND ────────────────────────────────────────────────────────────
  async function send() {
    // If a document or image is queued, send it instead
    if (pendingDocFile)   { await sendDoc(); return; }
    if (pendingImageFile) { await sendImage(); return; }
    const text = input.value.trim();
    if (!text) return;
    if (!job) { toast("Select a job first.", "warn"); return; }
    input.value = "";
    msgList.append(el("div", { class: "chat-msg user" },
      el("div", { class: "chat-bubble" }, text)));
    const thinking = el("div", { class: "chat-msg assistant" },
      el("div", { class: "chat-bubble chat-thinking" }, "Thinking…"));
    msgList.append(thinking);
    msgList.scrollTop = msgList.scrollHeight;
    sendBtn.disabled = input.disabled = true;
    try {
      const res = await call("/api/chat", { message: text, job_id: job });
      thinking.remove();
      if (res.action === "email_draft" && res.draft) {
        msgList.append(el("div", { class: "chat-msg assistant" },
          chatDraftCard(res.draft, msgList)));
      } else {
        const b = el("div", { class: "chat-bubble" });
        b.textContent = res.reply || "(no response)";
        msgList.append(el("div", { class: "chat-msg assistant" }, b));
      }
    } catch (err) {
      thinking.remove();
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble chat-err-bubble" }, "Error: " + err.message)));
    } finally {
      sendBtn.disabled = input.disabled = false;
      msgList.scrollTop = msgList.scrollHeight;
      input.focus();
    }
  }

  sendBtn.addEventListener("click", send);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });

  const chips = ["What are the upcoming deadlines?", "Show vendor facts",
                 "What's pending approval?", "What's the project status?"];

  $("chat").replaceChildren(
    el("h2", { class: "section" }, "AI Assistant"),
    el("p", { class: "dim small" },
      "Ask about project status, deadlines, vendors, or draft a vendor email. "
      + "Use the mic for voice, the image icon to analyze a document image, "
      + "or the paperclip to submit a vendor document for AI processing (requires manager approval)."),
    el("div", { class: "chat-chips" },
      ...chips.map((c) => el("button", { class: "chip",
        onclick: () => { input.value = c; send(); } }, c))),
    el("div", { class: "chat-container" },
      msgList,
      el("div", { class: "chat-form" },
        imgPreview,
        docPreview,
        el("div", { class: "chat-input-row" },
          micBtn,
          imgBtn,
          docBtn,
          imageFileIn,
          docFileIn,
          input,
          sendBtn))));
}

// ── NOTIFICATION ROW ─────────────────────────────────────────────────────────

function buildNotifRow(view) {
  const row = $("notif-row");
  if (!row) return;
  const items = [];
  const st = view.status || {};

  const pendingCount = (view.approvals || []).filter((a) => a.status === "pending").length;
  if (pendingCount > 0) {
    items.push({ title: `${pendingCount} Pending Approval${pendingCount > 1 ? "s" : ""}`,
      desc: "Action required from you", cls: "orange" });
  }
  const fired = (st.clocks || []).filter((c) => c.status === "fired").length;
  if (fired > 0) {
    items.push({ title: `${fired} Deadline${fired > 1 ? "s" : ""} Fired`,
      desc: "Requires immediate action", cls: "red" });
  }
  const atRisk = (st.at_risk || []).length;
  if (atRisk > 0) {
    items.push({ title: `${atRisk} Vendor${atRisk > 1 ? "s" : ""} at Risk`,
      desc: "Delivery may be delayed", cls: "orange" });
  }
  if (!items.length) {
    row.hidden = true; return;
  }
  row.hidden = false;
  row.replaceChildren(...items.map((n) => {
    const card = el("div", { class: "notif-card " + n.cls },
      el("div", { class: "notif-dot" }),
      el("div", { class: "notif-body" },
        el("div", { class: "notif-title" }, n.title),
        el("div", { class: "notif-desc"  }, n.desc)),
      el("button", { class: "notif-dismiss", title: "Dismiss" }, "×"));
    card.querySelector(".notif-dismiss").addEventListener("click", () => card.remove());
    return card;
  }));
}

// ── ADMIN TAB ─────────────────────────────────────────────────────────────────

async function renderAdminTab() {
  const pane = $("admin");
  if (!pane) return;
  pane.replaceChildren(el("p", { class: "dim small" }, "Loading…"));
  let data;
  try {
    data = await call("/api/admin/users");
  } catch (err) {
    pane.replaceChildren(el("p", { class: "err-msg" }, err.message));
    return;
  }
  const users  = data.users  || [];
  const tree   = data.tree   || [];
  const counts = { admin: 0, manager: 0, junior: 0 };
  for (const u of users) counts[u.role] = (counts[u.role] || 0) + 1;

  // Overview tiles
  const overview = el("div", { class: "admin-overview" },
    statTile("Total users", users.length),
    statTile("Admins",      counts.admin,   ""),
    statTile("Managers",    counts.manager, ""),
    statTile("Juniors",     counts.junior,  ""));

  // Org tree
  function buildNode(node) {
    const roleBadge = el("span", { class: "org-role-badge " + node.role }, node.role);
    const created   = el("span", { class: "org-created" }, node.created_at ? node.created_at.slice(0, 10) : "");
    const actions   = el("div", { class: "org-actions" });

    const resetBtn = el("button", { class: "btn ghost xs" }, "Reset link");
    resetBtn.addEventListener("click", async () => {
      try {
        const r = await call("/api/admin/users/" + node.id + "/reset-token", {});
        const link = location.origin + r.setup_url;
        toast("New link: " + link, "ok");
      } catch (e) { toast(e.message, "err"); }
    });

    const delBtn = el("button", { class: "btn danger xs" }, "Remove");
    delBtn.addEventListener("click", async () => {
      if (!confirm("Delete user '" + node.username + "'?")) return;
      try {
        await callDEL("/api/admin/users/" + node.id);
        toast("User deleted.", "ok");
        renderAdminTab();
      } catch (e) { toast(e.message, "err"); }
    });
    actions.append(resetBtn, delBtn);

    const li = el("li", {},
      el("span", { class: "org-username" }, node.username),
      roleBadge, created, actions);

    if (node.children && node.children.length) {
      li.append(el("ul", {}, ...node.children.map(buildNode)));
    }
    return li;
  }

  const treeEl = el("div", { class: "org-tree" },
    el("h2", { class: "section" }, "Organisational Hierarchy"),
    el("ul", {}, ...tree.map(buildNode)));

  // Create user form
  const unIn  = el("input", { placeholder: "Username", autocomplete: "off" });
  const roleIn = el("select", {},
    el("option", { value: "junior" },  "Junior"),
    el("option", { value: "manager" }, "Manager"),
    el("option", { value: "admin" },   "Admin"));
  const repIn = el("select", {},
    el("option", { value: "" }, "— None (admin only) —"),
    ...users.map((u) => el("option", { value: u.id }, u.username + " (" + u.role + ")")));
  const createNote = el("div", { class: "form-note" });
  const createBtn  = el("button", { class: "btn primary sm" }, "Create user");

  createBtn.addEventListener("click", async () => {
    createNote.textContent = "";
    try {
      const res = await call("/api/admin/users", {
        username:   unIn.value.trim(),
        role:       roleIn.value,
        reports_to: repIn.value || null,
      });
      const link = location.origin + res.setup_url;
      createNote.replaceChildren(
        el("div", {}, "User created!"),
        el("div", { class: "setup-link" }, link));
      unIn.value = "";
      renderAdminTab();
    } catch (e) { createNote.textContent = e.message; }
  });

  const form = el("div", { class: "admin-form" },
    el("h3", {}, "Create new user"),
    el("div", { class: "form-row" }, unIn, roleIn, repIn),
    createBtn, createNote);

  pane.replaceChildren(
    el("h2", { class: "section" }, "Administration"),
    overview, treeEl, form);
}

// ── UPLOAD TAB ───────────────────────────────────────────────────────────────

const VENDORS = ["TEST-VENDOR-A", "TEST-VENDOR-B", "TEST-VENDOR-C",
                 "TEST-VENDOR-D", "TEST-VENDOR-E", "TEST-VENDOR-F"];

const _ACCEPT_TYPES = ".txt,.pdf,.docx,.json,.csv,.tsv,.md,.html,.xml,.yml,.yaml,.rst,.log,.ini,.toml";

async function _doUpload(vendorCode, file, resultBox, btn, btnLabel) {
  if (!job) { toast("Select a job first.", "warn"); return; }
  btn.disabled = true;
  btn.textContent = "Sending for approval…";
  resultBox.replaceChildren();
  try {
    const bytes = await file.arrayBuffer();
    const resp = await fetch("/api/jobs/" + encodeURIComponent(job) + "/upload", {
      method: "POST",
      headers: {
        "X-Overseer": "1",
        "X-Upload-Vendor": vendorCode,
        "X-Upload-Filename": file.name,
        "Content-Type": file.type || "application/octet-stream",
      },
      body: bytes,
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "Upload failed");
    const replaced = data.replaced ? " (replaced existing)" : "";
    const factsHtml = (data.facts || []).length
      ? dataTable(["Field", "Value", "Source text"],
          data.facts.map((f) => [f.field, f.value,
            el("span", { class: "src-quote" }, f.source_text)]))
      : el("p", { class: "dim small" }, "No facts extracted from this document.");
    const conflicts = (data.conflicts || []);
    const conflictsHtml = conflicts.length
      ? el("div", { class: "warn-box" },
          el("strong", {}, "Conflicts detected: "),
          ...conflicts.map((c) =>
            el("div", {}, c.vendor + " " + c.field + ": " + c.old.value + " → superseded")))
      : null;
    if (data.pending_approval) {
      resultBox.replaceChildren(
        el("p", { class: "dim small" }, "✓ " + file.name + " sent for manager approval."));
      toast("Document submitted for manager approval.", "ok");
    } else {
      resultBox.replaceChildren(
        el("p", { class: "dim small" }, file.name + replaced),
        conflictsHtml || el("span", {}),
        factsHtml);
      toast((data.facts || []).length + " fact(s) extracted" + replaced + ".", "ok");
    }
    lastView = ""; refresh();
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; btn.textContent = btnLabel; }
}

// ── RENDER ────────────────────────────────────────────────────────────────────

function render(view) {
  const pct = view.days_done / view.days * 100;
  $("progress-fill").style.width = pct + "%";
  $("progress-fill").classList.toggle("running", view.running);
  $("prog-label").textContent = `${view.days_done}/${view.days}`;
  $("state").textContent =
    view.running          ? `Running day ${view.days_done}…`
    : view.days_done === view.days ? "Finished ✓"
    : view.stopped_by_you ? "Killed — press Start to resume"
    : `Stopped at day ${view.days_done}`;
  $("start").disabled = view.running;
  $("stop").disabled  = !view.running;
  $("problem").textContent = view.problem || "";

  const key = JSON.stringify([view.status, view.approvals, view.sent, view.facts.length, view.log.length]);
  if (key === lastView) return;
  lastView = key;

  buildNotifRow(view);
  overview(view);
  approvals(view);
  messages(view);
  evidence(view);
  activity(view);
}

// ── REFRESH ───────────────────────────────────────────────────────────────────

async function refresh() {
  clearTimeout(timer);
  if (!job) return;
  let again = false;
  try {
    const view = await call("/api/jobs/" + encodeURIComponent(job) + (day ? "?day=" + day : ""));
    if (view.job) render(view);
    else {
      $("state").textContent   = view.running ? "Starting…" : "Could not start";
      $("problem").textContent = view.problem || "";
      $("start").disabled      = view.running;
      $("stop").disabled       = !view.running;
    }
    again = view.running;
    fillJobs((await call("/api/jobs")).jobs);
  } catch (err) { $("state").textContent = err.message; }
  clearTimeout(timer);
  if (!$("app").hidden) timer = setTimeout(refresh, again ? 1000 : IDLE_MS);
}

// ── EVENT WIRING ──────────────────────────────────────────────────────────────

$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("login").querySelector("button[type=submit]");
  btn.disabled = true; btn.textContent = "Signing in…";
  try {
    const username = $("username") ? $("username").value.trim() : "";
    await call("/api/login", { username, password: $("password").value });
    $("password").value = "";
    if ($("username")) $("username").value = "";
    $("login-error").textContent = "";
    await showApp();
  } catch (err) {
    $("login-error").textContent = err.message;
    btn.disabled = false; btn.textContent = "Sign in";
  }
});

// Role chip — click to prefill username + default password, then submit
const ROLE_DEFAULTS = { admin: "admin123", manager: "manager123", junior: "junior123" };
document.querySelectorAll(".login-role-chip[data-role]").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll(".login-role-chip").forEach((c) => c.classList.remove("active"));
    chip.classList.add("active");
    const role = chip.dataset.role;
    if ($("username")) $("username").value = role;
    if ($("password")) $("password").value = ROLE_DEFAULTS[role] || "";
    // Auto-submit after a brief visual pause so the user sees the chip highlight
    setTimeout(() => $("login").requestSubmit(), 220);
  });
});

$("setup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw1 = $("setup-pw1").value;
  const pw2 = $("setup-pw2").value;
  const errEl = $("setup-error");
  if (pw1 !== pw2) { errEl.textContent = "Passwords do not match"; return; }
  const params = new URLSearchParams(location.search);
  const token  = params.get("token") || "";
  try {
    await call("/api/setup", { token, password: pw1 });
    errEl.textContent = "";
    $("setup-pw1").value = "";
    $("setup-pw2").value = "";
    toast("Password set! Please sign in.", "ok");
    showLogin();
  } catch (err) { errEl.textContent = err.message; }
});

$("signout").addEventListener("click", async () => {
  await call("/api/logout", {});
  location.reload();
});

$("job").addEventListener("change", (e) => {
  job = e.target.value; day = null; lastView = "";
  // Clear the new-job name input so it doesn't look like a rename field
  $("name").value = "";
  $("name").placeholder = "New job name";
  // Switch back to Overview so the full project view is immediately visible
  for (const btn of $("tabs").querySelectorAll("button[data-tab]")) {
    const isOv = btn.dataset.tab === "overview";
    btn.classList.toggle("on", isOv);
    $(btn.dataset.tab).hidden = !isOv;
  }
  renderUploadTab();   // refresh uploads list for new job
  refresh();
});

$("start").addEventListener("click", async () => {
  const jobName = $("name").value.trim();
  if (!jobName) { $("problem").textContent = "Enter a job name first."; return; }
  if (!activeProjectId) { $("problem").textContent = "Select a project first."; return; }
  try {
    await call("/api/jobs", { name: jobName, pace: 1, project_id: activeProjectId });
    job = jobName; day = null; lastView = "";
    const q = "?project_id=" + encodeURIComponent(activeProjectId);
    fillJobs((await call("/api/jobs" + q)).jobs);
    toast("Job started.", "ok");
    refresh();
  } catch (err) { $("problem").textContent = err.message; }
});

$("stop").addEventListener("click", async () => {
  try {
    await call("/api/jobs/" + encodeURIComponent(job) + "/stop", {});
    toast("Process killed. Resume with Start.", "warn");
    refresh();
  } catch (err) { $("problem").textContent = err.message; }
});

// Tab switching — sidebar nav clicks toggle tab-pane visibility
$("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (!btn) return;
  for (const other of $("tabs").querySelectorAll("button[data-tab]")) {
    other.classList.toggle("on", other === btn);
    $(other.dataset.tab).hidden = other !== btn;
  }
  // Render on-demand tabs
  if (btn.dataset.tab === "admin")    renderAdminTab();
  if (btn.dataset.tab === "projects") renderProjectsTab();
});

// Admin delete uses DELETE method — small helper
async function callDEL(path) {
  const res = await fetch(path, {
    method: "DELETE",
    headers: { "Content-Type": "application/json", "X-Overseer": "1" },
    body: JSON.stringify({}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

// ── PROJECTS ─────────────────────────────────────────────────────────────────

let activeProjectId = null;
let allProjects = [];
let allUsers = [];

async function loadProjects() {
  try {
    const data = await call("/api/projects");
    allProjects = data.projects || [];
    renderProjectSelector();
    renderProjectsTab();
  } catch (_) {}
}

function renderProjectSelector() {
  const sel = $("project-select");
  if (!sel) return;
  const prev = sel.value;
  sel.replaceChildren(el("option", { value: "" }, "— select a project —"));
  allProjects.forEach((p) => {
    sel.appendChild(el("option", { value: p.id }, p.name));
  });
  if (prev && allProjects.find((p) => p.id === prev)) sel.value = prev;
  else if (allProjects.length === 1) { sel.value = allProjects[0].id; activeProjectId = allProjects[0].id; }

  const canEdit = currentUser.role === "admin" || currentUser.role === "manager";
  if ($("new-project-btn")) $("new-project-btn").hidden = !canEdit;
  if ($("nav-projects"))    $("nav-projects").hidden    = false;
  updateProjectActions();
}

function updateProjectActions() {
  const pid = $("project-select") ? $("project-select").value : "";
  activeProjectId = pid || null;
  const canEdit = currentUser.role === "admin" || currentUser.role === "manager";
  if ($("project-actions")) $("project-actions").hidden = !(pid && canEdit);
}

$("project-select").addEventListener("change", async (e) => {
  activeProjectId = e.target.value || null;
  updateProjectActions();
  // reload jobs filtered by project
  const q = activeProjectId ? "?project_id=" + encodeURIComponent(activeProjectId) : "";
  const data = await call("/api/jobs" + q);
  fillJobs(data.jobs);
  if (data.jobs.length) { job = data.jobs[0].id; $("job").value = job; refresh(); }
  else { job = null; refresh(); }
  renderProjectsTab();
});

$("new-project-btn").addEventListener("click", () => {
  const name = prompt("New project name:");
  if (!name || !name.trim()) return;
  const desc = prompt("Description (optional):") || "";
  call("/api/projects", { name: name.trim(), description: desc.trim() })
    .then(() => { toast("Project created.", "ok"); loadProjects(); })
    .catch((err) => toast(err.message, "err"));
});

$("delete-project-btn").addEventListener("click", async () => {
  if (!activeProjectId) return;
  const p = allProjects.find((x) => x.id === activeProjectId);
  if (!confirm("Delete project \"" + (p ? p.name : activeProjectId) + "\" and all its jobs? This cannot be undone.")) return;
  try {
    await callDEL("/api/projects/" + encodeURIComponent(activeProjectId));
    toast("Project deleted.", "warn");
    activeProjectId = null;
    await loadProjects();
    const data = await call("/api/jobs");
    fillJobs(data.jobs);
  } catch (err) { toast(err.message, "err"); }
});

$("manage-members-btn").addEventListener("click", () => {
  if ($("nav-projects")) {
    for (const btn of $("tabs").querySelectorAll("button[data-tab]")) {
      btn.classList.toggle("on", btn.dataset.tab === "projects");
      $(btn.dataset.tab).hidden = btn.dataset.tab !== "projects";
    }
    renderProjectsTab();
  }
});

function renderProjectsTab() {
  const pane = $("projects");
  if (!pane || pane.hidden) return;
  pane.replaceChildren();

  const isAdmin   = currentUser.role === "admin";
  const isManager = currentUser.role === "manager";
  const canCreate = isAdmin || isManager;

  const hdr = el("div", { style: "padding:24px 24px 0;display:flex;align-items:center;gap:12px" },
    el("h2", { style: "margin:0;font-size:18px;color:var(--text)" }, "Projects"),
    canCreate ? el("button", { class: "btn secondary sm", onclick() {
      const name = prompt("New project name:");
      if (!name || !name.trim()) return;
      const desc = prompt("Description (optional):") || "";
      call("/api/projects", { name: name.trim(), description: desc.trim() })
        .then(() => { toast("Project created.", "ok"); loadProjects(); })
        .catch((err) => toast(err.message, "err"));
    }}, "+ New Project") : null);
  pane.appendChild(hdr);

  if (!allProjects.length) {
    pane.appendChild(el("p", { style: "padding:24px;color:var(--muted)" },
      canCreate ? "No projects yet. Click + New Project to create one."
                : "You have not been assigned to any projects yet."));
    return;
  }

  const grid = el("div", { class: "projects-grid" });
  allProjects.forEach((p) => {
    // manager can manage only projects they own
    const isMine = isAdmin || (isManager && p.created_by === currentUser.username);
    const memberChips = (p.members || []).map((m) =>
      el("span", { class: "member-chip" }, m.username || m.user_id));

    const memberRow = el("div", { class: "assign-member-row" });
    if (isMine && allUsers.length) {
      const sel = el("select");
      sel.appendChild(el("option", { value: "" }, "Assign user…"));
      (allUsers || []).forEach((u) => {
        const inProject = (p.members || []).some((m) => m.user_id === u.id);
        if (!inProject) sel.appendChild(el("option", { value: u.id }, u.username + " (" + u.role + ")"));
      });
      const addBtn = el("button", { class: "btn secondary xs", async onclick() {
        if (!sel.value) return;
        await call("/api/projects/" + encodeURIComponent(p.id) + "/members", { user_id: sel.value });
        toast("Member added.", "ok");
        loadProjects();
      }}, "Add");
      memberRow.append(sel, addBtn);
    }

    const removeBtns = isMine ? (p.members || []).map((m) =>
      el("span", {}, el("button", { class: "btn ghost xs", style: "font-size:10px", async onclick() {
        await callDEL("/api/projects/" + encodeURIComponent(p.id) + "/members/" + encodeURIComponent(m.user_id));
        toast("Member removed.", "warn");
        loadProjects();
      }}, "Remove " + (m.username || m.user_id))) ) : [];

    const card = el("div", { class: "project-card" + (p.id === activeProjectId ? " active" : "") },
      el("div", { class: "project-card-name" }, p.name),
      el("div", { class: "project-card-desc" }, p.description || ""),
      el("div", { class: "project-card-meta" }, "Created by " + p.created_by + " · " + p.created_at.slice(0, 10)),
      el("div", { class: "project-card-members" },
        memberChips.length ? memberChips : el("span", { style: "color:var(--muted2);font-size:11px" }, "No members"),
        ...removeBtns),
      memberRow,
      el("div", { class: "project-card-actions" },
        el("button", { class: "btn secondary xs", onclick() {
          $("project-select").value = p.id;
          $("project-select").dispatchEvent(new Event("change"));
          for (const btn of $("tabs").querySelectorAll("button[data-tab]")) {
            btn.classList.toggle("on", btn.dataset.tab === "overview");
            $(btn.dataset.tab).hidden = btn.dataset.tab !== "overview";
          }
        }}, "Open project"),
        isMine ? el("button", { class: "btn danger xs", async onclick() {
          if (!confirm("Delete project \"" + p.name + "\" and all its jobs?")) return;
          await callDEL("/api/projects/" + encodeURIComponent(p.id));
          toast("Deleted.", "warn");
          if (activeProjectId === p.id) activeProjectId = null;
          loadProjects();
        }}, "Delete") : null));
    grid.appendChild(card);
  });
  pane.appendChild(grid);
}

// ── BOOT ─────────────────────────────────────────────────────────────────────

initUploadTab();
initChatTab();

// If URL is /setup?token=..., show password-setup form instead of login
if (location.pathname === "/setup" && new URLSearchParams(location.search).has("token")) {
  showSetup();
} else {
  showApp().catch(showLogin);
}
