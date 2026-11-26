"""The local board (spec local-board): JSON API and one inline page, served by the dashboard's
HTTP server in local mode. Moves follow the table in design D3 and are compare-and-set."""

from __future__ import annotations

import json
import secrets as _secrets
import time
from typing import TYPE_CHECKING, Any

from .checklog import CheckLog
from .rex import focus_tab
from .secrets import redact
from .tracker.base import (
    BLOCKED,
    BUILDING,
    DESIGN_REVIEW,
    DESIGNING,
    IN_REVIEW,
    READY_FOR_BUILD,
    READY_FOR_DESIGN,
    TrackerError,
)

if TYPE_CHECKING:
    from .dashboard import Dashboard

COLUMNS = (
    READY_FOR_DESIGN,
    DESIGNING,
    DESIGN_REVIEW,
    READY_FOR_BUILD,
    BUILDING,
    IN_REVIEW,
    BLOCKED,
)
OPEN = set(COLUMNS)
DONE, CANCELED = "done", "canceled"
# (from, to) -> note rule: "no" | "optional" | "required"
MOVES: dict[tuple[str, str], str] = {
    (DESIGN_REVIEW, READY_FOR_BUILD): "no",
    (DESIGN_REVIEW, READY_FOR_DESIGN): "optional",
    (IN_REVIEW, READY_FOR_BUILD): "required",
    (IN_REVIEW, DONE): "no",
    (BLOCKED, READY_FOR_DESIGN): "no",
    (BLOCKED, READY_FOR_BUILD): "no",
    **{(state, CANCELED): "no" for state in COLUMNS},
}
TAIL = 200
MAX_TEXT = 20000


class BoardError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


def _tokens(usage: dict[str, Any]) -> dict[str, int]:
    total = {"input": 0, "output": 0}
    for per_model in usage.values():
        for counts in per_model.values():
            total["input"] += counts.get("input", 0)
            total["output"] += counts.get("output", 0)
    return total


def split_key(key: str) -> tuple[str, int]:
    repo, _, number = key.rpartition("-")
    if not repo or not number.isdigit():
        raise BoardError(404, "unknown task")
    return repo, int(number)


