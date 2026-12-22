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
