"""A local page for labeling full SEC contracts, one at a time.

It runs only on this computer. What the panel shows is always what was saved: each
change is written to disk first, and the panel is then drawn again from the saved answers.
"""

from __future__ import annotations

import argparse
import re
import zipfile
from collections.abc import Sequence
from html import escape
from pathlib import Path

from lexshift.labeling_log import check_seconds
from lexshift.labeling_server import (
    COMMON_SCRIPT,
    LocalServer,
    Reply,
    choice,
    clause_rules,
    clock_attributes,
    document,
    inline,
    markdown,
    plain,
    typed,
)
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
        shown = plain(text[start:end])
        return f'<span data-s="{start}">{shown}</span>'

    return "".join(
        f"<p>{' '.join(span(*place) for place in block)}</p>" for block in layout(text)
    )


def _clause_card(
    number: int, clause: Clause, given: ClauseAnswer | None, reasons: Sequence[str], off: str
) -> str:
    key = clause.key
    answers = "".join(
        choice(f"{key}-answer", value, label, given is not None and given.answer == value, off)
        for value, label in ANSWERS.items()
    )
    # Passages stay on the card if the answer changes, so a slip of the mouse loses nothing.
    passages = "".join(
        f'<li data-start="{passage.start}" data-end="{passage.end}">'
        f"<q>{plain(passage.text)}</q> "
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
            choice(f"{key}-reason", reason, reason, given.reason == reason, off)
            for reason in reasons
        ) + "</div>"
    unsure = choice(f"{key}-unsure", "unsure", "Unsure", bool(given and given.unsure),
                     off if given else " disabled", "checkbox")

    return (
        f'<section data-clause="{escape(key)}"><h2>{number}. {escape(clause.name)}</h2>'
        f"<p class=question>{inline(clause.question)}</p>"
        f"<div class=row>{answers}<span class=unsure>{unsure}</span></div>"
        f"{reason_part}{passage_part}{clause_rules(clause)}</section>"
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
            choice("unusable", reason, reason, state.unusable_reason == reason, off)
            for reason in guide.unusable_reasons
        ) + "</div>"
    parts.append(
        "<section><h2>Is the file usable?</h2><div class=row>"
        + choice("usable", "yes", "Usable", state.usable is True, off)
        + choice("usable", "no", "Not usable", state.usable is False, off)
        + f"</div>{reasons}<div class=rules><div>{markdown(guide.usable_rules)}</div></div>"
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


_SCRIPT = """
const box=document.getElementById('contract'),place=document.body.dataset.place;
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
box.scrollTop=Number(localStorage.getItem(place)||0);
box.addEventListener('scroll',()=>localStorage.setItem(place,box.scrollTop),{passive:true});
"""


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
    help_text = markdown(guide.how_to_work) + markdown(guide.answer_rules)
    body = (
        f"<header><h1>{name}</h1><span>Labeler {store.labeler_id}</span>"
        f'<span id="clock" data-label="Reading time">Reading time</span><nav>{"".join(links)}</nav>'
        f'<div id="error" role="alert" hidden></div></header>'
        f'<main id="contract">{render_contract(store.contracts[name].text)}</main>'
        f'<div id="side"><details><summary>How to work, and the three answers</summary>'
        f'{help_text}</details><div id="panel">{render_panel(name, store)}</div></div>'
    )
    attributes = (
        f"{clock_attributes(state.active_seconds, state.finished_at is not None)} "
        f'data-place="{store.labeler_id}-{name}"'
    )
    return document(f"{name} - contract labeling", attributes, body, COMMON_SCRIPT + _SCRIPT)


def _change(store: LabelStore, name: str, body: object) -> None:
    """Check one request fully before saving anything from it."""
    if not isinstance(body, dict):
        raise ValueError("Unexpected request.")
    action, seconds = body.get("action"), check_seconds(body.get("seconds", 0))
    reason = typed(body, "reason", str)
    if action == "usable":
        usable = body.get("usable")
        if type(usable) is not bool:
            raise ValueError("Say whether the file is usable.")
        store.usable(name, usable, reason)
    elif action == "clause":
        passages = typed(body, "passages", list, [])
        if not all(
            isinstance(place, list) and len(place) == 2 and all(type(n) is int for n in place)
            for place in passages
        ):
            raise ValueError("Unexpected passage.")
        store.clause(
            name, str(body.get("clause")), answer=str(body.get("answer")),
            passages=[(start, end) for start, end in passages],
            reason=reason, unsure=typed(body, "unsure", bool, False),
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


def make_server(
    contracts: Sequence[SecContract], guide: Guide, store: LabelStore, *, port: int
) -> LocalServer:
    """Create the local labeling server; the caller runs ``serve_forever``."""

    def contract(path: str) -> str | None:
        name = path.removeprefix("/contract/")
        return name if name != path and name in store.contracts else None

    def get(path: str) -> Reply | None:
        if path == "/":
            for item in contracts:
                if store.states[item.contract_id].finished_at is None:
                    return Reply(303, location=f"/contract/{item.contract_id}")
            links = " ".join(
                f'<a href="/contract/{item.contract_id}">{item.contract_id}</a>'
                for item in contracts
            )
            return Reply(200, document(
                "Finished", "class=plain",
                f"<h1>All {len(contracts)} contracts are finished</h1>"
                f"<p>You can close this page. To check one: {links}</p>",
            ))
        name = contract(path)
        if name is None:
            return None
        store.open(name)
        return Reply(200, render_page(name, contracts, store))

    def post(path: str, body: object) -> dict | None:
        name = contract(path)
        if name is None:
            return None
        _change(store, name, body)
        state = store.states[name]
        return {
            "panel": render_panel(name, store),
            "seconds": state.active_seconds,
            "finished": state.finished_at is not None,
        }

    return LocalServer(port, get, post)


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
    server.run()


if __name__ == "__main__":
    main()
