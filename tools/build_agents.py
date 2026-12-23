"""Build the bot and AI agent lists from the upstream repos pinned in agents_pins.json.

    python tools/build_agents.py           write the files
    python tools/build_agents.py --check   fail if the committed files differ

Writes data/agents.json, data/agents-prefilter.json and data/licenses/, and the collector
package's copies. Upstream Python is parsed, never run. From ai.robots.txt only names are taken:
part of its data came from Known Agents, under terms its MIT license may not cover.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "collector" / "quickstatus_collector"
PINS: dict[str, str] = json.loads((ROOT / "tools" / "agents_pins.json").read_text())
MANUAL = json.loads((ROOT / "tools" / "agents_manual.json").read_text())

AI_ROBOTS, BOTSCENT, POSTHOG, ISBOT = (
    "ai-robots-txt/ai.robots.txt", "nalinbhardwaj/botscent", "PostHog/posthog", "omrilotan/isbot")
POSTHOG_BOTS = "products/web_analytics/backend/hogql_queries/bot_definitions.py"
LICENSES = {AI_ROBOTS: "LICENSE", BOTSCENT: "LICENSE", POSTHOG: "LICENSE", ISBOT: "LICENSE"}

# Upstream kind -> ours. PostHog's search_crawler is a catch-all (Turnitin, job boards, lead
# lists), so the real search engines are listed in agents_manual.json. An upstream kind that is in
# neither table fails the build. None: too broad to map (a "crawler" can be search or AI), so each
# name needs an entry in agents_manual.json.
POSTHOG_KINDS = {
    "ai_assistant": "ai_agent", "ai_search": "ai_search", "ai_crawler": "ai_crawler",
    "search_crawler": "other_bot", "seo_crawler": "other_bot", "social_crawler": "other_bot",
    "monitoring": "other_bot", "http_client": "other_bot", "headless_browser": "other_bot",
}
BOTSCENT_KINDS = {
    "computer-use-agent": "ai_agent", "client": "other_bot", "previewer": "other_bot",
    "automation": "other_bot", "fetcher": None, "crawler": None,
}
# Bots no list knows yet. "ignore" is removed from the user agent first (CUBOT is a phone brand).
GENERIC_TOKENS = ("bot", "crawl", "spider", "+http")
IGNORE = ("cubot",)


class BuildError(Exception):
    pass


def fetch(repo: str, path: str) -> str:
    url = f"https://raw.githubusercontent.com/{repo}/{PINS[repo]}/{path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode("utf-8")


def literal(pattern: str) -> str | None:
    """The plain text a PostHog regex key matches, or None when it is a real regex."""
    text = re.sub(r"\\([.() /-])", r"\1", pattern)
    escaped = re.sub(r"\\[.() /-]", "", pattern)
    return None if re.search(r"[\\\[\](){}^$|*+?]", escaped) else text


def posthog_names(source: str) -> list[tuple[str, str, str]]:
    """(match, kind, operator) from the BOT_DEFINITIONS literal."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "BOT_DEFINITIONS":
            rows = []
            for key, call in zip(node.value.keys, node.value.values, strict=True):
                _, kind, _, operator = (ast.literal_eval(arg) for arg in call.args[:4])
                if kind not in POSTHOG_KINDS:
                    raise BuildError(f"PostHog kind {kind!r} is not mapped")
                match = literal(ast.literal_eval(key))
                if match:
                    rows.append((match, POSTHOG_KINDS[kind], operator))
            return rows
    raise BuildError("BOT_DEFINITIONS not found")


