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

// A 17px stroked toolbar icon from [tag, attrs] parts — built as nodes, never markup.
function icon(...parts) {
  const root = svg("svg", { width: "17", height: "17", viewBox: "0 0 24 24", fill: "none", "aria-hidden": "true" });
  const line = { stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" };
  for (const [tag, attrs] of parts) root.append(svg(tag, attrs.fill ? attrs : { ...line, ...attrs }));
  return root;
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
  if ($("admin-divider"))     $("admin-divider").hidden     = !isAdmin;
  if ($("nav-approvals"))     $("nav-approvals").hidden     = !canApprove;
  if ($("new-project-btn"))   $("new-project-btn").hidden   = !canEdit;

  // Juniors only view the jobs assigned to them
  if ($("start")) $("start").hidden = isJunior;
  if ($("stop"))  $("stop").hidden  = isJunior;
}

async function showApp() {
  // Try to get current user info
  try {
    const me = await call("/api/me");
    currentUser = me;
    if ($("user-display-name")) $("user-display-name").textContent = me.username || "User";
    if ($("user-role-badge"))   $("user-role-badge").textContent   = { admin: "Admin", manager: "Manager", junior: "Junior" }[me.role] || "";
    if ($("user-avatar"))       $("user-avatar").textContent = (me.username || "U")[0].toUpperCase();
    applyRole(me.role || "admin");
  } catch (_) {}

  $("login-wrap").hidden = true;
  $("setup-wrap").hidden = true;
  $("app").hidden = false;

  // Load projects first so selector is populated
  await loadProjects();

  // Load users for member assignment (admin: all users, manager: their own juniors)
  if (currentUser.role === "admin" || currentUser.role === "manager") {
    try { const u = await call("/api/users"); allUsers = u.users || []; } catch (_) {}
  }

  const data = await call("/api/jobs");
  if ($("mode")) $("mode").textContent = /demo/.test(data.mode) ? "Demo mode: replays saved model replies" : "Live: local models";
  fillJobs(data.jobs);
  if (!job && data.jobs.length) job = data.jobs[0].id;
  if (job) { $("job").value = job; $("name").value = ""; }
  else showTab("projects");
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

// ── DIALOGS ──────────────────────────────────────────────────────────────────

// A form in a native <dialog>. Resolves to the field values, or null on cancel.
function askForm({ title, intro = "", fields = [], submit = "Save", danger = false }) {
  return new Promise((resolve) => {
    const inputs = fields.map((f) => {
      const input = f.options
        ? el("select", { name: f.name }, ...f.options.map(([v, label]) => el("option", { value: v }, label)))
        : el(f.multiline ? "textarea" : "input", { name: f.name, maxlength: f.max || 120, rows: f.multiline ? 3 : null,
            required: f.required ? "" : null, autocomplete: "off" });
      input.value = f.value || "";
      return el("label", { class: "field" }, el("span", {}, f.label), input, f.hint ? el("small", {}, f.hint) : null);
    });
    const dlg = el("dialog", { class: "dialog" });
    const form = el("form", { method: "dialog" },
      el("h2", {}, title),
      intro ? el("p", { class: "dialog-intro" }, intro) : null,
      ...inputs,
      el("div", { class: "dialog-actions" },
        el("button", { class: "btn ghost", type: "button", onclick: () => dlg.close("") }, "Cancel"),
        el("button", { class: "btn " + (danger ? "danger" : "primary"), type: "submit", value: "ok" }, submit)));
    dlg.append(form);
    dlg.addEventListener("close", () => {
      const ok = dlg.returnValue === "ok";
      const out = Object.fromEntries(fields.map((f) => [f.name, form.elements[f.name].value.trim()]));
      dlg.remove();
      resolve(ok ? out : null);
    });
    document.body.append(dlg);
    dlg.showModal();
  });
}

const askConfirm = (title, intro, submit, danger = true) =>
  askForm({ title, intro, submit, danger }).then((r) => r !== null);

async function newProject() {
  const fields = [
    { name: "name", label: "Project name", required: true, hint: "For example: Helix hospital, MEP package" },
    { name: "description", label: "Description", multiline: true, max: 400 },
  ];
  if (currentUser.role === "admin") {
    const managers = allUsers.filter((u) => u.role === "manager");
    if (managers.length) fields.push({ name: "manager", label: "Project manager",
      options: [["", "Me"], ...managers.map((u) => [u.username, u.username])] });
  }
  const v = await askForm({ title: "New project", fields, submit: "Create project" });
  if (!v || !v.name) return;
  const body = { name: v.name, description: v.description };
  if (v.manager) body.manager = v.manager;
  call("/api/projects", body)
    .then(async (r) => { toast("Project created. Add its documents next.", "ok"); await loadProjects(); showTab("projects"); selectProject(r.id); })
    .catch((err) => toast(err.message, "err"));
}

// ── PLAIN-LANGUAGE HELPERS ───────────────────────────────────────────────────

const ACTION_WORDS = {
  send_po: "Issue a purchase order", send_notice: "Send a notice", send_rfi: "Ask a question",
  pay_fee: "Pay a fee", send_commitment: "Make a commitment", send_email: "Send an email",
};
let approvalVendors = {};

const vendorName = (code) => (approvalVendors[code] || {}).name || code;
const vendorByEmail = (email) => Object.keys(approvalVendors).find((c) => approvalVendors[c].email === email);
const shortDate = (iso) => {
  const d = new Date(iso + "T00:00:00");
  return isNaN(d) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
};

// "Send a notice to TEST-VENDOR-C (generator sets)" from a raw approval row.
function describeApproval(a) {
  const to = (a.payload || {}).recipient || "";
  const code = vendorByEmail(to) || (a.description.match(/TEST-VENDOR-[A-F]/) || [])[0];
  const verb = ACTION_WORDS[a.action_type.toLowerCase()] || a.action_type.replaceAll("_", " ");
  return `${verb} to ${code ? vendorName(code) : to}`;
}

// ── REUSABLE COMPONENTS ──────────────────────────────────────────────────────

const tag = (text, kind) => el("span", { class: "tag " + kind }, text);
const money = (n) => n === null ? "needs a date first" : "INR " + Number(n).toLocaleString("en-IN");

function statTile(label, value, kind = "", onclick = null, headline = "", more = "Open list") {
  const valEl = el("div", { class: "stat-value" }, "0");
  animateCount(valEl, value);
  return el(onclick ? "button" : "div", { class: "stat-tile " + kind + (onclick ? " clickable" : ""), onclick, type: onclick ? "button" : null },
    el("div", { class: "stat-accent" }),
    valEl,
    el("div", { class: "stat-label" }, label),
    headline ? el("div", { class: "stat-head" }, headline) : null,
    onclick ? el("div", { class: "stat-more" }, more) : null);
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

  const ROW = 40, PL = 230, PR = 28, PT = 34, PB = 40;
  const W = 1080, chartW = W - PL - PR;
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
      root.append(svg("text", { x, y: H - PB + 16, "text-anchor": "middle", "font-size": "12" }, lbl));
    }
    cur.setMonth(cur.getMonth() + 1);
  }

  // Axis baseline
  root.append(svg("line", { x1: PL, y1: H - PB, x2: W - PR, y2: H - PB, class: "g-axis" }));

  // Today line
  if (T && T >= minD && T <= maxD) {
    const x = toX(T);
    root.append(svg("line", { x1: x, y1: PT - 12, x2: x, y2: H - PB, class: "g-today" }));
    root.append(svg("text", { x, y: PT - 15, "text-anchor": "middle", "font-size": "12", class: "g-label-t" }, "Today"));
  }

  // Energization line
  const ex = toX(E);
  root.append(svg("line", { x1: ex, y1: PT - 12, x2: ex, y2: H - PB, class: "g-energ" }));
  root.append(svg("text", { x: ex, y: PT - 15, "text-anchor": "middle", "font-size": "12", class: "g-label-e" }, "Energization"));

  const riskStroke = { match: "#2B7A64", flag: "#B86E00", cannot_match: "#BF3B26" };
  const riskFill   = { match: "rgba(43,122,100,.16)", flag: "rgba(184,110,0,.16)", cannot_match: "rgba(191,59,38,.16)" };

  forecasts.forEach((f, i) => {
    const y = rowY(i);
    const shortName = clip(shortVendor(f.vendor), 26);
    root.append(svg("text", { x: PL - 14, y: y + 4, "text-anchor": "end", "font-size": "13" }, shortName));

    const q = pd(f.quoted_date), a = pd(f.adjusted_date);
    if (!q && !a) {
      root.append(svg("text", { x: PL + 10, y: y + 4, "font-size": "12", class: "g-nodate" }, "No confirmed date"));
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

    root.append(svg("circle", { cx: startX, cy: y, r: "5", fill: stroke, stroke: "#F8F8F5", "stroke-width": "2" }));
    if (a && q && Math.abs(endX - startX) > 3)
      root.append(svg("circle", { cx: endX, cy: y, r: "5", fill: stroke, stroke: "#F8F8F5", "stroke-width": "2" }));

    if (f.spare_days !== null) {
      const lbl = f.spare_days >= 0 ? `+${f.spare_days}d` : `${f.spare_days}d`;
      const tx = Math.max(endX, startX) + 9;
      const col = f.spare_days >= 30 ? "#2B7A64" : f.spare_days >= 0 ? "#B86E00" : "#BF3B26";
      if (tx < W - PR - 20)
        root.append(svg("text", { x: tx, y: y + 4, "font-size": "12", fill: col, "font-weight": "600" }, lbl));
    }
  });

  return root;
}

// ── SUPPLY MAP ────────────────────────────────────────────────────────────────

function supplyMap(links, shared) {
  if (!links.length) return emptyMsg("No sub-suppliers named yet.");
  const hot = new Set(shared.map((s) => s.sub));
  const shortV = (v) => shortVendor(v);
  const wrap = el("div", { class: "xray-wrap" });

  // Shared suppliers first: they are the point of this map
  if (shared.length) {
    const sec = el("div", { class: "xray-section xray-shared" });
    sec.append(el("div", { class: "xray-section-label" }, "Shared factories: one stoppage hits several orders"));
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
    sec.append(el("div", { class: "xray-section-label" }, "Single-vendor suppliers"));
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

// One status per clock, said once: what happened and how long ago or how long left.
function clockCards(clocks, today, info = approvalVendors) {
  if (!clocks.length) return emptyMsg("No deadlines found in the documents yet.");
  const order = { fired: 0, unverified: 1, active: 2 };
  return el("div", { class: "clocks-grid" },
    ...[...clocks].sort((x, y) => (order[x.status] ?? 3) - (order[y.status] ?? 3) || String(x.due_date).localeCompare(String(y.due_date))).map((c) => {
      const d = today && c.due_date ? daysBetween(c.due_date, today) : null;
      const wd = d === null ? "" : Math.abs(d) + " day" + (Math.abs(d) !== 1 ? "s" : "");
      let k = "ok", state;
      if (c.status === "fired" && d !== null && d < 0) { k = "bad"; state = `Passed ${wd} ago`; }
      else if (c.status === "fired") { k = "bad"; state = `Triggered. ${wd} left to act`; }
      else if (c.status === "unverified") { k = "warn"; state = "Dates unknown: may be earlier"; }
      else if (d !== null && d < 0) { k = "bad"; state = `Passed ${wd} ago`; }
      else if (d === 0) { k = "warn"; state = "Due today"; }
      else if (d !== null) { k = d <= 30 ? "warn" : "ok"; state = `${wd} left`; }
      const vendor = (info[c.vendor] || {}).name;
      return el("div", { class: "clock-card " + k },
        el("div", { class: "clock-name" }, CLOCK_NAMES[c.name] || c.name.replaceAll("_", " ")),
        el("div", { class: "clock-date" }, c.due_date ? longDate(c.due_date) : "\u2014"),
        state ? el("div", { class: "clock-countdown " + k }, state) : null,
        el("div", { class: "clock-vendor" }, vendor ? shortVendor(c.vendor) : c.vendor),
        c.source_doc ? el("div", { class: "clock-src" }, "From " + c.source_doc) : null);
    }));
}

// ── DEADLINE HERO ─────────────────────────────────────────────────────────────

const longDate = (iso) => {
  const d = new Date(iso + "T00:00:00");
  return isNaN(d) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
};

// The verdict comes from what has gone wrong, not from how far away energization is.
function projectVerdict(view) {
  const st = view.status;
  const fired = st.clocks.filter((c) => c.status === "fired").length;
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  const risk = st.at_risk.length;
  if (fired) return { kind: "bad", word: "Needs action", why: `${fired} deadline clock${fired > 1 ? "s have" : " has"} triggered` };
  if (risk)  return { kind: "warn", word: "At risk", why: `${risk} of ${st.forecasts.length} vendors may deliver late` };
  if (pending) return { kind: "warn", word: "Waiting on you", why: "Nothing is late yet" };
  return { kind: "ok", word: "On track", why: "No vendor is at risk" };
}

function siteBoard(view) {
  const st = view.status;
  const eDate = new Date(st.energization + "T00:00:00"), tDate = new Date(st.date + "T00:00:00");
  if (isNaN(eDate) || isNaN(tDate)) {
    return el("section", { class: "site-board empty" },
      el("div", { class: "sb-main" },
        el("p", { class: "sb-meta" }, "No job running"),
        el("p", { class: "sb-count" }, el("span", { class: "sb-n" }, "\u2014")),
        el("p", { class: "sb-date" }, "Start a job to see the energization countdown.")));
  }
  const d = Math.round((eDate - tDate) / 864e5);
  const v = projectVerdict(view);
  const pending = view.approvals.filter((a) => a.status === "pending");
  const fired = st.clocks.filter((c) => c.status === "fired").length;
  const parts = [`${st.at_risk.length} of ${st.forecasts.length} vendors at risk`];
  if (fired) parts.push(`${fired} deadline clock${fired > 1 ? "s" : ""} triggered`);
  return el("section", { class: "site-board sb-" + v.kind },
    el("div", { class: "sb-main" },
      el("p", { class: "sb-meta" }, `Day ${st.day || view.days} of ${view.days} \u00b7 simulated date ${longDate(st.date)}`),
      el("p", { class: "sb-count" },
        el("span", { class: "sb-n" }, String(Math.abs(d))),
        el("span", { class: "sb-u" }, d >= 0 ? "days to energization" : "days past energization")),
      el("p", { class: "sb-date" }, "Energization " + longDate(st.energization))),
    el("div", { class: "sb-side" },
      el("p", { class: "sb-verdict" }, v.word),
      el("p", { class: "sb-why" }, parts.join(". ") + ".")),
    pending.length
      ? el("button", { class: "sb-gate", type: "button", onclick: () => showTab("approvals") },
          el("span", { class: "sb-tape", "aria-hidden": "true" }),
          el("span", { class: "sb-gate-text" },
            el("strong", {}, `${pending.length} decision${pending.length > 1 ? "s are" : " is"} waiting for you`),
            el("span", {}, "Orders, fees and notices are not sent until a person approves them.")),
          el("span", { class: "sb-go" }, "Review"))
      : null);
}

// ── SHARED SUPPLIER CARD ──────────────────────────────────────────────────────

function sharedCard(s) {
  const nm = (c) => (approvalVendors[c] || {}).name || c;
  return el("div", { class: "card xray-card" },
    el("p", { class: "xray-claim" },
      el("strong", {}, s.sub), ` makes parts for both ${s.vendors.map(shortVendor).join(" and ")}. If that factory stops, both orders slip together.`),
    s.late_days_if_disrupted !== null
      ? el("p", { class: "dim small" },
          `If it stops: ${s.late_days_if_disrupted} days late. Value of asking now: ${money(s.question_value_inr)}.`)
      : null,
    s.unforecastable.length
      ? el("p", { class: "dim small" }, "No delivery forecast yet for " + s.unforecastable.map(shortVendor).join(" or ") + ".")
      : null,
    el("div", { class: "xray-evidence" },
      ...s.evidence.map((e) => el("figure", { class: "approval-quote" },
        el("blockquote", { class: "doc-quote" }, e.source_text),
        el("figcaption", {}, `${shortVendor(e.vendor)}, ${e.doc_name}`)))),
    el("p", { class: "note" }, "Assumed: a 56-day stoppage with a 20% chance. No document states these figures."));
}

// ── NEEDS ATTENTION ───────────────────────────────────────────────────────────

function attentionList(view) {
  const st = view.status;
  const items = [];
  view.approvals.filter((a) => a.status === "pending").forEach((a) =>
    items.push({ k: "gate", text: describeApproval(a), meta: "Waiting for approval", go: () => showTab("approvals") }));
  st.clocks.filter((c) => c.status === "fired").forEach((c) => {
    const past = st.date !== "\u2014" && daysBetween(c.due_date, st.date) < 0;
    items.push({ k: "bad", text: `${CLOCK_NAMES[c.name] || c.name.replaceAll("_", " ")}: ${vendorName(c.vendor)}`,
      meta: (past ? "Passed " : "Due ") + shortDate(c.due_date), go: () => openPanel("clocks") });
  });
  st.forecasts.filter((f) => f.status === "cannot_match").forEach((f) =>
    items.push({ k: "warn", text: `${vendorName(f.vendor)} has not confirmed a delivery date`, meta: "Ask for a date", go: () => openPanel("vendor:" + f.vendor) }));
  st.forecasts.filter((f) => f.status === "flag").forEach((f) =>
    items.push({ k: "warn", text: `${vendorName(f.vendor)} may deliver late`,
      meta: f.spare_days !== null ? `${f.spare_days} days spare` : "", go: () => openPanel("vendor:" + f.vendor) }));
  (st.shared_suppliers || []).forEach((x) =>
    items.push({ k: "warn", text: `${x.sub} supplies both ${x.vendors.map(vendorName).join(" and ")}`, meta: "Shared factory", go: null }));
  if (!items.length) return el("div", { class: "attn ok" }, "Nothing needs your attention right now.");
  return el("section", { class: "attn-box" },
    el("h2", { class: "attn-title" }, "Needs your attention", el("span", { class: "attn-count" }, String(items.length))),
    ...items.slice(0, 8).map((i) =>
      el(i.go ? "button" : "div", { class: "attn-item " + i.k, type: i.go ? "button" : null, onclick: i.go },
        el("span", { class: "attn-mark", "aria-hidden": "true" }),
        el("span", { class: "attn-text" }, i.text),
        el("span", { class: "attn-meta" }, i.meta))));
}

// ── OVERVIEW DRILL-DOWN PANELS ────────────────────────────────────────────────

let ovPanel = null;   // null | "risk" | "approvals" | "delivered" | "dups" | "vendor:<code>"

function openPanel(name) { ovPanel = name; lastView = ""; refresh(); window.scrollTo(0, 0); }

function panelShell(title, subtitle, ...content) {
  return [
    el("button", { class: "btn ghost sm back-btn", onclick: () => openPanel(null) }, "Back to overview"),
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
    ...(cards.length ? cards : [el("div", { class: "attn ok" }, "Nothing is waiting for approval.")]),
    done ? el("p", { class: "dim small" }, `${done} earlier decision${done !== 1 ? "s are" : " is"} in Approvals.`) : null);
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
    el("h2", { class: "section" }, "Deadlines"),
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

// The answer to a custom job. Model text is shown as text; only verified quotes count.
function reportCard(view) {
  const j = view.job || {};
  if (j.job_type !== "custom") return null;
  const r = view.report;
  const KIND = { match: "ok", flag: "warn", cannot_match: "bad" };
  const WORD = { match: "Every point verified", flag: "Some points could not be verified",
                 cannot_match: "Nothing could be verified" };
  const answers = ((j.brief || {}).questions || []).map((q, i) => [q, ((j.brief || {}).answers || [])[i] || "—"]);
  return el("section", { class: "card report-card" },
    el("p", { class: "dim small" }, "YOUR INSTRUCTION"),
    el("p", { class: "report-instruction" }, j.instruction || ""),
    answers.length ? dataTable(["Agent asked", "You answered"], answers) : null,
    !r ? el("p", { class: "dim small" }, view.running ? "Overseer is working on it. The answer appears when the job finishes."
                                                       : "No answer yet. Resume the job to finish it.")
       : el("div", {},
          el("p", { class: "dim small" }, "AGENT'S ANSWER · ",
            el("span", { class: "pill " + (KIND[r.status] || "") }, WORD[r.status] || r.status)),
          el("p", { class: "report-answer" }, r.answer),
          r.points.length ? dataTable(["Point", "Document", "Exact quote"],
            r.points.map((p) => [p.text, p.doc_name, el("span", { class: "src-quote" }, p.quote)])) : null,
          r.unverified.length ? el("div", { class: "warn-box" },
            el("strong", {}, "Not verified, because the quote is not in the document. Do not rely on these: "),
            ...r.unverified.map((p) => el("div", {}, p.text + " (" + (p.doc_name || "no document") + ")"))) : null,
          r.assumptions.length ? el("div", {}, el("p", { class: "dim small" }, "Assumptions the agent made:"),
            el("ul", {}, ...r.assumptions.map((a) => el("li", { class: "small" }, a)))) : null));
}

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

  const info0 = view.vendor_info || {};
  approvalVendors = info0;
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

  $("overview").replaceChildren(...[

    // A custom job: the manager's instruction and the agent's answer
    reportCard(view),

    siteBoard(view),

    el("div", { class: "tiles" },
      statTile("vendors at risk", st.at_risk.length, st.at_risk.length ? "warn" : "", () => openPanel("risk"),
        topRisk ? `Highest: ${nameOf(topRisk.f.vendor)}` : "All vendors on track", "See vendors by risk"),
      statTile("awaiting approval", pending, pending ? "gate" : "", () => openPanel("approvals"),
        pending ? describeApproval(oldestPending) : "Nothing waiting", "Review approvals"),
      statTile("deadlines to watch", soonClocks.length, soonClocks.length ? "warn" : "", () => openPanel("clocks"),
        soonClocks.length ? `${CLOCK_NAMES[soonClocks[0].c.name] || soonClocks[0].c.name.replaceAll("_", " ")}, ${soonClocks[0].d < 0 ? "passed " + Math.abs(soonClocks[0].d) + " days ago" : soonClocks[0].d === 0 ? "due today" : "due in " + soonClocks[0].d + " days"}` : "Nothing due soon", "See deadlines"),
      statTile("messages delivered", delivered, "", () => openPanel("delivered"),
        delivered ? `To ${new Set((view.sent || []).map((m) => m.recipient)).size} vendors` : "Nothing sent yet", "See messages"),
      statTile("duplicates blocked", dups, dups ? "bad" : "ok", () => openPanel("dups"),
        dups ? "Investigate now" : "Each message sent exactly once", "See proof")),
    attentionList(view),

    // Deadlines
    el("h2", { class: "section" }, "Deadlines"),
    clockCards(st.clocks, st.date),

    // X-Ray
    el("h2", { class: "section" }, "Shared suppliers"),
    ...(st.shared_suppliers.length
      ? [...st.shared_suppliers.map(sharedCard),
         el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]
      : [el("div", { class: "map-wrap" }, supplyMap(st.supply_links, st.shared_suppliers))]),

    // Delivery timeline
    el("h2", { class: "section" }, "Delivery timeline"),
    el("div", { class: "gantt-wrap" }, ganttChart(st.forecasts, st.energization, st.date)),

    el("p", { class: "note" },
      "Spare days are measured against the original 1 June 2027 date. Delay and mitigation costs are estimates, and the delivery history is synthetic."),
  ].filter(Boolean));
}

// ── APPROVALS TAB ─────────────────────────────────────────────────────────────

function riskLevel(actionType, warnings) {
  if (actionType.toLowerCase() === "send_po" || warnings.length >= 2) return { label: "HIGH RISK",   cls: "risk-high" };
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
    const to       = a.payload.recipient || "";
    const statusWord = { pending: "Waiting for you", approved: "Approved", rejected: "Rejected", withdrawn: "Withdrawn" };
    const riskWord = { "risk-high": "High risk", "risk-med": "Medium risk", "risk-low": "Low risk" };

    const head = el("header", { class: "approval-head" },
      el("div", { class: "approval-heading" },
        el("div", { class: "approval-pills" },
          el("span", { class: "approval-risk " + risk.cls }, riskWord[risk.cls]),
          tag(statusWord[a.status] || a.status, statusKind[a.status] || "warn")),
        el("h3", { class: "approval-title" }, describeApproval(a)),
        el("p", { class: "approval-to" }, to)));

    const body = el("div", { class: "approval-body" },
      warnings.length ? el("ul", { class: "approval-warn" }, ...warnings.map((w) => el("li", {}, readableDetail(w)))) : null,
      inner.message ? el("div", { class: "approval-message" },
        el("p", { class: "approval-label" }, "Message that will be sent"),
        el("p", {}, inner.message)) : null,
      inner.source_quote ? el("figure", { class: "approval-quote" },
        el("blockquote", { class: "doc-quote" }, inner.source_quote),
        el("figcaption", {}, "Quoted from " + (inner.document || "the vendor's document") + ". Overseer checked this text is in the file.")) : null,
      !inner.source_quote && inner.document ? el("p", { class: "approval-reason" }, "Source: " + inner.document) : null,
      review.unverified_planner_reason
        ? el("p", { class: "approval-reason" }, "The model's reason, not verified: " + review.unverified_planner_reason)
        : null);

    const card = el("article", { class: "approval-card " + a.status + (a.status === "pending" ? " card-pending" : "") },
      head, body);

    if (a.status !== "pending") return card;

    const field = (label, input) => el("label", { class: "field" }, el("span", {}, label), input);
    const nameIn = el("input", { maxlength: 60, autocomplete: "name", "data-key": a.id + "n" });
    const passIn = el("input", { type: "password", autocomplete: "current-password", "data-key": a.id + "p" });
    const confIn = el("input", { placeholder: "yes", autocomplete: "off", "data-key": a.id + "c" });
    const noteEl = el("p", { class: "decide-err", role: "alert" });

    const decide = (decision) => async () => {
      noteEl.textContent = "";
      try {
        await call("/api/approvals/" + a.id,
          { decision, name: nameIn.value, password: passIn.value, confirm: confIn.value });
        toast(decision === "approve" ? "Approved. The message is queued to send." : "Rejected. Nothing will be sent.", decision === "approve" ? "ok" : "warn");
        lastView = ""; refresh();
      } catch (err) { noteEl.textContent = err.message; }
    };

    card.append(el("div", { class: "approval-decide" },
      field("Your name", nameIn), field("Password", passIn), field("Type yes to confirm", confIn),
      el("div", { class: "approval-buttons" },
        el("button", { class: "btn primary", type: "button", onclick: decide("approve") }, "Approve and send"),
        el("button", { class: "btn ghost", type: "button", onclick: decide("reject") }, "Reject")),
      noteEl));

    return card;
}

function approvals(view) {
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  $("count").hidden = !pending;
  $("count").textContent = pending;

  approvalVendors = view.vendor_info || {};
  const cards = view.approvals.map(approvalCard);
  keepTyped($("approvals"), cards);

  const rule3Banner = el("div", { class: "rule3-banner" },
    el("div", { class: "r3b-icon", "aria-hidden": "true" }),
    el("div", { class: "r3b-text" },
      el("strong", {}, "Nothing irreversible leaves without you"),
      el("span", {}, "Orders, fees, notices and commitments stop here. The models can only propose them, and text inside a vendor email can never approve them.")),
    null);

  $("approvals").replaceChildren(
    rule3Banner,
    ...(cards.length
      ? cards
      : [el("div", { class: "card empty-state" }, el("p", {}, "Nothing is waiting for you. New requests appear here as the job runs."))]));
}

// ── MESSAGES TAB ──────────────────────────────────────────────────────────────

const MESSAGE_KIND = { send_rfi: "Question", send_notice: "Notice", send_po: "Purchase order", send_email: "Email" };

function messages(view) {
  approvalVendors = view.vendor_info || approvalVendors;
  const statusWord = { sent: "Delivered", failed: "Failed", pending: "Queued" };
  const statusKind = { sent: "ok", failed: "bad", pending: "warn" };
  const rows = [...view.sent].reverse().map((m) => {
    const code = vendorByEmail(m.recipient);
    const when = m.sent_at ? new Date(m.sent_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
    return el("article", { class: "msg-row" },
      el("header", { class: "msg-head" },
        el("span", { class: "msg-to" }, code ? vendorName(code) : m.recipient),
        el("span", { class: "msg-type" }, MESSAGE_KIND[m.action_type] || m.action_type.replaceAll("_", " ")),
        el("span", { class: "msg-when" }, when),
        tag(statusWord[m.status] || m.status, statusKind[m.status] || "warn")),
      el("p", { class: "msg-addr" }, m.recipient),
      el("p", { class: "msg-text" }, (m.payload || {}).message || "No message text."));
  });
  $("messages").replaceChildren(
    el("div", { class: "page-head" },
      el("h2", { class: "section" }, "Messages"),
      el("p", { class: "page-sub" }, "Everything Overseer has sent. Each message goes out once, even if the job is stopped and resumed.")),
    rows.length ? el("div", { class: "msg-list" }, ...rows)
                : el("div", { class: "card empty-state" }, el("p", {}, "Nothing sent yet. Questions to vendors appear here as the job runs.")));
}

// ── EVIDENCE TAB ──────────────────────────────────────────────────────────────

const FIELD_NAMES = {
  sub_supplier: "Sub-supplier", lead_time_weeks: "Lead time", delivery_date: "Delivery date",
  total_price_inr: "Total price", revised_price_inr: "Revised price", payment_terms: "Payment terms",
  quote_validity_days: "Quote valid for", price_change_clause: "Price change clause",
  site_delivery_date: "Site delivery date", warranty_months: "Warranty", storage_limit_months: "Storage limit",
  extension_notice_days: "Extension notice",
};
const FIELD_UNITS = { lead_time_weeks: "weeks", quote_validity_days: "days", warranty_months: "months",
  storage_limit_months: "months", extension_notice_days: "days before the limit" };
const fieldName = (f) => FIELD_NAMES[f] || f.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const shortVendor = (code) => vendorName(code).replace(/\s+(Pvt\.\s*)?Ltd\.?$/i, "");

function factValue(f) {
  const v = String(f.value);
  if (/_inr$/.test(f.field) && /^\d+$/.test(v)) return "INR " + Number(v).toLocaleString("en-IN");
  if (/^\d{4}-\d{2}-\d{2}$/.test(v)) return longDate(v);
  if (FIELD_UNITS[f.field] && /^\d+$/.test(v)) return `${v} ${FIELD_UNITS[f.field]}`;
  return v.charAt(0).toUpperCase() + v.slice(1);
}

function factStatus(f) {
  if (f.superseded_by)                         return { label: "Replaced by a later document", cls: "fs-conflict" };
  if (!f.source_text || !f.source_text.trim()) return { label: "No source sentence", cls: "fs-missing" };
  if (f.field === "sub_supplier")              return { label: "Supplier link", cls: "fs-xray" };
  return { label: "Checked against the file", cls: "fs-match" };
}

function evidence(view) {
  approvalVendors = view.vendor_info || approvalVendors;
  const facts = view.facts || [];
  const vendors = [...new Set(facts.map((f) => f.vendor))].sort();
  let activeVendor = null, showConflicts = false;
  const list = el("div", {});

  function rebuild() {
    const shown = facts.filter((f) => (!activeVendor || f.vendor === activeVendor) && (!showConflicts || f.superseded_by));
    list.replaceChildren(shown.length
      ? el("div", { class: "fact-list" }, ...shown.map((f) => {
          const st = factStatus(f);
          return el("article", { class: "fact-row" + (f.superseded_by ? " replaced" : "") },
            el("div", { class: "fact-main" },
              el("p", { class: "fact-field" }, fieldName(f.field)),
              el("p", { class: "fact-value" }, factValue(f)),
              el("p", { class: "fact-vendor" }, shortVendor(f.vendor)),
              el("span", { class: "fact-status " + st.cls }, st.label)),
            el("figure", { class: "fact-source" },
              el("blockquote", { class: "doc-quote" }, f.source_text || "No source sentence"),
              el("figcaption", {}, f.doc_name)));
        }))
      : el("div", { class: "card empty-state" }, el("p", {}, facts.length ? "No facts match this filter." : "No facts yet. They appear as Overseer reads each document.")));
  }

  const filterBar = el("div", { class: "facts-filter-bar", role: "group", "aria-label": "Filter facts" });
  const chip = (label, on, onclick) => el("button", { class: "ffb" + (on ? " ffb-active" : ""), type: "button", "aria-pressed": String(on), onclick }, label);
  function rebuildFilterBar() {
    const conflicts = facts.filter((f) => f.superseded_by).length;
    filterBar.replaceChildren(
      chip("All vendors", !activeVendor && !showConflicts, () => { activeVendor = null; showConflicts = false; rebuildFilterBar(); rebuild(); }),
      ...vendors.map((v) => chip(shortVendor(v), activeVendor === v,
        () => { activeVendor = activeVendor === v ? null : v; showConflicts = false; rebuildFilterBar(); rebuild(); })),
      ...(conflicts ? [chip(`Replaced (${conflicts})`, showConflicts, () => { showConflicts = !showConflicts; activeVendor = null; rebuildFilterBar(); rebuild(); })] : []));
  }
  rebuildFilterBar();
  rebuild();

  $("evidence").replaceChildren(
    el("div", { class: "page-head" },
      el("h2", { class: "section" }, "Evidence"),
      el("p", { class: "page-sub" }, `${facts.length} facts from the vendors' documents. Each one shows the sentence it came from, and Overseer checks that sentence is really in the file.`)),
    filterBar,
    list);
}

// ── ACTIVITY / AUDIT LOG TAB ──────────────────────────────────────────────────

const ACT_META = {
  proposal:      { label: "Action proposed",            who: "Overseer",  kind: "proposal" },
  fact:          { label: "Fact read from a document",  who: "Overseer",  kind: "fact" },
  fact_refused:  { label: "Fact not accepted",          who: "Check",     kind: "refused" },
  warning:       { label: "Risk found",                 who: "Overseer",  kind: "warning" },
  clock:         { label: "Deadline updated",           who: "Overseer",  kind: "clock" },
  xray:          { label: "Shared supplier found",      who: "Overseer",  kind: "xray" },
  trigger:       { label: "Project date changed",       who: "Project",   kind: "trigger" },
  schedule:      { label: "Schedule checked",           who: "Overseer",  kind: "schedule" },
  forecast:      { label: "Delivery forecast",          who: "Overseer",  kind: "schedule" },
  refused:       { label: "Request blocked",            who: "Check",     kind: "refused" },
  conflict:      { label: "Fact replaced",              who: "Overseer",  kind: "warning" },
  withdrawn:     { label: "Request withdrawn",          who: "Overseer",  kind: "withdrawn" },
  job_started:   { label: "Job started",                who: "Person",    kind: "trigger" },
  chatbot_email: { label: "Email drafted",              who: "Person",    kind: "chatbot_email" },
};

// Server log lines use codes; show them in words without changing what they say.
function readableDetail(text) {
  return String(text)
    .replace(/TEST-VENDOR-[A-F]/g, (c) => shortVendor(c))
    .replace(/\bneeds_approval\b/g, "waiting for approval")
    .replace(/\b(send_\w+)\b/g, (w) => (ACTION_WORDS[w] || w).toLowerCase())
    .replace(/\b\d{4}-\d{2}-\d{2}\b/g, (d) => shortDate(d))
    .replace(/\b([a-z]+(?:_[a-z]+)+)\b/g, (w) => FIELD_NAMES[w] ? FIELD_NAMES[w].toLowerCase() : w.replaceAll("_", " "));
}

function activity(view) {
  approvalVendors = view.vendor_info || approvalVendors;
  const typeOpts = ["", ...Object.keys(ACT_META)];

  const typeSel = el("select", { class: "audit-filter-select" },
    ...typeOpts.map((t) => {
      const o = el("option", { value: t }, t ? (ACT_META[t]?.label || t) : "All activity");
      if (t === actFilter.type) o.setAttribute("selected", "");
      return o;
    }));
  const textIn = el("input", { class: "audit-filter-input",
    placeholder: "Search", "aria-label": "Search activity", value: actFilter.text });

  typeSel.addEventListener("change", () => { actFilter.type = typeSel.value; rebuild(); });
  textIn.addEventListener("input",   () => { actFilter.text = textIn.value;  rebuild(); });

  const feedEl = el("div", { class: "audit-feed" });

  function rebuild() {
    const q = actFilter.text.toLowerCase();
    const filtered = view.log.filter((r) =>
      (!actFilter.type || r.action === actFilter.type) &&
      (!q || (readableDetail(r.detail) + " " + (ACT_META[r.action] || {}).label).toLowerCase().includes(q)));
    feedEl.replaceChildren(
      ...(filtered.length ? filtered.map((r) => {
        const m = ACT_META[r.action] || { label: r.action.replaceAll("_", " "), who: "Overseer", kind: "default" };
        return el("div", { class: "audit-row" },
          el("div", { class: "audit-icon " + m.kind }),
          el("div", { class: "audit-day" }, r.day > 0 ? "Day " + r.day : "Setup"),
          el("div", { class: "audit-body" },
            el("div", { class: "audit-label" }, m.label),
            el("div", { class: "audit-detail" }, readableDetail(r.detail))),
          el("div", { class: "audit-who" }, m.who));
      }) : [el("p", { class: "audit-empty" }, "Nothing matches this filter.")]));
  }

  rebuild();

  $("activity").replaceChildren(
    el("div", { class: "page-head" },
      el("h2", { class: "section" }, "Activity"),
      el("p", { class: "page-sub" }, `Everything Overseer did, day by day. ${view.log.length} entries, newest first.`)),
    el("div", { class: "audit-filters" }, typeSel, textIn),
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
      el("span", {}, draft.to_name + ", " + (draft.to_email || "no vendor chosen"))),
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
        el("div", { class: "chat-bubble" + cls }, res.detail));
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
  msgList.append(el("div", { class: "chat-empty" },
    el("p", { class: "chat-empty-title" }, "Ask about this job"),
    el("p", {}, "Answers come from the job's documents and facts. To write to a vendor, say \u201cemail TEST-VENDOR-A about the delivery date\u201d. Drafts go to Approvals before anything is sent.")));

  const input   = el("input", { class: "chat-input",
    placeholder: "Ask a question",
    "aria-label": "Message",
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
    title: "Attach a photo",
    type: "button",
  });
  imgBtn.append(icon(["rect", { x: "3", y: "3", width: "18", height: "18", rx: "3" }],
                     ["circle", { cx: "8.5", cy: "8.5", r: "1.5", fill: "currentColor" }],
                     ["path", { d: "M3 16l4-4 3 3 3-3 5 5" }]));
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
      el("div", { class: "chat-bubble chat-thinking" }, "Reading the photo…"));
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
    title: "Record a voice note",
    type: "button",
  });
  micBtn.append(icon(["rect", { x: "9", y: "2", width: "6", height: "12", rx: "3" }],
                     ["path", { d: "M5 10a7 7 0 0014 0" }],
                     ["line", { x1: "12", y1: "20", x2: "12", y2: "17" }],
                     ["line", { x1: "9", y1: "22", x2: "15", y2: "22" }]));

  function setMicRecording(on) {
    voiceRecording = on;
    micBtn.classList.toggle("chat-toolbar-btn--recording", on);
    micBtn.title = on ? "Stop recording" : "Record a voice note";
    input.placeholder = on ? "Recording. Click the microphone to stop" : "Ask a question";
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
          toast("No speech heard. Try again.", "warn");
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
    title: "Add a vendor document to the selected project",
    type: "button",
  });
  docBtn.append(icon(["path", { d: "M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13" }]));
  docBtn.addEventListener("click", () => docFileIn.click());

  async function sendDoc() {
    if (!pendingDocFile) return;
    if (!activeProjectId) { toast("Select a project first.", "warn"); return; }
    const vendor = docPreview._getVendor ? docPreview._getVendor() : VENDORS[0];
    const fileRef = pendingDocFile;
    clearDoc();

    msgList.append(el("div", { class: "chat-msg user" },
      el("div", { class: "chat-bubble" },
        "📄 Add to project: " + fileRef.name + " (vendor: " + vendor + ")")));
    const thinking = el("div", { class: "chat-msg assistant" },
      el("div", { class: "chat-bubble chat-thinking" }, "Reading the document…"));
    msgList.append(thinking);
    msgList.scrollTop = msgList.scrollHeight;
    sendBtn.disabled = docBtn.disabled = input.disabled = true;

    try {
      const bytes = await fileRef.arrayBuffer();
      const resp = await fetch("/api/projects/" + encodeURIComponent(activeProjectId) + "/documents", {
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
      const reply = "I have read ‘" + fileRef.name + "’ (" + data.chars.toLocaleString()
        + " characters) and added it to the project. Open Projects to see which jobs I suggest.";
      msgList.append(el("div", { class: "chat-msg assistant" },
        el("div", { class: "chat-bubble" }, reply)));
      toast("Document added to the project.", "ok");
      loadProjects();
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

  const chips = ["Which deadlines are coming up?", "Which vendors are at risk?",
                 "What is waiting for approval?", "Summarise the project"];

  $("chat").replaceChildren(
    el("div", { class: "page-head" },
      el("h2", { class: "section" }, "Assistant")),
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

let notifOpen = false;

// The bell shows a dot when something needs a person; the row opens on click.
function buildNotifRow(view) {
  const row = $("notif-row");
  if (!row) return;
  const items = [];
  const st = view.status || {};
  const pendingCount = (view.approvals || []).filter((a) => a.status === "pending").length;
  if (pendingCount > 0)
    items.push({ title: `${pendingCount} approval${pendingCount > 1 ? "s" : ""} waiting`, desc: "Nothing is sent until you decide", cls: "gate", tab: "approvals" });
  const fired = (st.clocks || []).filter((c) => c.status === "fired").length;
  if (fired > 0)
    items.push({ title: `${fired} deadline clock${fired > 1 ? "s" : ""} triggered`, desc: "Each one needs a reply or a notice", cls: "red", panel: "clocks" });
  const atRisk = (st.at_risk || []).length;
  if (atRisk > 0)
    items.push({ title: `${atRisk} vendor${atRisk > 1 ? "s" : ""} at risk`, desc: "Delivery may be late", cls: "orange", panel: "risk" });
  $("notif-count").hidden = !items.length;
  row.hidden = !notifOpen || !items.length;
  row.replaceChildren(...items.map((n) => el("button", {
    class: "notif-card " + n.cls, type: "button",
    onclick: () => { notifOpen = false; row.hidden = true; if (n.tab) showTab(n.tab); else { showTab("overview"); openPanel(n.panel); } },
  },
    el("div", { class: "notif-dot" }),
    el("div", { class: "notif-body" },
      el("div", { class: "notif-title" }, n.title),
      el("div", { class: "notif-desc" }, n.desc)))));
}

document.addEventListener("DOMContentLoaded", () => {
  $("notif-btn").addEventListener("click", () => {
    notifOpen = !notifOpen;
    $("notif-row").hidden = !notifOpen || !$("notif-row").children.length;
    $("notif-btn").setAttribute("aria-expanded", String(notifOpen));
  });
});

// ── ADMIN TAB ─────────────────────────────────────────────────────────────────

// Shows a one-time sign-in link the admin passes on to the person.
function showLinkDialog(title, intro, link) {
  const dlg = el("dialog", { class: "dialog" });
  const field = el("input", { readonly: "", value: link, "aria-label": "Sign-in link" });
  const copy = el("button", { class: "btn primary", type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(link); copy.textContent = "Copied"; }
    catch (_) { field.select(); }
  } }, "Copy link");
  dlg.append(el("form", { method: "dialog" },
    el("h2", {}, title), el("p", { class: "dialog-intro" }, intro),
    el("div", { class: "field" }, field),
    el("div", { class: "dialog-actions" }, el("button", { class: "btn ghost", value: "done" }, "Done"), copy)));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  field.select();
}

async function renderAdminTab() {
  const pane = $("admin");
  if (!pane) return;
  let data;
  try { data = await call("/api/admin/users"); }
  catch (err) { pane.replaceChildren(el("p", { class: "err-msg" }, err.message)); return; }
  const users = data.users || [];
  const byId = Object.fromEntries(users.map((u) => [u.id, u]));
  const ROLE = { admin: "Admin", manager: "Manager", junior: "Junior" };
  const order = { admin: 0, manager: 1, junior: 2 };

  const rows = [...users].sort((x, y) => order[x.role] - order[y.role] || x.username.localeCompare(y.username)).map((u) => {
    const me = u.username === currentUser.username;
    return el("tr", {},
      el("td", {}, el("div", { class: "person" },
        el("span", { class: "user-avatar sm", "aria-hidden": "true" }, u.username[0].toUpperCase()),
        el("span", {}, u.username, me ? el("span", { class: "dim" }, " (you)") : null))),
      el("td", {}, el("span", { class: "role-pill " + u.role }, ROLE[u.role] || u.role)),
      el("td", {}, u.reports_to && byId[u.reports_to] ? byId[u.reports_to].username : "\u2014"),
      el("td", { class: "dim" }, u.created_at ? shortDate(u.created_at.slice(0, 10)) : ""),
      el("td", { class: "row-actions" },
        el("button", { class: "btn ghost xs", type: "button", onclick: async () => {
          try {
            const r = await call("/api/admin/users/" + u.id + "/reset-token", {});
            showLinkDialog("New sign-in link for " + u.username, "Send this link to " + u.username + ". It lets them set a new password once.", location.origin + r.setup_url);
          } catch (e) { toast(e.message, "err"); }
        } }, "New sign-in link"),
        me ? null : el("button", { class: "btn ghost xs danger-text", type: "button", onclick: async () => {
          if (!await askConfirm("Remove " + u.username + "?", "They can no longer sign in. Their past decisions stay in the activity log.", "Remove")) return;
          try { await callDEL("/api/admin/users/" + u.id); toast(u.username + " removed.", "ok"); renderAdminTab(); }
          catch (e) { toast(e.message, "err"); }
        } }, "Remove")));
  });

  async function addPerson() {
    const v = await askForm({ title: "Add a person", submit: "Add person", fields: [
      { name: "username", label: "Username", required: true, max: 40 },
      { name: "role", label: "Role", options: [["junior", "Junior: views the jobs given to them"], ["manager", "Manager: runs projects and approves"], ["admin", "Admin: manages people"]] },
      { name: "reports_to", label: "Reports to", options: [["", "Nobody"], ...users.filter((u) => u.role !== "junior").map((u) => [u.id, u.username + " (" + ROLE[u.role] + ")"])] },
    ] });
    if (!v || !v.username) return;
    try {
      const res = await call("/api/admin/users", { username: v.username, role: v.role, reports_to: v.reports_to || null });
      await renderAdminTab();
      showLinkDialog(v.username + " is added", "Send them this link to set their password. It works once.", location.origin + res.setup_url);
    } catch (e) { toast(e.message, "err"); }
  }

  pane.replaceChildren(
    el("div", { class: "page-head page-head-row" },
      el("div", {},
        el("h2", { class: "section" }, "Team"),
        el("p", { class: "page-sub" }, `${users.length} people. Managers run projects and approve actions. Juniors see the jobs they are given.`)),
      el("button", { class: "btn primary", type: "button", onclick: addPerson }, "Add person")),
    el("div", { class: "table-card" },
      el("table", { class: "people" },
        el("thead", {}, el("tr", {}, ...["Name", "Role", "Reports to", "Added", ""].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...rows))));
}

// ── VENDORS AND FILE TYPES ───────────────────────────────────────────────────

const VENDORS = ["TEST-VENDOR-A", "TEST-VENDOR-B", "TEST-VENDOR-C",
                 "TEST-VENDOR-D", "TEST-VENDOR-E", "TEST-VENDOR-F"];

const _ACCEPT_TYPES = ".txt,.pdf,.docx,.json,.csv,.tsv,.md,.html,.xml,.yml,.yaml,.rst,.log,.ini,.toml";

// ── RENDER ────────────────────────────────────────────────────────────────────

function render(view) {
  const pct = view.days_done / view.days * 100;
  $("progress-fill").style.width = pct + "%";
  $("progress-fill").classList.toggle("running", view.running);
  $("prog-label").textContent = `${view.days_done}/${view.days}`;
  $("state").textContent =
    view.running          ? `Running, day ${view.days_done + 1}`
    : view.days_done === view.days ? "Finished"
    : view.stopped_by_you ? "Stopped. Resume picks up where it left off"
    : `Paused at day ${view.days_done}`;
  $("resume").hidden = view.running || view.days_done === view.days || !view.job.can_manage;
  $("stop").disabled  = !view.running || !view.job.can_manage;
  $("problem").textContent = view.problem || "";
  const TYPE = { document_check: "Document check", delivery_forecast: "Delivery forecast",
                 supplier_risk: "Supplier risk map", full_watch: "Full project watch", custom: "Custom job" };
  const who = (view.job.assignees || []).map((a) => a.username).join(", ");
  $("job-meta").textContent = (TYPE[view.job.job_type] || "Full project watch")
    + (who ? " · assigned to " + who : "");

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
      $("state").textContent   = view.running ? "Starting" : "Could not start";
      $("problem").textContent = view.problem || "";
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
  refresh();
});

// New jobs are chosen in the project's workspace, from the agent's suggestions
$("start").addEventListener("click", () => {
  if (!activeProjectId) { toast("Select or create a project first.", "warn"); }
  showTab("projects");
});

$("resume").addEventListener("click", async () => {
  try {
    await call("/api/jobs/" + encodeURIComponent(job) + "/resume", {});
    toast("Resumed from the last finished day.", "ok");
    refresh();
  } catch (err) { $("problem").textContent = err.message; }
});

$("stop").addEventListener("click", async () => {
  try {
    await call("/api/jobs/" + encodeURIComponent(job) + "/stop", {});
    toast("Job stopped. Resume continues from the last finished day.", "warn");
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
  sel.replaceChildren(el("option", { value: "" }, "All jobs"));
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

$("new-project-btn").addEventListener("click", newProject);

function renderProjectsTab() {
  const pane = $("projects");
  if (!pane || pane.hidden) return;
  const canCreate = currentUser.role === "admin" || currentUser.role === "manager";
  const project = allProjects.find((p) => p.id === activeProjectId);

  const list = el("div", { class: "pw-list" },
    ...allProjects.map((p) => el("button", {
      class: "pw-proj" + (p.id === activeProjectId ? " on" : ""),
      onclick() { selectProject(p.id); },
    }, el("strong", {}, p.name),
       el("span", { class: "dim small" }, (p.documents || 0) + " docs · manager: " + p.manager))),
    canCreate ? el("button", { class: "btn ghost sm", type: "button", onclick: newProject }, "New project") : null);

  pane.replaceChildren(...[
    el("div", { class: "pw-head" }, el("h2", { class: "section" }, "Projects"), agentBadge()),
    allProjects.length ? list : el("section", { class: "empty-hero" },
      el("h3", {}, canCreate ? "Start with a project" : "No project yet"),
      canCreate
        ? el("ol", { class: "empty-steps" },
            el("li", {}, el("strong", {}, "Create the project"), el("span", {}, "Give it a name, like the site or package it covers.")),
            el("li", {}, el("strong", {}, "Add vendor documents"), el("span", {}, "Submittals, quotes, warranties and emails. PDF, Word or text.")),
            el("li", {}, el("strong", {}, "Pick a job"), el("span", {}, "Overseer suggests jobs that fit the documents and runs them day by day.")))
        : el("p", {}, "Your manager adds you to a project. Its jobs then appear here."),
      canCreate ? el("button", { class: "btn primary", type: "button", onclick: newProject }, "Create project") : null),
    project ? projectWorkspace(project) : (allProjects.length ? emptyMsg("Choose a project above.") : null),
  ].filter(Boolean));
}

function selectProject(pid) {
  $("project-select").value = pid;
  $("project-select").dispatchEvent(new Event("change"));
}


let agentState = null;
function agentBadge() {
  const badge = el("span", { class: "pw-agent dim small" }, "Checking local models");
  call("/api/agents").then((s) => {
    agentState = s;
    const demo = /demo/i.test(($("mode") || {}).textContent || "");
    badge.className = "pw-agent small " + (s.ok ? "ok" : demo ? "warn" : "bad");
    badge.textContent = s.ok
      ? "\u25cf Local models ready: qwen2.5:14b plans, gemma4:e4b reads documents"
      : demo
        ? "\u25cf Demo mode: using saved model replies"
        : "\u25cf Local models not ready: " + (s.error ? "start Ollama with ollama serve" : "run ollama pull " + s.missing.join(" and ollama pull "));
  }).catch(() => { badge.textContent = "● Local AI status unknown"; });
  return badge;
}

function pwSection(n, title, ...content) {
  return el("section", { class: "pw-section" },
    el("h3", {}, el("span", { class: "pw-step" }, String(n)), title), ...content);
}

function projectWorkspace(p) {
  const mine = !!p.can_manage;
  const pid = encodeURIComponent(p.id);
  const box = el("div", { class: "pw" });
  const docsBox = el("div", {}), teamBox = el("div", {}), agentBox = el("div", {}), jobsBox = el("div", {});

  const head = el("div", { class: "pw-title" },
    el("div", {},
      el("h2", {}, p.name),
      el("p", { class: "dim small" }, (p.description || "No description") + " · manager: " + p.manager)),
    mine ? el("div", { class: "btn-row" },
      el("button", { class: "btn ghost xs", async onclick() {
        const v = await askForm({ title: "Edit project", submit: "Save changes", fields: [
          { name: "name", label: "Project name", value: p.name, required: true },
          { name: "description", label: "Description", value: p.description || "", multiline: true, max: 400 }] });
        if (!v) return;
        try {
          await callJSON("PATCH", "/api/projects/" + pid, { name: v.name, description: v.description });
          toast("Project updated.", "ok"); loadProjects();
        } catch (err) { toast(err.message, "err"); }
      }}, "Edit"),
      el("button", { class: "btn danger xs", async onclick() {
        if (!await askConfirm("Delete " + p.name + "?", "Its jobs, documents and history are deleted too. This cannot be undone.", "Delete project")) return;
        try {
          await callDEL("/api/projects/" + pid);
          toast("Project deleted.", "warn"); activeProjectId = null; loadProjects();
        } catch (err) { toast(err.message, "err"); }
      }}, "Delete")) : null);

  // 1. documents
  async function loadDocs() {
    const { documents } = await call("/api/projects/" + pid + "/documents");
    const rows = documents.map((d) => [d.doc_name, d.vendor, d.chars.toLocaleString() + " chars",
      d.uploaded_by, mine ? el("button", { class: "btn ghost xs", async onclick() {
        await callDEL("/api/projects/" + pid + "/documents/" + encodeURIComponent(d.id));
        toast("Document removed.", "warn"); loadDocs(); loadAgent();
      }}, "Remove") : ""]);
    const form = mine ? uploadForm(p.id, () => { loadDocs(); loadAgent(); loadProjects(); }) : null;
    docsBox.replaceChildren(...[
      documents.length ? dataTable(["Document", "Vendor", "Size", "Uploaded by", ""], rows)
                       : emptyMsg(mine ? "No documents yet. Upload the vendors' quotes, submittals, warranties and emails." : "No documents yet."),
      form].filter(Boolean));
  }

  // 2. team
  function loadTeam() {
    const juniors = (p.members || []).filter((m) => m.role === "junior");
    const chips = juniors.map((m) => el("span", { class: "member-chip" }, m.username,
      mine ? el("button", { class: "chip-x", title: "Remove", async onclick() {
        await callDEL("/api/projects/" + pid + "/members/" + encodeURIComponent(m.user_id));
        toast("Removed from project.", "warn"); loadProjects();
      }}, "×") : null));
    let add = null;
    if (mine) {
      const choices = allUsers.filter((u) => u.role === "junior" && !juniors.some((m) => m.user_id === u.id));
      const sel = el("select", { class: "sidebar-select" }, el("option", { value: "" }, "Add a junior…"),
        ...choices.map((u) => el("option", { value: u.id }, u.username)));
      add = el("div", { class: "assign-member-row" }, sel, el("button", { class: "btn ghost sm", type: "button", async onclick() {
        if (!sel.value) return;
        try {
          await call("/api/projects/" + pid + "/members", { user_id: sel.value });
          toast("Junior added to project.", "ok"); loadProjects();
        } catch (err) { toast(err.message, "err"); }
      }}, "Add"));
    }
    teamBox.replaceChildren(...[
      el("div", { class: "project-card-members" }, ...(chips.length ? chips : [emptyMsg("No juniors on this project yet.")])),
      add].filter(Boolean));
  }

  // 3. the agent asks what to do — one of its suggestions, or anything the manager writes
  async function loadAgent() {
    const data = await call("/api/projects/" + pid + "/suggestions");
    const hasDocs = data.suggestions.some((s) => s.applies);
    let chosen = data.recommended;
    let brief = null;                      // the agent's plan for a custom instruction
    const customBox = el("div", { class: "pw-custom", hidden: "" });

    const pick = (card, kind) => {
      chosen = kind;
      cards.forEach((c) => c.classList.toggle("on", c === card));
      customBox.hidden = kind !== "custom";
    };
    const cards = data.suggestions.map((s) => {
      const card = el("button", {
        class: "pw-job" + (s.recommended ? " rec" : "") + (s.applies ? "" : " off"),
        disabled: !s.applies ? "" : null,
        onclick() { pick(card, s.job_type); },
      },
        el("strong", {}, s.label, s.recommended ? el("span", { class: "pw-rec" }, "Recommended") : null),
        el("span", { class: "small" }, s.description),
        el("span", { class: "dim small" }, "Needs: " + s.reason));
      if (s.job_type === chosen) card.classList.add("on");
      return card;
    });
    const customCard = el("button", {
      class: "pw-job pw-job-custom" + (hasDocs ? "" : " off"), disabled: hasDocs ? null : "",
      onclick() { pick(customCard, "custom"); instruction.focus(); },
    },
      el("strong", {}, "Something else"),
      el("span", { class: "small" }, "Tell the agent in your own words what you need. It plans the work, may ask a few questions, and answers with quotes from the documents."),
      el("span", { class: "dim small" }, "Emails, orders and notices still wait for your approval."));
    cards.push(customCard);

    // the custom instruction, the agent's plan and its questions
    const instruction = el("textarea", { class: "pw-instruction", maxlength: "2000", rows: "3",
      placeholder: "e.g. Which vendors could miss energization? Draft emails asking them to confirm their dates." });
    const planBox = el("div", { class: "pw-plan" });
    const askBtn = el("button", { class: "btn secondary sm", async onclick() {
      if (!instruction.value.trim()) { toast("Write what the agent should do.", "warn"); return; }
      askBtn.disabled = true; askBtn.textContent = "Reading the documents…";
      try {
        brief = await call("/api/projects/" + pid + "/brief", { instruction: instruction.value });
        showPlan();
      } catch (err) { toast(err.message, "err"); }
      askBtn.disabled = false; askBtn.textContent = "Ask the agent to plan it";
    }}, "Ask the agent to plan it");
    instruction.addEventListener("input", () => { brief = null; planBox.replaceChildren(); });
    const STEP = { read: "read documents", facts: "check facts", report: "write the answer",
                   forecast: "forecast deliveries", chain: "map shared suppliers",
                   clocks: "watch deadlines", plan: "propose vendor messages" };
    let answerInputs = [];
    function showPlan() {
      answerInputs = brief.questions.map(() => el("input", { class: "sidebar-input", maxlength: "500",
        placeholder: "Your answer (optional)" }));
      planBox.replaceChildren(...[
        el("div", { class: "pw-ask" }, el("p", {}, brief.summary)),
        el("div", { class: "pw-steps" }, ...brief.steps.map((s) => el("span", { class: "member-chip" }, STEP[s] || s))),
        brief.questions.length ? el("div", { class: "pw-questions" },
          el("p", { class: "dim small" }, "The agent would like to know (answer what you can, then run):"),
          ...brief.questions.map((q, i) => el("label", { class: "pw-question" }, el("span", {}, q), answerInputs[i])))
          : null,
        el("p", { class: "dim small" }, "Planned by " + brief.planned_by + "."),
      ].filter(Boolean));
    }
    customBox.append(instruction, el("div", { class: "btn-row" }, askBtn), planBox);

    const juniors = (p.members || []).filter((m) => m.role === "junior");
    const nameIn = el("input", { class: "sidebar-input", maxlength: "40", placeholder: "Job name, e.g. week-1-check" });
    const boxes = juniors.map((m) => el("label", { class: "pw-check" },
      el("input", { type: "checkbox", value: m.user_id }), " " + m.username));
    const run = el("div", { class: "pw-run" },
      nameIn,
      el("div", { class: "pw-assign" }, el("span", { class: "dim small" }, "Assign to:"),
        ...(boxes.length ? boxes : [el("span", { class: "dim small" }, "add juniors in step 2 first (optional)")])),
      el("button", { class: "btn primary sm", async onclick(e) {
        const name = nameIn.value.trim();
        if (!chosen) { toast("Pick a job first.", "warn"); return; }
        if (!name) { toast("Give the job a name.", "warn"); return; }
        const body = { name, job_type: chosen,
          assignees: boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => i.value) };
        e.target.disabled = true;
        try {
          if (chosen === "custom") {
            if (!instruction.value.trim()) throw new Error("Write what the agent should do.");
            if (!brief) {        // run straight away: the agent plans it without questions
              brief = await call("/api/projects/" + pid + "/brief", { instruction: instruction.value });
            }
            body.brief_id = brief.brief_id;
            body.answers = answerInputs.map((i) => i.value);
          }
          await call("/api/projects/" + pid + "/jobs", body);
          toast("The agents have started the job.", "ok");
          job = name; day = null; lastView = "";
          fillJobs((await call("/api/jobs?project_id=" + pid)).jobs);
          showTab("overview"); refresh();
        } catch (err) { toast(err.message, "err"); }
        e.target.disabled = false;
      }}, "▶ Run job with the agents"));

    agentBox.replaceChildren(...[
      el("div", { class: "pw-ask" }, el("p", {}, data.question)),
      el("div", { class: "pw-jobs" }, ...cards), customBox, hasDocs ? run : null].filter(Boolean));
  }

  // 4. jobs
  async function loadJobs() {
    const { jobs } = await call("/api/jobs?project_id=" + pid);
    const label = (t) => ({ document_check: "Document check", delivery_forecast: "Delivery forecast",
      supplier_risk: "Supplier risk map", full_watch: "Full project watch", custom: "Custom" })[t] || t || "—";
    jobsBox.replaceChildren(jobs.length ? dataTable(["Job", "Type", "Status", "Started by", ""],
      jobs.map((j) => [j.id, label(j.job_type), j.status, j.created_by || "—",
        el("button", { class: "btn ghost xs", onclick() {
          job = j.id; day = null; lastView = ""; $("job").value = j.id; showTab("overview"); refresh();
        }}, "Open")]))
      : emptyMsg(mine ? "No jobs yet. Pick one in step 3." : "No jobs have been assigned to you in this project."));
  }

  box.append(...[head,
    pwSection(1, "Documents", docsBox),
    pwSection(2, "Team", teamBox),
    mine ? pwSection(3, "What should the agents do?", agentBox) : null,
    pwSection(mine ? 4 : 3, mine ? "Jobs" : "Your jobs", jobsBox)].filter(Boolean));
  loadDocs().catch((e) => docsBox.replaceChildren(emptyMsg(e.message)));
  loadTeam();
  if (mine) loadAgent().catch((e) => agentBox.replaceChildren(emptyMsg(e.message)));
  loadJobs().catch((e) => jobsBox.replaceChildren(emptyMsg(e.message)));
  return box;
}

function uploadForm(projectId, done) {
  const vendor = el("select", { "aria-label": "Vendor" }, ...VENDORS.map((v) => el("option", { value: v }, shortVendor(v))));
  const file = el("input", { type: "file", accept: _ACCEPT_TYPES, multiple: "", "aria-label": "Documents" });
  const btn = el("button", { class: "btn primary sm", type: "button", async onclick() {
    if (!file.files.length) { toast("Choose a file first.", "warn"); return; }
    btn.disabled = true;
    try {
      for (const f of file.files) {
        const resp = await fetch("/api/projects/" + encodeURIComponent(projectId) + "/documents", {
          method: "POST",
          headers: { "X-Overseer": "1", "X-Upload-Vendor": vendor.value,
                     "X-Upload-Filename": f.name, "Content-Type": f.type || "application/octet-stream" },
          body: await f.arrayBuffer(),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(f.name + ": " + (data.error || "upload failed"));
      }
      toast("Uploaded and read.", "ok");
      file.value = ""; done();
    } catch (err) { toast(err.message, "err"); }
    btn.disabled = false;
  }}, "Upload");
  return el("div", { class: "pw-upload" },
    el("label", { class: "field" }, el("span", {}, "Vendor"), vendor),
    el("label", { class: "field" }, el("span", {}, "Files (PDF, Word or text)"), file),
    btn);
}

function showTab(name) {
  for (const b of $("tabs").querySelectorAll("button[data-tab]")) {
    b.classList.toggle("on", b.dataset.tab === name);
    $(b.dataset.tab).hidden = b.dataset.tab !== name;
  }
  if (name === "projects") renderProjectsTab();
}

async function callJSON(method, path, body) {
  const res = await fetch(path, {
    method, headers: { "Content-Type": "application/json", "X-Overseer": "1" },
    body: JSON.stringify(body || {}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

// ── BOOT ─────────────────────────────────────────────────────────────────────

initChatTab();

// If URL is /setup?token=..., show password-setup form instead of login
if (location.pathname === "/setup" && new URLSearchParams(location.search).has("token")) {
  showSetup();
} else {
  showApp().catch(showLogin);
}
