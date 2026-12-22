import os
import re
import shutil
import subprocess
from pathlib import Path

from tandem import paths
from tandem.config import load_config

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".md", ".toml", ".yml", ".yaml", ".txt", ".cfg", ".json", ".svg", ".sh", ""}
SKIP = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build"}


def files():
    """Files that would be published: tracked or not ignored by git (local scratch and excludes left out)."""
    try:
        listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True,
                                text=True, check=True).stdout.splitlines()
        candidates = [ROOT / name for name in listed]
    except (OSError, subprocess.CalledProcessError):
        candidates = list(ROOT.rglob("*"))
    for path in candidates:
        if path.is_file() and not SKIP & set(path.relative_to(ROOT).parts) and path.suffix in TEXT:
            yield path


def test_example_config_loads():
    target = paths.config_dir() / "config.toml"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "examples/config.toml", target)
    cfg = load_config(None)
    assert cfg.profiles["critical"].on_missing == "fail"


def test_no_em_dash_or_personal_path():
    personal = re.compile(r"/home/[a-z]|/Users/[A-Za-z]")
    for path in files():
        text = path.read_text(errors="ignore")
        assert chr(0x2014) not in text, path
        assert not personal.search(text), path


def test_no_private_strings():
    """Private words (company, hosts, model names) come from a local file kept outside the repository."""
    denylist = os.environ.get("TANDEM_DENYLIST_FILE")
    if not denylist or not Path(denylist).is_file():
        return
    words = [w.strip().lower() for w in Path(denylist).read_text().splitlines() if w.strip() and not w.startswith("#")]
    for path in files():
        text = path.read_text(errors="ignore").lower()
        for word in words:
            assert not re.search(rf"\b{re.escape(word)}\b", text), f"{path} contains a private word"
