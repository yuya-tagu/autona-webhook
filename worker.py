# MIT License -- Copyright (c) 2026 taguyan (see LICENSE)
"""taguyan.webhook -- Autona's official "Webhook post" plugin (Worker
Protocol 1, ADR-009 appendix B.1).

Jobs:
- ``post_image``: the result image. Discord gets the image and the message
  (multipart: ``payload_json`` + ``files[0]``); Slack's incoming webhook
  takes no file, so it gets the message only.
- ``post_match``: one decided match (a ``match_record``) as a line of text,
  ``short`` or with each game (``games``).

The webhook URL is the secret setting ``webhook_url`` (environment
``AUTONA_SECRET_WEBHOOK_URL``; never in request.json). Its value is never
written to stdout, stderr or an artifact. Only https URLs of a Discord
webhook or of hooks.slack.com are accepted (``unsupported_host``).

Mentions: the text Autona hands over is not trusted (a player's name can be
``@everyone``), so every ``@everyone`` / ``@here`` in it is defused and
Discord gets ``allowed_mentions: {"parse": []}``. Only the setting
``mention: here`` adds a ping (``@here`` / Slack's ``<!here>``).

Standard library only.
"""

import json
import os
import re
import socket
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.client import HTTPException

import autona_plugin as ap

VERSION = "1.0.0"  # plugin.json's version (a test holds them equal)
USER_AGENT = f"AutonaWebhook/{VERSION} (+https://github.com/yuya-tagu/autona-webhook)"

# ADR-009 A.5: keep each network wait short so a cancel can finish in time.
TIMEOUT_SECONDS = 8.0
# One retry after a 429, only when the wait is short and the run is young
# (post_match's limit is 20 s: 3 + 5 + 8 stays under it).
RETRY_WAIT_MAX_SECONDS = 5.0
RETRY_START_WITHIN_SECONDS = 3.0
RESPONSE_READ_MAX_BYTES = 64 * 1024

DISCORD_HOSTS = ("discord.com", "discordapp.com")
SLACK_HOST = "hooks.slack.com"
DISCORD_FILE_MAX_BYTES = 10 * 1024 * 1024
DISCORD_CONTENT_MAX = 2000
SLACK_TEXT_MAX = 3000
URL_MAX_LENGTH = 2048

_DISCORD_PATH = re.compile(r"/api(?:/v[0-9]{1,2})?/webhooks/[0-9]{1,30}/[A-Za-z0-9_-]{1,200}/?")
_SLACK_PATH = re.compile(r"/services/[A-Za-z0-9]{1,40}/[A-Za-z0-9]{1,40}/[A-Za-z0-9]{1,100}/?")
_DIGITS = re.compile(r"[0-9]{1,30}")
_MENTION = re.compile(r"@(everyone|here)", re.IGNORECASE)
_DISCORD_MARKDOWN = re.compile(r"([\\*_~`|>#\[\]])")

SERVICE_NAMES = {"discord": "Discord", "slack": "Slack"}


# ── errors (PluginError texts never hold the URL) ──

def _error(code, ja, en, hint_ja=None, hint_en=None):
    hint = {"ja": hint_ja, "en": hint_en} if hint_ja else None
    return ap.PluginError(code, {"ja": ja, "en": en}, hint)


def _unsupported():
    return _error(
        "unsupported_host",
        "この URL には送れません。Discord か Slack の Incoming Webhook の URL を入れてください。",
        "This URL is not supported. Enter a Discord or Slack incoming webhook URL.",
        "https で始まる discord.com/api/webhooks/… か hooks.slack.com/services/… の URL だけを受けます。",
        "Only https URLs of discord.com/api/webhooks/... or hooks.slack.com/services/... are accepted.")


