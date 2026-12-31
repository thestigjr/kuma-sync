"""kuma-sync web page. Start with: python webui.py"""

import hmac
import os
import secrets
import sys
import time
from datetime import timedelta
from functools import wraps

from flask import (Flask, abort, flash, get_flashed_messages, jsonify, redirect,
                   render_template_string, request, send_file, session, url_for)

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
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self'; "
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
main{max-width:760px;margin:0 auto}h1{font-size:1.4rem;margin:.2rem 0 1rem}h2{font-size:1.05rem;margin:0 0 .6rem}h3{font-size:.95rem;margin:.9rem 0 .1rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:1rem;margin-bottom:1rem}
label{display:block;margin:.7rem 0 .2rem;font-weight:600}.hint{color:var(--muted);font-size:.85rem;margin:0 0 .2rem;font-weight:400}
input[type=text],input[type=number],input[type=password],textarea{width:100%;padding:.45rem;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--text);font:inherit}
.check{display:flex;gap:.5rem;align-items:flex-start;margin:.7rem 0 0;font-weight:600}.check input{margin-top:.3rem}
button{padding:.5rem 1rem;border:0;border-radius:6px;background:var(--accent);color:#fff;font:inherit;cursor:pointer}
button.plain{background:transparent;color:var(--accent);border:1px solid var(--line)}
.row{display:flex;gap:.6rem;flex-wrap:wrap;align-items:center;margin-top:.8rem}.top{display:flex;justify-content:space-between;align-items:center}
.banner{background:var(--warnbg);color:var(--warn);border-radius:6px;padding:.6rem .8rem;margin-bottom:1rem}
.banner.info{background:var(--card);color:var(--text);border:1px solid var(--line)}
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
fieldset.mode{border:1px solid var(--line);border-radius:6px;padding:.2rem .8rem .8rem;margin:.7rem 0 0}fieldset.mode legend{font-weight:600;padding:0 .3rem}
.mrow{display:flex;justify-content:space-between;gap:.8rem;flex-wrap:wrap;padding:.5rem 0;border-top:1px solid var(--line)}
.minfo{flex:1;min-width:200px}.mbtns{display:flex;gap:.4rem;align-items:center;flex-wrap:wrap}
.badge{font-size:.7rem;border:1px solid var(--line);border-radius:10px;padding:.05rem .45rem;margin-left:.5rem;color:var(--muted)}
.badge.run{color:var(--ok)}.badge.stop{color:var(--warn)}.badge.k-http,.badge.k-port{color:var(--accent)}
select{padding:.35rem .5rem;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--text);font:inherit}
"""

LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>kuma-sync login</title>
<link rel="icon" type="image/png" href="{{ url_for('icon') }}">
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
<link rel="icon" type="image/png" href="{{ url_for('icon') }}">
<style>{{ style|safe }}</style></head><body data-csrf="{{ csrf }}"><main>
<div class="top"><h1>kuma-sync <span class="hint">v{{ version }}</span></h1>
<form method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<button class="plain" type="submit">Log out</button></form></div>

{% for m in messages %}<div class="msg">{{ m }}</div>{% endfor %}
{% if s.mode == 'dry_run' %}<div class="banner"><strong>Dry run is on.</strong> The helper changes nothing in Uptime Kuma. It only writes to the log what it would do.</div>{% endif %}
{% if s.mode == 'manual' %}<div class="banner info"><strong>Manual mode is on.</strong> The helper adds nothing by itself. Use the buttons in the list of containers.</div>{% endif %}

<div class="card"><h2>Status</h2>
<dl><dt>State</dt><dd id="state">…</dd><dt>Last sync</dt><dd id="last">…</dd><dt>Result</dt><dd id="result">…</dd>
<dt>Uptime Kuma</dt><dd>{{ kuma_url or 'KUMA_URL is not set' }}</dd>
<dt>Folder file</dt><dd>{{ folder_file }} — <span class="{{ 'ok' if folder_ok else 'bad' }}">{{ 'found' if folder_ok else 'not found' }}</span></dd></dl>
<div id="progress" hidden>
<div class="pbar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="pbar"><div class="pfill" id="pfill"></div></div>
<div class="pline"><span id="pstage"></span><span id="ppct"></span></div></div>
<form method="post" action="{{ url_for('sync_now') }}" class="row" id="syncform"><input type="hidden" name="csrf" value="{{ csrf }}">
<button type="submit" id="syncbtn">{{ 'Scan now' if s.mode == 'manual' else 'Sync now' }}</button></form></div>

{% if s.mode == 'manual' %}
<div class="card" id="manual"><h2>Containers that need an action</h2>
<p class="note" id="mscan">…</p><p class="note" id="mdefaults"></p>
<div class="row" style="margin-top:.2rem"><button type="button" id="addall" disabled>Do all</button></div>
<div id="mrows"></div></div>
{% endif %}

<form method="post" action="{{ url_for('save', section='app') }}" class="card" id="app"><h2>kuma-sync settings</h2>
<p class="note">How this helper works: when it checks, which containers it uses, and whether it changes anything.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<fieldset class="mode"><legend>Mode</legend>
<label class="check"><input type="radio" name="mode" value="auto" {{ 'checked' if s.mode == 'auto' }}><span>Automatic<br><span class="hint">The helper adds, changes, moves, and deletes by itself.</span></span></label>
<label class="check"><input type="radio" name="mode" value="manual" {{ 'checked' if s.mode == 'manual' }}><span>Manual<br><span class="hint">The helper only scans. You add or change each monitor with a button.</span></span></label>
<label class="check"><input type="radio" name="mode" value="dry_run" {{ 'checked' if s.mode == 'dry_run' }}><span>Dry run<br><span class="hint">The helper changes nothing. It writes to the log what it would do.</span></span></label>
</fieldset>
<label for="sync_interval">Sync interval (seconds)</label><p class="hint">Time between two checks. Minimum 30.</p>
<input id="sync_interval" name="sync_interval" type="number" min="30" value="{{ s.sync_interval }}">
<label for="exclude">Excluded containers</label><p class="hint">Container names. One for each line, or separated by commas.</p>
<textarea id="exclude" name="exclude" rows="3">{{ s.exclude|join('\\n') }}</textarea>
<label class="check"><input type="checkbox" name="include_stopped" {{ 'checked' if s.include_stopped }}> Also monitor stopped containers</label>
<label class="check"><input type="checkbox" name="remove_missing" {{ 'checked' if s.remove_missing }}><span>Delete monitors of removed containers<br><span class="hint">Only monitors that this helper created. Used only in Automatic mode.</span></span></label>
<div class="row"><button type="submit">Save kuma-sync settings</button></div></form>

<form method="post" action="{{ url_for('save', section='monitors') }}" class="card" id="monitors"><h2>Uptime Kuma monitor settings</h2>
<p class="note">What the helper gives to the monitors that it creates in Uptime Kuma. Existing monitors do not change, except for the monitor type, the server IP, and the custom addresses.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<fieldset class="mode"><legend>Monitor type</legend>
<label class="check"><input type="radio" name="monitor_type" value="service" {{ 'checked' if s.monitor_type == 'service' }}><span>Service<br><span class="hint">Checks the web page of the container (WebUI address in Unraid). Without a web page: checks the first TCP port. Without a port: checks the container.</span></span></label>
<label class="check"><input type="radio" name="monitor_type" value="docker" {{ 'checked' if s.monitor_type == 'docker' }}><span>Docker container<br><span class="hint">Checks only that the container runs.</span></span></label>
<p class="hint" style="margin-top:.6rem"><strong>If you change the type, the helper replaces the monitors that it created. Their history is lost.</strong> Automatic mode does this at the next sync. Do a dry run first.</p>
</fieldset>
<label for="server_ip">Server IP</label><p class="hint">LAN address of your server, without http:// and without a port. Used for the Service type.</p>
<input id="server_ip" name="server_ip" type="text" maxlength="254" value="{{ s.server_ip }}">
<label for="custom_addresses">Custom addresses</label><p class="hint">Optional. Used for the Service type. One line for each container: name = address. Use http://, https://, tcp://host:port, or the word docker (checks only the container).<br>Example: netdata = http://netdata:19999</p>
<textarea id="custom_addresses" name="custom_addresses" rows="4">{% for name, address in s.custom_addresses.items() %}{{ name }} = {{ address }}
{% endfor %}</textarea>
<label for="name_format">Name format</label><p class="hint">{name} = container name. {Name} = container name with a capital first letter. Example: Docker - {Name}</p>
<input id="name_format" name="name_format" type="text" maxlength="100" value="{{ s.name_format }}">
<label for="monitor_interval">Heartbeat interval (seconds)</label><p class="hint">Check interval of each new monitor. Minimum 20.</p>
<input id="monitor_interval" name="monitor_interval" type="number" min="20" value="{{ s.monitor_interval }}">
<label for="monitor_retries">Retries</label><p class="hint">Failed checks before a new monitor is down. 0 to 10.</p>
<input id="monitor_retries" name="monitor_retries" type="number" min="0" max="10" value="{{ s.monitor_retries }}">
<label for="retry_interval">Heartbeat retry interval (seconds)</label><p class="hint">Time between the retries. Minimum 20.</p>
<input id="retry_interval" name="retry_interval" type="number" min="20" value="{{ s.retry_interval }}">
<label for="resend_interval">Resend notification if down X times consecutively</label><p class="hint">0 = do not resend.</p>
<input id="resend_interval" name="resend_interval" type="number" min="0" max="1000" value="{{ s.resend_interval }}">
<label class="check"><input type="checkbox" name="use_default_notifications" {{ 'checked' if s.use_default_notifications }}><span>Use the notifications that are marked Default in Uptime Kuma<br><span class="hint">The helper reads the list from Uptime Kuma when it creates a monitor.</span></span></label>
<label for="tags">Tags</label><p class="hint">Tag names for new monitors, separated by commas. The helper creates a tag that does not exist.</p>
<input id="tags" name="tags" type="text" value="{{ s.tags|join(', ') }}">
<label class="check"><input type="checkbox" name="folder_groups" {{ 'checked' if s.folder_groups }}><span>Make groups from Folder View folders<br><span class="hint">In Automatic mode, this also moves the monitors that the helper created before.</span></span></label>
<label for="ungrouped_group">Group for containers in no folder</label><p class="hint">Optional. Leave empty for no group. Used only when folder groups are on.</p>
<input id="ungrouped_group" name="ungrouped_group" type="text" maxlength="100" value="{{ s.ungrouped_group }}">
<div class="row"><button type="submit">Save monitor settings</button></div></form>

<form method="post" action="{{ url_for('save', section='checks') }}" class="card" id="checks"><h2>Checks for each container</h2>
<p class="note">What each container is checked by, and why. <strong>Auto</strong> follows the monitor type above. <strong>Address</strong> checks the web page or the TCP port. <strong>Container</strong> checks only that the container runs.</p>
<p class="hint"><strong>If a choice changes the check type, the helper replaces the monitor that it created. The history of the old monitor is lost.</strong> Automatic mode does this at the next sync. Do a dry run first. The list shows the containers that the helper monitors now.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
{% if checks_error %}<div class="msg bad">{{ checks_error }}</div>{% endif %}
{% if not checks and not checks_error %}<p class="note">No containers to show.</p>{% endif %}
{% for r in checks %}<div class="mrow"><div class="minfo">
<div><strong>{{ r.container }}</strong><span class="badge k-{{ r.kind }}">{{ r.kind_label }}</span>{% if not r.running %}<span class="badge stop">stopped</span>{% endif %}</div>
<div class="hint">Checks: {{ r.checks }} · {{ r.reason }}</div>
{% if r.other %}<div class="hint">{{ r.other }}</div>{% endif %}</div>
<div class="mbtns"><select name="ov:{{ r.container }}" aria-label="Check for {{ r.container }}">
<option value="auto" {{ 'selected' if r.override == 'auto' }}>Auto</option>
<option value="address" {{ 'selected' if r.override == 'address' }}>Address</option>
<option value="container" {{ 'selected' if r.override == 'container' }}>Container</option></select></div></div>
{% endfor %}
<div class="row"><button type="submit">Save container checks</button></div></form>

<div class="card"><h2>Log</h2><pre id="log">…</pre></div>
</main>
<script>
const $=id=>document.getElementById(id);
const CSRF=document.body.dataset.csrf;
let pending=false,clickTime=0,timer=null,seenVersion=-1;

function el(tag,cls,text){const e=document.createElement(tag);if(cls){e.className=cls;}if(text!==undefined){e.textContent=text;}return e;}
function post(url,fields){
  const fd=new FormData();fd.append("csrf",CSRF);fields.forEach(f=>fd.append(f[0],f[1]));
  return fetch(url,{method:"POST",body:fd,headers:{"X-Requested-With":"fetch"},credentials:"same-origin"});
}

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

/* ---- manual mode: list of containers that need an action ---- */
const ACTIONS={add:"Add monitor",replace:"Replace monitor",update:"Change address"};
function rowFor(i,d){
  const row=el("div","mrow");row.dataset.container=i.container;row.dataset.action=i.action;
  const info=el("div","minfo");
  const top=el("div");top.appendChild(el("strong",null,i.container));
  top.appendChild(el("span","badge "+(i.running?"run":"stop"),i.running?"running":"stopped"));
  info.appendChild(top);
  info.appendChild(el("div","hint","Checks: "+i.checks));
  if(i.action==="replace"){info.appendChild(el("div","hint","Replaces the old monitor. Its history is lost."));}
  else if(i.action==="update"){info.appendChild(el("div","hint","Changes the address of the monitor. The history stays."));}
  else{info.appendChild(el("div","hint","Monitor name: "+i.monitor_name+" · "+d.line));}
  info.appendChild(el("div","hint mmsg"));
  const btns=el("div","mbtns");
  const add=el("button",null,ACTIONS[i.action]||"Add monitor");add.type="button";add.className="addbtn";add.onclick=()=>addOne(row,i.container);
  const ex=el("button","plain","Exclude");ex.type="button";ex.className="plain exbtn";ex.onclick=()=>excludeOne(row,i.container);
  btns.appendChild(add);btns.appendChild(ex);row.appendChild(info);row.appendChild(btns);
  return row;
}
function setBusy(row,on,text){
  row.querySelectorAll("button").forEach(b=>{b.disabled=on;});
  if(text!==undefined){row.querySelector(".mmsg").textContent=text;row.querySelector(".mmsg").className="hint mmsg";}
}
function showRow(row,text,bad){const m=row.querySelector(".mmsg");m.textContent=text;m.className="hint mmsg "+(bad?"bad":"ok");}
function removeRow(row){
  const sec=row.parentElement;row.remove();
  if(!sec.querySelector(".mrow")){sec.remove();}
  const left=document.querySelectorAll(".mrow").length;
  $("addall").disabled=left===0;
  if(left===0){$("mrows").appendChild(el("p","note","Every container has a correct monitor."));}
}
async function loadPending(){
  if(!$("manual")){return;}
  const r=await fetch("/api/pending",{credentials:"same-origin"});
  if(!r.ok){return;}
  const d=await r.json();seenVersion=d.version;
  $("mscan").textContent=d.scanned_at?("Last scan: "+d.scanned_at):"No scan yet. Select Scan now.";
  $("mdefaults").textContent=d.defaults;
  const box=$("mrows");box.textContent="";
  $("addall").disabled=d.items.length===0;
  if(!d.items.length){if(d.scanned_at){box.appendChild(el("p","note","Every container has a correct monitor."));}return;}
  const groups={};
  d.items.forEach(i=>{const g=i.group||"No group";(groups[g]=groups[g]||[]).push(i);});
  const names=Object.keys(groups).filter(g=>g!=="No group").sort();
  if(groups["No group"]){names.push("No group");}
  names.forEach(g=>{
    const sec=el("div","grp");sec.appendChild(el("h3",null,g));
    groups[g].forEach(i=>sec.appendChild(rowFor(i,d)));box.appendChild(sec);
  });
}
async function callJson(url,fields){
  const r=await post(url,fields);let d={};
  try{d=await r.json();}catch(e){}
  if(d.version!==undefined){seenVersion=d.version;}
  return {ok:r.ok,data:d,status:r.status};
}
async function addOne(row,name){
  setBusy(row,true,"Working…");
  try{
    const r=await callJson("/manual/add",[["container",name]]);
    const res=(r.data.results||[])[0];
    if(r.ok&&res&&res.ok){showRow(row,res.message,false);setTimeout(()=>removeRow(row),1500);}
    else{setBusy(row,false);showRow(row,(res&&res.message)||r.data.message||("Error "+r.status),true);}
  }catch(e){setBusy(row,false);showRow(row,"The request failed.",true);}
  poll();
}
async function excludeOne(row,name){
  setBusy(row,true,"Excluding…");
  try{
    const r=await callJson("/manual/exclude",[["container",name]]);
    if(r.ok&&r.data.ok){showRow(row,"Excluded.",false);setTimeout(()=>removeRow(row),1000);}
    else{setBusy(row,false);showRow(row,r.data.message||("Error "+r.status),true);}
  }catch(e){setBusy(row,false);showRow(row,"The request failed.",true);}
}
async function addAll(){
  const rows=Array.from(document.querySelectorAll(".mrow"));
  const count=a=>rows.filter(r=>r.dataset.action===a).length;
  let question="Add "+count("add")+", replace "+count("replace")+", and change the address of "+count("update")+" monitors?";
  if(count("replace")){question+=" The history of the replaced monitors is lost.";}
  if(!rows.length||!confirm(question)){return;}
  $("addall").disabled=true;
  rows.forEach(r=>setBusy(r,true,"Waiting…"));
  try{
    const r=await callJson("/manual/add",rows.map(r=>["container",r.dataset.container]));
    const byName={};(r.data.results||[]).forEach(x=>{byName[x.container]=x;});
    rows.forEach(row=>{
      const res=byName[row.dataset.container];
      if(res&&res.ok){showRow(row,res.message,false);setTimeout(()=>removeRow(row),1500);}
      else{setBusy(row,false);showRow(row,res?res.message:(r.data.message||"No result."),true);}
    });
  }catch(e){rows.forEach(row=>{setBusy(row,false);showRow(row,"The request failed.",true);});}
  if($("mrows").querySelector(".mrow")){$("addall").disabled=false;}
  poll();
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
      busy=paint(d)||d.running;
      if($("manual")&&d.pending_version!==seenVersion&&!d.running){loadPending();}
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
if($("addall")){$("addall").addEventListener("click",addAll);}

poll();
</script></body></html>"""


