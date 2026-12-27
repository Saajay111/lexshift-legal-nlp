"""Run the CUAD leakage pilot one step at a time.

See ``docs/cuad_leakage_pilot.md`` for the steps and ``docs/cuad_leakage_rules.md`` for
the frozen rules.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from lexshift.cuad_leakage_issuers import (
    group_issuers,
    issuer_questions,
    read_decisions,
    write_questions,
)
from lexshift.cuad_leakage_pairs import (
    SENSITIVITY_PERCENTS,
    choose_items,
    choose_second_labels,
    find_candidates,
    similar_pairs,
)
from lexshift.cuad_leakage_report import LEAKAGE_LABELS, build_report
from lexshift.cuad_leakage_review import LabelStore, load_items, make_server, save_items
from lexshift.cuad_leakage_sources import (
    OFFICIAL_SPLIT_SHA256,
    RULES_SHA256,
    Contract,
    load_contracts,
    load_official_split,
    private_directory,
)

QUESTIONS = "issuer_questions.csv"
PAIRS = "pairs.json"
ANALYSIS = "analysis.json"
REPORT = "report.json"


def _write_new(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=1)


def _issuers(contracts: list[Contract], out: Path) -> None:
    questions = issuer_questions(contracts)
    write_questions(questions, out / QUESTIONS)
    print(f"Wrote {len(questions)} issuer question(s) to {out / QUESTIONS}")


def _issuer_groups(contracts: list[Contract], out: Path) -> dict[str, str]:
    questions = issuer_questions(contracts)
    return group_issuers(contracts, questions, read_decisions(questions, out / QUESTIONS))


def _pairs(contracts: list[Contract], out: Path) -> None:
    groups = _issuer_groups(contracts, out)
    for name in (PAIRS, ANALYSIS):
        if (out / name).exists():
            raise FileExistsError(f"{name} already exists; the pairs are chosen only once.")
    found = find_candidates(contracts, groups)
    items = choose_items(found)
    _write_new(out / ANALYSIS, {
        "rules_sha256": RULES_SHA256,
        "issuer_groups": groups,
        "candidates": [list(pair) for pair in found.rules],
        "similar": {
            str(percent): [list(pair) for pair in similar_pairs(found.scores, percent)]
            for percent in SENSITIVITY_PERCENTS
        },
        "second_labels": [item.item_id for item in choose_second_labels(items)],
    })
    save_items(out / PAIRS, items, found.contract_ids)
    print(f"{len(found.rules)} candidate pair(s); {len(items)} pages to label.")


def _analysis(contracts: list[Contract], out: Path) -> dict:
    analysis = json.loads((out / ANALYSIS).read_text(encoding="utf-8"))
    if analysis["rules_sha256"] != RULES_SHA256:
        raise ValueError("The rules changed after the pairs were chosen.")
    if analysis["issuer_groups"] != _issuer_groups(contracts, out):
        raise ValueError("Issuer decisions changed after the pairs were chosen.")
    return analysis


def _label(contracts: list[Contract], out: Path, labeler: str, port: int) -> None:
    analysis = _analysis(contracts, out)
    items = load_items(out / PAIRS, [item.contract_id for item in contracts])
    if labeler == "second":
        by_id = {item.item_id: item for item in items}
        items = [by_id[name] for name in analysis["second_labels"]]
    store = LabelStore(out / f"labels_{labeler}.csv")
    server = make_server(items, contracts, store, port=port)
    print(f"Open http://127.0.0.1:{server.server_address[1]}/ and press Ctrl+C here to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped. Every label is saved.")
    finally:
        server.server_close()


def _report(contracts: list[Contract], out: Path, split: Path) -> None:
    analysis = _analysis(contracts, out)
    ids = [item.contract_id for item in contracts]
    items = load_items(out / PAIRS, ids)
    owner = LabelStore(out / "labels_owner.csv").labels
    sides = load_official_split(split, ids, sha256=OFFICIAL_SPLIT_SHA256)
    report = build_report(
        items, owner, LabelStore(out / "labels_second.csv").labels,
        analysis["second_labels"], [tuple(pair) for pair in analysis["candidates"]],
        [sides[name] for name in ids],
    )
    labels = {item.pair: owner[item.item_id] for item in items if item.repeat_of is None}
    report["sensitivity"] = {
        percent: {
            "pairs": len(pairs),
            "labeled": sum(tuple(pair) in labels for pair in pairs),
            "leakage": sum(labels.get(tuple(pair)) in LEAKAGE_LABELS for pair in pairs),
        }
        for percent, pairs in analysis["similar"].items()
    }
    report["rules_sha256"] = RULES_SHA256
    text = json.dumps(report, indent=2)
    (out / REPORT).write_text(text, encoding="utf-8")
    print(text)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CUAD leakage pilot, one step at a time.")
    parser.add_argument("step", choices=("issuers", "pairs", "label", "report"))
    parser.add_argument("--release", type=Path, required=True, help="The CUAD_v1 folder.")
    parser.add_argument("--manifest", type=Path, required=True,
                        help="cuad_fulltext_manifest.csv with the recorded hashes.")
    parser.add_argument("--split", type=Path, required=True, help="The official data.zip.")
    parser.add_argument("--out", type=Path, required=True,
                        help="Private output folder, outside any Git repository.")
    parser.add_argument("--labeler", choices=("owner", "second"), default="owner")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args(arguments)
    try:
        out = private_directory(options.out)
        contracts = load_contracts(options.release, options.manifest)
        if options.step == "issuers":
            _issuers(contracts, out)
        elif options.step == "pairs":
            _pairs(contracts, out)
        elif options.step == "label":
            _label(contracts, out, options.labeler, options.port)
        else:
            _report(contracts, out, options.split)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Stopped: {error}") from error


if __name__ == "__main__":
    main()