def http_error(service, status, retry_after=None):
    """The PluginError of an HTTP status the webhook answered."""
    name = SERVICE_NAMES.get(service, service)
    if status in (401, 403, 404, 410):
        return _error(
            "webhook_not_found",
            f"{name} の Webhook が見つからないか、無効になっています（HTTP {status}）。",
            f"The {name} webhook does not exist or is disabled (HTTP {status}).",
            f"{name} で Webhook がまだあるかを確かめ、URL を設定し直してください。",
            f"Check that the webhook still exists in {name} and set its URL again.")
    if status == 413:
        return _too_large(name)
    if status == 429:
        wait_ja = f"（約 {int(retry_after + 0.999)} 秒待つ必要があります）" if retry_after else ""
        wait_en = f" (retry in about {int(retry_after + 0.999)} s)" if retry_after else ""
        return _error(
            "rate_limited",
            f"送信が多すぎて {name} に断られました{wait_ja}。",
            f"{name} refused the post: too many requests{wait_en}.",
            "少し待ってから送り直してください。自動で送る設定なら、間隔を空けてください。",
            "Wait a little and send again. If it is sent automatically, space the posts out.")
    if 500 <= status <= 599:
        return _error(
            "server_error",
            f"{name} のサーバーが失敗しました（HTTP {status}）。",
            f"{name}'s server failed (HTTP {status}).",
            "しばらく待ってから送り直してください。",
            "Wait a while and send again.")
    if status == 400:
        return _error(
            "rejected",
            f"{name} が送信を受け付けませんでした（HTTP 400）。",
            f"{name} rejected the post (HTTP 400).",
            "本文が長すぎないか、Webhook の URL が正しいかを確かめてください。",
            "Check that the message is not too long and that the webhook URL is right.")
    return _error(
        "unexpected_response",
        f"{name} から想定外の応答がありました（HTTP {status}）。",
        f"{name} answered unexpectedly (HTTP {status}).",
        "Webhook の URL が正しいかを確かめてください。",
        "Check that the webhook URL is right.")


def _too_large(name):
    return _error(
        "too_large",
        f"画像が大きすぎて {name} に送れません。",
        f"The image is too large for {name}.",
        "Discord の Webhook に送れる画像は 1 枚 10 MB までです。",
        "A Discord webhook takes images of up to 10 MB.")


def _timeout_error(name):
    return _error(
        "timeout",
        f"{name} が {int(TIMEOUT_SECONDS)} 秒以内に応答しませんでした。",
        f"{name} did not answer within {int(TIMEOUT_SECONDS)} s.",
        "ネットワークを確かめてください。届いていることもあるので、送り直す前に送信先を確かめてください。",
        "Check the network. The post may have arrived: look before sending again.")


def _network_error(name):
    return _error(
        "network_error",
        f"{name} に接続できませんでした。",
        f"Could not connect to {name}.",
        "インターネットへの接続とプロキシの設定を確かめてください。",
        "Check the internet connection and the proxy settings.")


def _invalid_input(what_ja, what_en):
    return _error("invalid_input", f"{what_ja}を読めませんでした。", f"Could not read {what_en}.",
                  "Autona からもう一度送ってください。", "Send it from Autona again.")


# ── redaction of what this worker writes to stderr ──

class Redactor:
    """Writes the secret and the parts of it a message could quote (the
    URL trimmed, its path, query and long path segments) as ***."""

    MIN_LENGTH = 8
    PLAIN_SEGMENTS = ("webhooks", "services")

    def __init__(self):
        self.values = set()

    def add_url(self, value):
        if not isinstance(value, str) or not value:
            return
        parts = [value, value.strip()]
        try:
            split = urllib.parse.urlsplit(value.strip())
            parts += [split.path, split.query, split.netloc + split.path]
            parts += [p for p in split.path.split("/") if p not in self.PLAIN_SEGMENTS]
        except ValueError:
            pass
        self.values.update(p for p in parts if len(p) >= self.MIN_LENGTH)

    def __call__(self, text):
        for value in sorted(self.values, key=len, reverse=True):
            text = text.replace(value, "***")
        return text


redact = Redactor()


