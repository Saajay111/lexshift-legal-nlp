import http.client
import json
import re
import sys
import threading
from pathlib import Path

import pytest
from passage_check_synthetic import PASSAGES, write_passages
from sec_labeling_synthetic import GUIDE

from lexshift import passage_check_page
from lexshift.passage_check import PassageStore, load_passages
from lexshift.passage_check_page import main, make_server
from lexshift.sec_labeling_inputs import parse_guide

GUIDE_READ = parse_guide(GUIDE)
_opened: list[str] = []
_watching = False


def _watch(event: str, arguments: tuple) -> None:
    if _watching and event in ("open", "os.listdir", "os.scandir"):
        _opened.append(f"{event} {arguments[0]}")


sys.addaudithook(_watch)


@pytest.fixture
def site(tmp_path: Path):
    passages = load_passages(write_passages(tmp_path / "private"), GUIDE_READ)
    store = PassageStore(tmp_path, "L1", passages, GUIDE_READ)
    server = make_server(store, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def request(method: str, path: str, body: object = None, **headers: str):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        if method == "POST":
            headers = {"Origin": f"http://127.0.0.1:{port}", **headers}
            body = json.dumps(body).encode()
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        return response.status, response.getheader("Location"), text

    yield request, store, server
    server.shutdown()
    server.server_close()


def visible(page: str) -> str:
    return re.sub(r"(?s)<(script|style).*?</\1>", "", page)


def test_one_passage_is_shown_with_its_own_rules_only(site) -> None:
    request, _, _ = site
    assert request("GET", "/")[:2] == (303, "/passage/T01")
    page = visible(request("GET", "/passage/T01")[2])
    assert "This umbrella &lt;b&gt;deal&lt;/b&gt; follows the laws of Oz &amp; Kansas." in page
    for value in ("Does this text contain the clause?", "Governing law",
                  "Is there a governing law clause?", "Yes 1", "No 1", "Note 1.",
                  "Passage 1 of 3", "0 of 3 answered", "Unsure"):
        assert value in page
    for other in ("kite club", "Pencils are", "Yes 3", "snack rule"):
        assert other not in page
    second = request("GET", "/passage/T02")[2]
    assert "\u2028one snack\ufffd a day" in second and "Yes 3" in second


def test_hidden_facts_are_not_on_any_page(site, tmp_path) -> None:
    request, store, _ = site
    other = PassageStore(tmp_path, "L2", list(store.passages.values()), GUIDE_READ)
    other.open("T01")
    other.answer("T01", "yes", unsure=True)
    for name, _, _ in PASSAGES:
        page = request("GET", f"/passage/{name}")[2]
        for hidden in ("SECRET", "L2", "source", "score", "checked>", "practice_key", "<mark"):
            assert hidden not in visible(page)
    assert "0 of 3 answered" in page


def test_answers_are_saved_and_can_be_changed_after_going_back(site) -> None:
    request, store, _ = site
    request("GET", "/passage/T01")
    status, _, reply = request("POST", "/passage/T01", {
        "action": "answer", "answer": "yes", "unsure": False, "seconds": 7.5})
    data = json.loads(reply)
    assert status == 200 and data["seconds"] == 7.5
    assert "1 of 3 answered" in data["panel"] and "checked" in data["panel"]
    assert request("GET", "/")[1] == "/passage/T02"
    page = request("GET", "/passage/T02")[2]
    assert 'href="/passage/T01"' in page and 'href="/passage/T03"' in page
    page = request("GET", "/passage/T01")[2]
    assert 'value="yes" checked' in page
    reply = request("POST", "/passage/T01", {"action": "answer", "answer": "no"})[2]
    assert "Times changed after going back: 1" in json.loads(reply)["panel"]
    assert store.states["T01"].changed_after_return == 1
    for name in ("T02", "T03"):
        request("GET", f"/passage/{name}")
        request("POST", f"/passage/{name}", {
            "action": "answer", "answer": "cannot_tell", "unsure": True})
    status, _, text = request("GET", "/")
    assert status == 200 and "All 3 passages are answered" in text
    assert 'href="/passage/T01"' in text


def test_reading_time_is_saved_on_its_own(site) -> None:
    request, store, _ = site
    status, _, reply = request("POST", "/passage/T02", {"action": "reading", "seconds": 15})
    assert status == 200 and json.loads(reply)["seconds"] == 15
    assert store.states["T02"].active_seconds == 15 and store.answered == 0


def test_bad_requests_change_nothing(site) -> None:
    request, store, server = site
    request("GET", "/passage/T01")
    size = store.path.stat().st_size
    good = {"action": "answer", "answer": "yes"}
    for body in ([], {}, {"action": "erase"}, {**good, "answer": "maybe"},
                 {**good, "answer": None}, {**good, "unsure": 1}, {**good, "seconds": 61}):
        assert request("POST", "/passage/T01", body)[0] == 400, body
    assert request("POST", "/passage/T01", good, Origin="https://example.com")[0] == 403
    assert request("GET", "/passage/T01", Host="example.com")[0] == 403
    for wrong in ("/passage/T09", "/passage/../passages/practice_key_do_not_open.csv",
                  "/practice_key_do_not_open.csv"):
        assert request("GET", wrong)[0] == 404
    assert request("POST", "/passage/T09", good)[0] == 404
    assert store.path.stat().st_size == size
    assert server.server_address[0] == "127.0.0.1"


def test_the_command_uses_its_own_folder_and_never_opens_the_key(
    tmp_path, monkeypatch, capsys
) -> None:
    global _watching
    root = write_passages(tmp_path / "private")
    ports = []

    class Server:
        def __init__(self, store: PassageStore, *, port: int) -> None:
            ports.append(port)
            self.server_address = ("127.0.0.1", port)
            self.store = store

        def run(self) -> None:
            self.store.open("T01")
            self.store.answer("T01", "yes")

    monkeypatch.setattr(passage_check_page, "make_server", Server)
    _opened.clear()
    _watching = True
    try:
        main(["--root", str(root), "--labeler", "L2"])
    finally:
        _watching = False
    assert any("practice_passages.jsonl" in item for item in _opened)
    assert not any("practice_key" in item for item in _opened)
    assert not any(item.startswith("os.") and "passages" in item for item in _opened)
    assert (root / "labels" / "passages_practice" / "labels_L2.jsonl").exists()
    assert ports == [8872]
    assert "umbrella" not in capsys.readouterr().out


def test_the_command_stops_on_a_changed_passage_or_a_git_folder(tmp_path) -> None:
    root = write_passages(tmp_path / "private")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(SystemExit, match="Git"):
        main(["--root", str(root), "--labeler", "L1", "--out", str(tmp_path / "repo")])
    path = root / "passages" / "practice_passages.jsonl"
    path.write_text(path.read_text("utf-8").replace("umbrella", "u"), "utf-8", newline="\n")
    with pytest.raises(SystemExit, match="T01.*text_sha256"):
        main(["--root", str(root), "--labeler", "L1"])
    assert not (root / "labels").exists()
