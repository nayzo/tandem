import json
import time

import pytest

from tandem import doctor, http, paths, probe
from tandem.catalog import Catalog, ModelInfo
from tandem.config import load_config

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
PRO_NEW = ModelInfo("vendor-6.3-pro", "pro", (6, 3), 3.0, 15.0, True, 900000)


def cfg(text='[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n[profiles.review]\nmodel = "vendor-6.2-pro"\n'):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_config(None)


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(doctor, "opencode_version", lambda: (1, 19, 4))
    monkeypatch.setattr(doctor, "load_catalog", lambda config: Catalog({PRO.id: PRO, PRO_NEW.id: PRO_NEW}, time.time()))


def test_doctor_reports_user_agent_override(offline, capsys):
    oc = paths.config_dir().parent / "opencode" / "opencode.json"
    oc.parent.mkdir(parents=True, exist_ok=True)
    oc.write_text(json.dumps({"agent": {"tandem-review": {"permission": {"bash": {"curl *": "allow"}}}}}))
    assert doctor.run(cfg()) == 1
    assert "agent.tandem-review.permission" in capsys.readouterr().out


def test_doctor_lists_proposals(offline, capsys):
    text = '[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n'
    for name in ("explore", "code", "critical", "review"):
        text += f'[profiles.{name}]\nmodel = "vendor-6.2-pro"\n'
    assert doctor.run(cfg(text)) == 0
    out = capsys.readouterr().out
    assert "vendor-6.3-pro available, 1.5x" in out
    assert "review    vendor-6.2-pro, effort high, by pinned" in out


def test_probe_records_refused_effort(monkeypatch):
    def post(url, key, body, timeout=120):
        if body.get("reasoning_effort") == "max":
            raise http.HttpError(400, "unsupported value")
        return {"choices": []}

    monkeypatch.setattr(http, "post_json", post)
    results = probe.run(cfg(), "vendor-6.2-pro")
    assert results["max"] is False and results["high"] is True
    assert probe.load()["vendor-6.2-pro"]["max"] is False
