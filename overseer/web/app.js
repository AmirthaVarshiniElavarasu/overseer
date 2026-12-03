"use strict";
// Everything from documents and models is shown as text, never as markup.
const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== null && value !== false) node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

let job = null;
let day = null;
let timer = null;
let lastView = "";

async function call(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Overseer": "1" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json();
  if (response.status === 401 && path !== "/api/login") showLogin();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

function showLogin() {
  clearTimeout(timer);
  $("app").hidden = true;
  $("login").hidden = false;
}

async function showApp() {
  const data = await call("/api/jobs");
  $("login").hidden = true;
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
  $("job").replaceChildren(...names.map((n) => el("option", { value: n }, n)));
  if (job) $("job").value = job;
}

function table(headings, rows) {
  if (!rows.length) return el("p", { class: "muted" }, "Nothing yet.");
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ...headings.map((h) => el("th", {}, h)))),
    el("tbody", {}, ...rows.map((cells) => el("tr", {}, ...cells.map((c) => el("td", {}, c)))))));
}

const tag = (text, kind) => el("span", { class: "tag " + kind }, text);
const money = (n) => (n === null ? "needs a date first" : "INR " + n.toLocaleString("en-IN"));

function tile(label, value, kind = "") {
  return el("div", { class: "card tile " + kind }, el("b", {}, String(value)), el("span", {}, label));
}

function overview(view) {
  const status = view.status;
  const { delivered, unique } = view.integrity;
  const pending = view.approvals.filter((a) => a.status === "pending").length;
  const dayPicker = el("input", {
    type: "number", min: 1, max: view.days, value: status.day || 1,
    onchange: (e) => { day = Number(e.target.value) || null; refresh(); },
  });
  const risk = { match: "ok", flag: "warn", cannot_match: "bad" };
  const word = { match: "On track", flag: "At risk", cannot_match: "No firm date" };
  $("overview").replaceChildren(
    el("div", { class: "tiles" },
      tile("vendors at risk", status.at_risk.length, status.at_risk.length ? "warn" : ""),
      tile("waiting for you", pending, pending ? "warn" : ""),
      tile("messages delivered", delivered),
      tile("duplicates", delivered - unique, delivered - unique ? "bad" : "ok")),
    el("h2", {}, "Vendor delivery forecast"),
    table(["Vendor", "State", "Quoted", "Expected", "Days spare", "Slip", "Value of asking"],
      status.forecasts.map((f) => [f.vendor, tag(word[f.status], risk[f.status]),
        f.quoted_date || "-", f.adjusted_date || "-",
        f.spare_days === null ? "-" : String(f.spare_days),
        "x" + f.slip_ratio.toFixed(2), money(f.question_value_inr)])),
    el("p", { class: "muted" }, "Spare days are measured against the original 1 June 2027 target. Delay and mitigation costs are assumed figures. Delivery history is synthetic."),
    el("h2", {}, "Deadlines"),
    el("p", { class: "muted" }, `Energization ${status.energization}. Simulated date ${status.date}.`),
    table(["Due", "Vendor", "Deadline", "State", "From", "Set by"],
      status.clocks.map((c) => [c.due_date, c.vendor, c.name.replaceAll("_", " "),
        tag(c.status === "fired" ? "Action needed" : "Running", c.status === "fired" ? "bad" : "ok"),
        c.source_doc, c.trigger_event])),
    el("h2", {}, "Daily status "), el("label", {}, "Day ", dayPicker,
      el("button", { class: "plain", onclick: () => { day = null; refresh(); } }, "Latest")),
    el("p", {}, status.answer),
    el("ul", {}, ...(status.happened.length ? status.happened : ["Nothing happened on this day."])
      .map((line) => el("li", {}, line))));
}

