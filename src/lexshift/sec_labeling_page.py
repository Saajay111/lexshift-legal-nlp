"""A local page for labeling full SEC contracts, one at a time.

It runs only on this computer. What the panel shows is always what was saved: each
change is written to disk first, and the panel is then drawn again from the saved answers.
"""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from collections.abc import Sequence
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lexshift.sec_labeling_inputs import (
    Clause,
    Guide,
    SecContract,
    load_contracts,
    load_guide,
    private_directory,
)
from lexshift.sec_labeling_store import ANSWERS, ClauseAnswer, LabelStore

FIRST_PORT = 8771
IDLE_SECONDS = 120
_MAX_BODY = 100_000
_LONG_LINE = 900
_WRAPPED_LINE = 60

Span = tuple[int, int]

_NUMBER = r"(?:\(?(?:[a-z]{1,2}|[ivx]+|\d{1,2})\)|\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}\.)"
_ONLY_NUMBER = re.compile(rf"(?:{_NUMBER}|[•·o-])", re.IGNORECASE)
_STARTS_CLAUSE = re.compile(rf"{_NUMBER}\s|(?:article|section)\s", re.IGNORECASE)
_BREAK = re.compile(
    r"[ \t\xa0]{3,}"
    rf"|(?<=[.;:])\s+(?=(?:{_NUMBER}|ARTICLE|SECTION|Article|Section)\s)"
    r"|(?<=[.;:])[ \t\xa0]{2,}"
)
_SENTENCE = re.compile(r"(?<=[.;])\s+(?=[A-Z(\"\u201c])")
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")


def _trim(text: str, start: int, end: int) -> Span | None:
    piece = text[start:end]
    if not piece.strip():
        return None
    start += len(piece) - len(piece.lstrip())
    return start, start + len(piece.strip())


def _split_long(text: str, line: Span) -> list[Span]:
    """Break one very long line where the wording suggests a new paragraph."""
    edges = [line[0]]
    for match in _BREAK.finditer(text, *line):
        edges.append(match.start())
    edges.append(line[1])
    pieces = []
    for start, end in zip(edges, edges[1:], strict=False):
        while end - start > _LONG_LINE:
            match = _SENTENCE.search(text, start + _LONG_LINE // 2, end)
            if match is None:
                break
            pieces.append((start, match.start()))
            start = match.start()
        pieces.append((start, end))
    return [span for piece in pieces if (span := _trim(text, *piece)) is not None]


def layout(text: str) -> list[list[Span]]:
    """Group the text into paragraphs, as positions in the unchanged text.

    Only spacing falls outside the spans, so no word is hidden, moved, or changed.
    """
    lines = [_trim(text, *match.span()) for match in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)]
    sizes = sorted(line[1] - line[0] for line in lines if line)
    full = max(_WRAPPED_LINE, 0.75 * sizes[int(0.95 * len(sizes))]) if sizes else 0
    blocks: list[list[Span]] = []
    previous: Span | None = None
    for line in lines:
        if line is not None:
            words = text[slice(*line)]
            wrapped = previous is not None and full <= previous[1] - previous[0] <= _LONG_LINE
            numbered = bool(blocks) and len(blocks[-1]) == 1 and _ONLY_NUMBER.fullmatch(
                text[slice(*blocks[-1][0])])
            if line[1] - line[0] > _LONG_LINE:
                blocks += [[piece] for piece in _split_long(text, line)]
            elif numbered and not _ONLY_NUMBER.fullmatch(words) or (
                wrapped and not _STARTS_CLAUSE.match(words)
            ):
                blocks[-1].append(line)
            else:
                blocks.append([line])
        previous = line
    return blocks


def render_contract(text: str) -> str:
    """Show the full text. Each span carries its position in the original."""
    def span(start: int, end: int) -> str:
        shown = escape(_CONTROL.sub("\ufffd", text[start:end]))
        return f'<span data-s="{start}">{shown}</span>'

    return "".join(
        f"<p>{' '.join(span(*place) for place in block)}</p>" for block in layout(text)
    )


