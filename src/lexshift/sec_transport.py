"""Injectable transport contracts and a deterministic, network-free fake."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol

from lexshift.sec_acquisition_schema import (
    REDIRECT_STATUS_CODES,
    RedirectObservation,
    validate_sec_url,
)


class TransportError(Exception):
    """Base class for simulated or production transport failures."""


class TransportTimeout(TransportError):
    """A connection or response read timed out."""


class TransportConnectionError(TransportError):
    """A connection could not be completed."""


class TransportInterrupted(TransportError):
    """A body stream ended unexpectedly after zero or more chunks."""


class InvalidTransportResponse(TransportError):
    """A transport returned a response outside the typed contract."""


_FIELD_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def _valid_headers(headers: object) -> bool:
    if not isinstance(headers, tuple):
        return False
    seen: set[str] = set()
    for pair in headers:
        if (
            not isinstance(pair, tuple)
            or len(pair) != 2
            or not isinstance(pair[0], str)
            or not isinstance(pair[1], str)
            or _FIELD_NAME.fullmatch(pair[0]) is None
            or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in pair[1])
        ):
            return False
        folded = pair[0].casefold()
        if folded in seen:
            return False
        seen.add(folded)
    return True


def _valid_timeout(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:
        return False


@dataclass(frozen=True)
class TransportRequest:
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 30.0

    def validate(self) -> None:
        if not validate_sec_url(self.url):
            raise ValueError("transport request URL must be HTTPS on www.sec.gov")
        if not _valid_headers(self.headers):
            raise ValueError("request headers must be non-empty string pairs")
        for value in (self.connect_timeout_seconds, self.read_timeout_seconds):
            if not _valid_timeout(value):
                raise ValueError("transport timeouts must be positive finite numbers")


def validate_redirect_sequence(
    observations: tuple[RedirectObservation, ...], initial_url: str, max_hops: int
) -> None:
    """Validate recorded redirects without following them or issuing requests."""
    if type(max_hops) is not int or max_hops < 0:
        raise ValueError("max_hops must be a nonnegative integer")
    if not validate_sec_url(initial_url):
        raise ValueError("initial redirect source must be HTTPS on www.sec.gov")
    if not isinstance(observations, tuple):
        raise ValueError("redirect observations must be a tuple")
    if len(observations) > max_hops:
        raise ValueError("redirect hop limit exceeded")
    visited: set[str] = {initial_url}
    previous = initial_url
    for item in observations:
        if not isinstance(item, RedirectObservation):
            raise ValueError("redirect sequence contains invalid member")
        item.validate()
        if item.source_url != previous:
            raise ValueError("redirect sequence is discontinuous")
        if item.target_url in visited:
            raise ValueError("redirect loop detected")
        visited.add(item.source_url)
        previous = item.target_url


@dataclass(frozen=True)
class TransportResponse:
    status_code: int
    requested_url: str
    headers: tuple[tuple[str, str], ...]
    body_chunks: tuple[bytes, ...] = ()
    interrupted_after_chunks: int | None = None

    def validate(self) -> None:
        if type(self.status_code) is not int or not 100 <= self.status_code <= 599:
            raise ValueError("HTTP status must be an integer from 100 through 599")
        if not validate_sec_url(self.requested_url):
            raise ValueError("response requested URL must be HTTPS on www.sec.gov")
        if not _valid_headers(self.headers):
            raise ValueError("response headers are invalid or contain duplicate names")
        if not isinstance(self.body_chunks, tuple) or any(
            not isinstance(chunk, bytes) for chunk in self.body_chunks
        ):
            raise ValueError("body chunks must be a tuple of bytes")
        if self.interrupted_after_chunks is not None and (
            type(self.interrupted_after_chunks) is not int
            or not 0 <= self.interrupted_after_chunks <= len(self.body_chunks)
        ):
            raise ValueError("interrupted_after_chunks must be between zero and chunk count")
        if 300 <= self.status_code <= 399:
            if self.status_code not in REDIRECT_STATUS_CODES:
                raise ValueError("redirect status must be a recognized redirect status")
            target = self.header("location")
            if target is None or not validate_sec_url(target) or target == self.requested_url:
                raise ValueError("redirect response requires a valid non-looping Location")
        elif self.header("location") is not None:
            # Location is permitted on non-redirect responses; it is not followed here.
            pass

    def iter_entity_bytes(self) -> Iterator[bytes]:
        """Yield decoded HTTP entity bytes (never described as wire bytes)."""
        for index, chunk in enumerate(self.body_chunks):
            if self.interrupted_after_chunks is not None and index >= self.interrupted_after_chunks:
                raise TransportInterrupted("simulated interrupted entity stream")
            yield chunk
        if self.interrupted_after_chunks is not None and self.interrupted_after_chunks >= len(
            self.body_chunks
        ):
            raise TransportInterrupted("simulated interrupted entity stream")

    def header(self, name: str) -> str | None:
        target = name.casefold()
        matches = [value for key, value in self.headers if key.casefold() == target]
        if len(matches) > 1:
            raise InvalidTransportResponse("duplicate header names are ambiguous")
        return matches[0] if matches else None


@dataclass(frozen=True)
class TransportFailure:
    error_type: str
    message: str

    def raise_error(self) -> None:
        if self.error_type == "timeout":
            raise TransportTimeout(self.message)
        if self.error_type == "connection":
            raise TransportConnectionError(self.message)
        if self.error_type == "interrupted":
            raise TransportInterrupted(self.message)
        raise TransportError(self.message)


TransportResult = TransportResponse | TransportFailure


class Transport(Protocol):
    """One HTTP exchange abstraction; production redirect policy is caller-owned."""

    def get(self, request: TransportRequest) -> TransportResponse:
        """Perform an exchange and return its response or raise TransportError."""


@dataclass
class FakeTransport:
    """Deterministic response-sequence transport; it cannot access the network."""

    responses: tuple[TransportResult, ...]
    requests: list[TransportRequest] = field(default_factory=list)
    _next_index: int = 0

    def __init__(self, responses: tuple[TransportResult, ...] | list[TransportResult]):
        self.responses = tuple(responses)
        self.requests = []
        self._next_index = 0

    def get(self, request: TransportRequest) -> TransportResponse:
        request.validate()
        self.requests.append(request)
        if self._next_index >= len(self.responses):
            raise TransportError("fake transport response sequence exhausted")
        result = self.responses[self._next_index]
        self._next_index += 1
        if isinstance(result, TransportFailure):
            result.raise_error()
        if not isinstance(result, TransportResponse):
            raise TransportError("fake transport contains invalid response member")
        try:
            result.validate()
        except ValueError as exc:
            raise InvalidTransportResponse(f"fake response is invalid: {exc}") from exc
        if result.requested_url != request.url:
            raise InvalidTransportResponse("fake response requested_url does not match request URL")
        return result

    @property
    def calls(self) -> int:
        return len(self.requests)
