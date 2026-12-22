import pytest

from lexshift.sec_transport import (
    FakeTransport,
    InvalidTransportResponse,
    RedirectObservation,
    TransportConnectionError,
    TransportFailure,
    TransportInterrupted,
    TransportRequest,
    TransportResponse,
    TransportTimeout,
    validate_redirect_sequence,
)


def response(status: int = 200, chunks: tuple[bytes, ...] = (b"a", b"bc")) -> TransportResponse:
    return TransportResponse(
        status,
        "https://www.sec.gov/a",
        (("Content-Type", "text/html"), ("Content-Encoding", "gzip")),
        chunks,
    )


def test_fake_transport_returns_configured_responses_and_records_calls() -> None:
    transport = FakeTransport([response(503), response(200)])
    request = TransportRequest("https://www.sec.gov/a")
    first = transport.get(request)
    second = transport.get(request)
    assert (first.status_code, second.status_code) == (503, 200)
    assert transport.calls == 2
    assert transport.requests == [request, request]
    assert b"".join(second.iter_entity_bytes()) == b"abc"
    assert second.header("content-encoding") == "gzip"


@pytest.mark.parametrize(
    ("error_type", "expected"),
    [("timeout", TransportTimeout), ("connection", TransportConnectionError)],
)
def test_fake_transport_simulates_transport_failures(
    error_type: str, expected: type[Exception]
) -> None:
    transport = FakeTransport([TransportFailure(error_type, "synthetic")])
    with pytest.raises(expected, match="synthetic"):
        transport.get(TransportRequest("https://www.sec.gov/a"))
    assert transport.calls == 1


def test_fake_transport_can_simulate_interrupted_stream() -> None:
    partial = TransportResponse(
        200,
        "https://www.sec.gov/a",
        (),
        (b"first", b"second"),
        interrupted_after_chunks=1,
    )
    transport = FakeTransport([partial])
    stream = transport.get(TransportRequest("https://www.sec.gov/a")).iter_entity_bytes()
    assert next(stream) == b"first"
    with pytest.raises(TransportInterrupted):
        next(stream)


def test_redirect_response_represents_only_its_own_exchange() -> None:
    item = TransportResponse(
        302,
        "https://www.sec.gov/a",
        (("Location", "https://www.sec.gov/b"),),
    )
    transport = FakeTransport([item])
    result = transport.get(TransportRequest("https://www.sec.gov/a"))
    assert result.status_code == 302
    assert result.requested_url == "https://www.sec.gov/a"
    assert result.header("location") == "https://www.sec.gov/b"
    assert transport.calls == 1


def test_fake_transport_rejects_response_for_different_request_url() -> None:
    transport = FakeTransport([response()])
    with pytest.raises(InvalidTransportResponse, match="does not match"):
        transport.get(TransportRequest("https://www.sec.gov/other"))


@pytest.mark.parametrize("status", [300, 304, 399])
def test_redirect_requires_recognized_redirect_status_and_location(status: int) -> None:
    headers = (("Location", "https://www.sec.gov/b"),) if status in {300, 304, 399} else ()
    with pytest.raises(InvalidTransportResponse):
        FakeTransport([TransportResponse(status, "https://www.sec.gov/a", headers)]).get(
            TransportRequest("https://www.sec.gov/a")
        )


@pytest.mark.parametrize(
    "headers",
    [
        (("Bad Name", "x"),),
        (("X-Test", "bad\rvalue"),),
        (("X-Test", "bad\nvalue"),),
        (("X-Test", "bad\x01value"),),
        (("X-Test", "one"), ("x-test", "two")),
    ],
)
def test_request_headers_reject_invalid_names_values_and_duplicates(
    headers: tuple[tuple[str, str], ...],
) -> None:
    with pytest.raises(ValueError):
        TransportRequest("https://www.sec.gov/a", headers=headers).validate()


@pytest.mark.parametrize(
    "headers",
    [
        (("Bad Name", "x"),),
        (("X-Test", "bad\rvalue"),),
        (("X-Test", "bad\x7fvalue"),),
        (("X-Test", "one"), ("x-test", "two")),
    ],
)
def test_response_headers_reject_invalid_names_values_and_duplicates(
    headers: tuple[tuple[str, str], ...],
) -> None:
    with pytest.raises(InvalidTransportResponse):
        FakeTransport([TransportResponse(200, "https://www.sec.gov/a", headers)]).get(
            TransportRequest("https://www.sec.gov/a")
        )


def test_header_lookup_is_case_insensitive() -> None:
    item = response()
    assert item.header("CONTENT-TYPE") == "text/html"


