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
    LOCAL_REVIEW,
    PUSHED,
    READY_FOR_BUILD,
    READY_FOR_DESIGN,
    Issue,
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
    LOCAL_REVIEW,
    PUSHED,
    IN_REVIEW,
    BLOCKED,
)
OPEN = set(COLUMNS)
DONE, CANCELED = "done", "canceled"
REVIEW_STATES = (LOCAL_REVIEW, PUSHED, IN_REVIEW)
# (from, to) -> note rule: "no" | "optional" | "required"
MOVES: dict[tuple[str, str], str] = {
    (DESIGN_REVIEW, READY_FOR_BUILD): "no",
    (DESIGN_REVIEW, READY_FOR_DESIGN): "optional",
    **{(s, READY_FOR_BUILD): "required" for s in REVIEW_STATES},
    **{(s, DONE): "no" for s in REVIEW_STATES},
    (BLOCKED, READY_FOR_DESIGN): "no",
    (BLOCKED, READY_FOR_BUILD): "no",
    **{(state, CANCELED): "no" for state in COLUMNS},
}
HANDOFF_OUTCOMES = ("local_review", "pushed", "in_review")
HANDOFF_MARKS = ("-in-review`", "-local-review`", "-pushed`")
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

    def _get_issue(self, key: str) -> Issue:
        repo, number = split_key(key)
        try:
            return self.tracker.get_issue(repo, number)
        except TrackerError as exc:
            raise BoardError(404, "unknown task") from exc

    def task(self, key: str) -> dict[str, Any]:
        issue = self._get_issue(key)
        running = self._running()
        data = self._card(issue, running, closed=issue.closed)
        rec = self.dash.runs.load(key)
        task = running.get(key)
        checks = CheckLog(self.dash.runs.run_dir(key) / "checks.log").tail(TAIL)
        if not checks and task is not None:
            checks = task.check_ring.snapshot()[-TAIL:]
        pr_url = rec.pr_url if rec and rec.pr_url.startswith("https://") else ""
        data.update(
            pr_url=pr_url,
            can_publish=(
                repo_cfg.publish
                if (repo_cfg := self.dash.config.repos.get(issue.repo))
                and repo_cfg.publish != "local"
                and issue.state == LOCAL_REVIEW
                else ""
            ),
            branch=issue.branch_name if rec and rec.outcome in HANDOFF_OUTCOMES else "",
            description=issue.description,
            comments=[
                {
                    "author": c.author,
                    "body": c.body.rsplit("\n\n— pi-factory `", 1)[0] if c.is_bot else c.body,
                    "created_at": c.created_at,
                }
                for c in issue.comments
            ],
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
            events=rec.events if rec else [],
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

    def comment(self, key: str, body: dict[str, Any]) -> dict[str, Any]:
        text = body.get("body")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise BoardError(400, f"write a comment of 1–{MAX_TEXT} characters")
        self.tracker.post_user_comment(self._get_issue(key), text.strip())
        return {"ok": True}

    def move(self, key: str, body: dict[str, Any]) -> dict[str, Any]:
        frm, to, note = body.get("from"), body.get("to"), body.get("note", "")
        if not all(isinstance(value, str) for value in (frm, to, note)) or len(note) > MAX_TEXT:
            raise BoardError(400, "invalid move")
        rule = MOVES.get((frm, to))  # type: ignore[arg-type]
        if rule is None:
            raise BoardError(400, "that move is not allowed")
        issue = self._get_issue(key)
        if issue.closed or issue.state != frm:
            raise BoardError(409, "the task changed; refresh")
        note = note.strip() if rule != "no" else ""
        if rule == "required" and not note:
            for comment in reversed(issue.comments):
                if comment.trusted or (comment.is_bot and comment.body.endswith(HANDOFF_MARKS)):
                    break
            else:
                comment = None
            if not (comment and comment.trusted):
                raise BoardError(400, "Post a comment before requesting changes")
        if frm in REVIEW_STATES:  # requesting changes is a full build; a blocked retry keeps it
            self._set_publish_only(key, False)
        try:
            if to in (DONE, CANCELED):
                self.tracker.close_issue(issue, "completed" if to == DONE else "not_planned")
            else:
                self.tracker.set_state(issue, to, note=note)
        except TrackerError as exc:
            raise BoardError(409, "the task changed; refresh") from exc
        self.dash.scheduler.wake.set()
        return {"ok": True}

    def _set_publish_only(self, key: str, value: bool) -> None:
        rec = self.dash.runs.load(key)
        if rec is not None and rec.publish_only != value:
            rec.publish_only = value
            self.dash.runs.save(rec)

    def publish(self, key: str) -> dict[str, Any]:
        """Publish a Local review card's existing commit per its project's policy: no agent
        turn, no checks. The next build run starts at the push step."""
        issue = self._get_issue(key)
        repo = self.dash.config.repos.get(issue.repo)
        if issue.closed or issue.state != LOCAL_REVIEW:
            raise BoardError(409, "only a Local review task can be published")
        if repo is None or repo.publish == "local":
            raise BoardError(400, "this project does not publish (publish = 'local')")
        if self.dash.runs.load(key) is None:
            raise BoardError(400, "no local run to publish")
        self._set_publish_only(key, True)
        try:
            self.tracker.set_state(issue, READY_FOR_BUILD)
        except TrackerError as exc:
            self._set_publish_only(key, False)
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
*{box-sizing:border-box}body{font:14px/1.5 system-ui,sans-serif;margin:0;background:#f4f6fc;color:#202a40}
header{padding:1.25rem 1.5rem;background:#fff;border-bottom:1px solid #dfe5f0}
header h1{font-size:1.3rem;margin:0}header p{margin:.15rem 0 1rem;color:#596780}
form{display:flex;gap:.75rem;align-items:end;flex-wrap:wrap}label{display:grid;gap:.25rem;font-size:.78rem;font-weight:650;color:#485875}
input,select,textarea,button{font:inherit}input,select,textarea{border:1px solid #cbd5e5;border-radius:8px;padding:.5rem;background:#fff;color:#202a40}
textarea{width:min(380px,85vw);min-height:6.5rem;resize:vertical}button{border:0;border-radius:8px;padding:.55rem .9rem;background:#4f46e5;color:#fff;cursor:pointer;font-weight:650}
button:hover{background:#3730a3}:focus-visible{outline:3px solid #f59e0b;outline-offset:2px}
#cols{display:flex;flex-wrap:wrap;gap:.9rem;padding:1.25rem;align-items:flex-start}.brk{flex-basis:100%;height:0;margin:-.9rem 0 0}
dialog{border:1px solid #cbd5e5;border-radius:12px;padding:1.25rem;background:#fff;color:#202a40}dialog::backdrop{background:#0008}
dialog form{flex-direction:column;align-items:stretch}dialog textarea,dialog input{width:min(520px,80vw)}dialog .row{display:flex;gap:.6rem}
.md h1,.md h2,.md h3,.md h4{margin:.8rem 0 .3rem;font-size:1.05em}.md p,.md ul,.md ol{margin:.35rem 0}.md code{background:#e2e8f0;border-radius:4px;padding:0 .25rem}
.md pre{background:#f1f5f9;padding:.6rem;overflow:auto}.md pre code{background:none;padding:0}
.col{--accent:#64748b;flex:0 0 245px;background:#e9eef7;border-radius:12px;padding:.65rem;border-top:4px solid var(--accent)}
.col h2{display:flex;justify-content:space-between;align-items:center;font-size:.85rem;margin:.1rem .2rem .7rem}
.count{background:#fff;color:#485875;border-radius:20px;padding:.1rem .5rem}.col.over{outline:2px dashed #4f46e5}
.card{background:#fff;border:1px solid #e2e8f2;border-radius:10px;padding:.8rem;margin-bottom:.6rem;cursor:pointer;box-shadow:0 2px 7px #24345a12;overflow-wrap:anywhere}
.card:hover{box-shadow:0 5px 14px #24345a24}.card .ref{color:#64748b;font-size:.75rem}.card .title{font-weight:650;margin:.4rem 0 .65rem}
.tags{display:flex;gap:.35rem;flex-wrap:wrap}.tag{font-size:.7rem;font-weight:650;border-radius:20px;padding:.15rem .5rem;background:#edf0ff;color:#4338ca}
.tag.state{background:color-mix(in srgb,var(--accent) 15%,white);color:var(--accent)}.card .run{color:#08745c;font-size:.75rem;margin-top:.6rem}
#detail{position:fixed;inset:0;background:#f4f6fc;padding:1.25rem clamp(1rem,5vw,4rem);overflow:auto;display:none;z-index:10}
#detail>*{max-width:1100px;margin-left:auto;margin-right:auto}#detail pre{background:#f1f5f9;padding:.7rem;max-height:14rem;overflow:auto;font-size:11px;white-space:pre-wrap}
#task-actions{display:flex;gap:.5rem;flex-wrap:wrap;margin:.75rem 0}
#timeline{margin:1rem auto;overflow-x:auto}.review-out:empty{display:none}.review-out{margin-top:.6rem;padding:.6rem;border:1px solid #f59e0b;border-radius:8px}.flowsvg{width:100%;min-width:760px;display:block}
.flowsvg .fnode rect{fill:var(--c);stroke:var(--c);stroke-width:2}.flowsvg .fnode.changes rect{stroke:#f59e0b;stroke-width:4}
.flowsvg .fnode.failed rect{stroke:#dc2626;stroke-width:4}.flowsvg .fnode.todo{opacity:.4}.flowsvg .fnode.todo rect{fill:none;stroke-dasharray:4 3}
.flowsvg .fnode.todo text{fill:currentColor}.flowsvg .fnode.current rect{stroke:#fff;stroke-width:4;animation:pulse 1.6s ease-in-out infinite}
@keyframes pulse{50%{opacity:.55}}.flowsvg text{text-anchor:middle;fill:#fff;font:650 12.5px system-ui,sans-serif}.flowsvg text.fs{font:10.5px system-ui,sans-serif;opacity:.9}
.flowsvg .fedge{fill:none;stroke:#94a3b8;stroke-width:2}.flowsvg .floop{fill:none;stroke:#f59e0b;stroke-width:2.5}
.flowsvg text.flabel{fill:#d97706;font:650 11px system-ui,sans-serif}.flowsvg .fmark{fill:#94a3b8}.flowsvg .fmark.b{fill:#f59e0b}.tl-empty{color:#64748b}
.legend{display:flex;flex-wrap:wrap;gap:.4rem .9rem;font-size:.78rem;color:#64748b}.legend i{display:inline-block;width:.8rem;height:.6rem;border-radius:3px;margin-right:.3rem;background:var(--c)}
.description{overflow-wrap:anywhere}.msg{color:#b42318;align-self:center}
.comment{border-top:1px solid #94a3b8;padding:.65rem 0}.comment p{margin:.25rem 0}.comment time{margin-left:.6rem;font-size:.85em}
#comment-form label,#comment-form textarea{width:100%}
@media(prefers-color-scheme:dark){body{background:#141a28;color:#e7ecf5}header,#detail,.card,dialog{background:#202a3b;color:#e7ecf5;border-color:#35435a}.col{background:#293449}
#detail{background:#141a28}.tl-phase{background:#202a3b}header p,.card .ref{color:#b3c0d3}label{color:#c5d1e3}input,select,textarea{background:#141a28;color:#e7ecf5;border-color:#52627a}
.count{background:#202a3b;color:#d7dfed}.card .run{color:#72e2bc}#detail pre,.md pre{background:#141a28}.md code{background:#141a28}}
</style></head><body>
<header><h1>pi-factory board</h1><p>Track work from design to review.</p>
<button id="new-task" type="button">Create task</button><span class="msg" id="msg" role="status"></span></header>
<dialog id="create-dialog"><form id="create"><label>Project<select id="repo" required></select></label>
<label>Title<input id="title" placeholder="Give this task a title" size="30" maxlength="300" required></label>
<label>Description<textarea id="desc" maxlength="20000">## What to change


## Acceptance criteria

- </textarea></label><div class="row"><button type="submit">Create task</button><button type="button" id="cancel-create">Cancel</button></div></form></dialog>
<div id="cols"></div><aside id="detail" aria-label="Task details">
<button id="close-detail" type="button">Close</button><div id="task-info"></div><h4>Timeline</h4><div id="timeline"></div>
<h4>Comments</h4><div id="comments"></div>
<form id="comment-form"><label>Write a comment<textarea id="comment-body" maxlength="20000" required></textarea></label>
<button type="submit">Comment</button><span id="comment-status" role="status"></span></form>
<div id="task-output"></div></aside>
<script>
const TOKEN=document.querySelector('meta[name=board-token]').content;
const NAMES={"factory:ready-for-design":"Ready for design","factory:designing":"Designing","factory:design-review":"Design review",
"factory:ready-for-build":"Ready for build","factory:building":"Building","factory:local-review":"Local review","factory:pushed":"Pushed","factory:in-review":"In review","factory:blocked":"Blocked",
done:"Done / Canceled"};
const OPEN=Object.keys(NAMES).filter(k=>k!=="done");
const ALLOWED={"factory:design-review":["factory:ready-for-build","factory:ready-for-design"],
"factory:local-review":["factory:ready-for-build","done"],"factory:pushed":["factory:ready-for-build","done"],
"factory:in-review":["factory:ready-for-build","done"],"factory:blocked":["factory:ready-for-design","factory:ready-for-build"]};
for(const s of OPEN)ALLOWED[s]=(ALLOWED[s]||[]).concat(["canceled"]);
let dragging=false,openKey=null,detailRequest=0;
const msgEl=document.getElementById('msg'),detail=document.getElementById('detail'),thread=document.getElementById('comments');
const commentForm=document.getElementById('comment-form'),commentBody=document.getElementById('comment-body');
const commentStatus=document.getElementById('comment-status');
const el=(t,txt,cls)=>{const e=document.createElement(t);if(txt!==undefined)e.textContent=txt;if(cls)e.className=cls;return e};
async function api(path,body){const o=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Board-Token':TOKEN},body:JSON.stringify(body)};
 const r=await fetch(path,o);let j={};try{j=await r.json()}catch(e){}return{status:r.status,data:j}}
function inline(parent,t){const re=/`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;let i=0,m;
 while((m=re.exec(t))){if(m.index>i)parent.append(t.slice(i,m.index));
  if(m[1]!==undefined)parent.append(el('code',m[1]));else if(m[2]!==undefined)parent.append(el('strong',m[2]));
  else if(m[3]!==undefined)parent.append(el('em',m[3]));
  else{const a=el('a',m[4]);a.href=m[5];a.target='_blank';a.rel='noopener noreferrer';parent.append(a)}i=re.lastIndex}
 if(i<t.length)parent.append(t.slice(i))}
function markdown(src){const root=el('div',undefined,'md description'),lines=String(src||'').split('\n');let i=0,list=null,para=null;
 const flush=()=>{list=null;para=null};
 while(i<lines.length){const l=lines[i++];let m;
  if(/^```/.test(l)){flush();const code=[];while(i<lines.length&&!/^```/.test(lines[i]))code.push(lines[i++]);i++;
   const pre=el('pre');pre.append(el('code',code.join('\n')));root.append(pre)}
  else if((m=/^(#{1,4})\s+(.*)$/.exec(l))){flush();const h=el('h'+m[1].length);inline(h,m[2]);root.append(h)}
  else if((m=/^\s*([-*]|\d+\.)\s+(.*)$/.exec(l))){const tag=/\d/.test(m[1])?'ol':'ul';
   if(!list||list.tagName.toLowerCase()!==tag){list=el(tag);root.append(list);para=null}const li=el('li');inline(li,m[2]);list.append(li)}
  else if(!l.trim())flush();
  else{if(!para){para=el('p');root.append(para);list=null}else para.append(' ');inline(para,l)}}
 return root}
const KIND={design:['#7c3aed','design'],build:['#0369a1','build'],checks:['#0f766e','checks'],review:['#b45309','review'],
 commit:['#047857','commit'],push:['#0e7490','push'],pr:['#4338ca','PR'],done:['#15803d','done'],blocked:['#b91c1c','blocked']};
const OUT={designed:'designed',in_review:'in review',local_review:'local review',pushed:'pushed'};
const svg=(t,a,...kids)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const k in a)e.setAttribute(k,a[k]);e.append(...kids.filter(Boolean));return e};
const fmtMs=ms=>ms<1000?'':ms<60000?Math.round(ms/1000)+'s':Math.floor(ms/60000)+'m'+String(Math.round(ms%60000/1000)).padStart(2,'0')+'s';
function timeline(events,running){const root=document.getElementById('timeline');root.replaceChildren();
 if(!events.length){root.append(el('div','No history recorded for this task yet.','tl-empty'));return}
 const items=[];let phase='',prev=null,pending='',blockedBefore=false;
 events.forEach((e,i)=>{const ms=events[i+1]?Date.parse(events[i+1].ts)-Date.parse(e.ts):0;
  if(e.kind==='phase'){phase=e.phase;if(prev)pending=prev==='blocked'?'retried':e.phase==='design'?'redesign':'changes requested';prev=e.phase;return}
  if(e.kind==='step'){const k={pi_turn:phase,checks:'checks',review:'review',commit:'commit',push:'push',pr:'pr'}[e.step];if(!k)return;
   items.push({kind:k,label:KIND[k][1],ms,status:'ok',why:k===phase||k==='design'?pending:''});if(k===phase||k==='design')pending='';return}
  if(e.kind==='repair'){const c=items.findLast(x=>x.kind==='checks');if(c){c.status='failed';c.sub='failed'}pending='checks failed';return}
  if(e.kind==='review'){const r=items.findLast(x=>x.kind==='review'),ok=e.verdict==='approve',v=e.verdict==='minor'?'minor':ok?'approved':'changes';
   if(r){r.label='review #'+e.number;r.status=ok?'ok':'changes';r.sub=v;r.reply=e.text||'(no reply text recorded)';r.verdict=ok?'APPROVE':v.toUpperCase()}if(!ok)pending='changes requested';return}
  if(e.kind==='outcome'){items.push({kind:'done',label:OUT[e.outcome]||e.outcome,status:'ok'});return}
  if(e.kind==='blocked'){const l=items[items.length-1];if(l)l.status='failed';items.push({kind:'blocked',label:'blocked',sub:e.reason.slice(0,16),status:'failed',tip:e.reason});prev='blocked'}});
 const end=items[items.length-1];
 if(running&&end&&end.kind!=='done'&&end.kind!=='blocked'){end.current=true;end.sub=end.sub||'running';end.ms=Date.now()-Date.parse(events[events.length-1].ts);
  const ORDER=phase==='design'?['design']:['build','checks','review','commit','pr'];
  for(const k of ORDER.slice(ORDER.indexOf(end.kind)+1))items.push({kind:k,label:KIND[k][1],status:'todo'})}
 const W=1000,NW=104,NH=50,STEP=126,PER=7,RH=130,TOP=70;
 items.forEach((x,k)=>{x.x=10+NW/2+(k%PER)*STEP;x.y=TOP+Math.floor(k/PER)*RH});
 const rows=Math.ceil(items.length/PER),marker=(id,c)=>svg('marker',{id,viewBox:'0 0 10 10',refX:'8',refY:'5',markerWidth:'7',markerHeight:'7',orient:'auto'},svg('path',{d:'M0 0L10 5L0 10z',class:'fmark '+c}));
 const links=items.slice(1).map((b,i)=>{const a=items[i],back=b.why&&b.kind!=='done';
  if(a.y===b.y&&!back)return svg('line',{x1:a.x+NW/2,y1:a.y,x2:b.x-NW/2-4,y2:b.y,class:'fedge','marker-end':'url(#arr)'});
  if(a.y===b.y){const t=a.y-NH/2-40;return svg('g',{},svg('path',{d:`M${a.x} ${a.y-NH/2} C${a.x} ${t} ${b.x} ${t} ${b.x} ${b.y-NH/2-4}`,class:'floop','marker-end':'url(#arrb)'}),
   svg('text',{x:(a.x+b.x)/2,y:t+6,class:'flabel'},'↩ '+b.why))}
  const mid=a.y+NH/2+24;return svg('g',{},svg('path',{d:`M${a.x} ${a.y+NH/2} L${a.x} ${mid} L${b.x} ${mid} L${b.x} ${b.y-NH/2-4}`,class:back?'floop':'fedge','marker-end':back?'url(#arrb)':'url(#arr)'}),
   back?svg('text',{x:(a.x+b.x)/2,y:mid-6,class:'flabel'},'↩ '+b.why):null)});
 const boxes=items.map(x=>{const g=svg('g',{class:'fnode '+(x.status==='ok'?'':x.status)+(x.current?' current':''),transform:`translate(${x.x-NW/2},${x.y-NH/2})`});
  g.style.setProperty('--c',KIND[x.kind][0]);g.append(svg('rect',{width:NW,height:NH,rx:9}),svg('text',{x:NW/2,y:21},x.label),
   svg('text',{x:NW/2,y:37,class:'fs'},[x.sub,fmtMs(x.ms||0)].filter(Boolean).join(' · ')));if(x.tip)g.append(svg('title',{},x.tip));
  if(x.reply){g.style.cursor='pointer';g.append(svg('title',{},'Click to see the review'));g.onclick=()=>{box.replaceChildren(el('h4',x.label+' – VERDICT: '+x.verdict),markdown(x.reply))}}return g});
 const box=el('div',undefined,'review-out');
 const chart=svg('svg',{viewBox:`0 0 ${W} ${TOP+(rows-1)*RH+60}`,class:'flowsvg',role:'img','aria-label':'The path this task took'},svg('defs',{},marker('arr',''),marker('arrb','b')),...links,...boxes);
 const legend=el('div',undefined,'legend');for(const k of['design','build','checks','review','commit','pr','done','blocked']){const i=el('span');const sw=el('i');sw.style.setProperty('--c',KIND[k][0]);i.append(sw,KIND[k][1]);legend.append(i)}
 legend.append(el('span','amber arc = sent back · red outline = failed · dashed = still to come'));root.append(chart,legend,box)}
function say(t){msgEl.textContent=t||''}
async function move(card,to){const r=await api('/api/task/'+card.key+'/move',{from:card.state,to});
 say(r.status===200?'':(r.data.error||'failed'));refresh();
 if(r.status===400&&['factory:local-review','factory:pushed','factory:in-review'].includes(card.state)&&to==='factory:ready-for-build'){
  await openDetail(card.key);if(openKey===card.key){commentStatus.textContent=r.data.error;commentBody.focus()}
 }}
function render(data){const cols=document.getElementById('cols');cols.replaceChildren();
 const repoSel=document.getElementById('repo');if(!repoSel.options.length)for(const r of data.repos){const o=el('option',r);o.value=r;repoSel.append(o)}
 const groups=OPEN.concat(['done']);
 const colors=['#6366f1','#7c3aed','#a21caf','#0369a1','#047857','#0f766e','#0e7490','#b45309','#b91c1c','#475569'];
 for(const [i,s] of groups.entries()){const col=el('div',undefined,'col');col.style.setProperty('--accent',colors[i]);
  const cards=data.cards.filter(c=>(s==='done'?(c.state==='done'||c.state==='canceled'):c.state===s));
  const heading=el('h2',NAMES[s]);heading.append(el('span',String(cards.length),'count'));col.append(heading);
  col.ondragover=e=>{e.preventDefault();col.classList.add('over')};col.ondragleave=()=>col.classList.remove('over');
  col.ondrop=e=>{e.preventDefault();col.classList.remove('over');const c=JSON.parse(e.dataTransfer.getData('text/plain'));
   const target=s==='done'?(ALLOWED[c.state]||[]).find(t=>t==='done'||t==='canceled'):s;
   if(!(ALLOWED[c.state]||[]).includes(target)){say('That move is not allowed');return}move(c,target)};
  for(const c of cards){
   const d=el('div',undefined,'card');d.draggable=OPEN.includes(c.state);d.tabIndex=0;d.setAttribute('role','button');
   d.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();d.click()}};
   d.ondragstart=e=>{dragging=true;e.dataTransfer.setData('text/plain',JSON.stringify(c))};d.ondragend=()=>{dragging=false};
   d.append(el('div',c.ref,'ref'),el('div',c.title,'title'));
   const tags=el('div',undefined,'tags');tags.append(el('span',c.repo,'tag'),el('span',c.state==='canceled'?'Canceled':c.state==='done'?'Done':NAMES[c.state]||c.state,'tag state'));d.append(tags);
   if(c.running){const r=c.running;d.append(el('div',r.phase+' · '+r.step+' · round '+r.round+' · '+Math.floor(r.elapsed/60)+'m'+String(r.elapsed%60).padStart(2,'0')+'s','run'))}
   if(c.tokens)d.append(el('div',c.tokens.input+' in / '+c.tokens.output+' out','ref'));
   d.onclick=()=>openDetail(c.key);col.append(d)}
  cols.append(col);if(s==='factory:building')cols.append(el('div',undefined,'brk'))}}
async function refresh(){if(dragging)return;const r=await api('/api/board');if(r.status===200)render(r.data)}
function openDetail(key){if(openKey!==key){openKey=key;detail.style.display='none';detail.scrollTop=0;
 thread.replaceChildren();commentForm.reset();commentStatus.textContent=''}return showDetail()}
document.getElementById('close-detail').onclick=()=>{openKey=null;detail.style.display='none'};
async function showDetail(){if(!openKey)return;const key=openKey,request=++detailRequest,r=await api('/api/task/'+key);
 if(r.status!==200||openKey!==key||request!==detailRequest)return;const t=r.data;
 const info=document.getElementById('task-info');
 info.replaceChildren(el('h3',t.ref+' '+t.title),el('div',t.state+(t.running?' ('+t.running.step+', round '+t.running.round+')':'')));
 const actions=el('div',undefined);actions.id='task-actions';for(const to of ALLOWED[t.state]||[]){
  const label=t.state==='factory:design-review'&&to==='factory:ready-for-build'?'Approve design':to==='done'?'Mark done':to==='canceled'?'Cancel':'Move to '+NAMES[to];
  const b=el('button',label);b.onclick=()=>move(t,to);actions.append(b)}if(actions.childElementCount)info.append(actions);
 info.append(markdown(t.description));timeline(t.events||[],!!t.running);
 if(t.running){const b=el('button','Focus in Rex');b.onclick=()=>api('/api/task/'+t.key+'/focus',{});info.append(b)}
 if(t.can_publish){const b=el('button','Publish (push'+(t.can_publish==='pr'?' + open PR':'')+')');
  b.onclick=async()=>{b.disabled=true;const r=await api('/api/task/'+t.key+'/publish',{});say(r.status===200?'':(r.data.error||'failed'));refresh()};info.append(b)}
 if(t.branch)info.append(el('div','Branch: '+t.branch));
 if(t.pr_url&&t.pr_url.startsWith('https://')){const a=el('a','Pull request: '+t.pr_url);a.href=t.pr_url;a.target='_blank';a.rel='noopener noreferrer';info.append(a)}
 if(t.tokens)info.append(el('div','Tokens: '+t.tokens.input+' in / '+t.tokens.output+' out'));
 if(t.run)info.append(el('div','Run: '+[t.run.phase,t.run.step,t.run.outcome,t.run.detail].filter(Boolean).join(' · ')));
 for(const c of t.comments.slice(thread.children.length)){const item=el('article',undefined,'comment');
  const date=new Date(Number(c.created_at)*1000),when=el('time',date.toLocaleString());when.dateTime=date.toISOString();
  item.append(el('strong',c.author),when,markdown(c.body));thread.append(item)}
 document.getElementById('task-output').replaceChildren(el('h4','Agent activity'),el('pre',t.agent.join('\n')),
  el('h4','Check output'),el('pre',t.checks.join('\n')));detail.style.display='block'}
commentForm.onsubmit=async e=>{e.preventDefault();const key=openKey,body=commentBody.value;
 if(!key)return;if(!body.trim()){commentStatus.textContent='Write a comment first';return}
 const button=commentForm.querySelector('button');button.disabled=true;
 try{const r=await api('/api/task/'+key+'/comments',{body});if(openKey!==key)return;
  commentStatus.textContent=r.status===201?'Comment posted':(r.data.error||'Could not post comment');
  if(r.status===201){if(commentBody.value===body)commentBody.value='';showDetail()}
 }catch(e){if(openKey===key)commentStatus.textContent='Could not post comment'}
 finally{button.disabled=false}};
const dlg=document.getElementById('create-dialog');
document.getElementById('new-task').onclick=()=>dlg.showModal();document.getElementById('cancel-create').onclick=()=>dlg.close();
document.getElementById('create').onsubmit=async e=>{e.preventDefault();const r=await api('/api/tasks',{repo:document.getElementById('repo').value,
 title:document.getElementById('title').value,description:document.getElementById('desc').value});
 if(r.status===201){document.getElementById('title').value='';document.getElementById('desc').value=document.getElementById('desc').defaultValue;say('');dlg.close()}else say(r.data.error||'failed');refresh()};
refresh();setInterval(()=>{refresh();showDetail()},2000);
</script></body></html>"""