def _inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(text))
    return re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)


def _markdown(text: str) -> str:
    """Show the few kinds of formatting the guide uses."""
    parts = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip().splitlines()
        items = [re.fullmatch(r"(?:-|(\d+)\.) (.+)", line) for line in lines]
        if lines and lines[0].startswith("|"):
            rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
            parts.append("<table>" + "".join(
                "<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in row) + "</tr>"
                for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)
            ) + "</table>")
            continue
        for line, item in zip(lines, items, strict=True):
            parts.append(f"<p>{_inline(line)}</p>" if item is None else (
                f"<p class=item>{item[1] + '.' if item[1] else '&bull;'} {_inline(item[2])}</p>"
            ))
    return "".join(parts)


def _choice(
    group: str, value: str, label: str, checked: bool, off: str, kind: str = "radio"
) -> str:
    mark = " checked" if checked else ""
    return (
        f'<label><input type="{kind}" id="{escape(group)}-{escape(value)}" '
        f'name="{escape(group)}" value="{escape(value)}"{mark}{off}> {escape(label)}</label>'
    )


def _clause_card(
    number: int, clause: Clause, given: ClauseAnswer | None, reasons: Sequence[str], off: str
) -> str:
    key = clause.key
    answers = "".join(
        _choice(f"{key}-answer", value, label, given is not None and given.answer == value, off)
        for value, label in ANSWERS.items()
    )
    # Passages stay on the card if the answer changes, so a slip of the mouse loses nothing.
    passages = "".join(
        f'<li data-start="{passage.start}" data-end="{passage.end}">'
        f"<q>{escape(_CONTROL.sub(chr(0xFFFD), passage.text))}</q> "
        f'<button data-do="remove"{off}>Remove</button></li>'
        for passage in (given.passages if given else ())
    )
    present = given is not None and given.answer == "present"
    passage_part = (
        f'<div{"" if present else " hidden"}><p>Select the shortest full sentence or sentences '
        f'in the contract, then:</p><button data-do="add" id="{key}-add"{off}>'
        f"Add selected text</button><ol>{passages}</ol></div>"
    )
    reason_part = ""
    if given is not None and given.answer == "cannot_tell":
        reason_part = "<p>Why?</p><div class=choices>" + "".join(
            _choice(f"{key}-reason", reason, reason, given.reason == reason, off)
            for reason in reasons
        ) + "</div>"
    unsure = _choice(f"{key}-unsure", "unsure", "Unsure", bool(given and given.unsure),
                     off if given else " disabled", "checkbox")

    def rules(title: str, values: Sequence[str]) -> str:
        rows = "".join(f"<li>{_inline(value)}</li>" for value in values)
        return f"<div><b>{title}</b><ul>{rows}</ul></div>"

    return (
        f'<section data-clause="{escape(key)}"><h2>{number}. {escape(clause.name)}</h2>'
        f"<p class=question>{_inline(clause.question)}</p>"
        f"<div class=row>{answers}<span class=unsure>{unsure}</span></div>"
        f"{reason_part}{passage_part}<div class=rules>{rules('Present', clause.present)}"
        f"{rules('Absent', clause.absent)}</div>{_markdown(clause.note)}</section>"
    )


