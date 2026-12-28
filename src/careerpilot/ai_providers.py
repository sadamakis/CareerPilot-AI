"""Interchangeable AI providers. The rest of CareerPilot only knows `complete()`.

A provider receives instructions and data, and must return an object that fits a schema. It never
sees contact details, and never decides anything: see tasks.py for how replies are checked.
"""

from __future__ import annotations

import json
import re
import ssl
from collections.abc import Callable
from typing import Protocol
from urllib.parse import urlsplit

import httpx
import truststore
from pydantic import ValidationError

from careerpilot import modes
from careerpilot.schemas import AISettings, Model

OLLAMA_URL = "http://127.0.0.1:11434"
_THIS_COMPUTER = {"127.0.0.1", "localhost", "::1"}


class AIUnavailable(RuntimeError):
    """The provider could not give a usable reply. Work continues without AI."""


class Provider(Protocol):
    name: str
    model: str

    def complete[Reply: Model](
        self, instructions: str, data: dict, reply: type[Reply]
    ) -> Reply: ...


def _parse[Reply: Model](text: str, reply: type[Reply]) -> Reply:
    # Some models wrap JSON in a code block even when told not to.
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return reply.model_validate_json(match[0] if match else text)
    except ValidationError as error:
        raise AIUnavailable("The AI reply did not have the expected form") from error


def _post(client: httpx.Client, url: str, body: dict, headers: dict | None = None) -> dict:
    try:
        response = client.post(url, json=body, headers=headers)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        raise AIUnavailable(f"The AI service answered HTTP {error.response.status_code}") from error
    except (httpx.HTTPError, ValueError) as error:
        raise AIUnavailable(f"The AI service is not reachable ({type(error).__name__})") from error


class Ollama:
    """A model on this computer. Free, and nothing leaves the machine."""

    name = "ollama"

    def __init__(self, client: httpx.Client, model: str, base_url: str | None = None):
        self.client, self.model, self.base_url = client, model, (base_url or OLLAMA_URL).rstrip("/")
        if urlsplit(self.base_url).hostname not in _THIS_COMPUTER:
            raise ValueError("Ollama must run on this computer")

    def complete[Reply: Model](self, instructions: str, data: dict, reply: type[Reply]) -> Reply:
        body = {
            "model": self.model,
            "stream": False,
            "format": reply.model_json_schema(),
            "options": {"temperature": 0},
            "messages": _messages(instructions, data),
        }
        answer = _post(self.client, f"{self.base_url}/api/chat", body)
        return _parse((answer.get("message") or {}).get("content") or "", reply)


class OpenAICompatible:
    """Any service with the widely copied chat completions interface, such as OpenAI or Gemini."""

    name = "openai_compatible"

    def __init__(self, client: httpx.Client, model: str, base_url: str, key: str):
        self.client, self.model, self.base_url, self.key = client, model, base_url.rstrip("/"), key
        if urlsplit(self.base_url).scheme != "https":
            raise ValueError("An external AI service must use https")

    def complete[Reply: Model](self, instructions: str, data: dict, reply: type[Reply]) -> Reply:
        schema = {"name": reply.__name__, "schema": reply.model_json_schema()}
        body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_schema", "json_schema": schema},
            "messages": _messages(instructions, data),
        }
        headers = {"Authorization": f"Bearer {self.key}"}
        answer = _post(self.client, f"{self.base_url}/chat/completions", body, headers)
        try:
            return _parse(answer["choices"][0]["message"]["content"] or "", reply)
        except (KeyError, IndexError, TypeError) as error:
            raise AIUnavailable("The AI service sent an unexpected reply") from error


class Manual:
    """Copy and paste through any chat assistant, for when no API is available."""

    name = "manual"
    model = "copy-and-paste"

    def __init__(self, ask: Callable[[str], str]):
        self.ask = ask

    def complete[Reply: Model](self, instructions: str, data: dict, reply: type[Reply]) -> Reply:
        schema = json.dumps(reply.model_json_schema())
        parts = [m["content"] for m in _messages(instructions, data)]
        return _parse(self.ask("\n\n".join([*parts, f"Reply only with JSON for: {schema}"])), reply)


def _messages(instructions: str, data: dict) -> list[dict]:
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(data, ensure_ascii=False, indent=1)},
    ]


def make_provider(
    settings: AISettings,
    secret: Callable[[str], str | None],
    *,
    client: httpx.Client | None = None,
    ask: Callable[[str], str] | None = None,
) -> Provider | None:
    """The provider this candidate has chosen, or None. Never sends data out without consent."""
    if settings.provider == "none":
        return None
    if settings.provider == "manual":
        return Manual(ask) if ask else None
    if not settings.model:
        raise ValueError("Set ai.model in the profile")
    if settings.provider == "ollama":
        return Ollama(
            client or httpx.Client(timeout=180, trust_env=False), settings.model, settings.base_url
        )
    if not settings.allow_external:
        raise ValueError(
            "This AI service is outside this computer. Set ai.allow_external in the profile to "
            "agree that career facts and application questions are sent to it"
        )
    if client is None:
        modes.require_network("an AI service on the internet")
    key = secret("ai_api_key")
    if not (settings.base_url and key):
        raise ValueError("Set ai.base_url in the profile and run `careerpilot secret ai_api_key`")
    secure = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return OpenAICompatible(
        client or httpx.Client(timeout=120, verify=secure), settings.model, settings.base_url, key
    )
