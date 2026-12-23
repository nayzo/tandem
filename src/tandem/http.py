"""The only module that sends the provider key. Error messages are built without it."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


MAX_RESPONSE = 32_000_000  # bytes: a catalog is far smaller; a larger answer is refused, never held whole


class Unreachable(Exception):
    """Network failure: DNS, refused connection, timeout, TLS."""


class HttpError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


def _request(url: str, key: str | None, body: dict[str, Any] | None, timeout: float) -> Any:
    headers = {"Content-Type": "application/json", "User-Agent": "tandem"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise HttpError(200, f"the response is larger than {MAX_RESPONSE} bytes")
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        # Masked before the cut: a key cut in half no longer matches and its start would show.
        detail = exc.read(65536).decode(errors="replace").replace("\n", " ")
        if key:
            detail = detail.replace(key, "***")
        raise HttpError(exc.code, detail[:300]) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(str(getattr(exc, "reason", exc))) from None
    except json.JSONDecodeError:
        raise HttpError(200, "the response is not JSON") from None


def get_json(url: str, key: str | None, timeout: float = 15) -> Any:
    return _request(url, key, None, timeout)


def post_json(url: str, key: str | None, body: dict[str, Any], timeout: float = 120) -> Any:
    return _request(url, key, body, timeout)
