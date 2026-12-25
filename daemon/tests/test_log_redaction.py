"""No secret in a URL reaches a log (`cli/serve.py` `redact_logs`): not uvicorn's lines, nor muxtower's own."""

import logging
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from muxtower.cli.serve import RedactLineFilter, RedactTokenFilter, redact_logs
from tests.test_failed_tokens import served

SECRET = "made-up_Trigger-secret"  # noqa: S105


@pytest.fixture
def redacted(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.LogCaptureFixture]:
    """What is logged once `redact_logs` ran, as `muxtower serve` runs it; its filters are gone afterwards."""
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):  # whatever log config an earlier test's server left
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="uvicorn.access")
    has_filters = [
        logging.getLogger("uvicorn.access"),
        logging.getLogger("uvicorn.error"),
        *logging.getLogger().handlers,
    ]
    before = [list(f.filters) for f in has_filters]
    redact_logs()
    yield caplog
    for f, filters in zip(has_filters, before, strict=True):
        f.filters[:] = filters


def test_a_trigger_s_secret_in_the_path_never_reaches_the_access_log(
    make_app: Callable[..., FastAPI], redacted: pytest.LogCaptureFixture
) -> None:
    """Over a real server. A wrong secret too: it may be the right one of another trigger."""
    with served(make_app()) as port:
        fire = f"http://127.0.0.1:{port}/v1/triggers/trg_1/fire"
        for path in (f"/{SECRET}?key=mail-7", f"/{SECRET}/", f"//{SECRET}", f"/%2F{SECRET}", f"/a/{SECRET}"):
            assert httpx.post(fire + path).status_code in (307, 404), path
        for odd in ("/v1/triggers/trg_1//fire", "/v1/triggers//trg_1/fire", "/v1/triggers//fire", "/v1/triggers/fire"):
            assert httpx.post(f"http://127.0.0.1:{port}{odd}/{SECRET}").status_code == 404, odd
        assert httpx.get(f"{fire}/{SECRET}").status_code == 405
    lines = [r.getMessage() for r in redacted.records if r.name == "uvicorn.access"]
    assert len(lines) == 10 and SECRET not in redacted.text
    assert '"POST /v1/triggers/trg_1/fire/[redacted]?key=mail-7 HTTP/1.1" 404' in lines[0]  # which trigger, still said


def test_muxtower_s_own_lines_are_redacted_too(redacted: pytest.LogCaptureFixture) -> None:
    path = f"/v1/triggers/trg_1/fire/{SECRET}"
    logging.getLogger("muxtower.example").warning("slow: %s %s", "POST", path)
    logging.getLogger("muxtower.example").warning("failed: %s", OSError(f"no answer from {path}"))
    logging.getLogger("muxtower.example").warning(f"slow: {path}?access_token={SECRET}")  # noqa: G004 - in the message
    logging.getLogger("muxtower.example").warning("%(path)s failed", {"path": path})
    assert [r.getMessage() for r in redacted.records] == [
        "slow: POST /v1/triggers/trg_1/fire/[redacted]",
        "failed: no answer from /v1/triggers/trg_1/fire/[redacted]",
        "slow: /v1/triggers/trg_1/fire/[redacted]?access_token=[redacted]",
        "/v1/triggers/trg_1/fire/[redacted] failed",
    ]


def test_a_line_whose_format_holds_the_path_is_kept_whole_without_the_secret(
    redacted: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """The secret an argument of its own, the path around it in the format: the finished line is what is cleaned."""
    log = logging.getLogger("muxtower.example")
    log.warning("slow /v1/triggers/%s/fire/%s took %d ms", "trg_1", SECRET, 12)
    log.warning("refused /v1/stream?access_token=%s from %s", SECRET, "192.0.2.7")
    assert [r.getMessage() for r in redacted.records] == [
        "slow /v1/triggers/trg_1/fire/[redacted] took 12 ms",
        "refused /v1/stream?access_token=[redacted] from 192.0.2.7",
    ]
    assert SECRET not in redacted.text and "Logging error" not in capsys.readouterr().err


def test_the_access_line_keeps_its_five_arguments_for_uvicorn_s_own_formatter() -> None:
    args = ("192.0.2.7:5", "POST", f"/v1/triggers/trg_1/fire/{SECRET}", "1.1", 404)
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert RedactTokenFilter().filter(record)
    assert record.msg == '%s - "%s %s HTTP/%s" %d'
    assert record.args == ("192.0.2.7:5", "POST", "/v1/triggers/trg_1/fire/[redacted]", "1.1", 404)


@pytest.mark.parametrize("path", ["/v1/triggers/trg_1/fire", "/v1/triggers/fire-by-name", "/v1/triggers/trg_1"])
def test_a_path_without_a_secret_is_logged_as_it_is(path: str) -> None:
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '"%s %s" %d', ("POST", path, 200), None)
    assert RedactTokenFilter().filter(record)
    assert record.getMessage() == f'"POST {path}" 200'


class Unsayable:
    def __str__(self) -> str:
        raise ValueError("no words")


@pytest.mark.parametrize("redact", [RedactTokenFilter, RedactLineFilter])
@pytest.mark.parametrize(("msg", "args"), [("%s", (Unsayable(),)), ("%s %s", ("one",))])
def test_a_line_that_cannot_be_said_is_left_to_logging(redact: type[logging.Filter], msg: str, args: Any) -> None:
    record = logging.LogRecord("muxtower.example", 20, "", 0, msg, args, None)
    assert redact().filter(record) and (record.msg, record.args) == (msg, args)
