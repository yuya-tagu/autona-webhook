import pytest

import autona_plugin as ap
import worker
from conftest import TOKEN

GOOD = [
    ("https://discord.com/api/webhooks/123456789/abcDEF_-xyz", "discord"),
    ("https://discordapp.com/api/webhooks/1/tok", "discord"),
    ("https://discord.com/api/v10/webhooks/1/tok/", "discord"),
    ("https://discord.com/api/webhooks/1/tok?thread_id=99", "discord"),
    ("https://DISCORD.com:443/api/webhooks/1/tok", "discord"),
    ("  https://discord.com/api/webhooks/1/tok  ", "discord"),
    ("https://hooks.slack.com/services/T0000/B0000/XXXXXXXX", "slack"),
]

BAD = [
    None,
    "",
    "   ",
    "http://discord.com/api/webhooks/1/tok",
    "ftp://discord.com/api/webhooks/1/tok",
    "javascript:alert(1)",
    "https://example.com/api/webhooks/1/tok",
    "https://discord.com.evil.example/api/webhooks/1/tok",
    "https://evil.example/discord.com/api/webhooks/1/tok",
    "https://user@discord.com/api/webhooks/1/tok",
    "https://user:pw@discord.com/api/webhooks/1/tok",
    "https://evil.example\\@discord.com/api/webhooks/1/tok",
    "https://discord.com:8443/api/webhooks/1/tok",
    "https://discord.com/api/webhooks/1",
    "https://discord.com/api/webhooks/abc/tok",
    "https://discord.com/api/webhooks/1/tok/extra",
    "https://discord.com/api/webhooks/1/tok?wait=true",
    "https://discord.com/api/webhooks/1/tok?thread_id=1&thread_id=2",
    "https://discord.com/api/webhooks/1/tok?thread_id=x",
    "https://discord.com/api/webhooks/1/tok#frag",
    "https://discord.com/api/webhooks/1/to ken",
    "https://discord.com/api/webhooks/1/t\tok",
    "https://disсord.com/api/webhooks/1/tok",  # a Cyrillic letter
    "https://ptb.discord.com/api/webhooks/1/tok",
    "https://slack.com/services/T0/B0/X",
    "https://hooks.slack.com/workflows/T0/A0/1/X",
    "https://hooks.slack.com/services/T0/B0/X?x=1",
    "https://hooks.slack.com:444/services/T0/B0/X",
    "http://127.0.0.1:8080/api/webhooks/1/tok",
    "https://127.0.0.1/api/webhooks/1/tok",
]


@pytest.mark.parametrize("url,service", GOOD)
def test_accepts_discord_and_slack_webhooks(url, service):
    target = worker.validate_url(url)
    assert target.service == service
    assert target.url == url.strip()
    assert "tok" not in repr(target) and "XXXX" not in repr(target)


@pytest.mark.parametrize("url", BAD)
def test_refuses_everything_else_as_unsupported_host(url):
    with pytest.raises(ap.PluginError) as caught:
        worker.validate_url(url)
    assert caught.value.code == "unsupported_host"
    assert set(caught.value.message) == {"ja", "en"}


def test_the_refusal_does_not_quote_the_url():
    url = f"https://example.com/api/webhooks/1/{TOKEN}"
    with pytest.raises(ap.PluginError) as caught:
        worker.validate_url(url)
    texts = [*caught.value.message.values(), *caught.value.hint.values()]
    assert all(TOKEN not in text and "example.com" not in text for text in texts)


def test_missing_secret_is_missing_url(make_request):
    request = make_request("post_match", None)
    with pytest.raises(ap.PluginError) as caught:
        worker.webhook_target(request)
    assert caught.value.code == "missing_url"