def describe_defaults(s):
    """Text for the list of containers: what a new monitor gets."""
    parts = [
        "service check" if s["monitor_type"] == "service" else "Docker container check",
        f"check every {s['monitor_interval']} s",
        f"{s['monitor_retries']} retries",
        f"retry every {s['retry_interval']} s",
        "no resend" if s["resend_interval"] == 0 else f"resend after {s['resend_interval']} down checks",
        "default notifications" if s["use_default_notifications"] else "no notifications",
    ]
    if s["tags"]:
        parts.append("tags: " + ", ".join(s["tags"]))
    return "New monitors get: " + ", ".join(parts) + "."


ICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kuma-sync.png")


@app.route("/icon.png")
@app.route("/favicon.ico")
def icon():
    """The icon of the page. No login needed, because the login page shows it too."""
    if not os.path.isfile(ICON_FILE):
        abort(404)
    return send_file(ICON_FILE, mimetype="image/png", max_age=86400)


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
    settings = sync.load_settings()
    try:
        checks, checks_error = sync.plan(settings), ""
    except Exception as exc:  # The page must work if Docker does not answer.
        checks, checks_error = [], f"Cannot read the Docker containers: {exc}"
    return render_template_string(
        MAIN_PAGE,
        style=STYLE,
        version=sync.__version__,
        csrf=csrf_token(),
        s=settings,
        checks=checks,
        checks_error=checks_error,
        messages=get_flashed_messages(),
        kuma_url=sync.KUMA_URL,
        folder_file=sync.FOLDER_FILE,
        folder_ok=os.path.isfile(sync.FOLDER_FILE),
    )


