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
  $("login-wrap").hidden = false;
}

async function showApp() {
  const data = await call("/api/jobs");
  $("login-wrap").hidden = true;
  $("app").hidden = false;
  $("mode").textContent = data.mode;
  fillJobs(data.jobs);
  if (!job && data.jobs.length) job = data.jobs[0].id;
  if (job) { $("job").value = job; $("name").value = job; }
  refresh();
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

function statTile(label, value, kind = "") {
  const valEl = el("div", { class: "stat-value" }, "0");
  animateCount(valEl, value);
  return el("div", { class: "stat-tile " + kind },
    valEl, el("div", { class: "stat-label" }, label));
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

  const ROW = 44, PL = 118, PR = 24, PT = 32, PB = 38;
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
  const vendors = [...new Set(links.map((l) => l.vendor))].sort();
  const subs    = [...new Set(links.map((l) => l.sub))].sort();
  const H = Math.max(vendors.length, subs.length) * 54 + 16;
  const rowY = (list, name) => (list.indexOf(name) + 0.5) * (H / list.length);

  const root = svg("svg", { viewBox: `0 0 620 ${H}`, class: "map", role: "img",
    "aria-label": "Supply chain map" });

  for (const l of links) {
    root.append(svg("line", {
      x1: 190, y1: rowY(vendors, l.vendor), x2: 430, y2: rowY(subs, l.sub),
      class: "edge" + (hot.has(l.sub) ? " hot" : "")
    }));
  }

  const box = (x, cy, label, kind, isHot) => {
    root.append(svg("rect", { x, y: cy - 18, width: 180, height: 36, rx: "9", class: kind }));
    root.append(svg("text", { x: x + 90, y: cy + 5, "text-anchor": "middle",
      class: isHot ? "hot" : "" }, label));
  };

  for (const v of vendors) box(10, rowY(vendors, v), v, "node", false);
  for (const s of subs)    box(430, rowY(subs, s), s, "node" + (hot.has(s) ? " hot" : ""), hot.has(s));

  return root;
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
  const d = Math.round((new Date(energization + "T00:00:00") - new Date(today + "T00:00:00")) / 864e5);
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
      el("span", {}, "⚠"),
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

// ── OVERVIEW TAB ──────────────────────────────────────────────────────────────

function overview(view) {
  const st = view.status;
  const { delivered, unique } = view.integrity;
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  const dups = delivered - unique;

  const riskWord = { match: "On track", flag: "At risk", cannot_match: "No firm date" };
  const riskKind = { match: "ok", flag: "warn", cannot_match: "bad" };

  const dayPicker = el("input", {
    type: "number", min: 1, max: view.days, value: st.day || 1,
    onchange: (e) => { day = Number(e.target.value) || null; refresh(); },
  });

  $("overview").replaceChildren(

    // Deadline hero
    deadlineHero(st.energization, st.date),

    // Status tiles
    el("div", { class: "tiles" },
      statTile("vendors at risk",    st.at_risk.length, st.at_risk.length ? "warn" : ""),
      statTile("awaiting approval",  pending,            pending ? "warn" : ""),
      statTile("messages delivered", delivered),
      statTile("duplicates blocked", dups,               dups ? "bad" : "ok")),

    // Deadline clocks — moved to top per requirements
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "⏱"), "Deadline clocks"),
    el("p", { class: "dim small" }, `Energization ${st.energization}  ·  Simulated date ${st.date}`),
    clockCards(st.clocks, st.date),

    // Daily status — also near the top
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "📋"), "Daily status"),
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
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "🔗"), "X-Ray — shared suppliers"),
    ...(st.shared_suppliers.length
      ? [...st.shared_suppliers.map(sharedCard),
         el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]
      : [el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]),

    // Delivery timeline
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "📦"), "Delivery timeline"),
    el("div", { class: "gantt-wrap" }, ganttChart(st.forecasts, st.energization, st.date)),

    // Forecast table
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "📊"), "Vendor forecast detail"),
    dataTable(
      ["Vendor", "State", "Quoted", "Adjusted", "Days spare", "Slip ×", "Value of asking"],
      st.forecasts.map((f) => [
        f.vendor,
        tag(riskWord[f.status], riskKind[f.status]),
        f.quoted_date   || "—",
        f.adjusted_date || "—",
        f.spare_days === null ? "—" : String(f.spare_days),
        "×" + f.slip_ratio.toFixed(2),
        money(f.question_value_inr),
      ])),
    el("p", { class: "note" },
      "Spare days vs original 1 Jun 2027. Delay/mitigation costs are assumed. Delivery history is synthetic."),
  );
}

// ── APPROVALS TAB ─────────────────────────────────────────────────────────────

