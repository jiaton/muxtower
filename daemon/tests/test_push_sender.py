"""What muxtower learns of a push from the push service, through the real library and real sockets on this machine."""

import socket
import threading
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from muxtower.notify import webpush_sender
from muxtower.notify.ports import StoredSubscription
from muxtower.notify.webpush_sender import WebPushSender

Serves = Callable[[Callable[[socket.socket], None]], str]


def _key() -> str:
    point = ec.generate_private_key(ec.SECP256R1()).public_key()
    raw = point.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return urlsafe_b64encode(raw).rstrip(b"=").decode()


def device(endpoint: str) -> StoredSubscription:
    return StoredSubscription(
        id="a",
        client_ref="hub",
        states=[],
        muted=[],
        endpoint=endpoint,
        p256dh=_key(),
        auth=urlsafe_b64encode(b"0" * 16).decode(),
    )


@pytest.fixture
def serves() -> Iterator[Serves]:
    """A push service that does `act` with the one connection it takes; its address."""
    open_ones: list[socket.socket] = []

    def serve(act: Callable[[socket.socket], None]) -> str:
        server = socket.create_server(("127.0.0.1", 0))
        open_ones.append(server)

        def take() -> None:
            conn, _ = server.accept()
            open_ones.append(conn)
            act(conn)

        threading.Thread(target=take, daemon=True).start()
        return f"http://127.0.0.1:{server.getsockname()[1]}/"

    yield serve
    for each in open_ones:
        each.close()


def test_a_push_service_that_never_answers_is_not_waited_for_long(
    tmp_path: Path, serves: Serves, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert webpush_sender.TIMEOUT == 10
    monkeypatch.setattr(webpush_sender, "TIMEOUT", 0.3)
    began = time.monotonic()
    assert WebPushSender(tmp_path).send(device(serves(lambda conn: None)), "{}") != "sent"
    assert time.monotonic() - began < 5