def render_panel(name: str, store: LabelStore) -> str:
    """Draw the questions from the saved answers."""
    state, guide = store.states[name], store.guide
    done = state.finished_at is not None
    off = " disabled" if done else ""
    parts = []
    if done:
        parts.append(
            "<section><h2>Finished</h2><p>The answers are locked.</p>"
            '<button data-do="reopen">Reopen to change an answer</button> '
            '<a href="/">Next contract</a></section>'
        )
    reasons = ""
    if state.usable is False:
        reasons = "<p>Why not?</p><div class=choices>" + "".join(
            _choice("unusable", reason, reason, state.unusable_reason == reason, off)
            for reason in guide.unusable_reasons
        ) + "</div>"
    parts.append(
        "<section><h2>Is the file usable?</h2><div class=row>"
        + _choice("usable", "yes", "Usable", state.usable is True, off)
        + _choice("usable", "no", "Not usable", state.usable is False, off)
        + f"</div>{reasons}<div class=rules><div>{_markdown(guide.usable_rules)}</div></div>"
        "</section>"
    )
    if state.usable:
        parts += [
            _clause_card(number, clause, state.clauses.get(clause.key),
                         guide.cannot_tell_reasons, off)
            for number, clause in enumerate(guide.clauses, 1)
        ]
    if not done:
        left = store.missing(name)
        todo = "".join(f"<li>{escape(item)}</li>" for item in left)
        parts.append(
            f"<section><h2>Finish</h2><ul>{todo}</ul>"
            f'<button data-do="finish"{" disabled" if left else ""}>'
            "Finish this contract</button></section>"
        )
    return "".join(parts)


_STYLE = """
:root{color-scheme:light dark}*{box-sizing:border-box}
body{font:15px/1.45 system-ui,sans-serif;margin:0;height:100vh;display:grid;
grid-template:auto 1fr/minmax(0,1.25fr) minmax(400px,1fr)}
body.plain{display:block;padding:40px}
header{grid-column:1/3;border-bottom:1px solid #8886;padding:8px 16px;display:flex;
flex-wrap:wrap;gap:6px 14px;align-items:center}
header nav{display:flex;flex-wrap:wrap;gap:4px}
nav a{padding:1px 6px;border:1px solid #8886;border-radius:4px;text-decoration:none}
nav a[aria-current]{outline:2px solid Highlight}
#error{grid-column:1/3;background:#b00020;color:#fff;padding:8px 12px;border-radius:4px}
#contract,#side{overflow:auto;padding:12px 20px 80px}
#contract{font:17px/1.6 Georgia,serif;font-variant-numeric:lining-nums;overflow-wrap:anywhere}
#contract p{max-width:78ch;margin:0 auto 12px;white-space:pre-wrap}
#side{border-left:1px solid #8886}#panel{user-select:none}
section{border:1px solid #8886;border-radius:8px;padding:10px 14px;margin:0 0 14px}
h1{font-size:18px;margin:0}h2{font-size:16px;margin:0 0 6px}p,ul,ol{margin:4px 0}
.question{font-weight:600}.row{display:flex;flex-wrap:wrap;gap:6px 18px;margin:8px 0}
.unsure{margin-left:auto}.choices label{display:block}
.rules{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:4px 16px;
font-size:13.5px;border-top:1px solid #8884;margin-top:8px;padding-top:6px}
ul,ol{padding-left:18px}.item{padding-left:14px}
td{border:1px solid #8886;padding:4px 8px;vertical-align:top}table{border-collapse:collapse}
button{font:inherit;padding:4px 10px;cursor:pointer}label{cursor:pointer}
q{overflow-wrap:anywhere}[hidden]{display:none!important}
"""

