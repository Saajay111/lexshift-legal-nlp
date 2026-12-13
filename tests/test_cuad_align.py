import json
from pathlib import Path

import pandas as pd

from lexshift import cuad_align
from lexshift.cuad_align import align_cuad_annotations, align_passage


def _run_fragment_alignment(tmp_path: Path, text: str, passage: str):
    txt_dir = tmp_path / "txt"
    txt_dir.mkdir(parents=True)
    (txt_dir / "ContractFragment.txt").write_text(
        text, encoding="utf-8", newline=""
    )
    annotations = pd.DataFrame([{
        "contract_id": "ContractFragment.pdf",
        "source_reference": "ContractFragment.pdf",
        "clause_category": "anti_assignment",
        "presence": True,
        "passage_id": "p1",
        "passage_text": passage,
    }])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)
    report = align_cuad_annotations(csv_path, txt_dir, tmp_path / "out")
    aligned = pd.read_csv(tmp_path / "out" / "cuad_passage_alignment.csv")
    return aligned.iloc[0], report


def test_unique_match_recovers_offsets_across_whitespace():
    text = "Intro\n\nThis   Agreement\tshall be governed by law.\nEnd"
    passage = "This Agreement shall be governed by law."
    result = align_passage(text, passage)
    assert result["status"] == "unique_whitespace_normalized_match"
    assert text[result["start_char"]:result["end_char"]] == (
        "This   Agreement\tshall be governed by law."
    )


def test_unique_match_is_case_insensitive_and_preserves_source_offsets():
    text = "Intro\\nIN NO EVENT shall COMPANY be liable.\\nEnd"
    passage = "in no event SHALL company be liable."
    result = align_passage(text, passage)
    assert result["status"] == "unique_casefolded_whitespace_match"
    assert text[result["start_char"]:result["end_char"]] == (
        "IN NO EVENT shall COMPANY be liable."
    )


def test_casefold_expansion_maps_offsets_to_original_character():
    text = "Intro STRASSE clause. End"
    passage = "Straße clause."
    result = align_passage(text, passage)
    assert result["status"] == "unique_casefolded_whitespace_match"
    assert text[result["start_char"]:result["end_char"]] == "STRASSE clause."

def test_exact_unique_match_takes_priority_over_casefold_duplicates():
    text = "First clause. SECOND clause. second clause."
    passage = "SECOND clause."
    result = align_passage(text, passage)
    assert result["status"] == "unique_whitespace_normalized_match"
    assert text[result["start_char"]:result["end_char"]] == "SECOND clause."
    assert result["occurrences"] == 1


def test_casefold_fallback_recovers_capitalization_difference():
    text = "Intro\\nIN NO EVENT shall COMPANY be liable.\\nEnd"
    passage = "in no event SHALL company be liable."
    result = align_passage(text, passage)
    assert result["status"] == "unique_casefolded_whitespace_match"
    assert text[result["start_char"]:result["end_char"]] == (
        "IN NO EVENT shall COMPANY be liable."
    )
    assert result["occurrences"] == 1

def test_repeated_passage_is_flagged_ambiguous():
    result = align_passage("Clause A. Clause A.", "Clause A.")
    assert result["status"] == "ambiguous_multiple_matches"
    assert result["start_char"] is None


def test_unmatched_passage_is_not_fabricated():
    result = align_passage("Entirely different text.", "Missing clause.")
    assert result["status"] == "not_found"
    assert result["end_char"] is None


