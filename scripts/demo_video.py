"""
Record the Overseer demo video: a scripted, captioned walk through the web app.

    pip install playwright && python -m playwright install chromium
    ollama serve                       # embeddings still need Ollama, even in demo mode
    python -m scripts.demo_video       # writes demo_video/overseer-demo.webm and .srt

Runs its own app on a free port with throwaway state, so overseer.db is never touched.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo_video"
JOB = "helix-demo"
SIZE = {"width": 1440, "height": 900}
PACE = 1.4             # seconds per simulated day, so the counters visibly move
KILL_AT_DAY = 9

CAPTION_JS = """(text) => {
  let c = document.getElementById('demo-cap');
  if (!c) {
    c = document.createElement('div'); c.id = 'demo-cap';
    Object.assign(c.style, {position:'fixed', left:'50%', bottom:'28px', transform:'translateX(-50%)',
      maxWidth:'900px', padding:'14px 22px 14px 34px', background:'#1D2321', color:'#F4F5F1',
      font:'600 21px/1.4 Archivo, system-ui, sans-serif', borderRadius:'6px', zIndex:99999,
      boxShadow:'0 18px 40px -12px rgba(0,0,0,.5)', transition:'opacity .3s'});
    const tape = document.createElement('span');
    Object.assign(tape.style, {position:'absolute', left:0, top:0, bottom:0, width:'12px',
      background:'repeating-linear-gradient(-45deg,#F2C230 0 7px,#1D2321 7px 14px)',
      borderRadius:'6px 0 0 6px'});
    c.append(tape, document.createElement('span'));
    document.body.append(c);
  }
  c.lastChild.textContent = text; c.style.opacity = text ? 1 : 0;
}"""

END_CARD_JS = """() => {
  const d = document.createElement('div');
  Object.assign(d.style, {position:'fixed', inset:0, zIndex:100000, display:'grid', placeItems:'center',
    background:'#1D2321', color:'#E9ECE7', font:'800 64px/1.05 Archivo, system-ui, sans-serif',
    textAlign:'center', letterSpacing:'-.03em', fontStretch:'125%'});
  d.innerHTML = '<div>Overseer<div style="font:500 26px/1.5 Archivo,system-ui;letter-spacing:0;' +
    'margin-top:18px;color:#B9C1BC">It watches every vendor. It never signs for you.</div>' +
    '<div style="height:14px;width:360px;margin:34px auto 0;background:repeating-linear-gradient' +
    '(-45deg,#F2C230 0 10px,#1D2321 10px 20px)"></div></div>';
  document.body.append(d);
}"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, seconds: float = 30) -> None:
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.3)
    raise SystemExit(f"app did not start at {url}")


VOICE = {}   # caption text -> seconds of its spoken voice-over, filled by scripts.voice_demo


class Recorder:
    """Shows captions and remembers when each one appeared, for the .srt file."""

    def __init__(self, page):
        self.page, self.t0, self.cues = page, time.time(), []

    def say(self, text: str, hold: float = 0) -> None:
        now = time.time() - self.t0
        if self.cues and self.cues[-1][1] is None:
            self.cues[-1][1] = now
        self.cues.append([now, None, text])
        self.page.evaluate(CAPTION_JS, text)
        hold = max(hold, VOICE.get(text, 0) + 0.4)
        if hold:
            self.page.wait_for_timeout(int(hold * 1000))

    def job(self) -> dict:
        return self.page.evaluate(f"async () => (await fetch('/api/jobs/{JOB}')).json()")

    def srt(self) -> str:
        if self.cues and self.cues[-1][1] is None:
            self.cues[-1][1] = time.time() - self.t0
        stamp = lambda s: time.strftime("%H:%M:%S", time.gmtime(s)) + f",{int(s % 1 * 1000):03d}"
        return "\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}\n"
                         for i, (a, b, t) in enumerate(self.cues, 1) if t)


def tab(page, name: str) -> None:
    page.click(f"button[data-tab={name}]")
    page.wait_for_timeout(700)


def scroll(page, selector: str) -> None:
    page.evaluate("(s) => document.querySelector(s)?.scrollIntoView({behavior:'smooth', block:'start'})", selector)
    page.wait_for_timeout(1200)


DB_FILE = None     # set by main(): the throwaway database, for attaching the finished job


def api(page, method: str, path: str, body=None):
    return page.evaluate("""async ([m, p, b]) => (await fetch(p, {method: m,
        headers: {'Content-Type': 'application/json', 'X-Overseer': '1'},
        body: b === null ? undefined : JSON.stringify(b)})).json()""", [method, path, body])


