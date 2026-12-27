"""Check that the third-party SEC samples are present and byte-for-byte unchanged."""

import hashlib
import re
from pathlib import Path

import pytest

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sec_real"
# SOURCES.md does not list hashes for the licence texts, so they are pinned here.
LICENCE_HASHES = {
    "LICENSE-edgartools.txt": (
        "249fb5021f07689c5fb17925c4d8bcd04fd9e2cee4b4b789499fb80b1e9dfe0c"
    ),
    "LICENSE-sec-edgar.txt": (
        "acb51acabf2b00b378445bb88739adfb15c306dd531ba7cc3f102bd4f2ccc9e4"
    ),
}
EXPECTED_HASHES = {
    **LICENCE_HASHES,
    "master.idx": "8b7e59c2315b19b11beef6d782c3d6cd32863414a347ac5b699c1b34b0c5f2b0",
    "master.20181231.idx": (
        "987b3f056fc5e3b4e9a525565af2303dff152dc8b0a85e6f5115772d6de1d485"
    ),
    "0001213900-24-004875-index.json": (
        "ace8f1ca9971f0ee80ce6f9e86c41d51073779bfcf5d4568f0c40fc172f34b21"
    ),
    "0001193125-24-152391-index-headers.html": (
        "40d89457aeae7b3859f27b22fa7c068e489a4ac9fcc0318bc6c70c654f8e3bb2"
    ),
    "header_excerpts/0000320193-24-000123.txt": (
        "d1cbdf084d34948dbc6d568e84a3a08d5d539c063b7cf4b2242cb69077884b95"
    ),
    "header_excerpts/0001193125-24-100942.txt": (
        "bb393a7a044ad646b4c6006c9527c305ed23b5555de66b5408c72ed17dc56456"
    ),
    "header_excerpts/0001104659-25-002604.txt": (
        "38afb3bf5366c8310e3f85eeb81ba55855012368e489a772d6d790a608dc23fa"
    ),
}


@pytest.mark.parametrize("name", EXPECTED_HASHES)
def test_real_sample_bytes_are_unchanged(name: str) -> None:
    digest = hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest()
    assert digest == EXPECTED_HASHES[name]


def test_real_sample_folder_has_no_unlisted_files() -> None:
    names = {
        path.relative_to(FIXTURE_DIR).as_posix()
        for path in FIXTURE_DIR.rglob("*")
        if path.is_file()
    }
    assert names == {*EXPECTED_HASHES, "SOURCES.md"}


def test_sources_file_lists_the_same_hashes() -> None:
    sources = (FIXTURE_DIR / "SOURCES.md").read_text(encoding="utf-8")
    listed = dict(
        re.findall(
            r"^## (\S+)\n(?:- (?!SHA-256|Excerpt SHA-256).*\n)*- (?:Excerpt )?SHA-256: (\w+)$",
            sources,
            re.MULTILINE,
        )
    )
    assert listed == {
        name: digest
        for name, digest in EXPECTED_HASHES.items()
        if name not in LICENCE_HASHES
    }


def test_header_excerpts_are_labelled_derived_and_carry_no_document_text() -> None:
    sources = (FIXTURE_DIR / "SOURCES.md").read_text(encoding="utf-8")
    assert "# Derived header excerpts" in sources
    assert "NOT byte-for-byte copies" in sources
    for path in (FIXTURE_DIR / "header_excerpts").iterdir():
        bodies = re.findall(r"<TEXT>(.*?)</TEXT>", path.read_text(encoding="utf-8"), re.DOTALL)
        assert bodies
        assert not any(body.strip() for body in bodies)