_SCRIPT = """
const box=document.getElementById('contract'),panel=document.getElementById('panel');
const error=document.getElementById('error'),clock=document.getElementById('clock');
const idle=Number(document.body.dataset.idle)*1000,place=document.body.dataset.place;
let saved=Number(document.body.dataset.seconds),finished=document.body.dataset.finished==='1';
let waiting=0,last=performance.now(),touched=last,queue=Promise.resolve();
function show(message){error.textContent=message;error.hidden=!message}
function take(){const s=Math.min(60,Math.round(waiting*10)/10);waiting=Math.max(0,waiting-s);
return s}
function send(body,after){
  const change=body.action!=='reading';
  if(change)panel.inert=true;
  queue=queue.then(async()=>{
    const seconds=take(),focus=document.activeElement&&document.activeElement.id;
    try{
      const reply=await fetch(location.pathname,{method:'POST',
        body:JSON.stringify({...body,seconds})});
      const text=await reply.text();
      if(!reply.ok)throw new Error(text);
      const data=JSON.parse(text);saved=data.seconds;finished=data.finished;show('');
      if(change){panel.innerHTML=data.panel;const old=focus&&document.getElementById(focus);
        if(old)old.focus({preventScroll:true})}
      if(after)after();
    }catch(problem){
      waiting+=seconds;
      if(change)panel.innerHTML=lastPanel;
      show('NOT SAVED. '+(problem instanceof TypeError?
        'The labeling program is not running. Start it again, then reload this page.':
        problem.message));
    }
    if(change){lastPanel=panel.innerHTML;panel.inert=false}
  });
}
let lastPanel=panel.innerHTML;
function selected(){
  const selection=getSelection();
  if(!selection.rangeCount||selection.isCollapsed)return null;
  const range=selection.getRangeAt(0);let start=null,end=null;
  if(!range.intersectsNode(box))return null;
  for(const span of box.querySelectorAll('span[data-s]')){
    const node=span.firstChild;
    if(!range.intersectsNode(node))continue;
    const from=node===range.startContainer?range.startOffset:0;
    const to=node===range.endContainer?range.endOffset:node.length;
    if(to<=from)continue;
    // Count whole characters, because the saved positions do.
    const count=n=>Number(span.dataset.s)+[...node.data.slice(0,n)].length;
    if(start===null)start=count(from);
    end=count(to);
  }
  return start===null?null:[start,end];
}
function clause(card,extra){
  const on=name=>card.querySelector(`input[name="${card.dataset.clause}-${name}"]:checked`);
  const answer=on('answer'),reason=on('reason');
  send({action:'clause',clause:card.dataset.clause,answer:answer&&answer.value,
    reason:reason?reason.value:null,unsure:!!on('unsure'),
    passages:[...card.querySelectorAll('li[data-start]')].map(
      item=>[Number(item.dataset.start),Number(item.dataset.end)]),...extra});
}
panel.addEventListener('change',event=>{
  const input=event.target,card=input.closest('[data-clause]');
  if(card)clause(card);
  else if(input.name==='usable')send({action:'usable',usable:input.value==='yes'});
  else if(input.name==='unusable')send({action:'usable',usable:false,reason:input.value});
});
// Keep the text selected in the contract while the questions are used.
panel.addEventListener('mousedown',event=>event.preventDefault());
panel.addEventListener('click',event=>{
  const button=event.target.closest('button');if(!button)return;
  const card=button.closest('[data-clause]'),act=button.dataset.do;
  if(act==='add'){
    const found=selected();
    if(!found)return show('Select the wording in the contract first.');
    const passages=[...card.querySelectorAll('li[data-start]')].map(
      item=>[Number(item.dataset.start),Number(item.dataset.end)]);
    clause(card,{passages:[...passages,found]});getSelection().removeAllRanges();
  }else if(act==='remove'){button.closest('li').remove();clause(card)}
  else if(act==='finish')send({action:'finish'},()=>{location.href='/'});
  else if(act==='reopen')send({action:'reopen'});
});
for(const name of ['mousemove','mousedown','keydown','wheel','touchmove'])
  addEventListener(name,()=>{touched=performance.now()},{passive:true,capture:true});
function away(){
  if(finished||waiting<0.1)return;
  const seconds=take();
  if(navigator.sendBeacon(location.pathname,JSON.stringify({action:'reading',seconds})))
    saved+=seconds;
  else waiting+=seconds;
}
setInterval(()=>{
  const now=performance.now(),gone=Math.min(2,(now-last)/1000);last=now;
  const active=!finished&&!document.hidden&&document.hasFocus()&&now-touched<idle;
  if(active)waiting+=gone;
  if(waiting>=15&&!finished)send({action:'reading'});
  const total=Math.floor(saved+waiting);
  clock.textContent=`Reading time ${Math.floor(total/60)}:${String(total%60).padStart(2,'0')}`+
    (finished?' (finished)':active?'':' (paused)');
},1000);
addEventListener('pagehide',away);
document.addEventListener('visibilitychange',()=>{if(document.hidden)away()});
box.scrollTop=Number(localStorage.getItem(place)||0);
box.addEventListener('scroll',()=>localStorage.setItem(place,box.scrollTop),{passive:true});
"""


