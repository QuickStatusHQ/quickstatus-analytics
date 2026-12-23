"""Which bot or AI agent a user agent names, from agents.json (built by tools/build_agents.py).

A name comes from the user agent alone, so it is a claim, not proof. People browsing inside
desktop apps (Claude, ChatGPT, Slack) are people: their user agent can't tell them from an agent.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple

_DATA = json.loads(Path(__file__).with_name("agents.json").read_text(encoding="utf-8"))

KINDS = ("ai_agent", "ai_search", "ai_crawler", "search_crawler", "other_bot")


class Agent(NamedTuple):
    id: str
    kind: str


# A bot that no list names.
UNNAMED = Agent("", "other_bot")

# The longest match wins: claude-searchbot, not a shorter name inside it.
_NAMED = sorted(
    ((row["match"], Agent(row["id"], row["kind"])) for row in _DATA["agents"]),
    key=lambda pair: -len(pair[0]))
_GENERIC = re.compile("|".join(f"(?:{pattern})" for pattern in _DATA["generic"]), re.IGNORECASE | re.ASCII)


def _names(token: str, text: str) -> bool:
    """The token starts a word of the text, or the whole text when it begins with ^."""
    if token[0] == "^":
        return text.startswith(token[1:])
    at = text.find(token)
    while at >= 0:
        if at == 0 or not (token[0].isalnum() and text[at - 1].isalnum()):
            return True
        at = text.find(token, at + 1)
    return False


def classify(user_agent: str | None) -> Agent | None:
    """The agent, UNNAMED for a bot we can't name, or None for a person."""
    ua = (user_agent or "").strip()
    lowered = ua.lower()
    for token, agent in _NAMED:
        if _names(token, lowered):
            return agent
    if len(ua) < 20 or not ua.startswith("Mozilla/") or _GENERIC.search(ua):
        return UNNAMED
    return None