def botscent_names(tokens: str, names: str) -> list[tuple[str, str | None, str | None]]:
    by_name = json.loads(names)["names"]
    rows = []
    for row in json.loads(tokens)["tokens"]:
        info = by_name[row["name"]]
        if info["kind"] not in BOTSCENT_KINDS:
            raise BuildError(f"botscent kind {info['kind']!r} is not mapped")
        match = row["token"] + ("/" if row.get("match") == "versioned" else "")
        rows.append((match, BOTSCENT_KINDS[info["kind"]], info.get("vendor")))
    return rows


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def build_agents(robots: str, tokens: str, names: str, posthog: str) -> list[dict]:
    manual = {name.lower(): entry for name, entry in MANUAL["kinds"].items()}
    skip = {name.lower().rstrip("/") for group in MANUAL["skip"].values() for name in group}
    rows = [(*row, POSTHOG) for row in posthog_names(posthog)]
    rows += [(*row, BOTSCENT) for row in botscent_names(tokens, names)]
    rows += [(name, None, None, AI_ROBOTS) for name in json.loads(robots)]
    rows += [(name, None, None, "manual") for name in MANUAL["add"]]
    agents: dict[str, dict] = {}
    unknown = []
    for match, kind, operator, source in rows:
        key = match.lower().rstrip("/")
        if key in skip or key in agents:
            continue
        fixed = manual.get(key)
        if fixed:
            kind, operator = fixed["kind"], fixed["operator"] or operator
        if kind is None:
            unknown.append(f"{match} ({source})")
            continue
        agents[key] = {
            "id": slug(key), "name": match.strip("/-"),
            "operator": None if operator == "Unknown" else operator, "kind": kind,
            "match": MANUAL["match"].get(key, match.lower()), "source": source,
        }
    if unknown:
        raise BuildError("no kind; add to agents_manual.json (kinds or skip): " + ", ".join(unknown))
    out = sorted(agents.values(), key=lambda agent: agent["id"])
    ids = [agent["id"] for agent in out]
    if len(set(ids)) != len(ids):
        raise BuildError(f"duplicate ids: {sorted({i for i in ids if ids.count(i) > 1})}")
    return out


def to_python(pattern: str) -> str:
    """An isbot (JavaScript) pattern for Python's re, which wants fixed-width look-behinds and
    no `\\d-.` inside a character class."""
    pattern = re.sub(
        r"\(\?<!([^()|]+(?:\|[^()|]+)+)\)",
        lambda m: "".join(f"(?<!{part})" for part in m.group(1).split("|")), pattern)
    pattern = pattern.replace(r"\d-.", r"\d\-.")
    try:
        re.compile(pattern, re.IGNORECASE | re.ASCII)
    except re.error as exc:
        raise BuildError(f"isbot pattern does not compile: {pattern!r}: {exc}") from exc
    return pattern


def build_prefilter(agents: list[dict]) -> dict:
    """Lowercase substrings for edge recipes; ^ means the user agent starts with it. A token that
    contains another one is left out."""
    tokens: list[str] = []
    for token in sorted({*GENERIC_TOKENS, *(agent["match"] for agent in agents)}, key=lambda t: (len(t), t)):
        if not any(shorter in token for shorter in tokens):
            tokens.append(token)
    return {"version": 1, "ignore": list(IGNORE), "tokens": sorted(tokens)}


def dump(data: object) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def build() -> dict[Path, str]:
    agents = build_agents(
        fetch(AI_ROBOTS, "robots.json"), fetch(BOTSCENT, "registry/tokens.json"),
        fetch(BOTSCENT, "registry/names.json"), fetch(POSTHOG, POSTHOG_BOTS))
    generic = [to_python(pattern) for pattern in json.loads(fetch(ISBOT, "src/patterns.json"))
               if pattern not in MANUAL["skip_generic"]] + MANUAL["add_generic"]
    files = {
        "agents.json": dump({"sources": PINS, "agents": agents, "generic": generic}),
        "agents-prefilter.json": dump(build_prefilter(agents)),
    }
    for repo, path in LICENSES.items():
        files[f"licenses/{repo.split('/')[1]}.LICENSE.txt"] = fetch(repo, path)
    return {folder / name: text for folder in (ROOT / "data", PACKAGE) for name, text in files.items()}


def main() -> int:
    try:
        files = build()
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if "--check" in sys.argv[1:]:
        stale = [str(path.relative_to(ROOT)) for path, text in files.items()
                 if not path.exists() or path.read_text(encoding="utf-8") != text]
        if stale:
            print("differs from the pinned sources: " + ", ".join(stale), file=sys.stderr)
        return 1 if stale else 0
    for path, text in files.items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