def _document(title: str, attributes: str, body: str, script: str = "") -> str:
    return (
        '<!DOCTYPE html><html lang="en" translate="no"><meta charset="utf-8">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style><body {attributes}>{body}"
        f"<script>{script}</script></body></html>"
    )


def render_page(name: str, contracts: Sequence[SecContract], store: LabelStore) -> str:
    """Render one contract beside its questions."""
    state, guide = store.states[name], store.guide
    links = []
    for contract in contracts:
        other = store.states[contract.contract_id]
        mark = " ✓" if other.finished_at else " …" if other.usable is not None else ""
        here = " aria-current=page" if contract.contract_id == name else ""
        links.append(f'<a href="/contract/{contract.contract_id}"{here}>'
                     f"{contract.contract_id}{mark}</a>")
    help_text = _markdown(guide.how_to_work) + _markdown(guide.answer_rules)
    body = (
        f"<header><h1>{name}</h1><span>Labeler {store.labeler_id}</span>"
        f'<span id="clock">Reading time</span><nav>{"".join(links)}</nav>'
        f'<div id="error" role="alert" hidden></div></header>'
        f'<main id="contract">{render_contract(store.contracts[name].text)}</main>'
        f'<div id="side"><details><summary>How to work, and the three answers</summary>'
        f'{help_text}</details><div id="panel">{render_panel(name, store)}</div></div>'
    )
    attributes = (
        f'data-idle="{IDLE_SECONDS}" data-seconds="{state.active_seconds}" '
        f'data-finished="{int(state.finished_at is not None)}" '
        f'data-place="{store.labeler_id}-{name}"'
    )
    return _document(f"{name} - contract labeling", attributes, body, _SCRIPT)


def _typed(body: dict, key: str, kind: type, default: object = None) -> object:
    value = body.get(key, default)
    if value is not default and type(value) is not kind:
        raise ValueError(f"Unexpected value for {key}.")
    return value


def _change(store: LabelStore, name: str, body: object) -> None:
    """Check one request fully before saving anything from it."""
    if not isinstance(body, dict):
        raise ValueError("Unexpected request.")
    action, seconds = body.get("action"), body.get("seconds", 0)
    if type(seconds) not in (int, float) or not 0 <= seconds <= 60:
        raise ValueError("Impossible reading time.")
    reason = _typed(body, "reason", str)
    if action == "usable":
        usable = body.get("usable")
        if type(usable) is not bool:
            raise ValueError("Say whether the file is usable.")
        store.usable(name, usable, reason)
    elif action == "clause":
        passages = _typed(body, "passages", list, [])
        if not all(
            isinstance(place, list) and len(place) == 2 and all(type(n) is int for n in place)
            for place in passages
        ):
            raise ValueError("Unexpected passage.")
        store.clause(
            name, str(body.get("clause")), answer=str(body.get("answer")),
            passages=[(start, end) for start, end in passages],
            reason=reason, unsure=_typed(body, "unsure", bool, False),
        )
    elif action == "reopen":
        store.reopen(name)
    elif action == "finish":
        if store.missing(name):
            raise ValueError(f"{name} is not complete yet.")
    elif action != "reading":
        raise ValueError("Unknown action.")
    store.reading(name, seconds)
    if action == "finish":
        store.finish(name)


class _Server(ThreadingHTTPServer):
    # On Windows, reuse would let two labeling pages share one port unnoticed.
    allow_reuse_address = False


