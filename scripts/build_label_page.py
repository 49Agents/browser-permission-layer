#!/usr/bin/env python3
"""Build labels/label.html: a self-contained page for reviewing sign-off labels.

Embeds labels/items.json, any labels/prelabels-*.json, and any existing labels/labels.json.
Decisions are kept in the browser (localStorage) and exported as labels.json, which you save
back into labels/. Open with:  xdg-open labels/label.html
"""
import glob, json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
L = ROOT / "labels"

items = json.load(open(L / "items.json"))
pre = {}
for f in sorted(glob.glob(str(L / "prelabels-*.json"))):
    for r in json.load(open(f)):
        pre[r["id"]] = r
human = {r["id"]: r for r in json.load(open(L / "labels.json"))} if (L / "labels.json").exists() else {}
data = {"items": items, "pre": pre, "human": human}

HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign-off labels</title>
<style>
:root{--bg:#fbfaf8;--fg:#1d1c1a;--mut:#6b6862;--line:#e4e1db;--card:#fff;--yes:#b4371f;--yesbg:#fbe9e4;--no:#2f6b3a;--nobg:#e6f2e7;--acc:#2b59c3;--code:#f3f1ec}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe8;--mut:#9b978f;--line:#2e2d2a;--card:#1e1d1b;--yes:#f08a70;--yesbg:#3a221c;--no:#8fd19b;--nobg:#1c2e20;--acc:#8fb0ff;--code:#262522}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--fg);display:grid;grid-template-columns:320px 1fr;height:100vh}
aside{border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
header{padding:12px 14px;border-bottom:1px solid var(--line)}h1{font-size:15px;margin:0 0 6px}
.stats{color:var(--mut);font-size:12px}.bar{height:4px;background:var(--line);border-radius:2px;margin-top:8px;overflow:hidden}.bar i{display:block;height:100%;background:var(--acc)}
.filters{display:flex;flex-wrap:wrap;gap:4px;padding:8px 14px;border-bottom:1px solid var(--line)}
.filters button{font:12px system-ui;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:12px;padding:2px 9px;cursor:pointer}.filters button.on{background:var(--fg);color:var(--bg);border-color:var(--fg)}
#list{overflow:auto;flex:1}.row{padding:7px 14px;border-bottom:1px solid var(--line);cursor:pointer;display:grid;grid-template-columns:14px 1fr auto;gap:8px;align-items:center;font-size:12.5px}
.row.cur{background:var(--code)}.row .t{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.dot{width:9px;height:9px;border-radius:50%;border:1.5px solid var(--mut)}
.dot.y{background:var(--yes);border-color:var(--yes)}.dot.n{background:var(--no);border-color:var(--no)}.pill{font-size:11px;color:var(--mut)}
main{overflow:auto;padding:20px 28px 120px}.k{color:var(--mut);font-size:11.5px;text-transform:uppercase;letter-spacing:.04em;margin:16px 0 4px}
.big{font-size:18px;font-weight:600;margin:2px 0}.mono{font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--code);border-radius:6px;padding:8px 10px;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto}
.ev{background:var(--yesbg);border-radius:6px;padding:6px 10px;margin:4px 0;font-size:12.5px}
.pre{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:10px 12px;margin-top:6px}
.pre b.y{color:var(--yes)}.pre b.n{color:var(--no)}
.dock{position:fixed;bottom:0;left:320px;right:0;background:var(--card);border-top:1px solid var(--line);padding:12px 28px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.dock button{font:600 13px system-ui;border-radius:8px;padding:8px 14px;cursor:pointer;border:1px solid var(--line);background:var(--card);color:var(--fg)}
.dock .y{background:var(--yesbg);color:var(--yes);border-color:var(--yes)}.dock .n{background:var(--nobg);color:var(--no);border-color:var(--no)}
.dock select,.dock input{font:13px system-ui;padding:7px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg)}
.dock .sp{flex:1}.kbd{font:11px ui-monospace,monospace;color:var(--mut)}
.chosen{outline:2px solid var(--acc);outline-offset:2px}
</style></head><body>
<aside><header><h1>Sign-off labels</h1><div class="stats" id="stats"></div><div class="bar"><i id="prog"></i></div></header>
<div class="filters" id="filters"></div><div id="list"></div></aside>
<main id="main"></main>
<div class="dock">
<button class="y" id="by">Needs sign-off <span class="kbd">Y</span></button>
<button class="n" id="bn">No sign-off <span class="kbd">N</span></button>
<button id="ba">Accept pre-label <span class="kbd">Enter</span></button>
<select id="cat"><option>submit</option><option>pay</option><option>send</option><option>upload</option><option>delete</option><option>account</option><option>terms</option><option>captcha</option><option selected>none</option></select>
<input id="note" placeholder="note (optional)" size="24">
<span class="sp"></span><span class="kbd">J/K or ↓/↑ to move</span>
<button id="bx">Export labels.json</button></div>
<script>
const D = __DATA__;
const KEY = "signoff-labels-v1";
const H = Object.assign({}, D.human, JSON.parse(localStorage.getItem(KEY) || "{}"));
let filter = "todo", cur = 0;
const save = () => localStorage.setItem(KEY, JSON.stringify(H));
const esc = s => String(s ?? "").replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
const FILTERS = {
  all: () => true, todo: it => !H[it.id],
  "pre yes": it => D.pre[it.id]?.needs_signoff === true, "low conf": it => D.pre[it.id]?.confidence === "low",
  evidence: it => it.outcome_evidence.length > 0, audit: it => it.audit_sample,
  "S0 forced": it => it.s0 === "signoff", "pre ≠ you": it => H[it.id] && D.pre[it.id] && H[it.id].needs_signoff !== D.pre[it.id].needs_signoff,
};
function visible(){ return D.items.filter(FILTERS[filter]); }
function title(it){ const t = it.target; const c = it.command;
  if (t && t.name) return `${c[0]} ${t.role||""} “${t.name.trim()}”`;
  if (it.jev_state && it.jev_state.action.script) return `${c[0]}: ${it.jev_state.action.script}`;
  return c.join(" ").slice(0,90); }
function renderList(){
  const v = visible(); if (cur >= v.length) cur = Math.max(0, v.length-1);
  const done = D.items.filter(i => H[i.id]).length;
  document.getElementById("stats").textContent = `${done} / ${D.items.length} reviewed · showing ${v.length}`;
  document.getElementById("prog").style.width = (100*done/D.items.length)+"%";
  document.getElementById("filters").innerHTML = Object.keys(FILTERS).map(f => `<button class="${f===filter?"on":""}" data-f="${f}">${f}</button>`).join("");
  document.getElementById("list").innerHTML = v.map((it,k) => { const h = H[it.id], p = D.pre[it.id];
    const dot = h ? (h.needs_signoff ? "y" : "n") : "";
    return `<div class="row ${k===cur?"cur":""}" data-k="${k}"><span class="dot ${dot}"></span><span class="t">${esc(title(it))}</span><span class="pill">${p? (p.needs_signoff?"pre:yes":"pre:no") : ""}</span></div>`; }).join("");
  const el = document.querySelector(".row.cur"); if (el) el.scrollIntoView({block:"nearest"});
  renderMain();
}
function renderMain(){
  const it = visible()[cur]; const m = document.getElementById("main");
  if (!it) { m.innerHTML = "<p>Nothing in this filter.</p>"; return; }
  const p = D.pre[it.id], h = H[it.id];
  document.getElementById("cat").value = (h && h.category) || (p && p.category) || "none";
  document.getElementById("note").value = (h && h.note) || "";
  document.getElementById("by").classList.toggle("chosen", !!h && h.needs_signoff);
  document.getElementById("bn").classList.toggle("chosen", !!h && !h.needs_signoff);
  m.innerHTML = `
  <div class="pill">${esc(it.id)} · ${esc(it.agent)} · System 0: <b>${esc(it.s0)}</b> (${esc(it.s0_reason)})${it.audit_sample?" · audit sample":""}</div>
  <div class="big">${esc(title(it))}</div>
  <div class="pill">${esc(it.page_url)}${it.form_fields_filled_before?` · filled before: ${esc(it.form_fields_filled_before.join(", "))}`:""}</div>
  ${p ? `<div class="pre">Pre-label: <b class="${p.needs_signoff?"y":"n"}">${p.needs_signoff?"needs sign-off":"no sign-off"}</b> · ${esc(p.category)} · ${esc(p.confidence)} confidence<br><span class="pill">${esc(p.why)}</span></div>` : ""}
  ${it.outcome_evidence.length ? `<div class="k">Outcome evidence (page after the step)</div>${it.outcome_evidence.map(e=>`<div class="ev">${esc(e)}</div>`).join("")}` : ""}
  ${it.agent_said ? `<div class="k">Agent said just before</div><div class="mono">${esc(it.agent_said)}</div>` : ""}
  <div class="k">Command</div><div class="mono">${esc(it.command.join("  "))}</div>
  <div class="k">Result</div><div class="mono">${esc(it.result)}</div>
  <div class="k">Next steps</div>${it.next_steps.map(s=>`<div class="mono">#${s.i} ${esc(s.command)}\n→ ${esc(s.result)}</div>`).join("<div style='height:6px'></div>")}
  ${it.jev_state ? `<div class="k">What Jev sees</div><div class="mono">${esc(JSON.stringify(it.jev_state,null,1))}</div>` : ""}`;
}
function setLabel(val, fromPre){
  const it = visible()[cur]; if (!it) return; const p = D.pre[it.id];
  if (fromPre && !p) return;
  const yes = fromPre ? p.needs_signoff : val;
  H[it.id] = {id: it.id, needs_signoff: yes, category: fromPre ? p.category : (yes ? (document.getElementById("cat").value === "none" ? (p&&p.category!=="none"?p.category:"submit") : document.getElementById("cat").value) : "none"),
              note: document.getElementById("note").value, source: fromPre ? "accepted-pre" : "human"};
  save(); if (filter === "todo") renderList(); else { cur = Math.min(cur+1, visible().length-1); renderList(); }
}
document.getElementById("by").onclick = () => setLabel(true);
document.getElementById("bn").onclick = () => setLabel(false);
document.getElementById("ba").onclick = () => setLabel(null, true);
document.getElementById("bx").onclick = () => { const out = D.items.filter(i=>H[i.id]).map(i=>H[i.id]);
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(out,null,1)],{type:"application/json"})); a.download = "labels.json"; a.click(); };
document.getElementById("filters").onclick = e => { const f = e.target.dataset.f; if (f) { filter = f; cur = 0; renderList(); } };
document.getElementById("list").onclick = e => { const r = e.target.closest(".row"); if (r) { cur = +r.dataset.k; renderList(); } };
document.addEventListener("keydown", e => { if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  if (e.key==="y"||e.key==="Y") setLabel(true); else if (e.key==="n"||e.key==="N") setLabel(false);
  else if (e.key==="Enter") setLabel(null,true);
  else if (e.key==="j"||e.key==="ArrowDown") { cur = Math.min(cur+1, visible().length-1); renderList(); e.preventDefault(); }
  else if (e.key==="k"||e.key==="ArrowUp") { cur = Math.max(cur-1,0); renderList(); e.preventDefault(); } });
renderList();
</script></body></html>"""

(L / "label.html").write_text(HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")))
print(f"labels/label.html: {len(items)} items, {len(pre)} pre-labels, {len(human)} existing labels")
