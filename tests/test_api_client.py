"""Retry policy of create_session(), checked against a local HTTP server."""

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import requests

from forever_ah_pipeline import api_client
from forever_ah_pipeline.api_client import create_session, get_access_token


@dataclass
class Step:
    """How the local server answers one request."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b"{}"
    delay: float = 0.0  # seconds to wait before answering
    drop: bool = False  # close the connection without answering


@dataclass
class FakeApi:
    url: str
    methods: list[str]  # HTTP method of every request received, in order


@pytest.fixture
def fake_api() -> Iterator[Callable[[list[Step]], FakeApi]]:
    """Starts a local server that answers requests with the given steps in order.

    The last step repeats once the others are used up.
    """
    servers: list[ThreadingHTTPServer] = []

    def start(steps: list[Step]) -> FakeApi:
        remaining = list(steps)
        methods: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                methods.append(self.command)
                # Read the request body so closing the socket does not reset the connection.
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                step = remaining.pop(0) if len(remaining) > 1 else remaining[0]
                if step.delay:
                    # Event.wait instead of time.sleep, which the tests replace.
                    threading.Event().wait(step.delay)
                if step.drop:
                    return
                try:
                    self.send_response(step.status)
                    for name, value in step.headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(step.body)))
                    self.end_headers()
                    self.wfile.write(step.body)
                except ConnectionError:
                    pass  # the client already gave up (read timeout test)

            do_GET = answer
            do_POST = answer

            def log_message(self, format: str, *args: Any) -> None:
                pass  # keep test output quiet

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return FakeApi(url=f"http://127.0.0.1:{server.server_port}/", methods=methods)

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def session() -> requests.Session:
    session = create_session()
    # create_session() mounts the retrying adapter for https:// only;
    # the local server speaks plain http, so reuse the same adapter there.
    session.mount("http://", session.get_adapter("https://"))
    return session


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Records the waits urllib3 asks for instead of sleeping."""
    recorded: list[float] = []
    monkeypatch.setattr(time, "sleep", recorded.append)
    return recorded


def test_retries_server_error_until_success(fake_api, session, waits):
    api = fake_api([Step(503), Step(503), Step(200)])

    response = session.get(api.url, timeout=5)

    assert response.status_code == 200
    assert len(api.methods) == 3
    # urllib3 sends the first retry without a wait.
    assert waits == [2]


def test_gives_up_after_three_retries(fake_api, session, waits):
    api = fake_api([Step(503)])

    response = session.get(api.url, timeout=5)

    # raise_on_status=False: the last response comes back, so raise_for_status()
    # in the callers reports the actual status code.
    assert response.status_code == 503
    assert len(api.methods) == 4
    assert waits == [2, 4]


def test_respects_retry_after_header(fake_api, session, waits):
    api = fake_api([Step(429, headers={"Retry-After": "3"}), Step(200)])

    response = session.get(api.url, timeout=5)

    assert response.status_code == 200
    assert waits == [3]


def test_does_not_retry_client_error(fake_api, session, waits):
    api = fake_api([Step(404)])

    response = session.get(api.url, timeout=5)

    assert response.status_code == 404
    assert len(api.methods) == 1
    assert waits == []


def test_retries_token_request(fake_api, session, waits, monkeypatch):
    api = fake_api([Step(503), Step(200, body=b'{"access_token": "test-token"}')])
    monkeypatch.setattr(api_client, "TOKEN_URL", api.url)

    token = get_access_token(session, "test-client-id", "test-client-secret")

    assert token == "test-token"
    assert api.methods == ["POST", "POST"]


def test_retries_read_timeout(fake_api, session, waits):
    api = fake_api([Step(delay=1.0), Step(200)])

    response = session.get(api.url, timeout=0.2)

    assert response.status_code == 200
    assert len(api.methods) == 2


def test_retries_dropped_connection(fake_api, session, waits):
    api = fake_api([Step(drop=True), Step(200)])

    response = session.get(api.url, timeout=5)

    assert response.status_code == 200
    assert len(api.methods) == 2