def make_server(
    contracts: Sequence[SecContract], guide: Guide, store: LabelStore, *, port: int
) -> _Server:
    """Create the local labeling server; the caller runs ``serve_forever``."""

    class Handler(BaseHTTPRequestHandler):
        def _reply(
            self, status: int, body: str = "", kind: str = "text/plain",
            location: str | None = None,
        ) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            if location is not None:
                self.send_header("Location", location)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(data)

        def _is_local(self) -> bool:
            # Refuse other sites that reach this server through the browser.
            local = f"127.0.0.1:{self.server.server_address[1]}"
            if self.command == "POST" and self.headers.get("Origin") != f"http://{local}":
                return False
            return self.headers.get("Host") == local

        def _contract(self) -> str | None:
            name = self.path.removeprefix("/contract/")
            return name if name != self.path and name in store.contracts else None

        def do_GET(self) -> None:
            if not self._is_local():
                return self._reply(403, "Not allowed.")
            if self.path == "/":
                for contract in contracts:
                    if store.states[contract.contract_id].finished_at is None:
                        return self._reply(303, location=f"/contract/{contract.contract_id}")
                links = " ".join(
                    f'<a href="/contract/{item.contract_id}">{item.contract_id}</a>'
                    for item in contracts
                )
                return self._reply(200, _document(
                    "Finished", "class=plain",
                    f"<h1>All {len(contracts)} contracts are finished</h1>"
                    f"<p>You can close this page. To check one: {links}</p>",
                ), "text/html")
            name = self._contract()
            if name is None:
                return self._reply(404, "Not found.")
            try:
                store.open(name)
            except (OSError, ValueError) as error:
                return self._reply(500, str(error))
            return self._reply(200, render_page(name, contracts, store), "text/html")

        def do_POST(self) -> None:
            length = self.headers.get("Content-Length") or ""
            if not length.isdecimal() or int(length) > _MAX_BODY:
                self.close_connection = True
                return self._reply(413, "The request is too large.")
            raw = self.rfile.read(int(length))
            if not self._is_local():
                return self._reply(403, "Not allowed.")
            name = self._contract()
            if name is None:
                return self._reply(404, "Not found.")
            try:
                _change(store, name, json.loads(raw))
            except ValueError as error:
                known = not isinstance(error, (json.JSONDecodeError, UnicodeDecodeError))
                return self._reply(400, str(error) if known else "Unreadable request.")
            except OSError:
                return self._reply(500, "The label file could not be written.")
            state = store.states[name]
            return self._reply(200, json.dumps({
                "panel": render_panel(name, store),
                "seconds": state.active_seconds,
                "finished": state.finished_at is not None,
            }), "application/json")

        def log_message(self, format: str, *args: object) -> None:
            return None

    return _Server(("127.0.0.1", port), Handler)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Label the SEC practice contracts.")
    parser.add_argument("--root", type=Path, required=True,
                        help="Private SEC folder that holds frame and text.")
    parser.add_argument("--labeler", required=True, help="Labeler ID, such as L1.")
    parser.add_argument("--out", type=Path,
                        help="Private label folder. Default: labels/practice in the SEC folder.")
    parser.add_argument("--port", type=int, help="Default: 8771 for L1, 8772 for L2, and so on.")
    options = parser.parse_args(arguments)
    try:
        contracts, guide = load_contracts(options.root), load_guide(options.root)
        out = private_directory(options.out or options.root / "labels" / "practice")
        store = LabelStore(out, options.labeler, contracts, guide)
        port = options.port or FIRST_PORT - 1 + int(options.labeler[1:])
        server = make_server(contracts, guide, store, port=port)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Stopped: {error}") from error
    print(f"All {len(contracts)} contracts match their hashes. Labeler {store.labeler_id}.")
    print(f"Open http://127.0.0.1:{server.server_address[1]}/ and press Ctrl+C here to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped. Every answer is saved.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
