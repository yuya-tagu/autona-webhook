import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")
FIXTURES = os.path.join(TESTS, "fixtures")
for path in (ROOT, TESTS):
    if path not in sys.path:
        sys.path.insert(0, path)

import autona_plugin as ap  # noqa: E402
from webhook_server import WebhookServer  # noqa: E402

# A distinctive token: no output of a run may hold it.
TOKEN = "SeCrEtToKeN-0123456789_abcdefXYZ"


@pytest.fixture
def server():
    srv = WebhookServer().start()
    yield srv
    srv.stop()


@pytest.fixture
def make_request(tmp_path, monkeypatch):
    """A Request as Autona writes it, with the secret in the environment."""

    def make(job, url, params=None, settings=None, inputs=None, locale="ja"):
        out_dir = tmp_path / "out"
        out_dir.mkdir(exist_ok=True)
        if url is None:
            monkeypatch.delenv("AUTONA_SECRET_WEBHOOK_URL", raising=False)
        else:
            monkeypatch.setenv("AUTONA_SECRET_WEBHOOK_URL", url)
        raw = {
            "protocol": 1, "plugin": "taguyan.webhook", "job": job,
            "run_id": "20261126-213000-a1b2", "trigger": {"kind": "action", "target": "result_image"},
            "locale": locale, "params": params or {},
            "settings": {"mention": "none", **(settings or {})},
            "inputs": inputs or {}, "out_dir": str(out_dir), "data_dir": str(tmp_path / "data"),
            "host": {"name": "Autona", "version": "2.4.0"},
        }
        return ap.Request(raw)

    return make


def fixture_path(name):
    return os.path.join(FIXTURES, name)