function approvals(view) {
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  $("count").hidden = !pending;
  $("count").textContent = pending;

  const statusKind = { pending: "warn", approved: "ok", rejected: "bad", withdrawn: "bad" };

  const cards = view.approvals.map((a) => {
    const review  = a.payload.review || {};
    const inner   = a.payload.payload || {};
    const warnings = review.warnings || [];

    const head = el("div", { class: "approval-head" },
      el("span", { class: "approval-type" }, a.action_type.replaceAll("_", " ")),
      el("span", { class: "approval-title" }, a.description),
      tag(a.status, statusKind[a.status] || "warn"));

    const body = el("div", { class: "approval-body" },
      ...warnings.map((w) => el("div", { class: "alert-bar" }, el("span", {}, "⚠"), el("span", {}, w))),
      inner.source_quote ? el("div", { class: "approval-quote" },
        el("div", { class: "approval-quote-label" }, "Source quote"),
        el("span", {}, inner.source_quote)) : null,
      inner.message ? el("div", { class: "approval-message" }, inner.message) : null,
      review.unverified_planner_reason
        ? el("div", { class: "approval-reason" }, "Model's reason (unverified): " + review.unverified_planner_reason)
        : null);

    const card = el("div", { class: "approval-card" }, head, body);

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
      el("button", { class: "btn primary sm", onclick: decide("approve") }, "✓ Approve"),
      el("button", { class: "btn danger sm",  onclick: decide("reject")  }, "✕ Reject"),
      noteEl));

    return card;
  });

  // Preserve typed values across redraws
  const typed = new Map([...$("approvals").querySelectorAll("input")]
    .map((i) => [i.dataset.key, i.value]));
  for (const card of cards)
    for (const inp of card.querySelectorAll("input"))
      inp.value = typed.get(inp.dataset.key) || "";

  $("approvals").replaceChildren(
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
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "📨"), "Outbox"),
    rows.length
      ? el("div", { class: "card", style: "padding:0;overflow:hidden;" },
          el("div", { class: "msg-list" }, ...rows))
      : emptyMsg("No messages sent yet."));
}

// ── EVIDENCE TAB ──────────────────────────────────────────────────────────────

function evidence(view) {
  $("evidence").replaceChildren(
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "🔍"), "Extracted facts with source text"),
    dataTable(
      ["Vendor", "Document", "Field", "Value", "Source text"],
      view.facts.map((f) => [
        f.vendor, f.doc_name, f.field, f.value,
        el("span", { class: "src-quote" }, f.source_text),
      ])));
}

// ── ACTIVITY / AUDIT LOG TAB ──────────────────────────────────────────────────

const ACT_META = {
  proposal:      { icon: "📤", label: "Action proposed",       who: "Overseer AI",     kind: "proposal" },
  fact:          { icon: "✅", label: "Fact extracted",         who: "Overseer AI",     kind: "fact" },
  warning:       { icon: "⚠",  label: "Risk identified",        who: "Overseer AI",     kind: "warning" },
  clock:         { icon: "⏱",  label: "Deadline computed",      who: "Overseer AI",     kind: "clock" },
  xray:          { icon: "🔗", label: "Shared supplier found",  who: "Overseer AI",     kind: "xray" },
  trigger:       { icon: "⚡", label: "Clock event triggered",  who: "System",          kind: "trigger" },
  schedule:      { icon: "📅", label: "Schedule assessed",      who: "Overseer AI",     kind: "schedule" },
  refused:       { icon: "🚫", label: "Unsafe input blocked",   who: "Security filter", kind: "refused" },
  withdrawn:     { icon: "↩",  label: "Notice withdrawn",       who: "System",          kind: "withdrawn" },
  chatbot_email: { icon: "📧", label: "Email sent",             who: "User via chat",   kind: "chatbot_email" },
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
        const m = ACT_META[r.action] || { icon: "·", label: r.action, who: "System", kind: "default" };
        return el("div", { class: "audit-row" },
          el("div", { class: "audit-icon " + m.kind }, m.icon),
          el("div", { class: "audit-day" }, r.day > 0 ? "Day " + r.day : "—"),
          el("div", { class: "audit-body" },
            el("div", { class: "audit-label" }, m.label),
            el("div", { class: "audit-detail" }, r.detail)),
          el("div", { class: "audit-who" }, m.who));
      }) : [emptyMsg("No entries match the filter.")]));
  }

  rebuild();

  $("activity").replaceChildren(
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "🗂"), "Audit Log"),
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
      el("span", { class: "dim small" }, "Review before sending")),
    el("div", { class: "chat-draft-field" },
      el("span", { class: "chat-draft-key" }, "To"),
      el("span", {}, draft.to_name + " — " + (draft.to_email || "no email on file"))),
    el("div", { class: "chat-draft-field" },
      el("span", { class: "chat-draft-key" }, "Subject"),
      el("span", {}, draft.subject)),
    el("pre", { class: "chat-draft-body" }, draft.body));

  const sendBtn    = el("button", { class: "btn primary sm" }, "Send");
  const discardBtn = el("button", { class: "btn ghost sm" }, "Discard");
  card.append(el("div", { class: "chat-draft-btns" }, sendBtn, discardBtn));

  sendBtn.addEventListener("click", async () => {
    sendBtn.disabled = true; sendBtn.textContent = "Sending…";
    try {
      const res = await call("/api/chat/email", { draft, job_id: job });
      const cls = res.ok ? "" : " chat-err-bubble";
      const result = el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble" + cls }, (res.ok ? "✓ " : "✗ ") + res.detail));
      card.closest(".chat-msg").after(result);
      card.closest(".chat-msg").remove();
      toast(res.ok ? "Email dispatched." : res.detail, res.ok ? "ok" : "warn");
      if (res.ok) { lastView = ""; refresh(); }
    } catch (err) {
      toast(err.message, "err");
      sendBtn.disabled = false; sendBtn.textContent = "Send";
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
    + "or say 'send email to [vendor name]' to draft a message.")));

  const input   = el("input", { class: "chat-input",
    placeholder: "Ask about the project, or draft a vendor email…",
    autocomplete: "off" });
  const sendBtn = el("button", { class: "btn primary" }, "Send");

  async function send() {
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
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });

  const chips = ["What are the upcoming deadlines?", "Show vendor facts",
                 "What's pending approval?", "What's the project status?"];

  $("chat").replaceChildren(
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "🤖"), "AI Assistant"),
    el("p", { class: "dim small" },
      "Ask about project status, deadlines, vendors, or draft a vendor email. Answers come from project data only."),
    el("div", { class: "chat-chips" },
      ...chips.map((c) => el("button", { class: "chip",
        onclick: () => { input.value = c; send(); } }, c))),
    el("div", { class: "chat-container" }, msgList,
      el("div", { class: "chat-form" }, input, sendBtn)));
}