def test_negative_rows_are_not_passage_examples(tmp_path: Path):
    txt_dir = tmp_path / "txt"
    txt_dir.mkdir()
    (txt_dir / "ContractA.txt").write_text(
        "The agreement is governed by Delaware law.", encoding="utf-8"
    )
    annotations = pd.DataFrame([
        {
            "contract_id": "ContractA.pdf",
            "source_reference": "ContractA.pdf",
            "clause_category": "governing_law",
            "presence": True,
            "passage_id": "p1",
            "passage_text": "The agreement is governed by Delaware law.",
        },
        {
            "contract_id": "ContractA.pdf",
            "source_reference": "ContractA.pdf",
            "clause_category": "non_compete",
            "presence": False,
            "passage_id": None,
            "passage_text": None,
        },
    ])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)
    report = align_cuad_annotations(csv_path, txt_dir, tmp_path / "out")
    aligned = pd.read_csv(tmp_path / "out" / "cuad_passage_alignment.csv")
    assert report["contracts_with_full_text"] == 1
    assert aligned.iloc[0]["alignment_status"] == "unique_whitespace_normalized_match"
    assert aligned.iloc[1]["alignment_status"] == (
        "not_applicable_contract_level_negative"
    )
    assert not (tmp_path / "out" / "raw_contract_text.txt").exists()


def test_alignment_ignores_flat_mirror_when_canonical_collection_is_complete(
    monkeypatch, tmp_path: Path
):
    text_root = tmp_path / "txt"
    mirror_dir = text_root / "Part_I"
    canonical_dir = text_root / "Part_III" / "Service"
    mirror_dir.mkdir(parents=True)
    canonical_dir.mkdir(parents=True)
    (mirror_dir / "ContractA.txt").write_text(
        "Incorrect mirror copy.", encoding="utf-8"
    )
    (canonical_dir / "ContractA.txt").write_text(
        "Canonical contract text contains the clause.", encoding="utf-8"
    )
    monkeypatch.setattr(cuad_align, "CANONICAL_CONTRACT_COUNT", 1)

    annotations = pd.DataFrame([{
        "contract_id": "ContractA.pdf",
        "source_reference": "ContractA.pdf",
        "clause_category": "governing_law",
        "presence": True,
        "passage_id": "p1",
        "passage_text": "Canonical contract text contains the clause.",
    }])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)

    report = align_cuad_annotations(csv_path, text_root, tmp_path / "out")
    manifest = pd.read_csv(tmp_path / "out" / "cuad_fulltext_manifest.csv")
    assert report["contracts_with_full_text"] == 1
    assert report["full_text_files_considered"] == 2
    assert report["full_text_selection_strategy"] == (
        "all_available_txt_files_scored_by_annotation_evidence"
    )
    assert manifest.iloc[0]["selected_text_path"].endswith(
        "Part_III/Service/ContractA.txt"
    )
    assert manifest.iloc[0]["status"] == "matched_full_text"


def test_duplicate_filename_selects_unique_best_annotation_match(tmp_path: Path):
    text_root = tmp_path / "txt"
    mirror_dir = text_root / "Part_I"
    organized_dir = text_root / "Part_I" / "License_Agreements"
    mirror_dir.mkdir(parents=True)
    organized_dir.mkdir(parents=True)
    (mirror_dir / "ContractB.txt").write_text(
        "Different text from the annotated passage.", encoding="utf-8"
    )
    (organized_dir / "ContractB.txt").write_text(
        "This Agreement is governed by Delaware law.", encoding="utf-8"
    )

    annotations = pd.DataFrame([{
        "contract_id": "ContractB.pdf",
        "source_reference": "ContractB.pdf",
        "clause_category": "governing_law",
        "presence": True,
        "passage_id": "p1",
        "passage_text": "This Agreement is governed by Delaware law.",
    }])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)

    report = align_cuad_annotations(csv_path, text_root, tmp_path / "out")
    manifest = pd.read_csv(tmp_path / "out" / "cuad_fulltext_manifest.csv")
    aligned = pd.read_csv(tmp_path / "out" / "cuad_passage_alignment.csv")

    assert report["contracts_with_full_text"] == 1
    assert manifest.iloc[0]["candidate_file_count"] == 2
    assert manifest.iloc[0]["selection_reason"] == (
        "unique_highest_annotation_match_count"
    )
    assert manifest.iloc[0]["selected_text_path"].endswith(
        "License_Agreements/ContractB.txt"
    )
    assert aligned.iloc[0]["alignment_status"] == (
        "unique_whitespace_normalized_match"
    )


