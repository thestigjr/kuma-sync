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
details.card>summary{cursor:pointer;list-style:none;border-radius:4px}details.card>summary::-webkit-details-marker{display:none}
details.card>summary h2{display:inline;margin:0}details.card>summary h2::before{content:"▸ ";color:var(--muted,#888)}
details.card[open]>summary{margin-bottom:.6rem}details.card[open]>summary h2::before{content:"▾ "}
details.card>summary:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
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
.seg{align-items:center}.seg button{background:var(--bg);color:var(--text);border:1px solid var(--line)}.seg button[aria-pressed=true]{background:var(--accent);color:#fff;border-color:var(--accent)}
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

<details class="card" id="status-card" data-open="1"><summary><h2>Status</h2></summary>
<dl><dt>State</dt><dd id="state">…</dd><dt>Last sync</dt><dd id="last">…</dd><dt>Result</dt><dd id="result">…</dd>
<dt>Uptime Kuma</dt><dd>{{ kuma_url or 'KUMA_URL is not set' }}</dd>
<dt>Folder file</dt><dd>{{ folder_file }} — <span class="{{ 'ok' if folder_ok else 'bad' }}">{{ 'found' if folder_ok else 'not found' }}</span></dd></dl>
<div id="progress" hidden>
<div class="pbar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="pbar"><div class="pfill" id="pfill"></div></div>
<div class="pline"><span id="pstage"></span><span id="ppct"></span></div></div>
<form method="post" action="{{ url_for('sync_now') }}" class="row" id="syncform"><input type="hidden" name="csrf" value="{{ csrf }}">
<button type="submit" id="syncbtn">Scan now</button></form></details>

<details class="card" id="app"><summary><h2>kuma-sync settings</h2></summary>
<form method="post" action="{{ url_for('save', section='app') }}">
<p class="note">How this helper works: when it scans, and which containers it uses.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<label for="sync_interval">Scan interval (seconds)</label><p class="hint">Time between two scans. A scan changes nothing. Minimum 30.</p>
<input id="sync_interval" name="sync_interval" type="number" min="30" value="{{ s.sync_interval }}">
<label for="exclude">Excluded containers</label><p class="hint">Container names. One for each line, or separated by commas.</p>
<textarea id="exclude" name="exclude" rows="3">{{ s.exclude|join('\\n') }}</textarea>
<label class="check"><input type="checkbox" name="include_stopped" {{ 'checked' if s.include_stopped }}> Also monitor stopped containers</label>
<div class="row"><button type="submit">Save kuma-sync settings</button></div></form></details>

<details class="card" id="monitors"><summary><h2>Uptime Kuma monitor settings</h2></summary>
<form method="post" action="{{ url_for('save', section='monitors') }}">
<p class="note">What the helper gives to the monitors that it creates in Uptime Kuma. Existing monitors do not change. The server IP and the custom addresses are used when you change a monitor.</p>
<input type="hidden" name="csrf" value="{{ csrf }}">
<label for="server_ip">Server IP</label><p class="hint">LAN address of your server, without http:// and without a port. Used for the check <strong>Address</strong>.</p>
<input id="server_ip" name="server_ip" type="text" maxlength="254" value="{{ s.server_ip }}">
<label for="custom_addresses">Custom addresses</label><p class="hint">Optional. Used for the check <strong>Address</strong>. One line for each container: name = address. Use http://, https://, tcp://host:port, or the word docker (checks only the container).<br>Example: netdata = http://netdata:19999</p>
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
<label class="check"><input type="checkbox" name="folder_groups" {{ 'checked' if s.folder_groups }}><span>Make groups from Folder View folders<br><span class="hint">A new monitor goes into its group when you add it. The helper does not move monitors that exist.</span></span></label>
<label for="ungrouped_group">Group for containers in no folder</label><p class="hint">Optional. Leave empty for no group. Used only when folder groups are on.</p>
<input id="ungrouped_group" name="ungrouped_group" type="text" maxlength="100" value="{{ s.ungrouped_group }}">
<div class="row"><button type="submit">Save monitor settings</button></div></form></details>

<details class="card" id="containers" data-open="1"><summary><h2>Containers</h2></summary>
<p class="note">Each row shows the monitor that the container has in Uptime Kuma now. The blue button is the type of that monitor. <strong>Container</strong> checks only that the container runs. <strong>Address</strong> checks the web page. Without a web page, it checks the first TCP port. Select the other button to change the monitor. The helper changes a monitor only when you select a button.</p>
<p class="hint"><strong>A change of the type replaces the monitor. The history of the old monitor is lost.</strong> The page asks you first.</p>
<p class="note" id="mscan">…</p><p class="note" id="mdefaults"></p>
<div class="msg" id="mstatus" hidden></div>
<div class="mrow" id="bulkbar"><label class="check"><input type="checkbox" id="selall"><span>Select all</span></label>
<div class="mbtns seg"><span class="hint">Set the selected containers:</span>
<button type="button" id="bulk-container">Container</button><button type="button" id="bulk-address">Address</button></div></div>
<div id="mrows"></div></details>

<details class="card" id="log-card"><summary><h2>Log</h2></summary>
<pre id="log">…</pre>
<form method="get" action="{{ url_for('download_log') }}" class="row"><button type="submit">Download log</button><span class="hint">The file has the last 300 lines that the helper keeps in memory.</span></form></details>
</main>
<script>
const $=id=>document.getElementById(id);
const CSRF=document.body.dataset.csrf;
/* ---- sections that open and close. The state is kept in this browser only. ---- */
(function(){
  const cards=Array.from(document.querySelectorAll("details.card"));
  let saved={};
  try{saved=JSON.parse(localStorage.getItem("kuma-sync-open")||"{}")||{};}catch(e){saved={};}
  cards.forEach(d=>{
    if(Object.prototype.hasOwnProperty.call(saved,d.id)){d.open=!!saved[d.id];}else{d.open=d.dataset.open==="1";}
    d.addEventListener("toggle",()=>{
      saved[d.id]=d.open;
      try{localStorage.setItem("kuma-sync-open",JSON.stringify(saved));}catch(e){}
    });
  });
  function openTarget(){
    const target=location.hash?document.getElementById(location.hash.slice(1)):null;
    if(target&&target.tagName==="DETAILS"){target.open=true;target.scrollIntoView();}
  }
  openTarget();
  window.addEventListener("hashchange",openTarget);
})();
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

/* ---- the list of containers ---- */
const KIND={docker:"container",http:"web page",port:"TCP port",other:"other type"};
let rowsData=[],selected=new Set(),working=false;
function isAddress(k){return k==="http"||k==="port";}
function rowFor(i){
  const row=el("div","mrow");row.dataset.container=i.container;
  const info=el("div","minfo");
  const top=el("div");
  const lab=el("label","check");lab.style.display="inline-flex";lab.style.marginRight=".5rem";
  const cb=el("input");cb.type="checkbox";cb.checked=selected.has(i.container);cb.setAttribute("aria-label","Select "+i.container);
  cb.onchange=()=>{if(cb.checked){selected.add(i.container);}else{selected.delete(i.container);}$("selall").checked=selected.size===rowsData.length;};
  lab.appendChild(cb);top.appendChild(lab);
  top.appendChild(el("strong",null,i.container));
  top.appendChild(el("span","badge "+(i.running?"run":"stop"),i.running?"running":"stopped"));
  info.appendChild(top);
  info.appendChild(el("div","hint",i.current?("Monitor: "+i.current_text):("No monitor yet. Monitor name: "+i.monitor_name)));
  if(i.by_hand){info.appendChild(el("div","hint","You made this monitor. Change it in Uptime Kuma. The helper does not change it."));}
  if(i.stale==="update"){info.appendChild(el("div","hint","The address of the container changed. Select Address to change the monitor to "+i.address_text+"."));}
  if(i.stale==="replace"){info.appendChild(el("div","hint","The address of the container changed. Select Address to replace the monitor with "+i.address_text+"."));}
  if(!i.can_address){info.appendChild(el("div","hint",i.address_reason));}
  else if(!i.current||i.current==="docker"){info.appendChild(el("div","hint","Address: "+i.address_text));}
  info.appendChild(el("div","hint mmsg"));
  const btns=el("div","mbtns seg");btns.setAttribute("role","group");btns.setAttribute("aria-label","Check of "+i.container);
  const c=el("button",null,"Container");c.type="button";c.setAttribute("aria-pressed",i.current==="docker"?"true":"false");
  const a=el("button",null,"Address");a.type="button";a.setAttribute("aria-pressed",isAddress(i.current)?"true":"false");
  if(i.by_hand||i.current==="other"){c.disabled=true;a.disabled=true;}
  if(!i.can_address){a.disabled=true;}
  c.onclick=()=>change([i.container],"container");a.onclick=()=>change([i.container],"address");
  const ex=el("button","plain","Exclude");ex.type="button";ex.onclick=()=>excludeOne(row,i.container);
  btns.appendChild(c);btns.appendChild(a);btns.appendChild(ex);row.appendChild(info);row.appendChild(btns);
  return row;
}
function showStatus(text,bad){const m=$("mstatus");m.hidden=!text;m.textContent=text||"";m.className="msg"+(bad?" bad":"");}
function setBusy(on){document.querySelectorAll("#containers button").forEach(b=>{b.disabled=on;});}
async function loadRows(){
  const r=await fetch("/api/rows",{credentials:"same-origin"});
  if(!r.ok){return;}
  const d=await r.json();seenVersion=d.version;rowsData=d.rows;
  $("mscan").textContent=d.scanned_at?("Last scan: "+d.scanned_at):"No scan yet. Select Scan now.";
  $("mdefaults").textContent=d.defaults;
  selected=new Set(Array.from(selected).filter(n=>rowsData.some(x=>x.container===n)));
  $("selall").checked=rowsData.length>0&&selected.size===rowsData.length;
  const box=$("mrows");box.textContent="";
  if(!rowsData.length){if(d.scanned_at){box.appendChild(el("p","note","No containers to show."));}return;}
  const groups={};
  rowsData.forEach(i=>{const g=i.group||"";(groups[g]=groups[g]||[]).push(i);});
  const names=Object.keys(groups).filter(g=>g!=="").sort();
  if(groups[""]){names.push("");}
  names.forEach(g=>{
    const sec=el("div","grp");
    if(names.length>1||g!==""){sec.appendChild(el("h3",null,g||"No group"));}
    groups[g].forEach(i=>sec.appendChild(rowFor(i)));box.appendChild(sec);
  });
}
async function callJson(url,fields){
  const r=await post(url,fields);let d={};
  try{d=await r.json();}catch(e){}
  if(d.version!==undefined){seenVersion=d.version;}
  return {ok:r.ok,data:d,status:r.status};
}
function needsReplace(i,choice){
  if(i.by_hand||!i.current){return false;}
  if(choice==="container"){return isAddress(i.current);}
  return i.current==="docker"||i.stale==="replace";
}
function needsAny(i,choice){
  if(i.by_hand||i.current==="other"){return false;}
  if(choice==="container"){return i.current!=="docker";}
  return i.can_address&&(!isAddress(i.current)||i.stale!=="");
}
async function change(names,choice){
  if(working){return;}
  const items=names.map(n=>rowsData.find(x=>x.container===n)).filter(Boolean);
  const todo=items.filter(i=>needsAny(i,choice));
  const skipped=items.filter(i=>!needsAny(i,choice)&&(i.by_hand||i.current==="other"||(choice==="address"&&!i.can_address)));
  const skipText=skipped.length?(" Skipped: "+skipped.map(i=>i.container+(i.by_hand?" (you made the monitor)":i.current==="other"?" (other monitor type)":" (no address)")).join(", ")+"."):"";
  if(!todo.length){showStatus("Nothing to change."+skipText,false);return;}
  const repl=todo.filter(i=>needsReplace(i,choice));
  if(repl.length&&!confirm("Replace "+repl.length+" monitor(s)? The history of the old monitor is lost: "+repl.map(i=>i.container).join(", ")+".")){return;}
  working=true;setBusy(true);showStatus("Working…",false);
  let msg="",bad=false;
  try{
    const r=await callJson("/containers/set",[["choice",choice]].concat(todo.map(i=>["container",i.container])));
    const res=r.data.results||[];
    const ok=res.filter(x=>x.ok),fail=res.filter(x=>!x.ok);
    msg=ok.length+" changed."+(fail.length?(" "+fail.length+" failed: "+fail.map(x=>x.container+": "+x.message).join(" · ")):"");
    bad=fail.length>0;
    if(!res.length){msg=r.data.message||("Error "+r.status);bad=true;}
    else{msg+=skipText;}
  }catch(e){msg="The request failed.";bad=true;}
  working=false;setBusy(false);
  await loadRows();showStatus(msg,bad);poll();
}
async function excludeOne(row,name){
  if(working){return;}
  working=true;setBusy(true);
  try{
    const r=await callJson("/containers/exclude",[["container",name]]);
    showStatus(r.ok&&r.data.ok?("Excluded "+name+"."):(r.data.message||("Error "+r.status)),!(r.ok&&r.data.ok));
  }catch(e){showStatus("The request failed.",true);}
  working=false;setBusy(false);await loadRows();
}
$("selall").addEventListener("change",e=>{
  selected=e.target.checked?new Set(rowsData.map(x=>x.container)):new Set();
  document.querySelectorAll('#mrows input[type="checkbox"]').forEach(b=>{b.checked=e.target.checked;});
});
$("bulk-container").addEventListener("click",()=>{if(!selected.size){showStatus("Select at least one container first.",true);return;}change(Array.from(selected),"container");});
$("bulk-address").addEventListener("click",()=>{if(!selected.size){showStatus("Select at least one container first.",true);return;}change(Array.from(selected),"address");});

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
      if(d.rows_version!==seenVersion&&!d.running&&!working){loadRows();}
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


def describe_defaults(s):
    """Text for the list of containers: what a new monitor gets."""
    parts = [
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
    return render_template_string(
        MAIN_PAGE,
        style=STYLE,
        version=sync.__version__,
        csrf=csrf_token(),
        s=settings,
        messages=get_flashed_messages(),
        kuma_url=sync.KUMA_URL,
        folder_file=sync.FOLDER_FILE,
        folder_ok=os.path.isfile(sync.FOLDER_FILE),
    )


SECTIONS = {
    "app": {"title": "kuma-sync settings"},
    "monitors": {"title": "Monitor settings"},
}


def _raw_values(section, f, old):
    """Read only the fields of one section. A save in one section never changes the other."""
    if section == "app":
        return {
            "sync_interval": f.get("sync_interval", ""),
            "exclude": f.get("exclude", ""),
            "include_stopped": "include_stopped" in f,
        }
    return {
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
    flash(f"{title} saved. A scan starts now.")
    worker.run_now()  # The list can be different now.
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


@app.route("/containers/set", methods=["POST"])
@login_required
def containers_set():
    check_csrf()
    choice = request.form.get("choice", "")
    names = list(dict.fromkeys(n.strip() for n in request.form.getlist("container") if n.strip()))[:200]
    if choice not in sync.CHOICES or not names:
        return jsonify(ok=False, message="Give a choice (container or address) and a container.", results=[],
                       version=worker.rows_version), 400
    results = worker.change([(n, choice) for n in names])
    for r in results:
        r.pop("row", None)  # The page reads the new rows with /api/rows.
    return jsonify(results=results, version=worker.rows_version)


@app.route("/containers/exclude", methods=["POST"])
@login_required
def containers_exclude():
    check_csrf()
    name = request.form.get("container", "").strip()
    if name not in {r["container"] for r in worker.rows}:
        return jsonify(ok=False, message="This container is not in the list.",
                       version=worker.rows_version), 404
    settings = sync.load_settings()
    if name not in settings["exclude"]:
        settings["exclude"].append(name)
    try:
        sync.save_settings(settings)
    except OSError as exc:
        return jsonify(ok=False, message=f"Cannot save the settings: {exc}",
                       version=worker.rows_version), 500
    worker.remove_rows([name])
    sync.log.info('Container "%s" added to the excluded containers from the web page.', name)
    return jsonify(ok=True, version=worker.rows_version)


@app.route("/api/rows")
@login_required
def rows_api():
    s = sync.load_settings()
    return jsonify(
        rows=worker.rows,
        scanned_at=worker.scanned_at,
        version=worker.rows_version,
        defaults=describe_defaults(s),
    )


@app.route("/log/download")
@login_required
def download_log():
    now = time.localtime()
    lines = list(sync.LOG_BUFFER)
    head = [
        f"kuma-sync v{sync.__version__} log, downloaded {time.strftime('%Y-%m-%d %H:%M:%S', now)}",
        f"{len(lines)} lines. The helper keeps the last {sync.LOG_BUFFER.maxlen} lines in memory. "
        "It loses them when the container restarts.",
        "",
    ]
    name = "kuma-sync-log-" + time.strftime("%Y%m%d-%H%M%S", now) + ".txt"
    resp = app.response_class("\n".join(head + lines) + "\n", mimetype="text/plain")
    resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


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
