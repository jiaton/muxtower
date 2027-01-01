"""What muxtower learns of a push from the push service, through the real library and real sockets on this machine."""

import socket
import ssl
import threading
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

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


def answers(status: str) -> Callable[[socket.socket], None]:
    def act(conn: socket.socket) -> None:
        conn.recv(65536)
        conn.sendall(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n".encode())

    return act


def takes_it_and_closes(conn: socket.socket) -> None:
    conn.recv(65536)
    conn.close()


@pytest.mark.parametrize(
    ("act", "told"),
    [
        (answers("201 Created"), "sent"),
        (answers("410 Gone"), "gone"),
        (answers("403 Forbidden"), "refused"),
        (answers("503 Service Unavailable"), "refused"),
        (takes_it_and_closes, "unknown"),
        (lambda conn: None, "unknown"),  # never an answer
    ],
)
def test_an_answer_tells_and_none_leaves_it_open(
    tmp_path: Path, serves: Serves, monkeypatch: pytest.MonkeyPatch, act: Callable[[socket.socket], None], told: str
) -> None:
    monkeypatch.setattr(webpush_sender, "TIMEOUT", 0.5)
    assert WebPushSender(tmp_path).send(device(serves(act)), "{}") == told


def test_nothing_was_sent_where_there_was_no_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webpush_sender, "TIMEOUT", 0.5)
    sender = WebPushSender(tmp_path)
    with socket.create_server(("127.0.0.1", 0)) as server:
        closed = server.getsockname()[1]
    assert sender.send(device(f"http://127.0.0.1:{closed}/"), "{}") == "refused"
    with socket.create_server(("127.0.0.1", 0), backlog=0) as full:  # takes nobody: no connection in time
        callers = [socket.socket() for _ in range(4)]
        for each in callers:
            each.setblocking(False)
            each.connect_ex(full.getsockname())
        assert sender.send(device(f"http://127.0.0.1:{full.getsockname()[1]}/"), "{}") == "refused"
        for each in callers:
            each.close()

    def no_such_name(*_: object, **__: object) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", no_such_name)
    assert sender.send(device("http://push.example/"), "{}") == "refused"


def test_a_certificate_that_is_not_valid_sends_nothing_and_a_broken_handshake_says_nothing(
    tmp_path: Path, serves: Serves
) -> None:
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "x")])
    now, files = datetime.now(UTC), (tmp_path / "c.pem", tmp_path / "k.pem")
    made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
    made = made.serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
    files[0].write_bytes(made.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    files[1].write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*files)

    def act(conn: socket.socket) -> None:
        try:
            context.wrap_socket(conn, server_side=True).recv(65536)
        except OSError:
            pass

    sender = WebPushSender(tmp_path)
    assert sender.send(device(serves(act).replace("http:", "https:")), "{}") == "refused"
    assert sender.send(device(serves(takes_it_and_closes).replace("http:", "https:")), "{}") == "unknown"


def test_what_fails_before_the_call_sent_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    broken = device("http://127.0.0.1:1/").model_copy(update={"p256dh": "AAAA"})
    assert WebPushSender(tmp_path).send(broken, "{}") == "refused"
    assert "Traceback" not in caplog.text


def test_a_fault_of_ours_is_logged_whole(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def breaks(**_: object) -> None:
        raise TypeError("made up")

    monkeypatch.setattr(webpush_sender, "webpush", breaks)
    assert WebPushSender(tmp_path).send(device("http://127.0.0.1:1/"), "{}") == "refused"
    assert "Traceback" in caplog.text


def test_what_the_network_says_is_not_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    assert WebPushSender(tmp_path).send(device("http://127.0.0.1:1/marked-address"), "{}") == "refused"
    assert "ConnectionError" in caplog.text
    assert "Traceback" not in caplog.text and "marked-address" not in caplog.text


def test_a_push_service_that_never_answers_is_not_waited_for_long(
    tmp_path: Path, serves: Serves, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert webpush_sender.TIMEOUT == 10
    monkeypatch.setattr(webpush_sender, "TIMEOUT", 0.3)
    began = time.monotonic()
    assert WebPushSender(tmp_path).send(device(serves(lambda conn: None)), "{}") != "sent"
    assert time.monotonic() - began < 5