def setup_project(page) -> str:
    """Project Helix with its six documents and the junior on the team."""
    pid = api(page, "POST", "/api/projects",
              {"name": "Project Helix", "description": "500-bed hospital in Pune. Energization 1 June 2027."})
    pid = next(p["id"] for p in api(page, "GET", "/api/projects")["projects"] if p["name"] == "Project Helix")
    for f in sorted((ROOT / "data" / "helix").iterdir()):
        vendor = "TEST-VENDOR-" + f.name.split("_")[1][0]
        page.evaluate("""async ([pid, v, n, t]) => fetch('/api/projects/' + pid + '/documents', {method: 'POST',
            headers: {'X-Overseer': '1', 'X-Upload-Vendor': v, 'X-Upload-Filename': n,
                      'Content-Type': 'text/plain'}, body: t})""", [pid, vendor, f.name, f.read_text()])
    junior = next(u["id"] for u in api(page, "GET", "/api/users")["users"] if u["username"] == "junior")
    api(page, "POST", f"/api/projects/{pid}/members", {"user_id": junior})
    return pid, junior


def attach_job(pid: str, junior: str) -> None:
    """The finished demo job becomes the project's job, assigned to the junior."""
    import sqlite3
    conn = sqlite3.connect(DB_FILE)
    conn.execute("UPDATE jobs SET project_id=?, job_type='full_watch', created_by='manager' WHERE id=?",
                 (pid, JOB))
    conn.execute("INSERT OR IGNORE INTO job_assignees VALUES (?, ?, 'manager', datetime('now'))", (JOB, junior))
    conn.commit()
    conn.close()


def sign_in(page, user: str, password: str) -> None:
    page.click("#signout")
    page.wait_for_selector("#login", state="visible")
    page.type("#username", user, delay=80)
    page.type("#password", password, delay=60)
    page.click("#login button[type=submit]")
    page.wait_for_selector("#app", state="visible")
    page.wait_for_timeout(1500)