def diag(text):
    """A diagnostic line for worker.log (stderr), redacted."""
    try:
        sys.stderr.write(redact(str(text)).rstrip("\n") + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


# ── the URL ──

class Target:
    """A checked webhook: ``service`` "discord" / "slack" and ``url``."""

    def __init__(self, service, url):
        self.service = service
        self.url = url

    def __repr__(self):  # never the URL
        return f"Target({self.service})"


def validate_url(url):
    """The Target of a Discord / Slack webhook URL; PluginError
    unsupported_host for anything else (not https, another host, userinfo,
    a port other than 443, another path, a query other than Discord's
    thread_id, whitespace inside)."""
    if not isinstance(url, str):
        raise _unsupported()
    text = url.strip()
    if (not text or len(text) > URL_MAX_LENGTH or "\\" in text
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) > 0x7e for ch in text)):
        raise _unsupported()
    try:
        split = urllib.parse.urlsplit(text)
        port = split.port
    except ValueError:
        raise _unsupported() from None
    if (split.scheme != "https" or split.username is not None or split.password is not None
            or port not in (None, 443) or split.fragment or "@" in split.netloc):
        raise _unsupported()
    host = (split.hostname or "").lower()
    if host in DISCORD_HOSTS and _DISCORD_PATH.fullmatch(split.path):
        query = urllib.parse.parse_qsl(split.query, keep_blank_values=True)
        if len(query) <= 1 and all(key == "thread_id" and _DIGITS.fullmatch(value)
                                   for key, value in query):
            return Target("discord", text)
    if host == SLACK_HOST and _SLACK_PATH.fullmatch(split.path) and not split.query:
        return Target("slack", text)
    raise _unsupported()


def webhook_target(request):
    """The secret webhook_url, checked."""
    url = request.secret("webhook_url")
    redact.add_url(url)
    if not url:
        raise _error("missing_url", "Webhook の URL が設定されていません。",
                     "The webhook URL is not set.",
                     "プラグインの設定で Webhook の URL を入れてください。",
                     "Enter the webhook URL in the plugin's settings.")
    return validate_url(url)


# ── the text ──

def defuse_mentions(text):
    """@everyone / @here written so that they do not ping."""
    return _MENTION.sub("@​\\1", text)


def escape_discord(text):
    """Untrusted text as plain text in a Discord message: markdown escaped,
    mass mentions defused."""
    return defuse_mentions(_DISCORD_MARKDOWN.sub(r"\\\1", text))