SECTIONS = {
    "app": {"title": "kuma-sync settings"},
    "monitors": {"title": "Monitor settings"},
    "checks": {"title": "Container checks"},
}


def _raw_values(section, f, old):
    """Read only the fields of one section. A save in one section never changes the other."""
    if section == "checks":
        # The form has only the containers in the list. The choices for other containers stay.
        overrides = dict(old["overrides"])
        for key, value in f.items():
            if key.startswith("ov:"):
                if value in sync.OVERRIDE_VALUES:
                    overrides[key[3:]] = value
                else:
                    overrides.pop(key[3:], None)
        return {"overrides": overrides}
    if section == "app":
        return {
            "mode": f.get("mode", ""),
            "sync_interval": f.get("sync_interval", ""),
            "exclude": f.get("exclude", ""),
            "include_stopped": "include_stopped" in f,
            "remove_missing": "remove_missing" in f,
        }
    return {
        "monitor_type": f.get("monitor_type", ""),
        "server_ip": f.get("server_ip", ""),
        "custom_addresses": f.get("custom_addresses", ""),
        "name_format": f.get("name_format", ""),
        "monitor_interval": f.get("monitor_interval", ""),
        "monitor_retries": f.get("monitor_retries", ""),
        "retry_interval": f.get("retry_interval", ""),
        "resend_interval": f.get("resend_interval", ""),
        "use_default_notifications": "use_default_notifications" in f,
        "tags": f.get("tags", ""),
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
    old = sync.load_settings()
    settings, errors = sync.clean_settings(_raw_values(section, request.form, old), old)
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
    if settings["mode"] == "manual" and old["mode"] != "manual":
        worker.run_now()  # Fill the list of containers.
        flash("Manual mode is on. A scan starts now.")
    elif settings["mode"] == "manual" and section in ("monitors", "checks"):
        worker.run_now()  # The type, the addresses, or the checks can be different now.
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


def _manual_only():
    """Return an error response if manual mode is off."""
    if sync.load_settings()["mode"] != "manual":
        return jsonify(ok=False, message="Manual mode is not on.", results=[],
                       version=worker.pending_version), 409
    return None


@app.route("/manual/add", methods=["POST"])
@login_required
def manual_add():
    check_csrf()
    refused = _manual_only()
    if refused:
        return refused
    if request.form.get("all") == "1":
        names = None
    else:
        names = [n.strip() for n in request.form.getlist("container") if n.strip()][:200]
        if not names:
            return jsonify(ok=False, message="No container given.", results=[],
                           version=worker.pending_version), 400
    results = worker.add_manual(names)
    return jsonify(results=results, version=worker.pending_version)


@app.route("/manual/exclude", methods=["POST"])
@login_required
def manual_exclude():
    check_csrf()
    refused = _manual_only()
    if refused:
        return refused
    name = request.form.get("container", "").strip()
    if name not in {p["container"] for p in worker.pending}:
        return jsonify(ok=False, message="This container is not in the list.",
                       version=worker.pending_version), 404
    settings = sync.load_settings()
    if name not in settings["exclude"]:
        settings["exclude"].append(name)
    try:
        sync.save_settings(settings)
    except OSError as exc:
        return jsonify(ok=False, message=f"Cannot save the settings: {exc}",
                       version=worker.pending_version), 500
    worker.remove_pending([name])
    sync.log.info('Container "%s" added to the excluded containers from the web page.', name)
    return jsonify(ok=True, version=worker.pending_version)


@app.route("/api/pending")
@login_required
def pending_api():
    s = sync.load_settings()
    return jsonify(
        items=worker.pending,
        scanned_at=worker.scanned_at,
        version=worker.pending_version,
        line=f"check every {s['monitor_interval']} s, {s['monitor_retries']} retries",
        defaults=describe_defaults(s),
    )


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
    # A long channel timeout, because "Do all" can take a while.
    serve(app, host="0.0.0.0", port=UI_PORT, threads=4, channel_timeout=300)


if __name__ == "__main__":
    main()
