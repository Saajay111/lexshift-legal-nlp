import http.client
import json
import re
import threading
from html import unescape
from pathlib import Path

import pytest
from sec_labeling_synthetic import GUIDE, TEXTS, write_inputs

from lexshift.sec_labeling_inputs import load_contracts, parse_guide
from lexshift.sec_labeling_page import layout, main, make_server, render_contract
from lexshift.sec_labeling_store import LabelStore

GUIDE_READ = parse_guide(GUIDE)
KEYS = [clause.key for clause in GUIDE_READ.clauses]


def shown(text: str) -> list[str]:
    return [" ".join(text[start:end] for start, end in block) for block in layout(text)]


def check_nothing_is_lost(text: str) -> None:
    spans = [span for block in layout(text) for span in block]
    assert spans == sorted(spans)
    position = 0
    for start, end in spans:
        assert start < end and not text[position:start].strip()
        assert "\n" not in text[start:end] and "\r" not in text[start:end]
        position = end
    assert not text[position:].strip()


def test_wrapped_lines_join_and_short_lines_stay_apart() -> None:
    long = "The supplier shall deliver every invented pencil to the buyer at the place and time"
    text = (
        f"TITLE\r\n\r\n{long}\r\nstated in the order.\r\nBuyer:\r\nSeller:\r\n\r\n\r\n"
        "(a)\r\n\r\nFirst."
    )
    check_nothing_is_lost(text)
    assert shown(text) == [
        "TITLE", f"{long} stated in the order.", "Buyer:", "Seller:", "(a) First."]


def test_a_contract_on_one_line_is_broken_up_without_losing_a_character() -> None:
    sentence = "The parties agree to share the invented snacks in equal parts every day. "
    text = (
        "SNACK DEAL   " + sentence * 6 + "2.1 Color. " + sentence * 6 + "(b) " + sentence * 60
    )
    check_nothing_is_lost(text)
    blocks = shown(text)
    assert blocks[0] == "SNACK DEAL"
    assert any(block.startswith("2.1 Color.") for block in blocks)
    assert any(block.startswith("(b) The parties") for block in blocks)
    assert max(map(len, blocks)) < 1_300


@pytest.mark.parametrize("text", [
    "", " \n\u00a0\n", "x" * 5_000, "a\rb\x0bc\x85d\u2028e", "(a)", "(a)\n\n(b)\n\n",
    *TEXTS.values(),
])
def test_odd_texts_lose_nothing(text: str) -> None:
    check_nothing_is_lost(text)


def test_the_shown_text_is_escaped_and_carries_exact_positions() -> None:
    text = TEXTS["T01"] + "\x00\x1b end"
    page = render_contract(text)
    assert "<b>" not in page
    pieces = re.findall(r'<span data-s="(\d+)">([^<]*)</span>', page)
    assert len(pieces) >= 3
    for start, piece in pieces:
        original = text[int(start):int(start) + len(unescape(piece))]
        assert unescape(piece) == re.sub(r"[\x00-\x08\x0e-\x1f]", "\ufffd", original)