def escape_slack(text):
    """Text for Slack: & < > escaped (no <!channel> and no link from it)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _limit(text, length):
    return text if len(text) <= length else text[:length - 1] + "…"


def _field(record, key):
    value = record.get(key)
    return value.strip() if isinstance(value, str) else ""


def _score(record):
    score = record.get("score")
    if (isinstance(score, list) and len(score) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in score)):
        return score
    return None


def match_lines(record, style="short", locale="ja", quote=lambda text: text):
    """The lines of a match_record: ``{round} {p1} {a}-{b} {p2}``, then with
    ``games`` one line per counted game (its characters; a game has no
    winner in the record). ``quote`` escapes each value from the record."""
    p1 = quote(_field(record, "p1") or "?")
    p2 = quote(_field(record, "p2") or "?")
    score = _score(record)
    result = f"{score[0]}-{score[1]}" if score else "?-?"
    round_name = _field(record, "round")
    head = f"{p1} {result} {p2}"
    if round_name:
        head = f"{quote(round_name)} {head}"
    lines = [head]
    if style == "games":
        games = record.get("games") if isinstance(record.get("games"), list) else []
        for number, game in enumerate((g for g in games if isinstance(g, dict)), 1):
            c1 = quote(_field(game, "c1") or "?")
            c2 = quote(_field(game, "c2") or "?")
            if locale == "ja":
                lines.append(f"{number} 戦目: {c1} vs {c2}")
            else:
                lines.append(f"Game {number}: {c1} vs {c2}")
    return lines


def quote_for(service):
    return escape_discord if service == "discord" else escape_slack


def compose(service, body, mention):
    """(the text to post, the request's JSON fields) for ``body`` (already
    escaped for the service). Only ``mention == "here"`` pings."""
    here = mention == "here"
    if service == "discord":
        content = ("@here " + body).rstrip() if here else body
        content = _limit(content, DISCORD_CONTENT_MAX)
        return content, {"content": content,
                         "allowed_mentions": {"parse": ["everyone"] if here else []}}
    text = ("<!here> " + body).rstrip() if here else body
    text = _limit(text, SLACK_TEXT_MAX)
    return text, {"text": text}


def user_message(service, message):
    """The user's own message (their markdown kept on Discord); mass
    mentions come only from the mention setting."""
    message = message if isinstance(message, str) else ""
    message = message.strip()
    return defuse_mentions(message) if service == "discord" else escape_slack(message)


# ── HTTP ──

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an unexpected answer (a 3xx HTTPError)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener():
    return urllib.request.build_opener(_NoRedirect())


def multipart(fields, files):
    """(body, content type) of multipart/form-data: ``fields`` [(name,
    text)], ``files`` [(name, file name, content type, bytes)]."""
    boundary = "autona-" + uuid.uuid4().hex
    chunks = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n"
                      f"Content-Type: application/json\r\n\r\n".encode("ascii"))
        chunks.append(value.encode("utf-8") + b"\r\n")
    for name, filename, content_type, data in files:
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                      f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n"
                      .encode("ascii"))
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _json_body(fields):
    return json.dumps(fields, ensure_ascii=False).encode("utf-8"), "application/json"


def _retry_after(error):
    """Seconds a 429 asks to wait (Retry-After, else Discord's JSON
    retry_after), or None."""
    header = error.headers.get("Retry-After") if error.headers else None
    try:
        if header is not None:
            return max(0.0, float(header))
    except ValueError:
        pass
    try:
        data = json.loads(error.read(RESPONSE_READ_MAX_BYTES).decode("utf-8", "replace"))
        value = data.get("retry_after") if isinstance(data, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return max(0.0, float(value))
    except (ValueError, OSError, HTTPException):
        pass
    return None


def _is_timeout(problem):
    return isinstance(problem, (TimeoutError, socket.timeout))


def deliver(target, body, content_type, opener=None, timeout=TIMEOUT_SECONDS,
            clock=time.monotonic):
    """POST ``body`` to the webhook -> the HTTP status (2xx). A 429 with a
    short wait is retried once (the wait ends at a cancel: Cancelled);
    everything else is a PluginError. The cancel is looked at before the
    first send; once a send is out it is not taken back."""
    opener = opener or build_opener()
    name = SERVICE_NAMES[target.service]
    started = clock()
    for attempt in (1, 2):
        ap.check_cancel()
        request = urllib.request.Request(
            target.url, data=body, method="POST",
            headers={"Content-Type": content_type, "User-Agent": USER_AGENT})
        try:
            with opener.open(request, timeout=timeout) as response:
                response.read(RESPONSE_READ_MAX_BYTES)
                status = response.status
            if 200 <= status <= 299:
                return status
            raise http_error(target.service, status)
        except urllib.error.HTTPError as problem:
            status = problem.code
            retry_after = _retry_after(problem) if status == 429 else None
            diag(f"{name} answered HTTP {status}")
            if (status == 429 and attempt == 1 and retry_after is not None
                    and retry_after <= RETRY_WAIT_MAX_SECONDS
                    and clock() - started <= RETRY_START_WITHIN_SECONDS):
                ap.log({"ja": f"{name} に待つよう言われました（{retry_after:.1f} 秒）",
                        "en": f"{name} asked to wait ({retry_after:.1f} s)"})
                if ap.wait_cancel(retry_after):
                    raise ap.Cancelled() from None
                continue
            raise http_error(target.service, status, retry_after) from None
        except urllib.error.URLError as problem:
            diag(f"{name}: could not connect ({type(problem.reason).__name__})")
            if _is_timeout(problem.reason):
                raise _timeout_error(name) from None
            raise _network_error(name) from None
        except (TimeoutError, socket.timeout):
            diag(f"{name}: timed out")
            raise _timeout_error(name) from None
        except (HTTPException, OSError) as problem:
            diag(f"{name}: connection failed ({type(problem).__name__})")
            raise _network_error(name) from None
    raise http_error(target.service, 429)  # not reached


# ── the jobs ──

def _write_artifact(request, text):
    with open(request.out_path("message.txt"), "w", encoding="utf-8", newline="\n") as file:
        file.write(text + "\n")
    return ap.artifact("message.txt", "text", {"ja": "送った本文", "en": "Posted text"})


def _mention(request):
    return "here" if request.settings.get("mention") == "here" else "none"


def post_image(request, opener=None):
    ap.stage("prepare", {"ja": "準備", "en": "Prepare"}, 1, 2)
    target = webhook_target(request)
    name = SERVICE_NAMES[target.service]
    body = user_message(target.service, request.params.get("message"))
    if target.service == "slack":
        if not body:
            raise _error(
                "nothing_to_send",
                "Slack には画像を送れないので、本文が空だと送る物がありません。",
                "Slack takes no image, so an empty message leaves nothing to send.",
                "本文を入れるか、Discord の Webhook を使ってください。",
                "Write a message, or use a Discord webhook.")
        text, fields = compose("slack", body, _mention(request))
        payload, content_type = _json_body(fields)
    else:
        path = request.input_path("image")
        try:
            with open(path, "rb") as file:
                data = file.read(DISCORD_FILE_MAX_BYTES + 1)
        except (OSError, TypeError):
            raise _invalid_input("リザルト画像", "the result image") from None
        if len(data) > DISCORD_FILE_MAX_BYTES:
            raise _too_large(name)
        extension = os.path.splitext(path)[1].lower()
        filename, image_type = (("result.jpg", "image/jpeg") if extension in (".jpg", ".jpeg")
                                else ("result.png", "image/png"))
        text, fields = compose("discord", body, _mention(request))
        fields["attachments"] = [{"id": 0, "filename": filename}]
        payload, content_type = multipart(
            [("payload_json", json.dumps(fields, ensure_ascii=False))],
            [("files[0]", filename, image_type, data)])
    ap.check_cancel()
    ap.stage("send", {"ja": "送信", "en": "Send"}, 2, 2)
    deliver(target, payload, content_type, opener=opener)
    artifacts = [_write_artifact(request, text)] if text else []
    if target.service == "slack":
        summary = {"ja": "Slack に本文を送りました（画像は送れません）",
                   "en": "Posted the message to Slack (no image)"}
    else:
        summary = {"ja": "Discord に画像を送りました", "en": "Posted the image to Discord"}
    return ap.Done(summary, artifacts)


def read_match(request):
    path = request.input_path("match")
    try:
        with open(path, encoding="utf-8-sig") as file:
            record = json.load(file)
    except (OSError, TypeError, ValueError):
        raise _invalid_input("試合の記録", "the match record") from None
    if not isinstance(record, dict):
        raise _invalid_input("試合の記録", "the match record")
    return record


def post_match(request, opener=None):
    ap.stage("prepare", {"ja": "準備", "en": "Prepare"}, 1, 2)
    target = webhook_target(request)
    record = read_match(request)
    style = "games" if request.params.get("style") == "games" else "short"
    lines = match_lines(record, style, request.locale, quote_for(target.service))
    text, fields = compose(target.service, "\n".join(lines), _mention(request))
    payload, content_type = _json_body(fields)
    ap.check_cancel()
    ap.stage("send", {"ja": "送信", "en": "Send"}, 2, 2)
    deliver(target, payload, content_type, opener=opener)
    plain = _limit(match_lines(record, "short", request.locale)[0], 400)
    name = SERVICE_NAMES[target.service]
    return ap.Done({"ja": f"{name} に送りました: {plain}", "en": f"Posted to {name}: {plain}"},
                   [_write_artifact(request, text)])


def guarded(handler):
    """Any other exception: its traceback redacted on stderr, then exit 1
    (the SDK's) with a message that holds nothing of the request."""
    def run(request):
        try:
            return handler(request)
        except (ap.PluginError, ap.Cancelled):
            raise
        except Exception:
            diag(traceback.format_exc())
            raise RuntimeError("unexpected failure (details redacted above)") from None
    return run


JOBS = {"post_image": guarded(post_image), "post_match": guarded(post_match)}


if __name__ == "__main__":
    ap.main(JOBS)