def test_identical_duplicate_files_collapse_to_one_candidate(tmp_path: Path):
    text_root = tmp_path / "txt"
    first_dir = text_root / "Part_I"
    second_dir = text_root / "Part_II"
    first_dir.mkdir(parents=True)
    second_dir.mkdir(parents=True)
    clause = "This Agreement is governed by Delaware law.\n"
    (first_dir / "ContractC.txt").write_text(clause, encoding="utf-8", newline="")
    (second_dir / "ContractC.txt").write_text(
        clause.replace("\n", "\r\n"), encoding="utf-8", newline=""
    )

    annotations = pd.DataFrame([{
        "contract_id": "ContractC.pdf",
        "source_reference": "ContractC.pdf",
        "clause_category": "governing_law",
        "presence": True,
        "passage_id": "p1",
        "passage_text": "This Agreement is governed by Delaware law.",
    }])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)

    report = align_cuad_annotations(csv_path, text_root, tmp_path / "out")
    manifest = pd.read_csv(tmp_path / "out" / "cuad_fulltext_manifest.csv")
    aligned = pd.read_csv(tmp_path / "out" / "cuad_passage_alignment.csv")

    assert report["contracts_with_full_text"] == 1
    assert manifest.iloc[0]["candidate_file_count"] == 2
    assert manifest.iloc[0]["distinct_content_count"] == 1
    assert manifest.iloc[0]["selection_reason"] == "identical_content_duplicates_collapsed"
    assert manifest.iloc[0]["status"] == "matched_full_text"
    assert aligned.iloc[0]["alignment_status"] == "unique_whitespace_normalized_match"


def test_distinct_duplicate_filename_tie_remains_ambiguous(tmp_path: Path):
    text_root = tmp_path / "txt"
    first_dir = text_root / "Part_I"
    second_dir = text_root / "Part_II"
    first_dir.mkdir(parents=True)
    second_dir.mkdir(parents=True)
    clause = "This Agreement is governed by Delaware law."
    (first_dir / "ContractC.txt").write_text(
        clause + " First version.", encoding="utf-8"
    )
    (second_dir / "ContractC.txt").write_text(
        clause + " Second version.", encoding="utf-8"
    )

    annotations = pd.DataFrame([{
        "contract_id": "ContractC.pdf",
        "source_reference": "ContractC.pdf",
        "clause_category": "governing_law",
        "presence": True,
        "passage_id": "p1",
        "passage_text": clause,
    }])
    csv_path = tmp_path / "annotations.csv"
    annotations.to_csv(csv_path, index=False)

    report = align_cuad_annotations(csv_path, text_root, tmp_path / "out")
    manifest = pd.read_csv(tmp_path / "out" / "cuad_fulltext_manifest.csv")
    aligned = pd.read_csv(tmp_path / "out" / "cuad_passage_alignment.csv")

    assert report["contracts_with_full_text"] == 0
    assert manifest.iloc[0]["distinct_content_count"] == 2
    assert manifest.iloc[0]["status"] == "ambiguous_full_text_filename"
    assert aligned.iloc[0]["alignment_status"] == "ambiguous_full_text_filename"

def test_filename_key_normalizes_unicode_and_punctuation():
    assert cuad_align._filename_key("MACY'S,INC.pdf") == (
        cuad_align._filename_key("MACY_S,INC.txt")
    )
    assert cuad_align._filename_key("MOELIS&CO.pdf") == (
        cuad_align._filename_key("MOELIS_CO.txt")
    )
    assert cuad_align._filename_key("LECLANCHE\u0301 S.A..pdf") == (
        cuad_align._filename_key("LECLANCHÉ S.A..txt")
    )


def test_ordered_fragments_store_exact_text_and_separate_offsets(tmp_path: Path):
    passage = "First clause.<omitted>Final clause."
    text = "First   clause. Intervening contract text. Final clause."
    row, report = _run_fragment_alignment(tmp_path, text, passage)

    assert row["alignment_status"] == "ordered_fragments_matched"
    assert pd.isna(row["start_char"])
    assert pd.isna(row["end_char"])
    assert pd.isna(row["occurrences"])
    assert row["passage_text"] == passage
    details = json.loads(row["fragment_alignment_json"])
    assert details["sequence_count"] == 1
    assert [fragment["fragment_index"] for fragment in details["fragments"]] == [0, 1]
    assert [fragment["text"] for fragment in details["fragments"]] == [
        "First clause.", "Final clause."
    ]
    for fragment in details["fragments"]:
        match = fragment["matches"][0]
        assert text[match["start_char"]:match["end_char"]].replace("   ", " ") == (
            fragment["text"]
        )
    assert report["ordered_fragment_alignment"]["matched_unique_sequence"] == 1


