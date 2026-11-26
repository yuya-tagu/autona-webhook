"""The jobs in this process against the local stand-in (tests/loopback.py
lets the worker post to 127.0.0.1)."""

import email.parser
import email.policy
import json
import socket

import pytest

import autona_plugin as ap
import loopback
import worker
from conftest import TOKEN, fixture_path
from webhook_server import Reply


@pytest.fixture(autouse=True)
def allow_loopback(monkeypatch):
    monkeypatch.setattr(worker, "validate_url", loopback.loopback_validate)
    monkeypatch.setattr(worker, "build_opener", loopback.loopback_opener)


def image_input():
    return {"image": {"kind": "result_image", "format": 1,
                      "path": fixture_path("result_image.png"), "sha256": "0" * 64}}


def match_input():
    return {"match": {"kind": "match_record", "format": 1,
                      "path": fixture_path("match_record.json")}}


def parts_of(recorded):
    head = f"Content-Type: {recorded['headers']['Content-Type']}\r\n\r\n".encode("ascii")
    message = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        head + recorded["body"])
    assert message.is_multipart()
    return {part.get_param("name", header="content-disposition"): part
            for part in message.iter_parts()}


def png_bytes():
    with open(fixture_path("result_image.png"), "rb") as file:
        return file.read()


# ── post_image ──

def test_post_image_to_discord_is_multipart_with_the_image(server, make_request):
    request = make_request("post_image", server.discord_url(TOKEN),
                           params={"message": "TOP8 が決まりました"}, inputs=image_input())
    done = worker.post_image(request)
    assert done.summary["en"] == "Posted the image to Discord"
    recorded, = server.requests
    assert recorded["path"] == f"/api/webhooks/123456/{TOKEN}"
    assert recorded["headers"]["User-Agent"].startswith("AutonaWebhook/")
    parts = parts_of(recorded)
    assert set(parts) == {"payload_json", "files[0]"}
    payload = json.loads(parts["payload_json"].get_content())
    assert payload == {"content": "TOP8 が決まりました", "allowed_mentions": {"parse": []},
                       "attachments": [{"id": 0, "filename": "result.png"}]}
    image = parts["files[0]"]
    assert image.get_filename() == "result.png"
    assert image.get_content_type() == "image/png"
    assert image.get_content() == png_bytes()
    with open(request.out_path("message.txt"), encoding="utf-8") as file:
        assert file.read() == "TOP8 が決まりました\n"
    assert done.artifacts == [{"path": "message.txt", "kind": "text",
                               "label": {"ja": "送った本文", "en": "Posted text"}}]


def test_post_image_with_here_and_no_message(server, make_request):
    request = make_request("post_image", server.discord_url(TOKEN), settings={"mention": "here"},
                           params={"message": ""}, inputs=image_input())
    worker.post_image(request)
    payload = json.loads(parts_of(server.requests[0])["payload_json"].get_content())
    assert payload["content"] == "@here"
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}


def test_post_image_to_slack_sends_the_text_only(server, make_request):
    request = make_request("post_image", server.slack_url(TOKEN),
                           params={"message": "TOP8 <!channel>"}, inputs=image_input())
    done = worker.post_image(request)
    recorded, = server.requests
    assert recorded["headers"]["Content-Type"] == "application/json"
    assert json.loads(recorded["body"]) == {"text": "TOP8 &lt;!channel&gt;"}
    assert b"PNG" not in recorded["body"]
    assert "Slack" in done.summary["en"]


def test_post_image_to_slack_without_a_message_sends_nothing(server, make_request):
    request = make_request("post_image", server.slack_url(TOKEN), params={"message": "  "},
                           inputs=image_input())
    with pytest.raises(ap.PluginError) as caught:
        worker.post_image(request)
    assert caught.value.code == "nothing_to_send"
    assert server.requests == []


def test_post_image_refuses_an_image_over_discords_limit(server, make_request, tmp_path):
    big = tmp_path / "big.png"
    big.write_bytes(b"\x89PNG" + b"\0" * worker.DISCORD_FILE_MAX_BYTES)
    inputs = {"image": {"kind": "result_image", "format": 1, "path": str(big)}}
    request = make_request("post_image", server.discord_url(TOKEN), inputs=inputs)
    with pytest.raises(ap.PluginError) as caught:
        worker.post_image(request)
    assert caught.value.code == "too_large"
    assert server.requests == []


def test_post_image_without_the_image_is_invalid_input(server, make_request):
    request = make_request("post_image", server.discord_url(TOKEN), inputs={})
    with pytest.raises(ap.PluginError) as caught:
        worker.post_image(request)
    assert caught.value.code == "invalid_input"


def test_a_jpg_goes_as_jpeg(server, make_request, tmp_path):
    jpg = tmp_path / "image.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0fake")
    inputs = {"image": {"kind": "result_image", "format": 1, "path": str(jpg)}}
    worker.post_image(make_request("post_image", server.discord_url(TOKEN), inputs=inputs))
    image = parts_of(server.requests[0])["files[0]"]
    assert image.get_filename() == "result.jpg" and image.get_content_type() == "image/jpeg"


# ── post_match ──

def test_post_match_to_discord_with_games(server, make_request):
    request = make_request("post_match", server.discord_url(TOKEN), params={"style": "games"},
                           inputs=match_input(), locale="en")
    done = worker.post_match(request)
    recorded, = server.requests
    assert recorded["headers"]["Content-Type"] == "application/json"
    payload = json.loads(recorded["body"])
    assert payload["allowed_mentions"] == {"parse": []}
    assert payload["content"].split("\n") == [
        "Winners Semi-Final PlayerA 3-1 PlayerB",
        "Game 1: fighter\\_1 vs fighter\\_2", "Game 2: fighter\\_1 vs fighter\\_2",
        "Game 3: fighter\\_1 vs fighter\\_3", "Game 4: fighter\\_1 vs fighter\\_3"]
    assert done.summary["en"] == "Posted to Discord: Winners Semi-Final PlayerA 3-1 PlayerB"


