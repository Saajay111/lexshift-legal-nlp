"""A local page for checking whether short passages contain a clause."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from html import escape
from pathlib import Path

from lexshift.labeling_server import (
    COMMON_SCRIPT,
    LocalServer,
    Reply,
    choice,
    clause_rules,
    clock_attributes,
    document,
    inline,
    plain,
    typed,
)
from lexshift.passage_check import ANSWERS, PassageStore, load_passages
from lexshift.sec_labeling_inputs import load_guide, private_directory

FIRST_PORT = 8871

_SCRIPT = """
panel.addEventListener('change',()=>{
  const answer=panel.querySelector('input[name=answer]:checked');
  if(answer)send({action:'answer',answer:answer.value,
    unsure:panel.querySelector('input[name=unsure]').checked});
});
// Wait for the last answer to be saved, and stay here if it was not.
function go(id){queue=queue.then(()=>{if(error.hidden)document.getElementById(id)?.click()})}
const keys={1:'answer-yes',2:'answer-no',3:'answer-cannot_tell',u:'unsure-unsure'};
addEventListener('keydown',event=>{
  if(event.ctrlKey||event.altKey||event.metaKey||event.repeat)return;
  const key=event.key.toLowerCase();
  if(key==='arrowleft')go('back');
  else if(key==='arrowright'||key==='enter')go('next');
  else if(keys[key]){if(!panel.inert)document.getElementById(keys[key]).click()}
  else return;
  event.preventDefault();
});
"""


def render_panel(name: str, store: PassageStore) -> str:
    """Draw the question from the saved answer."""
    state = store.states[name]
    clause = next(
        item for item in store.guide.clauses if item.key == store.passages[name].clause)
    answers = "".join(
        choice("answer", value, f"{number}. {label}", state.answer == value, "")
        for number, (value, label) in enumerate(ANSWERS.items(), 1)
    )
    unsure = choice("unsure", "unsure", "Unsure (U)", state.unsure,
                    "" if state.answer else " disabled", "checkbox")
    changed = ""
    if state.changed_after_return:
        changed = f"<p>Times changed after going back: {state.changed_after_return}</p>"
    return (
        f"<section><h2>{escape(clause.name)}</h2>"
        "<p class=question>Does this text contain the clause?</p>"
        f"<div class=row>{answers}<span class=unsure>{unsure}</span></div>{changed}"
        f"<p>{store.answered} of {len(store.states)} answered</p></section>"
        f"<section><p class=question>{inline(clause.question)}</p>"
        f"<p>Present means yes, and Absent means no.</p>{clause_rules(clause)}</section>"
    )


def render_page(name: str, store: PassageStore) -> str:
    """Render one passage beside its question."""
    names = list(store.passages)
    place = names.index(name)
    back = f'<a id="back" href="/passage/{names[place - 1]}">&larr; Back</a>' if place else ""
    after = f"/passage/{names[place + 1]}" if place + 1 < len(names) else "/"
    body = (
        f"<header><h1>Passage {place + 1} of {len(names)}</h1>"
        f"<span>{name}</span><span>Labeler {store.labeler_id}</span>"
        '<span id="clock" data-label="Time on this passage">Time on this passage</span>'
        f'<nav>{back}<a id="next" href="{after}">Next &rarr; (Enter)</a></nav>'
        '<div id="error" role="alert" hidden></div></header>'
        f'<main id="contract"><p>{plain(store.passages[name].text)}</p></main>'
        f'<div id="side"><div id="panel">{render_panel(name, store)}</div></div>'
    )
    return document(
        f"Passage {place + 1} of {len(names)}",
        clock_attributes(store.states[name].active_seconds), body, COMMON_SCRIPT + _SCRIPT,
    )


def make_server(store: PassageStore, *, port: int) -> LocalServer:
    """Create the local server; the caller runs it."""

    def passage(path: str) -> str | None:
        name = path.removeprefix("/passage/")
        return name if name != path and name in store.passages else None

    def get(path: str) -> Reply | None:
        if path == "/":
            name = store.first_unanswered()
            if name is not None:
                return Reply(303, location=f"/passage/{name}")
            links = " ".join(
                f'<a href="/passage/{name}">{name}</a>' for name in store.passages)
            return Reply(200, document(
                "All answered", "class=plain",
                f"<h1>All {len(store.passages)} passages are answered</h1>"
                f"<p>You can close this page. To check or change one: {links}</p>",
            ))
        name = passage(path)
        if name is None:
            return None
        store.open(name)
        return Reply(200, render_page(name, store))

    def post(path: str, body: object) -> dict | None:
        name = passage(path)
        if name is None:
            return None
        if not isinstance(body, dict):
            raise ValueError("Unexpected request.")
        seconds = body.get("seconds", 0)
        if body.get("action") == "answer":
            store.answer(name, str(body.get("answer")),
                         unsure=typed(body, "unsure", bool, False), seconds=seconds)
        elif body.get("action") == "reading":
            store.reading(name, seconds)
        else:
            raise ValueError("Unknown action.")
        return {
            "panel": render_panel(name, store),
            "seconds": store.states[name].active_seconds,
            "finished": False,
        }

    return LocalServer(port, get, post)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Check the SEC practice passages.")
    parser.add_argument("--root", type=Path, required=True,
                        help="Private SEC folder that holds frame and passages.")
    parser.add_argument("--labeler", required=True, help="Labeler ID, such as L1.")
    parser.add_argument("--out", type=Path, help="Private label folder. "
                        "Default: labels/passages_practice in the SEC folder.")
    parser.add_argument("--port", type=int, help="Default: 8871 for L1, 8872 for L2, and so on.")
    options = parser.parse_args(arguments)
    try:
        guide = load_guide(options.root)
        passages = load_passages(options.root, guide)
        out = private_directory(options.out or options.root / "labels" / "passages_practice")
        store = PassageStore(out, options.labeler, passages, guide)
        server = make_server(store, port=options.port or FIRST_PORT - 1 + int(options.labeler[1:]))
    except (OSError, ValueError) as error:
        raise SystemExit(f"Stopped: {error}") from error
    print(f"All {len(passages)} passages match their hashes. Labeler {store.labeler_id}.")
    print(f"Open http://127.0.0.1:{server.server_address[1]}/ and press Ctrl+C here to stop.")
    server.run()


if __name__ == "__main__":
    main()
