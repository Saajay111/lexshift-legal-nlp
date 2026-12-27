import http.client
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest
from cuad_leakage_synthetic import contract, words

from lexshift.cuad_leakage_pairs import LabelItem, Rule
from lexshift.cuad_leakage_review import (
    LABELS,
    LabelStore,
    load_items,
    make_server,
    render_page,
    save_items,
    shared_passages,
)

LEFT = contract(
    "Ash_20200101_10-K_EX-10.1_1_EX-10.1_Supply Agreement.pdf",
    f"Opening of Ash <script>alert(1)</script> {words('s', 30)} {words('a', 900)}",
    title="SUPPLY & SERVICE AGREEMENT", parties="Ash Co; Elm Co", date="1/2/05",
)
RIGHT = contract(
    "Birch_20200101_10-K_EX-10.1_1_EX-10.1_Supply Agreement.pdf",
    f"Opening of Birch {words('b', 900)} {words('S', 30)}",
    title="SUPPLY AGREEMENT", parties="Birch Co", date="3/4/05",
)
ITEMS = [
    LabelItem("001", 0, 1, "candidate", (Rule.SIMILARITY,)),
    LabelItem("002", 1, 0, "candidate", (Rule.SIMILARITY,), "001"),
]


def test_shared_passages_are_longest_first_with_original_wording() -> None:
    left = f"{words('x', 20)} One, two THREE four five six seven eight. {words('y', 12)}"
    right = f"{words('y', 12)} gap one two three four five (six) seven eight; {words('z', 9)}"
    found = shared_passages(left, right)
    assert [(left[p.left[0]:p.left[1]], right[p.right[0]:p.right[1]]) for p in found] == [
        (words("y", 12), words("y", 12)),
        ("One, two THREE four five six seven eight",
         "one two three four five (six) seven eight"),
    ]
    assert [p.words for p in found] == [12, 8]
    assert shared_passages(words("x", 7), words("x", 7)) == []


def test_identical_long_texts_give_one_passage_quickly() -> None:
    text = words("same", 20_000)
    assert [p.words for p in shared_passages(text, text)] == [20_000]
    blanks = "_ 0 " * 20_000
    assert [p.words for p in shared_passages(blanks, blanks)][0] == 20_000


def test_page_shows_the_evidence_side_by_side_and_hides_how_the_pair_was_found() -> None:
    item = LabelItem("zq9", 1, 0, "candidate", (Rule.SIMILARITY,), "zq8")
    page = render_page(item, 2, 2, RIGHT, LEFT, None)
    for value in ("SUPPLY &amp; SERVICE AGREEMENT", "Ash Co; Elm Co", "1/2/05", "Birch Co",
                  "Opening of Ash", "Opening of Birch", "30 words", "2 of 2"):
        assert value in page
    assert page.index("Opening of Birch") < page.index("Opening of Ash")
    assert "<script>alert(1)</script>" not in page
    for hidden in ("similarity", "candidate", "repeat", "%", "score", "zq"):
        assert hidden not in page.split("<body>")[1].split("<script>")[0].casefold()
    for label in LABELS:
        assert f'value="{label}"' in page


def test_store_saves_every_label_and_keeps_the_latest(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    store = LabelStore(path)
    store.save("001", "template")
    assert LabelStore(path).labels == {"001": "template"}
    store.save("002", "unsure")
    store.save("001", "duplicate")
    assert LabelStore(path).labels == {"001": "duplicate", "002": "unsure"}
    assert len(path.read_text(encoding="utf-8").splitlines()) == 4
    with pytest.raises(ValueError, match="Unknown label"):
        store.save("001", "maybe")


def test_items_survive_saving_and_are_not_replaced(tmp_path: Path) -> None:
    ids = [LEFT.contract_id, RIGHT.contract_id]
    path = tmp_path / "pairs.json"
    save_items(path, ITEMS, ids)
    assert load_items(path, ids) == ITEMS
    assert load_items(path, ids[::-1])[0].left == 1
    with pytest.raises(FileExistsError):
        save_items(path, ITEMS, ids)


@pytest.fixture
def site(tmp_path: Path):
    store = LabelStore(tmp_path / "labels.csv")
    server = make_server(ITEMS, [LEFT, RIGHT], store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def request(method: str, path: str, label: str | None = None, **headers: str):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        body = urlencode({"label": label}) if label is not None else None
        connection.request(method, path, body, {
            "Content-Type": "application/x-www-form-urlencoded", **headers})
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        return response.status, response.getheader("Location"), text

    yield request, store, port
    server.shutdown()
    server.server_close()


def test_labeling_saves_and_moves_to_the_next_unlabeled_pair(site) -> None:
    request, store, port = site
    origin = {"Origin": f"http://127.0.0.1:{port}"}
    assert request("GET", "/")[:2] == (303, "/pair/1")
    assert request("POST", "/pair/1", "template", **origin)[:2] == (303, "/")
    assert store.labels == {"001": "template"}
    assert request("GET", "/")[:2] == (303, "/pair/2")
    assert "current" in request("GET", "/pair/1")[2]
    request("POST", "/pair/2", "duplicate", **origin)
    status, _, text = request("GET", "/")
    assert status == 200 and "All 2 pairs are labeled" in text


def test_two_labelers_cannot_share_one_port(site, tmp_path: Path) -> None:
    _, _, port = site
    with pytest.raises(OSError):
        make_server(ITEMS, [LEFT, RIGHT], LabelStore(tmp_path / "other.csv"), port=port)


def test_bad_requests_change_nothing(site) -> None:
    request, store, port = site
    origin = {"Origin": f"http://127.0.0.1:{port}"}
    assert request("GET", "/pair/3")[0] == 404
    assert request("GET", "/pair/x")[0] == 404
    assert request("POST", "/pair/1", "maybe", **origin)[0] == 400
    assert request("POST", "/pair/1", "template", Origin="https://example.com")[0] == 403
    assert request("GET", "/pair/1", Host="example.com")[0] == 403
    assert store.labels == {}
