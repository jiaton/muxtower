from typing import Protocol


class Transcriber(Protocol):
    def transcribe(self, audio: bytes, content_type: str, language: str | None, prompt: str | None) -> str:
        """Blocking; raises TooManyRequests (with its wait, when it says one) when the provider limits the rate,
        Unavailable when it cannot be reached or refuses."""
        ...
