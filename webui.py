"""kuma-sync web page. Start with: python webui.py"""

import hmac
import os
import secrets
import sys
import time
from datetime import timedelta
from functools import wraps

from flask import (Flask, abort, flash, get_flashed_messages, jsonify, redirect,
                   render_template_string, request, session, url_for)

import sync

UI_USERNAME = os.environ.get("UI_USERNAME", "admin")
UI_PASSWORD = os.environ.get("UI_PASSWORD", "")
UI_PORT = int(os.environ.get("UI_PORT", "8585"))

MAX_FAILURES = 5        # Failed logins that cause a lock.
LOCK_SECONDS = 60       # Length of the lock.
_failures = {}          # {ip: (count, locked_until)}

worker = sync.Worker()
app = Flask(__name__)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)


def _load_secret_key():
    """Keep the session key in the config folder, so that logins stay after a restart."""
    path = os.path.join(sync.CONFIG_DIR, "secret.key")
    try:
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        os.makedirs(sync.CONFIG_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(key)
        os.chmod(path, 0o600)
    except OSError:
        sync.log.warning("Cannot save the session key. Logins end when the container restarts.")
    return key


app.secret_key = _load_secret_key()


@app.after_request
def security_headers(resp):
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    return resp


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf", "")
    if not hmac.compare_digest(sent.encode(), session.get("csrf", "").encode()):
        abort(400, "Form check failed. Go back, reload the page, and try again.")


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("auth"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


STYLE = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d2330;--muted:#5c6577;--line:#d9dde5;--accent:#2f6fed;--warn:#b45309;--warnbg:#fef3c7;--ok:#15803d;--bad:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--card:#1d2128;--text:#e6e9ef;--muted:#9aa3b2;--line:#323946;--accent:#6b9bff;--warn:#fbbf24;--warnbg:#3a2f0f;--ok:#4ade80;--bad:#f87171}}
*{box-sizing:border-box}body{margin:0;padding:1rem;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,sans-serif}
main{max-width:760px;margin:0 auto}h1{font-size:1.4rem;margin:.2rem 0 1rem}h2{font-size:1.05rem;margin:0 0 .6rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:1rem;margin-bottom:1rem}
label{display:block;margin:.7rem 0 .2rem;font-weight:600}.hint{color:var(--muted);font-size:.85rem;margin:0 0 .2rem}
input[type=text],input[type=number],input[type=password],textarea{width:100%;padding:.45rem;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--text);font:inherit}
.check{display:flex;gap:.5rem;align-items:flex-start;margin:.7rem 0 0;font-weight:600}.check input{margin-top:.3rem}
button{padding:.5rem 1rem;border:0;border-radius:6px;background:var(--accent);color:#fff;font:inherit;cursor:pointer}
button.plain{background:transparent;color:var(--accent);border:1px solid var(--line)}
.row{display:flex;gap:.6rem;flex-wrap:wrap;align-items:center;margin-top:.8rem}.top{display:flex;justify-content:space-between;align-items:center}
.banner{background:var(--warnbg);color:var(--warn);border-radius:6px;padding:.6rem .8rem;margin-bottom:1rem}
.msg{padding:.5rem .8rem;border-radius:6px;border:1px solid var(--line);margin-bottom:.6rem}
pre{margin:0;max-height:320px;overflow:auto;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:.6rem;font-size:.8rem;white-space:pre-wrap;word-break:break-word}
dl{display:grid;grid-template-columns:auto 1fr;gap:.2rem 1rem;margin:0}dt{color:var(--muted)}dd{margin:0;word-break:break-all}
.ok{color:var(--ok)}.bad{color:var(--bad)}
[hidden]{display:none!important}
.note{color:var(--muted);font-size:.85rem;margin:0 0 .4rem}
.pbar{height:10px;background:var(--bg);border:1px solid var(--line);border-radius:6px;overflow:hidden;margin-top:.9rem}
.pfill{height:100%;width:0;background:var(--accent);transition:width .4s ease}.pfill.bad{background:var(--bad)}
.pline{display:flex;justify-content:space-between;font-size:.85rem;color:var(--muted);margin-top:.3rem}
button:disabled{opacity:.6;cursor:default}
"""

LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>kuma-sync login</title>
<style>{{ style|safe }}</style></head><body><main style="max-width:380px">
<h1>kuma-sync</h1><div class="card">
{% for m in messages %}<div class="msg">{{ m }}</div>{% endfor %}
<form method="post" action="{{ url_for('login') }}">
<input type="hidden" name="csrf" value="{{ csrf }}">
<label for="u">User name</label><input id="u" name="username" type="text" autocomplete="username" autofocus>
<label for="p">Password</label><input id="p" name="password" type="password" autocomplete="current-password">
<div class="row"><button type="submit">Log in</button></div></form></div></main></body></html>"""

MAIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>kuma-sync</title>
<style>{{ style|safe }}</style></head><body><main>
<div class="top"><h1>kuma-sync <span class="hint">v{{ version }}</span></h1>
<form method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<button class="plain" type="submit">Log out</button></form></div>

{% for m in messages %}<div class="msg">{{ m }}</div>{% endfor %}
{% if s.dry_run %}<div class="banner"><strong>Dry run is on.</strong> The helper changes nothing in Uptime Kuma. It only writes to the log what it would do.</div>{% endif %}

<div class="card"><h2>Status</h2>
<dl><dt>State</dt><dd id="state">…</dd><dt>Last sync</dt><dd id="last">…</dd><dt>Result</dt><dd id="result">…</dd>
<dt>Uptime Kuma</dt><dd>{{ kuma_url or 'KUMA_URL is not set' }}</dd>
<dt>Folder file</dt><dd>{{ folder_file }} — <span class="{{ 'ok' if folder_ok else 'bad' }}">{{ 'found' if folder_ok else 'not found' }}</span></dd></dl>
<div id="progress" hidden>
<div class="pbar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="pbar"><div class="pfill" id="pfill"></div></div>
<div class="pline"><span id="pstage"></span><span id="ppct"></span></div></div>
<form method="post" action="{{ url_for('sync_now') }}" class="row" id="syncform"><input type="hidden" name="csrf" value="{{ csrf }}">
<button type="submit" id="syncbtn">Sync now</button></form></div>

<form method="post" action="{{ url_for('save', section='app') }}" class="card" id="app"><h2>kuma-sync settings</h2>
<p class="note">How this helper works: when it checks, which containers it uses, and whether it changes anything.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<label for="sync_interval">Sync interval (seconds)</label><p class="hint">Time between two checks. Minimum 30.</p>
<input id="sync_interval" name="sync_interval" type="number" min="30" value="{{ s.sync_interval }}">
<label for="exclude">Excluded containers</label><p class="hint">Container names. One for each line, or separated by commas.</p>
<textarea id="exclude" name="exclude" rows="3">{{ s.exclude|join('\\n') }}</textarea>
<label class="check"><input type="checkbox" name="include_stopped" {{ 'checked' if s.include_stopped }}> Also monitor stopped containers</label>
<label class="check"><input type="checkbox" name="remove_missing" {{ 'checked' if s.remove_missing }}> Delete monitors of removed containers (only monitors that this helper created)</label>
<label class="check"><input type="checkbox" name="dry_run" {{ 'checked' if s.dry_run }}> Dry run (change nothing, only write to the log)</label>
<div class="row"><button type="submit">Save kuma-sync settings</button></div></form>

<form method="post" action="{{ url_for('save', section='monitors') }}" class="card" id="monitors"><h2>Uptime Kuma monitor settings</h2>
<p class="note">What the helper gives to the monitors that it creates in Uptime Kuma. The check interval and the retries apply only to monitors that the helper creates from now on. Existing monitors do not change.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<label for="monitor_interval">Monitor interval (seconds)</label><p class="hint">Check interval of each new monitor. Minimum 20.</p>
<input id="monitor_interval" name="monitor_interval" type="number" min="20" value="{{ s.monitor_interval }}">
<label for="monitor_retries">Monitor retries</label><p class="hint">Failed checks before a new monitor is down. 0 to 10.</p>
<input id="monitor_retries" name="monitor_retries" type="number" min="0" max="10" value="{{ s.monitor_retries }}">
<label class="check"><input type="checkbox" name="folder_groups" {{ 'checked' if s.folder_groups }}> Make groups from Folder View folders</label>
<p class="hint">This setting also moves the monitors that the helper created before.</p>
<label for="ungrouped_group">Group for containers in no folder</label><p class="hint">Optional. Leave empty for no group. Used only when folder groups are on.</p>
<input id="ungrouped_group" name="ungrouped_group" type="text" maxlength="100" value="{{ s.ungrouped_group }}">
<div class="row"><button type="submit">Save monitor settings</button></div></form>

<div class="card"><h2>Log</h2><pre id="log">…</pre></div>
</main>
<script>
const $=id=>document.getElementById(id);
let pending=false,clickTime=0,timer=null;

function paint(d){
  const secs=(Date.now()-clickTime)/1000;
  if(pending&&(d.running||(d.since_finish!==null&&d.since_finish<secs+0.5)||secs>10)){pending=false;}
  const recentOk=d.ok===true&&d.since_finish!==null&&d.since_finish<5;
  const recentBad=d.ok===false&&d.since_finish!==null&&d.since_finish<60;
  const box=$("progress"),fill=$("pfill");
  let stage="",pct=0,bad=false,show=true;
  if(d.running){stage=d.stage||"Working";pct=d.percent;}
  else if(pending){stage="Starting";pct=0;}
  else if(recentOk){stage="Done";pct=100;}
  else if(recentBad){stage=d.message;pct=Math.max(d.percent,5);bad=true;}
  else{show=false;}
  box.hidden=!show;
  fill.style.width=pct+"%";fill.className="pfill"+(bad?" bad":"");
  $("pbar").setAttribute("aria-valuenow",pct);
  $("pstage").textContent=stage;$("ppct").textContent=bad?"":pct+"%";
  $("syncbtn").disabled=d.running||pending;
  return d.running||pending||recentOk||recentBad;
}

async function poll(){
  clearTimeout(timer);
  let busy=pending;
  try{
    const r=await fetch("{{ url_for('status') }}",{credentials:"same-origin"});
    if(r.status===401||r.redirected){location.reload();return;}
    if(r.ok){
      const d=await r.json();
      $("state").textContent=d.running?"Syncing now":"Idle";
      $("last").textContent=d.last_run||"Not yet";
      const res=$("result");res.textContent=d.message;res.className=d.ok===false?"bad":(d.ok?"ok":"");
      const log=$("log");const atEnd=log.scrollTop+log.clientHeight>=log.scrollHeight-20;
      log.textContent=d.log.join("\\n");if(atEnd){log.scrollTop=log.scrollHeight;}
      busy=paint(d);
    }
  }catch(e){}
  timer=setTimeout(poll,busy?1000:3000);
}

$("syncform").addEventListener("submit",async e=>{
  e.preventDefault();
  pending=true;clickTime=Date.now();
  $("syncbtn").disabled=true;
  try{
    await fetch(e.target.action,{method:"POST",body:new FormData(e.target),
      headers:{"X-Requested-With":"fetch"},credentials:"same-origin"});
  }catch(err){}
  poll();
});

poll();
</script></body></html>"""


@app.route("/login", methods=["GET", "POST"])
def login():
    ip = request.remote_addr or "?"
    if request.method == "POST":
        count, locked_until = _failures.get(ip, (0, 0.0))
        if locked_until > time.time():
            flash("Too many failed logins. Wait one minute.")
        else:
            check_csrf()
            user_ok = hmac.compare_digest(request.form.get("username", "").encode(), UI_USERNAME.encode())
            pass_ok = hmac.compare_digest(request.form.get("password", "").encode(), UI_PASSWORD.encode())
            if user_ok and pass_ok:
                _failures.pop(ip, None)
                session.clear()
                session.permanent = True
                session["auth"] = True
                return redirect(url_for("index"))
            count += 1
            _failures[ip] = (count, time.time() + LOCK_SECONDS if count >= MAX_FAILURES else 0.0)
            sync.log.warning("Failed web login from %s.", ip)
            flash("User name or password is not correct.")
    return render_template_string(
        LOGIN_PAGE, style=STYLE, csrf=csrf_token(), messages=get_flashed_messages()
    )


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    return render_template_string(
        MAIN_PAGE,
        style=STYLE,
        version=sync.__version__,
        csrf=csrf_token(),
        s=sync.load_settings(),
        messages=get_flashed_messages(),
        kuma_url=sync.KUMA_URL,
        folder_file=sync.FOLDER_FILE,
        folder_ok=os.path.isfile(sync.FOLDER_FILE),
    )


SECTIONS = {
    "app": {"title": "kuma-sync settings"},
    "monitors": {"title": "Monitor settings"},
}


def _raw_values(section, f):
    """Read only the fields of one section. A save in one section never changes the other."""
    if section == "app":
        return {
            "sync_interval": f.get("sync_interval", ""),
            "exclude": f.get("exclude", ""),
            "include_stopped": "include_stopped" in f,
            "remove_missing": "remove_missing" in f,
            "dry_run": "dry_run" in f,
        }
    return {
        "monitor_interval": f.get("monitor_interval", ""),
        "monitor_retries": f.get("monitor_retries", ""),
        "folder_groups": "folder_groups" in f,
        "ungrouped_group": f.get("ungrouped_group", ""),
    }


@app.route("/settings/<section>", methods=["POST"])
@login_required
def save(section):
    if section not in SECTIONS:
        abort(404)
    check_csrf()
    title = SECTIONS[section]["title"]
    settings, errors = sync.clean_settings(_raw_values(section, request.form), sync.load_settings())
    if errors:
        for err in errors:
            flash(err)
        flash(f"{title} not saved.")
        return redirect(url_for("index", _anchor=section))
    try:
        sync.save_settings(settings)
    except OSError as exc:
        flash(f"Cannot save the settings: {exc}. Check the /config folder mapping.")
        return redirect(url_for("index", _anchor=section))
    worker.set_interval(settings["sync_interval"])
    sync.log.info("%s saved from the web page.", title)
    flash(f"{title} saved. The next sync uses them.")
    return redirect(url_for("index", _anchor=section))


@app.route("/sync", methods=["POST"])
@login_required
def sync_now():
    check_csrf()
    worker.run_now()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    flash("Sync started. See the log below.")
    return redirect(url_for("index"))


@app.route("/api/status")
@login_required
def status():
    state = dict(worker.state)
    finished = state.pop("finished_at")
    state["since_finish"] = None if finished is None else round(time.time() - finished, 1)
    return jsonify(**state, log=list(sync.LOG_BUFFER)[-100:])


def main():
    sync.setup_logging()
    if not UI_PASSWORD:
        sync.log.error("UI_PASSWORD is empty. The web page does not start without a password.")
        sys.exit(1)
    sync.log.info("kuma-sync v%s starts. Web page on port %d.", sync.__version__, UI_PORT)
    worker.start()
    from waitress import serve
    serve(app, host="0.0.0.0", port=UI_PORT, threads=4)


if __name__ == "__main__":
    main()
