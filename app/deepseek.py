"""Bounded, server-side access to the DeepSeek Chat Completions API."""

from dataclasses import dataclass
from typing import Any

import httpx


class DeepSeekError(RuntimeError):
    """A provider failure that can be reported without leaking its response."""


@dataclass(frozen=True)
class ModelReply:
    message: dict[str, Any]
    usage: dict[str, Any]


class DeepSeek:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 20.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._timeout = timeout_seconds
        self._client = client
        self.model = model

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelReply:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "thinking": {"type": "disabled"},
            "temperature": 0.1,
            "max_tokens": 1300,
            "stream": False,
        }
        try:
            if self._client is not None:
                response = await self._client.post(
                    self._endpoint, json=payload, headers=headers, timeout=self._timeout
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(self._endpoint, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            if not isinstance(message, dict) or not isinstance(usage, dict):
                raise ValueError("invalid chat completion")
        except httpx.HTTPStatusError as error:
            raise DeepSeekError(f"DeepSeek HTTP {error.response.status_code}") from error
        except (httpx.HTTPError, IndexError, KeyError, TypeError, ValueError) as error:
            raise DeepSeekError("DeepSeek did not return a usable completion") from error
        return ModelReply(message, usage)