@pytest.fixture
def site(tmp_path: Path):
    contracts = load_contracts(write_inputs(tmp_path / "private"))
    store = LabelStore(tmp_path, "L1", contracts, GUIDE_READ)
    server = make_server(contracts, GUIDE_READ, store, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def request(method: str, path: str, body: object = None, **headers: str):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        if method == "POST":
            headers = {"Origin": f"http://127.0.0.1:{port}", **headers}
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        return response.status, dict(response.getheaders()), text

    yield request, store, server
    server.shutdown()
    server.server_close()


def visible(page: str) -> str:
    return re.sub(r"(?s)<(script|style).*?</\1>", "", page)


def test_the_file_question_comes_before_the_clauses(site) -> None:
    request, store, _ = site
    status, headers, _ = request("GET", "/")
    assert (status, headers["Location"]) == (303, "/contract/T01")
    page = visible(request("GET", "/contract/T01")[2])
    assert store.states["T01"].opened_at
    assert "PENCIL SUPPLY AGREEMENT" in page
    assert "a blank &lt;form&gt;" in page and "<form>" not in page
    assert "Read it all." in page
    assert "Is there a governing law clause?" not in page
    status, _, reply = request("POST", "/contract/T01", {"action": "usable", "usable": True})
    assert status == 200
    panel = json.loads(reply)["panel"]
    for clause in GUIDE_READ.clauses:
        assert clause.question in panel
    for rule in ("Yes 3", "No 3", "Note 3.", "<em>Another</em> yes"):
        assert rule in panel
    assert panel.count("Cannot tell") == 5


def test_the_page_hides_what_a_labeler_must_not_see(site, tmp_path) -> None:
    request, store, _ = site
    other = LabelStore(tmp_path, "L2", list(store.contracts.values()), GUIDE_READ)
    other.usable("T01", False, "a blank <form>")
    other.finish("T01")
    request("POST", "/contract/T01", {"action": "usable", "usable": True})
    page = request("GET", "/contract/T01")[2]
    for hidden in ("SECRETGROUP", "title_group", "secret-file", "L2", "<mark", "Undecided"):
        assert hidden not in page
    assert store.states["T01"].usable is True


def test_answers_are_saved_shown_again_and_finished(site) -> None:
    request, store, _ = site
    path = "/contract/T01"
    request("POST", path, {"action": "usable", "usable": True, "seconds": 3})
    start = TEXTS["T01"].index("governed")
    status, _, reply = request("POST", path, {
        "action": "clause", "clause": KEYS[0], "answer": "present",
        "passages": [[start, start + 8]], "unsure": True, "seconds": 2.5})
    assert status == 200 and "governed" in json.loads(reply)["panel"]
    assert store.states["T01"].active_seconds == 5.5
    # A refused request must not add its time, because the page will send it again.
    assert request("POST", path, {"action": "finish", "seconds": 4})[0] == 400
    assert store.states["T01"].active_seconds == 5.5
    for key in KEYS[1:]:
        request("POST", path, {"action": "clause", "clause": key, "answer": "absent"})
    page = request("GET", path)[2]
    assert f'data-start="{start}"' in page and "checked" in page
    status, _, reply = request("POST", path, {"action": "finish", "seconds": 1})
    assert status == 200 and json.loads(reply)["finished"] is True
    assert request("GET", "/")[1]["Location"] == "/contract/T02"
    assert "Reopen" in request("GET", path)[2]
    request("POST", "/contract/T02", {
        "action": "usable", "usable": False, "reason": "not a contract"})
    request("POST", "/contract/T02", {"action": "finish"})
    status, _, text = request("GET", "/")
    assert status == 200 and "All 2 contracts are finished" in text


def test_reading_time_is_saved_on_its_own(site) -> None:
    request, store, _ = site
    status, _, reply = request("POST", "/contract/T02", {"action": "reading", "seconds": 15})
    assert status == 200 and json.loads(reply)["seconds"] == 15
    assert store.states["T02"].active_seconds == 15


def test_bad_requests_change_nothing(site) -> None:
    request, store, server = site
    path = "/contract/T01"
    request("POST", path, {"action": "usable", "usable": True})
    size = store.path.stat().st_size
    good = {"action": "clause", "clause": KEYS[0], "answer": "absent"}
    for body in (
        b"{", b"\xff", b"[]", b'{"action":"reading","seconds":NaN}', {"action": "erase"},
        {**good, "answer": "maybe"}, {**good, "clause": "x"}, {**good, "reason": "x"},
        {**good, "passages": [[0, "5"]]}, {**good, "passages": [[True, 5]]},
        {**good, "passages": [[0, 9_999]]}, {**good, "unsure": "no"},
        {**good, "seconds": "1"}, {**good, "seconds": -1},
        {"action": "usable", "usable": 1},
    ):
        assert request("POST", path, body)[0] == 400, body
    assert request("POST", path, good, Origin="https://example.com")[0] == 403
    assert request("POST", path, good, Origin="null")[0] == 403
    assert request("GET", path, Host="example.com")[0] == 403
    assert request("POST", path, b" " * 200_000)[0] == 413
    for wrong in ("/contract/T03", "/contract/..", "/labels_L1.jsonl"):
        assert request("GET", wrong)[0] == 404
    assert store.path.stat().st_size == size
    assert server.server_address[0] == "127.0.0.1"
    policy = request("GET", path)[1]["Content-Security-Policy"]
    assert "default-src 'none'" in policy


def test_one_labelers_port_cannot_be_shared(site, tmp_path) -> None:
    _, store, server = site
    with pytest.raises(OSError):
        make_server(list(store.contracts.values()), GUIDE_READ, store,
                    port=server.server_address[1])


def test_a_damaged_archive_stops_with_a_message(tmp_path) -> None:
    root = write_inputs(tmp_path / "private")
    (root / "text" / "text_part_001.zip").write_bytes(b"not a zip")
    with pytest.raises(SystemExit, match="Stopped"):
        main(["--root", str(root), "--labeler", "L1"])


def test_the_command_refuses_a_git_folder_and_changed_text(tmp_path, capsys) -> None:
    root = write_inputs(tmp_path / "private")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(SystemExit, match="Git"):
        main(["--root", str(root), "--labeler", "L1", "--out", str(tmp_path / "repo" / "x")])
    table = root / "frame" / "practice_20.csv"
    lines = table.read_text("utf-8-sig").splitlines()
    lines[1] = lines[1][:-64] + "0" * 64
    table.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(SystemExit, match="T01.*text_sha256"):
        main(["--root", str(root), "--labeler", "L1"])
    assert not (root / "labels").exists()
    assert "PENCIL" not in capsys.readouterr().out
