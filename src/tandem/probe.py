"""Which reasoning efforts a model accepts, found by asking the provider with a tiny request per effort.

Results are kept in `<state dir>/probes.json` and merged into the catalog, so selection can downgrade an effort the
model refuses instead of failing the delegation.
"""

from __future__ import annotations

import json

from tandem import catalog, http, paths
from tandem.config import Config

EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
PROMPT = "Reply with the single word: ok"


def _file():
    return paths.state_dir() / "probes.json"


def load() -> dict[str, dict[str, bool]]:
    try:
        return json.loads(_file().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def run(config: Config, model: str) -> dict[str, bool]:
    results: dict[str, bool] = {}
    url = f"{config.provider.base_url}/v1/chat/completions"
    for effort in EFFORTS:
        body = {"model": model, "messages": [{"role": "user", "content": PROMPT}], "max_completion_tokens": 16}
        if effort != "none":
            body["reasoning_effort"] = effort
        try:
            http.post_json(url, config.api_key(), body, timeout=120)
            results[effort] = True
        except http.HttpError as exc:
            if exc.status in (401, 403) or exc.status == 429 or exc.status >= 500:
                raise  # not an answer about the effort: record nothing
            results[effort] = False
    data = load()
    data[model] = results
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True))
    catalog.invalidate()  # the next load merges the new results
    return results
