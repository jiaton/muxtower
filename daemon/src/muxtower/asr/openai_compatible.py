"""Speech to text through an OpenAI-compatible `/audio/transcriptions` endpoint: Groq (Whisper) and
OpenAI both speak it. The only code here that sends audio anywhere."""

import logging
import math
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from muxtower.errors import TooManyRequests, Unavailable

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "whisper-large-v3-turbo"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-transcribe"),
}
NAMES = {"groq": "Groq", "openai": "OpenAI"}  # as shown to the owner
TIMEOUT = httpx.Timeout(60, connect=10)
logger = logging.getLogger(__name__)


# The provider tells the format by the file's name: a phone browser records WebM (Chrome) or MP4 (Safari).
EXTENSIONS = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "mp4", "audio/m4a": "m4a"}


class OpenAICompatibleTranscriber:
    def __init__(self, provider: str, api_key: str, model: str | None = None) -> None:
        base_url, default_model = PROVIDERS[provider]
        self.url = f"{base_url}/audio/transcriptions"
        self.api_key = api_key
        self.model = model or default_model
        self.provider = provider

    def transcribe(self, audio: bytes, content_type: str, language: str | None, prompt: str | None) -> str:
        data = {"model": self.model, "response_format": "json"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt
        try:
            response = httpx.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                data=data,
                files={"file": (f"speech.{EXTENSIONS.get(content_type, 'wav')}", audio, content_type)},
                timeout=TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise Unavailable(f"cannot reach {self.provider} ({type(exc).__name__})") from exc
        if response.status_code != 200:
            reason = _reason(response, self.api_key)  # the provider's own words, never a key nor the audio
            logger.warning("%s refused a transcription: HTTP %s %s", self.provider, response.status_code, reason)
            # A quota used up is a 429 too (OpenAI), but no wait helps: told as any other refusal, with its reason.
            if response.status_code == 429 and _code(response) != "insufficient_quota":
                wait = retry_after(response.headers.get("retry-after"), datetime.now(UTC))
                again = "" if wait is None else f"; try again in {wait} s"
                raise TooManyRequests(f"{NAMES[self.provider]} is rate limited{again}", retry_after=wait)
            raise Unavailable(
                f"{self.provider} answered HTTP {response.status_code}" + (f": {reason}" if reason else "")
            )
        text = response.json().get("text")
        return text.strip() if isinstance(text, str) else ""


MAX_WAIT = 24 * 3600  # seconds: a longer wait is no rate limit's, and taken as none said


def retry_after(value: str | None, now: datetime) -> int | None:
    """A `Retry-After` header in whole seconds, at least one: seconds (a fraction too) or an HTTP date. None when
    there is none, or it says nothing usable (over MAX_WAIT too)."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            at = parsedate_to_datetime(value)
        except (ValueError, OverflowError):  # a zone past what a date holds
            return None
        seconds = (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp() - now.timestamp()
    return max(1, math.ceil(seconds)) if seconds <= MAX_WAIT else None  # NaN is not either


# What looks like an API key in a provider's message (Groq gsk_…, OpenAI sk-…), as some echo it back, or like an id of
# the owner's there (org_…, proj_…, user-…, req_…): one with a digit or a long tail, not a word ("user-defined").
KEYLIKE = re.compile(r"\b(?:gsk|sk)[-_][\w-]{4,}|\b(?:org|proj|user|req)[-_](?=\w*\d|\w{16})[\w-]{4,}|\b[\w-]{32,}\b")


def _error(response: httpx.Response) -> object:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None


def _code(response: httpx.Response) -> object:
    error = _error(response)
    return (error.get("code") or error.get("type")) if isinstance(error, dict) else None


def _reason(response: httpx.Response, api_key: str) -> str:
    """The error message an OpenAI-compatible API gives (`{"error": {"message": …}}`), shortened, with
    the key and anything shaped like one, or like an organization's id, taken out."""
    error = _error(response)
    message = error.get("message") if isinstance(error, dict) else error
    if not message:
        return ""
    text = str(message).replace(api_key, "…") if api_key else str(message)
    return KEYLIKE.sub("…", text)[:200]
