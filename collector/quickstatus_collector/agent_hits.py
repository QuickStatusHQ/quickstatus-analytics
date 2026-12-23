"""`POST /a`: page requests by AI agents and bots, reported by a site's own server or CDN (an edge
recipe). Each becomes a queue message with the page and the agent's name. The IP address and user
agent of the request go no further than this module (PRIVACY.md, "AI agents and bots")."""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlsplit

from .agents import classify
from .events import UNSAFE_RE, BeaconError, split_url

HITS_MAX = 50
# Real ones are under 500 characters; the patterns run over every character.
USER_AGENT_MAX = 1000
# The DNS limit. A longer one could make a message the queue refuses.
HOST_MAX = 253
SIGNATURE_FIELDS = ("signature", "signature_input", "signature_agent")


def parse_hits(data: Any) -> list[dict[str, Any]]:
    """Validate a body: a list of {"url", "user_agent", "ip", "signature", "signature_input",
    "signature_agent"}. Unknown keys are ignored."""
    if not isinstance(data, list) or not all(isinstance(hit, dict) for hit in data):
        raise BeaconError("body must be a JSON list of objects")
    for hit in data:
        url = hit.get("url")
        if not isinstance(url, str) or UNSAFE_RE.search(url):
            raise BeaconError("url must be a URL")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise BeaconError("url must be an http(s) URL")
        if len(parts.hostname) > HOST_MAX:
            raise BeaconError(f"the hostname in url must be at most {HOST_MAX} characters")
        if not isinstance(hit.get("user_agent"), str):
            raise BeaconError("user_agent must be a string")
        for name in ("ip", *SIGNATURE_FIELDS):
            if not isinstance(hit.get(name), str | None):
                raise BeaconError(f"{name} must be a string or null")
    return data


def is_signed(hit: dict[str, Any]) -> bool:
    return any(hit.get(name) for name in SIGNATURE_FIELDS)


def message(hit: dict[str, Any], *, site: str, key: str, ts_ms: int) -> dict[str, Any] | None:
    """The queue message for one hit, or None for a person. The key is sent as its hash: this
    collector has no database, so the reader of the queue compares it with the site's key."""
    agent = classify(hit["user_agent"][:USER_AGENT_MAX])
    if agent is None:
        return None
    host, path, _ = split_url(hit["url"].split("#", 1)[0])
    return {
        "site": site,
        "ts": ts_ms,
        "host": host,
        "path": path,
        "agent": agent.id,
        "bucket": agent.kind,
        "confidence": "likely",
        "key": hashlib.sha256(key.encode()).hexdigest(),
    }
