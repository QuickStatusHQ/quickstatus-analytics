"""The bot and AI agent lists: every kind is ours, licenses travel with the data, and no browser
or app that people use is ever taken for a bot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quickstatus_collector.agents import KINDS, classify
from quickstatus_collector.events import BOT_RE, is_bot

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
PACKAGE = REPO / "collector" / "quickstatus_collector"
LISTS = json.loads((DATA / "agents.json").read_text())
PREFILTER = json.loads((DATA / "agents-prefilter.json").read_text())
FIXTURES = json.loads((DATA / "user-agent-fixtures.json").read_text())


def reported(user_agent: str) -> bool:
    """What an edge recipe does with the prefilter."""
    ua = user_agent.lower()
    for word in PREFILTER["ignore"]:
        ua = ua.replace(word, "")
    return any(ua.startswith(token[1:]) if token[0] == "^" else token in ua for token in PREFILTER["tokens"])


@pytest.mark.parametrize("name", FIXTURES["people"])
def test_people_are_never_bots(name):
    ua = FIXTURES["people"][name]
    assert classify(ua) is None
    assert not reported(ua)


@pytest.mark.parametrize("bot", FIXTURES["bots"], ids=lambda bot: bot["id"] or f"unnamed {bot['user_agent']}")
def test_bots_get_their_name_and_kind(bot):
    assert classify(bot["user_agent"]) == (bot["id"], bot["kind"])


@pytest.mark.parametrize("word", BOT_RE.pattern.replace(r"(?<!cu)bot\b", "bot").split("|"))
def test_every_bot_that_e_filters_today_is_still_a_bot(word):
    ua = f"{FIXTURES['people']['Chrome, macOS']} {word}"
    assert is_bot(ua)
    # The one difference: WhatsApp's in-app browser is a person, its link preview isn't.
    assert (classify(ua) is None) == (word == "whatsapp")


def test_every_listed_agent_is_recognised_and_passes_the_prefilter():
    for agent in LISTS["agents"]:
        match = agent["match"]
        ua = f"{match[1:]}/1.0" if match[0] == "^" else f"Mozilla/5.0 (compatible; {match}1.0)"
        assert classify(ua) is not None and reported(ua), agent["id"]


def test_entries_hold_only_the_documented_fields():
    for agent in LISTS["agents"]:
        assert set(agent) == {"id", "name", "operator", "kind", "match", "source"}
        assert agent["kind"] in KINDS
    assert {agent["kind"] for agent in LISTS["agents"]} == set(KINDS)


def test_only_names_come_from_ai_robots_txt():
    manual = {name.lower() for name in json.loads((REPO / "tools" / "agents_manual.json").read_text())["kinds"]}
    for agent in LISTS["agents"]:
        if agent["source"] == "ai-robots-txt/ai.robots.txt":
            name = agent["name"].lower()
            assert agent["match"].lstrip("^") == name and name in manual, agent["id"]


def test_every_source_has_its_license_and_the_package_ships_the_same_files():
    for repo in LISTS["sources"]:
        assert (DATA / "licenses" / f"{repo.split('/')[1]}.LICENSE.txt").stat().st_size > 500
    assert {agent["source"] for agent in LISTS["agents"]} <= {*LISTS["sources"], "manual"}
    for path in (DATA / "agents.json", DATA / "agents-prefilter.json", *(DATA / "licenses").iterdir()):
        assert (PACKAGE / path.relative_to(DATA)).read_bytes() == path.read_bytes(), path.name