def test_redirect_observation_rejects_invalid_urls_and_loops() -> None:
    for observation in (
        RedirectObservation(302, "http://www.sec.gov/a", "https://www.sec.gov/b"),
        RedirectObservation(302, "https://www.sec.gov/a", "https://evil.test/b"),
        RedirectObservation(302, "https://www.sec.gov/a", "https://www.sec.gov/a"),
    ):
        with pytest.raises(ValueError):
            observation.validate()


def test_redirect_sequence_rejects_loop_and_excessive_hops() -> None:
    observations = (
        RedirectObservation(302, "https://www.sec.gov/a", "https://www.sec.gov/b"),
        RedirectObservation(307, "https://www.sec.gov/b", "https://www.sec.gov/a"),
    )
    with pytest.raises(ValueError, match="loop"):
        validate_redirect_sequence(observations, "https://www.sec.gov/a", 5)
    with pytest.raises(ValueError, match="hop limit"):
        validate_redirect_sequence(observations[:1], "https://www.sec.gov/a", 0)


def test_redirect_sequence_rejects_discontinuity_and_initial_source_mismatch() -> None:
    continuous = (
        RedirectObservation(302, "https://www.sec.gov/a", "https://www.sec.gov/b"),
        RedirectObservation(307, "https://www.sec.gov/c", "https://www.sec.gov/d"),
    )
    with pytest.raises(ValueError, match="discontinuous"):
        validate_redirect_sequence(continuous, "https://www.sec.gov/a", 5)
    with pytest.raises(ValueError, match="discontinuous"):
        validate_redirect_sequence(continuous[:1], "https://www.sec.gov/start", 5)


def test_redirect_sequence_rejects_invalid_initial_source() -> None:
    with pytest.raises(ValueError, match="initial"):
        validate_redirect_sequence((), "https://evil.test/a", 5)


@pytest.mark.parametrize(
    "transport_request",
    [
        TransportRequest("http://www.sec.gov/a"),
        TransportRequest("https://www.sec.gov.evil.test/a"),
        TransportRequest("https://www.sec.gov/a", connect_timeout_seconds=float("inf")),
        TransportRequest("https://www.sec.gov/a", read_timeout_seconds=0),
        TransportRequest("https://www.sec.gov/a", headers=(("bad", 2),)),  # type: ignore[arg-type]
    ],
)
def test_fake_transport_rejects_invalid_request_contract(
    transport_request: TransportRequest,
) -> None:
    transport = FakeTransport([response()])
    with pytest.raises(ValueError):
        transport.get(transport_request)
    assert transport.calls == 0


@pytest.mark.parametrize(
    "bad_response",
    [
        TransportResponse(True, "https://www.sec.gov/a", ()),
        TransportResponse(200, "http://www.sec.gov/a", ()),
        TransportResponse(200, "https://www.sec.gov/a", (("x", 1),)),  # type: ignore[arg-type]
        TransportResponse(200, "https://www.sec.gov/a", (), ("text",)),  # type: ignore[arg-type]
        TransportResponse(200, "https://www.sec.gov/a", (), (), interrupted_after_chunks=1),
    ],
)
def test_fake_transport_rejects_invalid_response_shapes(bad_response: TransportResponse) -> None:
    transport = FakeTransport([bad_response])
    with pytest.raises(InvalidTransportResponse):
        transport.get(TransportRequest("https://www.sec.gov/a"))
    assert transport.calls == 1


@pytest.mark.parametrize(
    ("chunks", "interrupt_after", "yielded"),
    [((b"a", b"b"), 0, ()), ((b"a", b"b"), 1, (b"a",)), ((b"a", b"b"), 2, (b"a", b"b"))],
)
def test_interruption_boundary_is_exactly_after_configured_chunks(
    chunks: tuple[bytes, ...], interrupt_after: int, yielded: tuple[bytes, ...]
) -> None:
    item = TransportResponse(
        200,
        "https://www.sec.gov/a",
        (),
        chunks,
        interrupted_after_chunks=interrupt_after,
    )
    stream = item.iter_entity_bytes()
    for chunk in yielded:
        assert next(stream) == chunk
    with pytest.raises(TransportInterrupted):
        next(stream)


def test_redirect_response_requires_same_host_valid_location() -> None:
    item = TransportResponse(
        302, "https://www.sec.gov/a", (("Location", "https://outside.test/a"),)
    )
    with pytest.raises(InvalidTransportResponse):
        FakeTransport([item]).get(TransportRequest(item.requested_url))