// ── UPLOAD TAB ───────────────────────────────────────────────────────────────

const VENDORS = ["TEST-VENDOR-A", "TEST-VENDOR-B", "TEST-VENDOR-C",
                 "TEST-VENDOR-D", "TEST-VENDOR-E", "TEST-VENDOR-F"];

function buildUploadPanel() {
  const vendorSel = el("select", { class: "sidebar-select" },
    ...VENDORS.map((v) => { const o = el("option", {}, v); o.value = v; return o; }));
  const fileIn = el("input", { type: "file", accept: ".txt,.pdf,.docx",
                               class: "upload-file-input" });
  const btn = el("button", { class: "btn primary sm" }, "Upload & process");
  const resultBox = el("div", { class: "upload-result" });

  btn.addEventListener("click", async () => {
    if (!job) { toast("Start a job first.", "warn"); return; }
    const file = fileIn.files[0];
    if (!file) { toast("Choose a file first.", "warn"); return; }
    btn.disabled = true;
    btn.textContent = "Uploading…";
    resultBox.replaceChildren();
    try {
      const bytes = await file.arrayBuffer();
      const resp = await fetch("/api/jobs/" + encodeURIComponent(job) + "/upload", {
        method: "POST",
        headers: {
          "X-Overseer": "1",
          "X-Upload-Vendor": vendorSel.value,
          "X-Upload-Filename": file.name,
          "Content-Type": file.type || "application/octet-stream",
        },
        body: bytes,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Upload failed");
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
      resultBox.replaceChildren(
        el("p", { class: "dim small" }, "Event ID: " + data.event_id),
        conflictsHtml || el("span", {}),
        factsHtml);
      toast((data.facts || []).length + " fact(s) extracted.", "ok");
      lastView = "";
      refresh();
    } catch (err) { toast(err.message, "err"); }
    finally { btn.disabled = false; btn.textContent = "Upload & process"; }
  });

  return el("div", { class: "upload-panel" },
    el("h2", { class: "section" }, el("span", { class: "s-icon" }, "📤"), "Upload document"),
    el("p", { class: "dim small" }, "Send a vendor document (PDF, DOCX or TXT) for immediate fact extraction. The job must be created first."),
    el("label", { class: "upload-row" }, el("span", {}, "Vendor"), vendorSel),
    el("label", { class: "upload-row" }, el("span", {}, "File (.txt .pdf .docx)"), fileIn),
    btn,
    resultBox);
}

function initUploadTab() {
  $("upload").replaceChildren(buildUploadPanel());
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
  try {
    await call("/api/login", { password: $("password").value });
    $("password").value = "";
    $("login-error").textContent = "";
    await showApp();
  } catch (err) { $("login-error").textContent = err.message; }
});

$("signout").addEventListener("click", async () => {
  await call("/api/logout", {});
  location.reload();
});

$("job").addEventListener("change", (e) => {
  job = e.target.value; day = null; lastView = "";
  $("name").value = job;
  refresh();
});

$("start").addEventListener("click", async () => {
  try {
    await call("/api/jobs", { name: $("name").value.trim(), pace: 1 });
    job = $("name").value.trim(); day = null; lastView = "";
    fillJobs((await call("/api/jobs")).jobs);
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
});

// ── BOOT ─────────────────────────────────────────────────────────────────────

initUploadTab();
initChatTab();
showApp().catch(showLogin);