class Board:
    def __init__(self, dash: Dashboard):
        self.dash = dash
        self.token = _secrets.token_urlsafe(24)

    @property
    def tracker(self):
        return self.dash.scheduler.deps.tracker

    def _running(self) -> dict[str, Any]:
        sched = self.dash.scheduler
        with sched._lock:
            return dict(sched.tasks)

    def _card(self, issue, running: dict[str, Any], closed: bool = False) -> dict[str, Any]:
        card: dict[str, Any] = {
            "key": issue.key,
            "ref": issue.ref,
            "repo": issue.repo,
            "title": issue.title,
            "state": (DONE if issue.close_reason == "completed" else CANCELED)
            if closed
            else issue.state,
        }
        task = running.get(issue.key)
        if task is not None:
            snap = task.snapshot()
            card["running"] = {
                "phase": snap["phase"],
                "step": snap["step"],
                "round": snap["round"],
                "elapsed": int(time.time() - snap["started_at"]),
            }
        rec = self.dash.runs.load(issue.key)
        if rec is not None:
            card["tokens"] = _tokens(rec.usage)
        return card

    def board(self) -> dict[str, Any]:
        running = self._running()
        cards = [self._card(i, running) for i in self.tracker.list_issues() if i.state in OPEN]
        cards += [self._card(i, running, closed=True) for i in self.tracker.list_closed(TAIL // 10)]
        return _clean(
            {"columns": list(COLUMNS), "cards": cards, "repos": sorted(self.dash.config.repos)}
        )

    def task(self, key: str) -> dict[str, Any]:
        repo, number = split_key(key)
        try:
            issue = self.tracker.get_issue(repo, number)
        except TrackerError as exc:
            raise BoardError(404, "unknown task") from exc
        running = self._running()
        data = self._card(issue, running, closed=issue.closed)
        rec = self.dash.runs.load(key)
        task = running.get(key)
        checks = CheckLog(self.dash.runs.run_dir(key) / "checks.log").tail(TAIL)
        if not checks and task is not None:
            checks = task.check_ring.snapshot()[-TAIL:]
        data.update(
            description=issue.description,
            notes=[c.body for c in issue.comments],
            run=(
                {
                    "phase": rec.phase,
                    "round": rec.round,
                    "step": rec.step,
                    "outcome": rec.outcome,
                    "detail": rec.outcome_detail[:2000],
                }
                if rec
                else None
            ),  # fmt: skip
            agent=task.agent_ring.snapshot()[-TAIL:] if task else [],
            checks=checks,
        )
        return _clean(data)

    def create(self, body: dict[str, Any]) -> dict[str, Any]:
        repo, title, desc = body.get("repo"), body.get("title"), body.get("description", "")
        if repo not in self.dash.config.repos:
            raise BoardError(400, "unknown repository")
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            raise BoardError(400, "a title of 1-300 characters is required")
        if not isinstance(desc, str) or len(desc) > MAX_TEXT:
            raise BoardError(400, "invalid description")
        issue = self.tracker.create_issue(repo, title.strip(), desc)
        self.dash.scheduler.wake.set()
        return {"key": issue.key}

    def move(self, key: str, body: dict[str, Any]) -> dict[str, Any]:
        repo, number = split_key(key)
        frm, to, note = body.get("from"), body.get("to"), body.get("note") or ""
        if not isinstance(note, str) or len(note) > MAX_TEXT:
            raise BoardError(400, "invalid note")
        rule = MOVES.get((frm, to))  # type: ignore[arg-type]
        if rule is None:
            raise BoardError(400, "that move is not allowed")
        if rule == "required" and not note.strip():
            raise BoardError(400, "a note is required for this move")
        try:
            issue = self.tracker.get_issue(repo, number)
        except TrackerError as exc:
            raise BoardError(404, "unknown task") from exc
        if issue.closed or issue.state != frm:
            raise BoardError(409, "the task changed; refresh")
        try:
            if to in (DONE, CANCELED):
                self.tracker.close_issue(issue, "completed" if to == DONE else "not_planned")
            else:
                self.tracker.set_state(issue, to)
            if note.strip() and rule != "no":
                self.tracker.post_comment(issue, note.strip())
        except TrackerError as exc:
            raise BoardError(409, "the task changed; refresh") from exc
        self.dash.scheduler.wake.set()
        return {"ok": True}

    def focus(self, key: str) -> dict[str, Any]:
        task = self._running().get(key)
        if task is None:
            raise BoardError(404, "no running phase")
        return {"ok": focus_tab(task.ref)}


def dumps(data: Any) -> bytes:
    return json.dumps(data).encode()


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="board-token" content="__TOKEN__"><title>pi-factory board</title><style>
body{font:13px system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1b1f23}
header{display:flex;gap:.6rem;align-items:center;padding:.5rem 1rem;background:#fff;border-bottom:1px solid #ddd}
header h1{font-size:1rem;margin:0 1rem 0 0}input,select,textarea,button{font:inherit}
#cols{display:flex;gap:.6rem;padding:.8rem;overflow-x:auto;align-items:flex-start}
.col{min-width:200px;width:200px;background:#e9ebee;border-radius:6px;padding:.4rem}
.col h2{font-size:.8rem;margin:.1rem .2rem .4rem}.col.over{outline:2px dashed #3b82f6}
.card{background:#fff;border-radius:5px;padding:.4rem .5rem;margin-bottom:.4rem;cursor:pointer;box-shadow:0 1px 2px #0002}
.card .ref{color:#666;font-size:.75rem}.card .run{color:#067647;font-size:.75rem}
#detail{position:fixed;right:0;top:0;bottom:0;width:min(560px,100%);background:#fff;border-left:1px solid #ccc;
padding:1rem;overflow:auto;display:none}#detail pre{background:#f6f8fa;padding:.5rem;max-height:14rem;overflow:auto;font-size:11px;white-space:pre-wrap}
.msg{color:#b42318;margin-left:1rem}
@media(prefers-color-scheme:dark){body{background:#111;color:#e6e6e6}header,#detail,.card{background:#1c1c1c}.col{background:#262626}
#detail pre{background:#111}}
</style></head><body>
<header><h1>pi-factory board</h1>
<select id="repo"></select><input id="title" placeholder="title" size="30">
<input id="desc" placeholder="description (optional)" size="30"><button id="add">Create</button>
<span class="msg" id="msg"></span></header>
<div id="cols"></div><div id="detail"></div>
<script>
const TOKEN=document.querySelector('meta[name=board-token]').content;
const NAMES={"factory:ready-for-design":"Ready for design","factory:designing":"Designing","factory:design-review":"Design review",
"factory:ready-for-build":"Ready for build","factory:building":"Building","factory:in-review":"In review","factory:blocked":"Blocked",
done:"Done / Canceled"};
const OPEN=Object.keys(NAMES).filter(k=>k!=="done");
const ALLOWED={"factory:design-review":["factory:ready-for-build","factory:ready-for-design"],
"factory:in-review":["factory:ready-for-build","done"],"factory:blocked":["factory:ready-for-design","factory:ready-for-build"]};
const NOTE={"factory:design-review>factory:ready-for-design":"optional","factory:in-review>factory:ready-for-build":"required"};
for(const s of OPEN)ALLOWED[s]=(ALLOWED[s]||[]).concat(["canceled"]);
let dragging=false,openKey=null,msgEl=document.getElementById('msg');
const el=(t,txt,cls)=>{const e=document.createElement(t);if(txt!==undefined)e.textContent=txt;if(cls)e.className=cls;return e};
async function api(path,body){const o=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Board-Token':TOKEN},body:JSON.stringify(body)};
 const r=await fetch(path,o);let j={};try{j=await r.json()}catch(e){}return{status:r.status,data:j}}
function say(t){msgEl.textContent=t||''}
async function move(card,to){let note='';const n=NOTE[card.state+'>'+to];
 if(n){note=prompt('Note for pi'+(n==='required'?' (required)':' (optional)'))||'';if(n==='required'&&!note.trim())return}
 const r=await api('/api/task/'+card.key+'/move',{from:card.state,to,note});
 say(r.status===200?'':(r.data.error||'failed'));refresh()}
function render(data){const cols=document.getElementById('cols');cols.replaceChildren();
 const repoSel=document.getElementById('repo');if(!repoSel.options.length)for(const r of data.repos){const o=el('option',r);o.value=r;repoSel.append(o)}
 const groups=OPEN.concat(['done']);
 for(const s of groups){const col=el('div',undefined,'col');col.append(el('h2',NAMES[s]));
  col.ondragover=e=>{e.preventDefault();col.classList.add('over')};col.ondragleave=()=>col.classList.remove('over');
  col.ondrop=e=>{e.preventDefault();col.classList.remove('over');const c=JSON.parse(e.dataTransfer.getData('text/plain'));
   const target=s==='done'?(ALLOWED[c.state]||[]).find(t=>t==='done'||t==='canceled'):s;
   if(!(ALLOWED[c.state]||[]).includes(target)){say('That move is not allowed');return}move(c,target)};
  for(const c of data.cards.filter(c=>(s==='done'?(c.state==='done'||c.state==='canceled'):c.state===s))){
   const d=el('div',undefined,'card');d.draggable=OPEN.includes(c.state);
   d.ondragstart=e=>{dragging=true;e.dataTransfer.setData('text/plain',JSON.stringify(c))};d.ondragend=()=>{dragging=false};
   d.append(el('div',c.ref+(c.state==='done'||c.state==='canceled'?' · '+c.state:''),'ref'),el('div',c.title));
   if(c.running){const r=c.running;d.append(el('div',r.phase+' · '+r.step+' · round '+r.round+' · '+Math.floor(r.elapsed/60)+'m'+String(r.elapsed%60).padStart(2,'0')+'s','run'))}
   if(c.tokens)d.append(el('div',c.tokens.input+' in / '+c.tokens.output+' out','ref'));
   d.onclick=()=>{openKey=c.key;showDetail()};col.append(d)}
  cols.append(col)}}
async function refresh(){if(dragging)return;const r=await api('/api/board');if(r.status===200)render(r.data)}
async function showDetail(){if(!openKey)return;const r=await api('/api/task/'+openKey);const d=document.getElementById('detail');
 if(r.status!==200)return;const t=r.data;d.replaceChildren();d.style.display='block';
 const close=el('button','Close');close.onclick=()=>{openKey=null;d.style.display='none'};d.append(close);
 d.append(el('h3',t.ref+' '+t.title),el('div',t.state+(t.running?' ('+t.running.step+', round '+t.running.round+')':'')),el('p',t.description));
 if(t.running){const b=el('button','Focus in Rex');b.onclick=()=>api('/api/task/'+t.key+'/focus',{});d.append(b)}
 if(t.tokens)d.append(el('div','Tokens: '+t.tokens.input+' in / '+t.tokens.output+' out'));
 if(t.run)d.append(el('div','Run: '+[t.run.phase,t.run.step,t.run.outcome,t.run.detail].filter(Boolean).join(' · ')));
 d.append(el('h4','Notes'),el('pre',t.notes.join('\n---\n')),el('h4','Agent activity'),el('pre',t.agent.join('\n')),
  el('h4','Check output'),el('pre',t.checks.join('\n')))}
document.getElementById('add').onclick=async()=>{const r=await api('/api/tasks',{repo:document.getElementById('repo').value,
 title:document.getElementById('title').value,description:document.getElementById('desc').value});
 if(r.status===201){document.getElementById('title').value='';document.getElementById('desc').value='';say('')}else say(r.data.error||'failed');refresh()};
refresh();setInterval(()=>{refresh();showDetail()},2000);
</script></body></html>"""
