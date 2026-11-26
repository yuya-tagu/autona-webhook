import json

import worker
from conftest import ROOT, fixture_path


def golden():
    with open(fixture_path("match_record.json"), encoding="utf-8") as file:
        return json.load(file)


def test_version_matches_the_manifest():
    with open(f"{ROOT}/plugin.json", encoding="utf-8") as file:
        assert json.load(file)["version"] == worker.VERSION


def test_short_line_from_the_golden_record():
    assert worker.match_lines(golden(), "short") == ["Winners Semi-Final PlayerA 3-1 PlayerB"]


def test_games_lists_each_counted_game_in_the_locale():
    record = golden()
    ja = worker.match_lines(record, "games", "ja")
    assert ja == ["Winners Semi-Final PlayerA 3-1 PlayerB",
                  "1 戦目: fighter_1 vs fighter_2", "2 戦目: fighter_1 vs fighter_2",
                  "3 戦目: fighter_1 vs fighter_3", "4 戦目: fighter_1 vs fighter_3"]
    en = worker.match_lines(record, "games", "en")
    assert en[1] == "Game 1: fighter_1 vs fighter_2"
    assert len(en) == 1 + len(record["games"])


def test_missing_parts_do_not_break_the_line():
    assert worker.match_lines({"p1": "A", "p2": "B", "score": [2, 0], "round": ""}) == ["A 2-0 B"]
    assert worker.match_lines({}) == ["? ?-? ?"]
    assert worker.match_lines({"p1": 5, "score": [True, 1]}) == ["? ?-? ?"]
    assert worker.match_lines({"p1": "A", "p2": "B", "score": [1, 0],
                               "games": [{"c1": "", "c2": None}, "junk"]}, "games", "en") \
        == ["A 1-0 B", "Game 1: ? vs ?"]


def test_discord_escapes_markdown_and_defuses_mentions_from_the_record():
    record = dict(golden(), p1="@everyone", p2="**Bold**", round="[link](https://x)")
    line, = worker.match_lines(record, "short", quote=worker.quote_for("discord"))
    assert "@​everyone" in line and "@everyone" not in line
    assert "\\*\\*Bold\\*\\*" in line
    assert "\\[link\\](https://x)" in line
    games = worker.match_lines(golden(), "games", "en", worker.quote_for("discord"))
    assert games[1] == "Game 1: fighter\\_1 vs fighter\\_2"


def test_slack_escapes_control_sequences_from_the_record():
    record = dict(golden(), p1="<!channel>", p2="A & B")
    line, = worker.match_lines(record, "short", quote=worker.quote_for("slack"))
    assert line == "Winners Semi-Final &lt;!channel&gt; 3-1 A &amp; B"


def test_compose_pings_only_with_the_mention_setting():
    text, fields = worker.compose("discord", "hello", "none")
    assert text == "hello" and fields == {"content": "hello", "allowed_mentions": {"parse": []}}
    text, fields = worker.compose("discord", "hello", "here")
    assert text == "@here hello" and fields["allowed_mentions"] == {"parse": ["everyone"]}
    assert worker.compose("discord", "", "here")[0] == "@here"
    text, fields = worker.compose("slack", "hello", "here")
    assert fields == {"text": "<!here> hello"}
    assert worker.compose("slack", "hello", "none")[1] == {"text": "hello"}


def test_compose_keeps_discord_under_its_limit():
    text, fields = worker.compose("discord", "x" * 5000, "here")
    assert len(text) == worker.DISCORD_CONTENT_MAX and text.endswith("…")


def test_user_message_defuses_mass_mentions_but_keeps_markdown():
    assert worker.user_message("discord", " **TOP8** @everyone @Here ") == \
        "**TOP8** @​everyone @​Here"
    assert worker.user_message("slack", "<!channel> a&b") == "&lt;!channel&gt; a&amp;b"
    assert worker.user_message("discord", None) == ""