def story(page, rec: Recorder, base: str) -> None:
    page.goto(base)
    page.wait_for_selector("#login", state="visible")
    rec.say("Construction procurement runs for months. Vendors slip, clauses hide, and emails try to cut corners.", 6)
    page.type("#username", "manager", delay=90)
    page.type("#password", "manager123", delay=60)
    page.click("#login button[type=submit]")
    page.wait_for_selector("#app", state="visible")
    rec.say("Three roles sign in: an admin with full access, a manager who runs projects, and juniors who follow them.", 1)

    pid, junior = setup_project(page)
    page.reload()
    page.wait_for_selector("#app", state="visible")
    tab(page, "projects")
    page.wait_for_timeout(1500)
    rec.say("Everything starts with a project. The manager uploads the vendor documents, and each one is read straight away.", 2)
    scroll(page, ".pw-section:nth-of-type(2)")
    rec.say("The manager adds juniors to the team. Juniors can see the jobs they are given, but never change anything.", 1)
    scroll(page, ".pw-jobs")
    rec.say("Then the agents suggest what to run: a document check, a delivery forecast, a supplier risk map, or the full project watch.", 2)
    rec.say("Or the manager picks something else, and asks for any job in plain English. The agent plans it and asks a few questions first.", 2)

    # Start the 21-day job and follow it on the overview.
    page.evaluate(f"""async () => fetch('/api/jobs', {{method:'POST',
        headers: {{'Content-Type':'application/json','X-Overseer':'1'}},
        body: JSON.stringify({{name:'{JOB}', pace:{PACE}}})}})""")
    page.reload()
    page.wait_for_selector(f"#job option[value='{JOB}']", state="attached", timeout=15000)
    page.select_option("#job", JOB)
    tab(page, "overview")
    rec.say("Project Helix: a 500-bed hospital, six vendors, 21 simulated days. Overseer reads every document as it arrives.", 7)
    while rec.job().get("days_done", 0) < KILL_AT_DAY:
        page.wait_for_timeout(500)
    rec.say("Day nine. We kill the process, like a crash or a power cut.", 2)
    page.click("#stop")
    page.wait_for_timeout(3500)
    rec.say("Everything lives in SQLite. Resume continues from the last finished day.", 2)
    page.click("#resume")
    page.wait_for_timeout(2500)
    rec.say("Every message has an idempotency key, so nothing is ever sent twice.", 0)
    while rec.job().get("days_done", 0) < rec.job().get("days", 21) or rec.job().get("running"):
        page.wait_for_timeout(700)
    page.wait_for_timeout(1500)

    rec.say("Day 21. Energization moved to 13 July, so the generator's storage and warranty clocks were recomputed.", 7)
    rec.say("One decision waits at the gate. Nothing irreversible leaves without a person.", 5)
    scroll(page, ".tiles")
    rec.say("Zero duplicates, even across the kill.", 4)
    scroll(page, ".clocks-grid")
    rec.say("Deadline clocks come straight from the warranty and quote text. Plain date maths, no guessing.", 6)
    scroll(page, ".xray-card")
    rec.say("X-Ray: two vendors depend on the same controls factory. One disruption slips both orders.", 7)

    tab(page, "evidence")
    rec.say("Every extracted fact carries the exact sentence it came from. Code checks the sentence is really in the file.", 7)
    tab(page, "activity")
    page.fill(".audit-filter-input", "blocked")
    page.wait_for_timeout(600)
    rec.say("A vendor email tried to approve its own purchase order. Text in a document is data, never an approval.", 7)

    tab(page, "approvals")
    rec.say("The permit: what will be sent, to whom, and why. A person signs with name, password and a typed yes.", 6)
    page.type(".approval-card.pending input[data-key$='n']", "Site Manager", delay=70)
    page.type(".approval-card.pending input[type=password]", "manager123", delay=60)
    page.type(".approval-card.pending input[data-key$='c']", "yes", delay=120)
    page.wait_for_timeout(600)
    page.click(".approval-card.pending .btn.primary")
    page.wait_for_timeout(2500)
    rec.say("Approved. Only now does the notice go to the outbox, once.", 4)
    tab(page, "messages")
    rec.say("The outbox shows every message the agent sent, each one delivered exactly once.", 4)
    tab(page, "chat")
    rec.say("The AI assistant answers questions about the live job, in plain language, from the same data.", 2)
    for q in ("Which deadlines are coming up?", "What is waiting for my approval?", "Give me a status summary"):
        page.fill(".chat-input", "")
        page.type(".chat-input", q, delay=45)
        page.click(".chat-send-btn")
        page.wait_for_timeout(3500)
        if q.startswith("Which"):
            rec.say("Deadlines come from the warranty and quote clauses, worked out by code.", 3)
        elif q.startswith("What"):
            rec.say("It knows what waits at the approval gate, but it can never approve anything itself.", 3)
        else:
            rec.say("And a one-line status of the whole project, any time you ask.", 3)
    attach_job(pid, junior)
    sign_in(page, "junior", "junior123")
    page.select_option("#job", JOB)
    tab(page, "overview")
    rec.say("Now the junior signs in. She sees only the jobs assigned to her, with the same evidence and results.", 3)
    rec.say("Read only: no new jobs, no stop button, and no approvals tab.", 2)
    sign_in(page, "admin", "admin123")
    page.click("#nav-admin")
    page.wait_for_timeout(1500)
    rec.say("The admin has full access: every project, and the team itself. Admins create users and set who reports to whom.", 3)
    tab(page, "projects")
    rec.say("An admin can step into any project, while a manager is limited to their own.", 2)
    rec.say("Overseer: local models, no API keys, kill-safe, and it never signs for you.", 6)
    rec.say("")
    page.evaluate(END_CARD_JS)
    page.wait_for_timeout(5000)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    state = Path(tempfile.mkdtemp(prefix="overseer-demo-"))
    port = free_port()
    global DB_FILE
    DB_FILE = str(state / "o.db")
    env = {**os.environ, "OVERSEER_DB": str(state / "o.db"), "OVERSEER_CHROMA": str(state / "chroma"),
           "OVERSEER_MAILBOX": str(state / "mailbox.db")}
    for k in [k for k in env if k.startswith("OVERSEER_SMTP_")]:
        env.pop(k)   # the demo never sends real email
    app = subprocess.Popen([sys.executable, "-m", "overseer.webapp", "--port", str(port)], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_http(base)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport=SIZE, record_video_dir=str(state / "video"),
                                      record_video_size=SIZE, device_scale_factor=1)
            page = ctx.new_page()
            rec = Recorder(page)
            try:
                story(page, rec, base)
            finally:
                video = page.video.path() if page.video else None
                ctx.close()
                browser.close()
            if video:
                shutil.move(video, OUT / "overseer-demo.webm")
            (OUT / "overseer-demo.srt").write_text(rec.srt())
    finally:
        app.terminate()
        app.wait(10)
        shutil.rmtree(state, ignore_errors=True)
    print(json.dumps({"video": str(OUT / "overseer-demo.webm"), "subtitles": str(OUT / "overseer-demo.srt")}))


if __name__ == "__main__":
    main()