def test_repeated_fragment_can_have_one_unique_ordered_sequence(tmp_path: Path):
    row, _ = _run_fragment_alignment(
        tmp_path, "A before B. A after.", "A<omitted>B."
    )

    details = json.loads(row["fragment_alignment_json"])
    assert row["alignment_status"] == "ordered_fragments_matched"
    assert details["sequence_count"] == 1
    assert details["fragments"][0]["occurrence_count"] == 2
    assert details["fragments"][1]["occurrence_count"] == 1


def test_multiple_ordered_sequences_remain_not_found(tmp_path: Path):
    row, report = _run_fragment_alignment(
        tmp_path, "A B A B", "A<omitted>B"
    )

    details = json.loads(row["fragment_alignment_json"])
    assert row["alignment_status"] == "not_found"
    assert pd.isna(row["start_char"])
    assert pd.isna(row["end_char"])
    assert details["sequence_count"] == 2
    assert report["ordered_fragment_alignment"]["multiple_sequences"] == 1


def test_ambiguous_whole_passage_with_marker_does_not_use_fragment_fallback(
    tmp_path: Path,
):
    passage = "Clause A<omitted>Clause B."
    row, _ = _run_fragment_alignment(
        tmp_path, f"{passage} {passage}", passage
    )

    assert row["alignment_status"] == "ambiguous_multiple_matches"
    assert row["occurrences"] == 2
    assert pd.isna(row["fragment_alignment_json"])


def test_missing_fragment_remains_not_found(tmp_path: Path):
    row, report = _run_fragment_alignment(
        tmp_path, "A is present.", "A<omitted>Z"
    )

    details = json.loads(row["fragment_alignment_json"])
    assert row["alignment_status"] == "not_found"
    assert [fragment["occurrence_count"] for fragment in details["fragments"]] == [1, 0]
    assert details["sequence_count"] == 0
    assert report["ordered_fragment_alignment"]["no_valid_sequence"] == 1


def test_fragment_matching_does_not_casefold_or_strip_punctuation(tmp_path: Path):
    case_row, _ = _run_fragment_alignment(
        tmp_path / "case", "Alpha and Beta.", "alpha<omitted>Beta."
    )
    punctuation_row, _ = _run_fragment_alignment(
        tmp_path / "punctuation", "first clause and final clause.",
        "first-clause<omitted>final clause.",
    )

    assert case_row["alignment_status"] == "not_found"
    assert json.loads(case_row["fragment_alignment_json"])["fragments"][0][
        "occurrence_count"
    ] == 0
    assert punctuation_row["alignment_status"] == "not_found"
    assert json.loads(punctuation_row["fragment_alignment_json"])["fragments"][0][
        "occurrence_count"
    ] == 0


def test_fragments_found_only_out_of_order_remain_not_found(tmp_path: Path):
    row, _ = _run_fragment_alignment(
        tmp_path, "B then A", "A<omitted>B"
    )

    details = json.loads(row["fragment_alignment_json"])
    assert row["alignment_status"] == "not_found"
    assert [fragment["occurrence_count"] for fragment in details["fragments"]] == [1, 1]
    assert details["sequence_count"] == 0


def test_empty_fragments_are_skipped_without_renumbering(tmp_path: Path):
    passage = "<omitted>A<omitted><omitted>B<omitted>"
    row, _ = _run_fragment_alignment(tmp_path, "A between B", passage)

    details = json.loads(row["fragment_alignment_json"])
    assert row["alignment_status"] == "ordered_fragments_matched"
    assert row["passage_text"] == passage
    assert [fragment["fragment_index"] for fragment in details["fragments"]] == [1, 3]