function approvals(view) {
  const pending = view.approvals.filter((a) => a.status === "pending");
  $("count").hidden = !pending.length;
  $("count").textContent = pending.length;
  const cards = view.approvals.map((a) => {
    const review = a.payload.review || {};
    const card = el("div", { class: "card" }, el("h3", {}, a.description, " ",
      tag(a.status, a.status === "pending" ? "warn" : a.status === "approved" ? "ok" : "bad")),
      ...(review.warnings || []).map((w) => el("p", { class: "alert" }, "WARNING: " + w)),
      review.unverified_planner_reason
        ? el("p", { class: "muted" }, "Model's reason (not verified): " + review.unverified_planner_reason) : null,
      el("p", {}, "Will be sent:"),
      el("pre", {}, JSON.stringify(a.payload.payload, null, 2)));
    if (a.status !== "pending") return card;
    const name = el("input", { placeholder: "Your name", maxlength: 60 });
    const password = el("input", { type: "password", placeholder: "Password" });
    const confirm = el("input", { placeholder: "Type yes" });
    const note = el("p", { class: "error" });
    const send = (decision) => async () => {
      try {
        await call("/api/approvals/" + a.id,
          { decision, name: name.value, password: password.value, confirm: confirm.value });
        lastView = "";
        refresh();
      } catch (error) { note.textContent = error.message; }
    };
    card.append(el("div", { class: "decide" }, name, password, confirm,
      el("button", { onclick: send("approve") }, "Approve"),
      el("button", { class: "danger", onclick: send("reject") }, "Reject")), note);
    return card;
  });
  $("approvals").replaceChildren(...(cards.length ? cards
    : [el("p", { class: "muted" }, "Nothing needs your approval.")]));
}

function render(view) {
  $("progress").value = view.days_done;
  $("state").textContent = `Day ${view.days_done} of ${view.days}: ` + (view.running ? "running"
    : view.days_done === view.days ? "finished"
      : view.stopped_by_you ? "process killed. Press Start or resume." : "stopped");
  $("start").disabled = view.running;
  $("stop").disabled = !view.running;
  $("problem").textContent = view.problem || "";

  // Redraw only when something changed, so a half-filled approval form survives.
  const key = JSON.stringify([view.status, view.approvals, view.sent, view.facts.length, view.log.length]);
  if (key === lastView) return;
  lastView = key;
  overview(view);
  approvals(view);
  $("messages").replaceChildren(el("h2", {}, "Outbox"),
    table(["To", "Type", "State", "Message"], view.sent.map((m) => [m.recipient, m.action_type,
      tag(m.status, m.status === "sent" ? "ok" : m.status === "failed" ? "bad" : "warn"),
      m.payload.message || JSON.stringify(m.payload)])));
  $("evidence").replaceChildren(el("h2", {}, "Facts and the exact text they came from"),
    table(["Vendor", "Document", "Field", "Value", "Source text"],
      view.facts.map((f) => [f.vendor, f.doc_name, f.field, f.value, f.source_text])));
  $("activity").replaceChildren(el("h2", {}, "Audit log"),
    table(["Day", "Action", "Detail"],
      view.log.map((r) => [r.day === null ? "-" : String(r.day), r.action, r.detail])));
}

async function refresh() {
  clearTimeout(timer);
  if (!job) return;
  let again = false;
  try {
    const view = await call("/api/jobs/" + encodeURIComponent(job) + (day ? "?day=" + day : ""));
    if (view.job) render(view);
    else {
      $("state").textContent = view.running ? "Starting..." : "Could not start";
      $("problem").textContent = view.problem || "";
      $("start").disabled = view.running;
      $("stop").disabled = !view.running;
    }
    again = view.running;
  } catch (error) { $("state").textContent = error.message; }
  if (again) timer = setTimeout(refresh, 1000);
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await call("/api/login", { password: $("password").value });
    $("password").value = "";
    $("login-error").textContent = "";
    await showApp();
  } catch (error) { $("login-error").textContent = error.message; }
});
$("signout").addEventListener("click", async () => { await call("/api/logout", {}); location.reload(); });
$("job").addEventListener("change", (e) => {
  job = e.target.value; day = null; lastView = ""; $("name").value = job; refresh();
});
$("start").addEventListener("click", async () => {
  try {
    await call("/api/jobs", { name: $("name").value.trim(), pace: 1 });
    job = $("name").value.trim(); day = null; lastView = "";
    fillJobs((await call("/api/jobs")).jobs);
    refresh();
  } catch (error) { $("problem").textContent = error.message; }
});
$("stop").addEventListener("click", async () => {
  try { await call("/api/jobs/" + encodeURIComponent(job) + "/stop", {}); refresh(); }
  catch (error) { $("problem").textContent = error.message; }
});
$("tabs").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  for (const other of $("tabs").children) {
    other.classList.toggle("on", other === button);
    $(other.dataset.tab).hidden = other !== button;
  }
});

showApp().catch(showLogin);
