"""
STRATA / console.py -- dependency-free web console served by the endpoint.

A single HTML page (no CDN, no build step) that talks only to the shipped
OpenAI-compatible HTTP surface.  It makes the substrate's distinguishing
features visible: the parse certificate, the composition plan, the proof tree,
the integrity/root, and verified snapshots.
"""
from __future__ import annotations

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>STRATA console</title>
<style>
:root{--bg:#0e1117;--panel:#161b22;--panel2:#1c2430;--line:#2a3441;--fg:#e6edf3;--mut:#8b98a5;--acc:#58d3a2;--acc2:#7aa2f7;--warn:#f0b36b;--bad:#f0738a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
header{display:flex;align-items:center;gap:14px;padding:12px 18px;border-bottom:1px solid var(--line);background:var(--panel)}
header h1{font-size:17px;margin:0;letter-spacing:.04em}header h1 span{color:var(--acc)}
.badge{font-size:11px;color:var(--mut);border:1px solid var(--line);border-radius:20px;padding:2px 9px}
#status{margin-left:auto;font-size:12px;color:var(--mut);font-variant-numeric:tabular-nums}
#status b{color:var(--acc);font-weight:600}
.wrap{display:grid;grid-template-columns:270px 1fr 340px;gap:0;height:calc(100vh - 51px)}
aside,section{border-right:1px solid var(--line);overflow:auto}
.pad{padding:14px}
h2{font-size:11px;text-transform:uppercase;letter-spacing:.12em;color:var(--mut);margin:0 0 10px}
.cap{display:block;width:100%;text-align:left;background:transparent;border:0;border-bottom:1px solid var(--line);color:var(--fg);padding:8px 14px;cursor:pointer}
.cap:hover{background:var(--panel2)}.cap b{display:block;font-size:12px;font-weight:600}.cap i{display:block;font-style:normal;color:var(--mut);font-size:11px;margin-top:2px}
.cat{font-size:10px;color:var(--acc2);text-transform:uppercase;letter-spacing:.1em;padding:12px 14px 4px}
#chat{display:flex;flex-direction:column;height:100%}
#log{flex:1;overflow:auto;padding:18px}
.msg{max-width:760px;margin-bottom:14px;padding:10px 13px;border-radius:10px;white-space:pre-wrap;word-break:break-word}
.msg.user{background:#1d3040;margin-left:auto;border:1px solid #2b4a5e}
.msg.bot{background:var(--panel);border:1px solid var(--line)}
.msg .who{font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);margin-bottom:5px}
.msg.fail{border-color:var(--warn)}
.composer{display:flex;gap:8px;padding:12px;border-top:1px solid var(--line);background:var(--panel)}
input[type=text]{flex:1;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:10px 12px;outline:none;font:inherit}
input[type=text]:focus{border-color:var(--acc)}
button{background:var(--acc);color:#08231a;border:0;border-radius:8px;padding:10px 15px;font-weight:600;cursor:pointer;font:inherit}
button.ghost{background:transparent;color:var(--mut);border:1px solid var(--line);font-weight:400}
button.ghost:hover{color:var(--fg);border-color:var(--acc)}
.tabs{display:flex;gap:4px;padding:10px 12px 0;flex-wrap:wrap}
.tab{background:transparent;border:1px solid var(--line);color:var(--mut);border-radius:6px;padding:4px 9px;font-size:11px;cursor:pointer}
.tab.on{color:var(--acc);border-color:var(--acc)}
pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:11px;overflow:auto;font:11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;color:#cbd6e2;max-height:calc(100vh - 150px)}
.tools{display:flex;gap:6px;padding:10px 12px;border-top:1px solid var(--line);flex-wrap:wrap}
.hint{color:var(--mut);font-size:11px;padding:0 12px 12px}
.ok{color:var(--acc)}.no{color:var(--bad)}
@media(max-width:1000px){.wrap{grid-template-columns:1fr;height:auto}aside,section{border-right:0;border-bottom:1px solid var(--line)}#log{min-height:320px}}
</style>
</head>
<body>
<header>
  <h1>STRATA <span>console</span></h1>
  <span class="badge" id="ver">v1.1</span>
  <span class="badge">deterministic · exact · proof-carrying</span>
  <div id="status">connecting…</div>
</header>
<div class="wrap">
  <aside>
    <div class="pad"><h2>Capabilities</h2><span class="hint" id="capcount"></span></div>
    <div id="caps"></div>
  </aside>
  <section id="chat">
    <div id="log"></div>
    <div class="composer">
      <input id="q" type="text" autocomplete="off" placeholder="e.g. find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30">
      <button id="send">Send</button>
    </div>
    <div class="hint">Try <b>help</b>, <b>show examples</b>, <b>same for erin</b> (follow-up), or <b>prove optimal_slot(req1,?D,?S,?E)</b>.</div>
  </section>
  <section>
    <div class="tabs" id="tabs"></div>
    <div class="pad"><pre id="detail">Send a request to inspect its parse certificate, plan, proof and integrity.</pre></div>
    <div class="tools">
      <button class="ghost" id="save">Save snapshot</button>
      <button class="ghost" id="load">Load snapshot</button>
      <button class="ghost" id="state">Refresh state</button>
      <input id="file" type="file" accept=".json,application/json" hidden>
    </div>
    <div class="hint" id="toolhint">Snapshots restore verified knowledge lenses, not a pickle of the process.</div>
  </section>
</div>
<script>
const $=s=>document.querySelector(s); let last=null, tab='parse';
const tabs=['parse','plan','proof','receipts','state','raw'];
function drawTabs(){ $('#tabs').innerHTML=tabs.map(t=>`<button class="tab ${t===tab?'on':''}" data-t="${t}">${t}</button>`).join('');
  $('#tabs').querySelectorAll('.tab').forEach(b=>b.onclick=()=>{tab=b.dataset.t;drawTabs();show()}); }
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function add(who,text,fail){const d=document.createElement('div');d.className='msg '+(who==='you'?'user':'bot')+(fail?' fail':'');
  d.innerHTML='<div class="who">'+who+'</div>'+esc(text);$('#log').appendChild(d);$('#log').scrollTop=$('#log').scrollHeight;}
function show(){ if(!last){return}
  const st=last.strata||{}, obj = tab==='parse'?(st.parse||last.parse||{}) : tab==='plan'?(st.plan||[]) :
    tab==='proof'?(st.proof||[]) : tab==='receipts'?(st.receipts||[]) : tab==='state'?{state_root:st.state_root,integrity:st.integrity,counters:st.counters,activated_modules:st.activated_modules,trace_fingerprint:st.trace_fingerprint} : last;
  $('#detail').textContent=JSON.stringify(obj,null,2); }
async function refresh(){ try{const s=await (await fetch('/v1/strata/state')).json();
  $('#status').innerHTML=`root <b>${s.store.root}</b> · ${s.store.atoms} atoms · ${s.lenses} lenses · integrity <b>${s.integrity?.ok?'ok':'FAILED'}</b> · ${s.version||''}`;
}catch(e){$('#status').textContent='endpoint unreachable'} }
async function caps(){ try{const r=await (await fetch('/v1/strata/capabilities')).json(); const list=r.data||r;
  let cat='',h=''; list.forEach(c=>{if(c.category!==cat){cat=c.category;h+=`<div class="cat">${esc(cat)}</div>`}
    h+=`<button class="cap" data-x="${esc(c.example)}"><b>${esc(c.id)}</b><i>${esc(c.description||c.example)}</i></button>`});
  $('#caps').innerHTML=h; $('#capcount').textContent=list.length+' grounded capabilities · click to try';
  $('#caps').querySelectorAll('.cap').forEach(b=>b.onclick=()=>{$('#q').value=b.dataset.x;$('#q').focus()});
}catch(e){} }
async function send(){ const q=$('#q').value.trim(); if(!q)return; $('#q').value=''; add('you',q);
  try{ const r=await (await fetch('/v1/chat/completions',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({model:'strata-1',messages:[{role:'user',content:q}]})})).json();
    last=r; const c=r.choices?.[0]?.message?.content||'(empty response)'; add('strata',c,!!r.strata?.transparent_failure);
    if(r.strata?.transparent_failure) add('strata','(transparent failure: no guess was made)',true);
    drawTabs();show();refresh();
  }catch(e){add('strata','Request failed: '+e,true)} }
$('#send').onclick=send; $('#q').onkeydown=e=>{if(e.key==='Enter')send()};
$('#state').onclick=()=>{refresh();add('strata','State refreshed. See the state tab.')};
$('#save').onclick=async()=>{const s=await (await fetch('/v1/strata/snapshot')).json();
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(s,null,1)],{type:'application/json'}));
  a.download='strata-snapshot.json';a.click();$('#toolhint').textContent='Snapshot saved: '+s.counts.lenses+' lenses, root '+s.root;};
$('#load').onclick=()=>$('#file').click();
$('#file').onchange=async e=>{const f=e.target.files[0];if(!f)return;try{
  const snap=JSON.parse(await f.text());
  const r=await (await fetch('/v1/strata/snapshot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({snapshot:snap})})).json();
  $('#toolhint').innerHTML='Restore: '+r.added_lenses+' added, '+r.removed_lenses+' removed · knowledge identity <span class="'+(r.knowledge_root_match?'ok':'no')+'">'+(r.knowledge_root_match?'match':'MISMATCH')+'</span> · integrity <span class="'+(r.integrity?.ok?'ok':'no')+'">'+(r.integrity?.ok?'ok':'FAILED')+'</span>';
  add('strata','Snapshot restored. '+r.added_lenses+' lenses added, '+r.removed_lenses+' removed.');refresh();
}catch(err){$('#toolhint').textContent='Restore failed: '+err}};
drawTabs();caps();refresh();
add('strata','STRATA ready. Ask for a capability from the left, or type "help". Answers are derived from exact knowledge with re-executable proof tickets.');
</script>
</body></html>
"""


def console_html() -> str:
    return HTML
