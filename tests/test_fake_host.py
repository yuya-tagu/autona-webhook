"""The worker as a process, through the SDK's fake host (autona_plugin.py:
request.json, the environment's subtraction, the secret as
AUTONA_SECRET_WEBHOOK_URL, the job object, the end table of ADR-009 A.6).

The dev copy runs ``python loopback_worker.py`` (worker.py with
tests/loopback.py) so that it can post to the local stand-in; one test runs
the real ``python worker.py`` to see its refusal of another host."""

import json
import os
import shutil
import sys

import pytest

import autona_plugin as ap
from conftest import FIXTURES, ROOT, TESTS, TOKEN
from webhook_server import Reply

SHIPPED = ("worker.py", "autona_plugin.py", "icon.png", "LICENSE")


def environ():
    env = dict(os.environ)
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    env[path_key] = os.path.dirname(sys.executable) + os.pathsep + env.get(path_key, "")
    return env


def make_dev_copy(base, script):
    folder = base / "dev-webhook"
    folder.mkdir()
    for name in SHIPPED:
        if os.path.exists(os.path.join(ROOT, name)):
            shutil.copy2(os.path.join(ROOT, name), folder / name)
    for name in ("loopback.py", "loopback_worker.py"):
        shutil.copy2(os.path.join(TESTS, name), folder / name)
    with open(os.path.join(ROOT, "plugin.json"), encoding="utf-8") as file:
        manifest = json.load(file)
    manifest["entry"] = ["python", script]
    (folder / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return folder


@pytest.fixture
def dev(tmp_path):
    return make_dev_copy(tmp_path, "loopback_worker.py")


def run(folder, tmp_path, job, url, **options):
    events = []
    result = ap.fake_run(str(folder), job, secrets={"webhook_url": url},
                         work=str(tmp_path / "work"), environ=environ(),
                         on_event=events.append, **options)
    return result, events


def assert_no_secret(result, events, token=TOKEN):
    """The secret is in no file of the job folder (request.json,
    worker.log, out/), no event and nothing the run reports."""
    for root, _, files in os.walk(result.folder):
        for name in files:
            with open(os.path.join(root, name), "rb") as file:
                assert token.encode() not in file.read(), name
    assert token not in json.dumps([e.get("raw") for e in events], ensure_ascii=False)
    assert token not in json.dumps(result.as_dict(), ensure_ascii=False)


def test_check_dev_copy_passes(dev):
    report = ap.check_folder(str(dev), dev=True, environ=environ())
    assert report["ok"], report
    assert report["describe"]["answer"]["id"] == "taguyan.webhook"


def test_post_image_action_to_discord(dev, tmp_path, server):
    result, events = run(dev, tmp_path, "post_image", server.discord_url(TOKEN),
                         params={"message": "TOP8"}, trigger="action:result_image",
                         inputs={"image": os.path.join(FIXTURES, "result_image.png")})
    assert (result.state, result.exit_code) == ("done", 0), result.as_dict()
    assert result.rejected == []
    assert [a["path"] for a in result.final["artifacts"]] == ["message.txt"]
    recorded, = server.requests
    assert recorded["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b'name="files[0]"; filename="result.png"' in recorded["body"]
    assert b'"content": "TOP8"' in recorded["body"]
    with open(os.path.join(FIXTURES, "result_image.png"), "rb") as file:
        assert file.read() in recorded["body"]
    request = json.loads(open(os.path.join(result.folder, "request.json"), encoding="utf-8").read())
    assert "webhook_url" not in request["settings"]
    assert_no_secret(result, events)


def test_post_match_hook_to_slack(dev, tmp_path, server):
    result, events = run(dev, tmp_path, "post_match", server.slack_url(TOKEN),
                         params={"style": "games"}, trigger="hook:match_decided",
                         settings={"mention": "here"},
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")})
    assert (result.state, result.exit_code) == ("done", 0), result.as_dict()
    text = json.loads(server.requests[0]["body"])["text"]
    assert text.startswith("<!here> Winners Semi-Final PlayerA 3-1 PlayerB\n1 戦目: ")
    assert_no_secret(result, events)


def test_an_http_error_ends_error_with_its_code(dev, tmp_path, server):
    server.script(Reply(404, {}, f'{{"message": "Unknown Webhook {TOKEN}"}}'.encode()))
    result, events = run(dev, tmp_path, "post_match", server.discord_url(TOKEN),
                         trigger="hook:match_decided",
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")})
    assert (result.state, result.exit_code) == ("error", 2), result.as_dict()
    assert result.final["code"] == "webhook_not_found"
    log = open(os.path.join(result.folder, "worker.log"), encoding="utf-8").read()
    assert "HTTP 404" in log
    assert_no_secret(result, events)


def test_the_real_worker_refuses_another_host(tmp_path, server):
    folder = make_dev_copy(tmp_path, "worker.py")
    result, events = run(folder, tmp_path, "post_match",
                         f"https://example.com/api/webhooks/1/{TOKEN}",
                         trigger="hook:match_decided",
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")})
    assert (result.state, result.exit_code) == ("error", 2), result.as_dict()
    assert result.final["code"] == "unsupported_host"
    assert server.requests == []
    assert_no_secret(result, events)


def test_the_real_worker_refuses_the_loopback_server(tmp_path, server):
    folder = make_dev_copy(tmp_path, "worker.py")
    result, events = run(folder, tmp_path, "post_match", server.discord_url(TOKEN),
                         trigger="hook:match_decided",
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")})
    assert result.final["code"] == "unsupported_host"
    assert server.requests == []


def test_a_cancel_during_the_429_wait_ends_cancelled(dev, tmp_path, server):
    server.script(Reply(429, {"Retry-After": "4"}))
    result, events = run(dev, tmp_path, "post_match", server.discord_url(TOKEN),
                         trigger="hook:match_decided", cancel_after=2.0,
                         inputs={"match": os.path.join(FIXTURES, "match_record.json")})
    assert (result.state, result.exit_code) == ("cancelled", 130), result.as_dict()
    assert len(server.requests) == 1
    assert_no_secret(result, events)
