"""The built exe (python build.py): skipped until dist/<id>/ exists. Only
the refusal path runs here (the exe has no way to post to the loopback
stand-in, and no test posts to Discord or Slack)."""

import json
import os

import pytest

import autona_plugin as ap
from conftest import FIXTURES, ROOT, TOKEN

with open(os.path.join(ROOT, "plugin.json"), encoding="utf-8") as _file:
    PLUGIN_ID = json.load(_file)["id"]
STAGED = os.path.join(ROOT, "dist", PLUGIN_ID)

pytestmark = pytest.mark.skipif(not os.path.isfile(os.path.join(STAGED, "bin", "webhook.exe")),
                                reason="not built (python build.py)")


def test_installed_check_passes():
    report = ap.check_folder(STAGED)
    assert report["ok"], report


def test_exe_refuses_another_host_without_leaking_the_secret(tmp_path):
    events = []
    result = ap.fake_run(STAGED, "post_match", trigger="hook:match_decided",
                         secrets={"webhook_url": f"https://example.com/api/webhooks/1/{TOKEN}"},
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")},
                         work=str(tmp_path), on_event=events.append)
    assert (result.state, result.exit_code) == ("error", 2), result.as_dict()
    assert result.final["code"] == "unsupported_host"
    for root, _, files in os.walk(result.folder):
        for name in files:
            with open(os.path.join(root, name), "rb") as file:
                assert TOKEN.encode() not in file.read()
    assert TOKEN not in json.dumps([e.get("raw") for e in events], ensure_ascii=False)