def test_post_match_to_slack_short_with_here(server, make_request):
    request = make_request("post_match", server.slack_url(TOKEN), params={"style": "short"},
                           settings={"mention": "here"}, inputs=match_input())
    worker.post_match(request)
    assert json.loads(server.requests[0]["body"]) == {
        "text": "<!here> Winners Semi-Final PlayerA 3-1 PlayerB"}


def test_post_match_with_a_broken_record_is_invalid_input(server, make_request, tmp_path):
    broken = tmp_path / "match.json"
    broken.write_text("{not json", encoding="utf-8")
    inputs = {"match": {"kind": "match_record", "format": 1, "path": str(broken)}}
    request = make_request("post_match", server.discord_url(TOKEN), inputs=inputs)
    with pytest.raises(ap.PluginError) as caught:
        worker.post_match(request)
    assert caught.value.code == "invalid_input"
    assert server.requests == []


# ── HTTP answers ──

@pytest.mark.parametrize("status,code", [
    (400, "rejected"), (401, "webhook_not_found"), (403, "webhook_not_found"),
    (404, "webhook_not_found"), (410, "webhook_not_found"), (413, "too_large"),
    (500, "server_error"), (503, "server_error"), (302, "unexpected_response"),
    (418, "unexpected_response"),
])
def test_http_errors_map_to_codes(server, make_request, status, code):
    headers = {"Location": "https://evil.example/"} if status == 302 else {}
    server.script(Reply(status, headers, b'{"message": "nope"}'))
    request = make_request("post_match", server.discord_url(TOKEN), inputs=match_input())
    with pytest.raises(ap.PluginError) as caught:
        worker.post_match(request)
    error = caught.value
    assert error.code == code
    assert set(error.message) == {"ja", "en"} and set(error.hint) == {"ja", "en"}
    texts = [*error.message.values(), *error.hint.values()]
    assert all(TOKEN not in text and "127.0.0.1" not in text for text in texts)
    assert len(server.requests) == 1  # a redirect is not followed


def test_a_short_429_is_retried_once(server, make_request):
    server.script(Reply(429, {"Retry-After": "0.2"}), Reply(204))
    worker.post_match(make_request("post_match", server.discord_url(TOKEN), inputs=match_input()))
    assert len(server.requests) == 2


def test_a_short_429_from_discords_json_is_retried(server, make_request):
    server.script(Reply(429, {"Content-Type": "application/json"}, b'{"retry_after": 0.1}'),
                  Reply(204))
    worker.post_match(make_request("post_match", server.discord_url(TOKEN), inputs=match_input()))
    assert len(server.requests) == 2


def test_a_long_429_is_rate_limited(server, make_request):
    server.script(Reply(429, {"Retry-After": "30"}))
    with pytest.raises(ap.PluginError) as caught:
        worker.post_match(make_request("post_match", server.slack_url(TOKEN), inputs=match_input()))
    assert caught.value.code == "rate_limited"
    assert "30" in caught.value.message["en"]
    assert len(server.requests) == 1


def test_a_second_429_is_rate_limited(server, make_request):
    server.script(Reply(429, {"Retry-After": "0.1"}))
    with pytest.raises(ap.PluginError) as caught:
        worker.post_match(make_request("post_match", server.slack_url(TOKEN), inputs=match_input()))
    assert caught.value.code == "rate_limited"
    assert len(server.requests) == 2


def test_no_answer_in_time_is_timeout(server):
    server.script(Reply(204, delay=2.0))
    target = worker.Target("discord", server.discord_url(TOKEN))
    with pytest.raises(ap.PluginError) as caught:
        worker.deliver(target, b"{}", "application/json", timeout=0.3)
    assert caught.value.code == "timeout"


def test_nothing_listening_is_network_error():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    target = worker.Target("slack", f"http://127.0.0.1:{port}/services/T/B/{TOKEN}")
    with pytest.raises(ap.PluginError) as caught:
        worker.deliver(target, b"{}", "application/json", timeout=3)
    assert caught.value.code == "network_error"


# ── no secret in what the worker writes ──

def test_diagnostics_on_stderr_hold_no_secret(server, make_request, capsys):
    server.script(Reply(404, {}, f'{{"message": "Unknown Webhook {TOKEN}"}}'.encode()))
    with pytest.raises(ap.PluginError):
        worker.post_match(make_request("post_match", server.discord_url(TOKEN),
                                       inputs=match_input()))
    captured = capsys.readouterr()
    assert "HTTP 404" in captured.err
    assert TOKEN not in captured.err + captured.out


def test_an_unexpected_failure_prints_a_redacted_traceback(make_request, monkeypatch, capsys):
    url = f"https://discord.com/api/webhooks/1/{TOKEN}"

    def explode(request):
        raise ValueError(f"cannot open {url.strip()} or /api/webhooks/1/{TOKEN} or {TOKEN}")

    request = make_request("post_match", url)
    worker.webhook_target(request)  # the secret is known to the redactor
    with pytest.raises(RuntimeError) as caught:
        worker.guarded(explode)(request)
    assert TOKEN not in str(caught.value)
    assert caught.value.__suppress_context__
    err = capsys.readouterr().err
    assert "ValueError" in err and "***" in err and TOKEN not in err
