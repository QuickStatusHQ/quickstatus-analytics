"""The two signs of a script behind an ordinary user agent. A match is logged; the visit still counts."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quickstatus_collector import Collector, create_app
from quickstatus_collector.bot_rules import HOSTING_ASNS
from quickstatus_collector.events import is_bot

REPO = Path(__file__).resolve().parents[2]
HEADERS = json.loads(Path(__file__).with_name("browser-headers.json").read_text())
APPS = json.loads((REPO / "data" / "user-agent-fixtures.json").read_text())["people"]
CHROME = next(b["headers"] for b in HEADERS["people"] if b["name"] == "Chrome 159, Linux")
UA_ONLY = {"user-agent": CHROME["user-agent"]}
SITE, IP = "k3x9mpq2wa", "198.51.100.7"
AMAZON, HOME = 16509, 7922


@pytest.fixture
def rules_for(caplog):
    """Send one page view; the names of the rules it matched. It has to be counted either way."""
    caplog.set_level(logging.INFO, logger="quickstatus_collector")

    async def salt(_now):
        return b"z" * 32

    async def send(_batch):
        pass

    def visit(headers: dict[str, str], *, asn: int | None = HOME, forwarded: str = IP) -> list[str]:
        caplog.clear()
        collector = Collector(salt=salt, send=send, asn=lambda ip: asn if ip == IP else None)
        body = json.dumps({"s": SITE, "u": "https://example.com/", "w": 1440})
        response = TestClient(create_app(collector)).post("/e", content=body, headers={"x-forwarded-for": forwarded, **headers})
        assert response.status_code == 202
        (event,) = collector.buffer.items
        assert event["vid"] and "bot" not in event
        lines = [r.getMessage() for r in caplog.records if r.name == "quickstatus_collector"]
        names = [line.split()[2].rstrip(":") for line in lines]
        assert lines == [f"bot rule {name}: site {SITE}, ts {event['ts']}" for name in names]
        return names

    return visit


@pytest.mark.parametrize("browser", HEADERS["people"], ids=lambda b: b["name"])
def test_peoples_browsers_match_no_rule(rules_for, browser):
    assert rules_for(browser["headers"]) == []


@pytest.mark.parametrize("browser", HEADERS["scripts"], ids=lambda b: b["name"])
def test_a_changed_user_agent_is_noticed(rules_for, browser):
    assert rules_for(browser["headers"]) == [browser["rule"]]


def test_an_address_of_a_hosting_company_is_noticed(rules_for):
    assert rules_for(CHROME, asn=AMAZON) == ["hosting-network"]
    assert rules_for(CHROME, asn=None) == []
    assert rules_for(UA_ONLY, asn=AMAZON) == ["missing-headers", "hosting-network"]


def test_behind_a_proxy_missing_headers_say_nothing(rules_for):
    """Some proxies drop headers they don't know. The address is still the visitor's."""
    proxied = {"x-qs-proxy": "1"}
    assert rules_for({**UA_ONLY, **proxied}, forwarded=f"{IP}, 203.0.113.9") == []
    assert rules_for({**CHROME, **proxied}, forwarded=f"{IP}, 203.0.113.9", asn=AMAZON) == ["hosting-network"]
    assert rules_for({**HEADERS["scripts"][0]["headers"], **proxied}, forwarded=f"{IP}, 203.0.113.9") == ["contradicting-headers"]


def test_missing_headers_only_count_for_plain_chrome_and_edge(rules_for):
    """Apps and other browsers built on Chromium may leave the headers out, and so does Chrome before 90."""
    judged = {name for name, agent in APPS.items() if not is_bot(agent) and rules_for({"user-agent": agent})}
    assert judged == {"Chrome, macOS", "Chrome, Windows", "Chrome, ChromeOS", "Edge"}
    plain = UA_ONLY["user-agent"]
    assert rules_for({"user-agent": plain.replace("Chrome/159", "Chrome/88")}) == []
    assert rules_for({"user-agent": plain.replace("X11; Linux x86_64", "Linux; Android 10; K")}) == []  # a tablet


def test_networks_that_people_browse_through_are_not_on_the_list():
    private_relay = {13335, 20940, 36183, 54113}  # https://mask-api.icloud.com/egress-ip-ranges.csv
    assert not HOSTING_ASNS & private_relay
