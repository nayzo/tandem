import io
import urllib.error

import pytest

from tandem import http


def test_a_key_cut_by_the_error_limit_is_still_masked(monkeypatch):
    key = "sk-sentinel-http-" + "0123456789abcdef" * 3
    body = ("x" * 290 + key).encode()

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(body))

    monkeypatch.setattr(http.urllib.request, "urlopen", refuse)
    with pytest.raises(http.HttpError) as caught:
        http._request("https://gateway.example.test/v1/models", key, None, 1)
    assert key[:8] not in caught.value.detail


def test_an_oversized_response_is_refused_without_reading_it_all(monkeypatch):
    monkeypatch.setattr(http, "MAX_RESPONSE", 1000)
    body = io.BytesIO(b'{"data": "' + b"x" * 5000 + b'"}')

    class Response(io.BufferedReader):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(http.urllib.request, "urlopen", lambda request, timeout: Response(body))
    with pytest.raises(http.HttpError) as caught:
        http._request("https://gateway.example.test/v1/models", None, None, 1)
    assert "larger than" in caught.value.detail
    assert body.tell() <= 1001 + io.DEFAULT_BUFFER_SIZE
