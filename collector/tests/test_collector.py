"""The collector does what PRIVACY.md says: the visitor id matches the published formula and
test vectors, and nothing that leaves the collector (queue messages, logs) holds the IP address
or user agent.

    cd collector && pip install -e '.[test]' && pytest
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import socket
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from quickstatus_collector import Collector, DailySalt, create_app, parse_beacon, visitor_id
from quickstatus_collector.app import IP_LIMIT, PROXY_EDGE_LIMIT, PROXY_IP_LIMIT, IpLimiter, chunks, limit_key
from quickstatus_collector.events import enrich, is_bot, split_url
from quickstatus_collector.sources import SOURCES, source_for

REPO = Path(__file__).resolve().parents[2]
VECTORS = json.loads((REPO / "data" / "visitor-id-vectors.json").read_text())["vectors"]
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
IP = "198.51.100.7"


AGENT_HEADERS = {"X-QS-Site": "k3x9mpq2wa", "X-QS-Key": "a-site-key", "X-Forwarded-For": "203.0.113.9"}


def agent_hit(user_agent="Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ChatGPT-User/1.0; +https://openai.com/bot)",
              url="https://www.example.com/docs?token=secret#part", **extra) -> dict:
    return {"url": url, "user_agent": user_agent, "ip": IP, **extra}


def from_spec(salt: bytes, site: str, ip: str, user_agent: str) -> bytes:
    """PRIVACY.md, written out independently of the package."""
    data = b""
    for part in (salt, site.encode("utf-8"), ip.encode("utf-8"), user_agent.encode("utf-8")):
        data += len(part).to_bytes(4, "big") + part
    return hashlib.sha256(data).digest()[:16]


@pytest.mark.parametrize("v", VECTORS, ids=lambda v: v["note"])
def test_visitor_id_vectors(v):
    salt = bytes.fromhex(v["salt_hex"])
    assert visitor_id(salt, v["site"], v["ip"], v["user_agent"]).hex() == v["visitor_id_hex"]
    assert from_spec(salt, v["site"], v["ip"], v["user_agent"]).hex() == v["visitor_id_hex"]


def test_privacy_md_lists_the_same_vectors():
    text = (REPO / "PRIVACY.md").read_text()
    for v in VECTORS[:2]:
        assert f"`{v['ip']}` | `{v['visitor_id_hex']}`" in text


@pytest.mark.parametrize("path", sorted((REPO / "schema" / "examples").glob("*.json")), ids=lambda p: p.name)
def test_the_collector_accepts_every_schema_example(path):
    parse_beacon(json.loads(path.read_text()))


def test_schema_fields_are_the_ones_the_collector_reads():
    schema = json.loads((REPO / "schema" / "event.v1.json").read_text())
    assert set(schema["properties"]) == {"s", "n", "u", "r", "w", "e", "d", "v", "c"}
    assert schema["required"] == ["s", "n", "u"]


def test_sources_json_is_the_published_list():
    package = json.loads((REPO / "collector" / "quickstatus_collector" / "sources.json").read_text())
    assert package == json.loads((REPO / "data" / "sources.json").read_text())
    assert source_for("news.google.com") == "Google" and source_for("chatgpt.com") == "ChatGPT"
    assert SOURCES["claude.ai"] == ("Claude", True)


@pytest.mark.parametrize(("utm_source", "referrer", "source"), [
    ("chatgpt.com", None, "ChatGPT"),
    ("WWW.ChatGPT.com", None, "ChatGPT"),
    ("chatgpt.com", "https://example.com/", "ChatGPT"),  # a link within the site is no referrer
    ("chatgpt.com", "https://www.google.com/", "Google"),
    ("google.com", None, None),
    ("twitter", None, None),
])
def test_an_ai_utm_source_names_the_source_when_there_is_no_referrer(utm_source, referrer, source):
    beacon = parse_beacon({"s": "k3x9mpq2wa", "u": f"https://example.com/?utm_source={utm_source}", "r": referrer})
    item = enrich(beacon, ip=IP, user_agent=UA, salt=b"x" * 32, ts_ms=0)
    assert item.get("source") == source
    assert item["utm"] == {"source": utm_source}


@pytest.mark.parametrize("query", ["ref=chatgpt.com", "source=chatgpt.com"])
def test_ref_and_source_name_an_ai_assistant_like_utm_source(query):
    beacon = parse_beacon({"s": "k3x9mpq2wa", "u": f"https://example.com/?{query}"})
    assert enrich(beacon, ip=IP, user_agent=UA, salt=b"x" * 32, ts_ms=0)["source"] == "ChatGPT"


@pytest.mark.parametrize("path", sorted((REPO / "schema" / "examples").glob("*.json")), ids=lambda p: p.name)
def test_accepts_every_schema_example(path):
    parse_beacon(json.loads(path.read_text()))


def test_queue_message_holds_no_ip_or_user_agent():
    beacon = parse_beacon({"s": "k3x9mpq2wa", "u": "https://example.com/pricing?utm_source=x&email=a@b.c", "w": 1440})
    item = enrich(beacon, ip=IP, user_agent=UA, salt=b"s" * 32, ts_ms=1, geo=("DE", "Berlin", "Berlin"))
    text = json.dumps(item)
    assert IP not in text and "Mozilla" not in text and "a@b.c" not in text
    assert set(item) <= {"site", "ts", "vid", "name", "host", "path", "ref", "source", "utm", "country", "region",
                         "city", "device", "os", "browser", "engaged_ms", "scroll", "value", "currency"}
    assert is_bot("curl/8.0") and not is_bot(UA)


async def test_daily_salt_shared_then_local_fallback():
    calls: list[date] = []

    async def load(day):
        calls.append(day)
        return b"d" * 32

    salt = DailySalt(load)
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert await salt.get(now) == b"d" * 32 and await salt.get(now) == b"d" * 32 and calls == [date(2026, 1, 1)]

    async def down(_day):
        raise OSError("store unreachable")

    fallback = DailySalt(down)
    local = await fallback.get(now)
    assert len(local) == 32 and local != b"d" * 32 and await fallback.get(now) == local


@pytest.fixture
def collector(monkeypatch):
    # Limit tests count requests in one window; a slow runner must not let early hits expire.
    monkeypatch.setattr("quickstatus_collector.app.IP_WINDOW_SECONDS", 3600.0)
    sent: list[list[dict]] = []

    async def salt(_now):
        return b"z" * 32

    async def send(batch):
        sent.append(batch)

    c = Collector(salt=salt, send=send)
    c.sent = sent  # type: ignore[attr-defined]
    return c


def test_collect_buffers_an_enriched_event_and_limits_per_ip(collector):
    with TestClient(create_app(collector)) as client:
        body = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
        assert client.post("/e", content=body, headers={"user-agent": UA, "x-forwarded-for": IP}).status_code == 202
        (item,) = collector.buffer.items
        assert item["vid"] == visitor_id(b"z" * 32, "k3x9mpq2wa", IP, UA).hex()
        assert client.post("/e", content=body, headers={"user-agent": "curl/8"}).status_code == 202
        assert collector.buffer.items[-1]["bot"] == 1
        codes = [client.post("/e", content=body, headers={"user-agent": UA, "x-forwarded-for": "192.0.2.1"}).status_code
                 for _ in range(IP_LIMIT + 1)]
        assert codes[-1] == 429 and codes[0] == 202
        assert client.post("/e", content=b"x" * 5000).status_code == 413


async def test_flush_keeps_events_when_the_queue_fails(collector):
    for i in range(3):
        collector.buffer.add({"site": "k3x9mpq2wa", "n": i})

    async def boom(_batch):
        raise RuntimeError("queue down")

    good = collector.send
    collector.send = boom
    assert await collector.flush_once() == 0 and len(collector.buffer.items) == 3
    collector.send = good
    assert await collector.flush_once() == 3 and not collector.buffer.items
    assert all(len(json.dumps(c)) <= 200 for c in chunks([{"a": "x" * 50}] * 10, 200))


async def test_no_log_line_holds_the_client_ip(collector, caplog):
    """A real uvicorn server with its access log on, as a careless deploy would start it. The visit
    matches two bot rules, which are logged."""
    collector.asn = lambda _ip: 16509
    access = logging.getLogger("uvicorn.access")
    access.disabled = False
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(collector), host="127.0.0.1", port=port, access_log=True, log_level="debug"))
    task = asyncio.create_task(server.serve())
    access.addHandler(caplog.handler)  # uvicorn's access logger doesn't propagate to root
    try:
        while not server.started:
            await asyncio.sleep(0.02)
        caplog.set_level(logging.DEBUG)
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"http://127.0.0.1:{port}/e",
                content=json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/"}),
                headers={"user-agent": UA, "x-forwarded-for": IP},
            )
            agents = await client.post(
                f"http://127.0.0.1:{port}/a", json=[agent_hit(signature="sig1=:c2VjcmV0:")], headers=AGENT_HEADERS)
        assert response.status_code == agents.status_code == 202
        server_side = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
        logged = "\n".join(f"{r.name} {r.getMessage()} {r.args}" for r in server_side)
        assert IP not in logged and "Mozilla" not in logged, logged
        assert logged.count("bot rule") == 2 and "16509" not in logged, logged
        await collector.flush_once()
        for kept in (logged, json.dumps(collector.sent)):
            assert not any(text in kept for text in (IP, "Mozilla", "c2VjcmV0", AGENT_HEADERS["X-QS-Key"]))
        assert len(collector.sent[0]) == 2
    finally:
        access.removeHandler(caplog.handler)
        server.should_exit = True
        await task


def test_spoofed_proxy_header_and_bots_stay_under_the_limits(collector):
    body = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        # A client inventing a visitor per request through X-QS-Proxy is capped by its own address.
        codes = [client.post("/e", content=body, headers={
            "user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": f"10.0.{i // 250}.{i % 250}, 203.0.113.9"}).status_code
            for i in range(PROXY_IP_LIMIT + 1)]
        assert codes.count(202) == PROXY_IP_LIMIT and codes[-1] == 429
        # Keyed by site too: another site behind the same (possibly shared) proxy address is unaffected.
        other = json.dumps({"s": "othersite01", "u": "https://other.example/", "w": 1440})
        assert client.post("/e", content=other, headers={
            "user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": "10.9.9.9, 203.0.113.9"}).status_code == 202
        bots = [client.post("/e", content=body, headers={"user-agent": "curl/8.5", "x-forwarded-for": "203.0.113.10"}).status_code
                for _ in range(IP_LIMIT + 1)]
        assert bots[-1] == 429


def test_get_on_e_lists_post_in_allow(collector):
    with TestClient(create_app(collector)) as client:
        response = client.get("/e")
        assert response.status_code == 405
        assert set(response.headers["allow"].replace(" ", "").split(",")) == {"POST", "OPTIONS"}
        assert client.options("/e").status_code == 204


def test_hash_routes_keep_their_route_and_engage_needs_e():
    assert split_url("https://www.example.com/#/settings")[1] == "/#/settings"
    assert split_url("https://www.example.com/#!/settings")[1] == "/#!/settings"
    assert split_url("https://www.example.com/docs?x=1")[1] == "/docs"
    # The route's query is never stored, but its UTM tags count; other fragments are dropped.
    assert split_url("https://www.example.com/#/reset?token=SECRET&utm_source=x") == (
        "www.example.com", "/#/reset", {"source": "x"})
    assert split_url("https://www.example.com/#access_token=ya29.SECRET&token_type=Bearer")[1] == "/"
    assert split_url("https://www.example.com/pricing#faq")[1] == "/pricing"
    assert split_url("https://www.example.com/#/callback#access_token=SECRET")[1] == "/#/callback"
    with pytest.raises(ValueError):
        parse_beacon({"s": "k3x9mpq2wa", "n": "engage", "u": "https://example.com/"})


def test_lookalike_google_hosts_and_cubot_phones():
    for host in ("google.com", "google.de", "www.google.co.uk", "news.google.fr", "google.com.au"):
        assert source_for(host) == "Google", host
    for host in ("google.attacker.example", "google.com.attacker", "google.xyz", "google.top", "google.icu"):
        assert source_for(host) == host, host
    cubot = "Mozilla/5.0 (Linux; Android 12; CUBOT X30) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/23.0 Chrome/115.0 Mobile Safari/537.36"
    assert not is_bot(cubot)
    assert is_bot("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)")


def test_random_site_ids_through_a_spoofed_proxy_hit_the_address_ceiling(collector):
    with TestClient(create_app(collector)) as client:
        codes = []
        for i in range(PROXY_EDGE_LIMIT + 1):
            body = json.dumps({"s": f"site{i:06d}", "u": "https://example.com/", "w": 1440})
            codes.append(client.post("/e", content=body, headers={
                "user-agent": UA, "x-qs-proxy": "1",
                "x-forwarded-for": f"10.{i // 62500}.{i // 250 % 250}.{i % 250}, 203.0.113.50"}).status_code)
        assert codes.count(202) == PROXY_EDGE_LIMIT and codes[-1] == 429


def test_a_site_over_its_proxy_limit_does_not_block_other_sites(collector):
    """Denied requests aren't recorded, so one site going over 600 doesn't use up the shared
    per-address ceiling, and rejected spoofed IPs leave no limiter entries."""
    proxy = "192.0.2.50"

    def post(client, site, i):
        body = json.dumps({"s": site, "u": "https://example.com/", "w": 1440})
        return client.post("/e", content=body, headers={
            "user-agent": UA, "x-qs-proxy": "1",
            "x-forwarded-for": f"10.{i // 62500}.{i // 250 % 250}.{i % 250}, {proxy}"}).status_code

    with TestClient(create_app(collector)) as client:
        codes = [post(client, "busysite01", i) for i in range(PROXY_IP_LIMIT + 400)]
        assert codes.count(202) == PROXY_IP_LIMIT
        assert len(collector.edge_limiter.hits[proxy]) == PROXY_IP_LIMIT
        assert len(collector.limiter.hits) == PROXY_IP_LIMIT
        assert post(client, "othersite01", 99_999) == 202


@pytest.mark.parametrize("body", [
    {"n": "a\u0000b"}, {"n": "\ud800"}, {"u": "https://example.com/p\u0000q"}, {"u": "https://example.com/\x1b[2J"},
])
def test_control_characters_and_lone_surrogates_never_reach_the_queue(body):
    """A database can't store them, so one such event would fail the batch it is written with."""
    with pytest.raises(ValueError):
        parse_beacon({"s": "k3x9mpq2wa", "u": "https://example.com/", **body})


def test_percent_encoded_control_characters_are_removed_from_utm_tags():
    assert split_url("https://example.com/?utm_source=news%00letter&utm_medium=%00")[2] == {"source": "newsletter"}
    beacon = parse_beacon({"s": "k3x9mpq2wa", "u": "https://example.com/", "r": "https://a.example/\u0000"})
    assert beacon.referrer is None


def test_deeply_nested_json_is_a_400(collector):
    with TestClient(create_app(collector)) as client:
        assert client.post("/e", content="[" * 4000, headers={"user-agent": UA, "x-forwarded-for": IP}).status_code == 400


def test_forwarded_entries_must_be_ip_addresses(collector):
    body = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        for forwarded in ("A" * 6000 + ", 203.0.113.9", "fe80::1%" + "x" * 500 + ", 203.0.113.9", "10.0.0.1, not-an-ip"):
            response = client.post("/e", content=body, headers={"user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": forwarded})
            assert response.status_code == 400, forwarded[:40]
        assert not collector.limiter.hits and not collector.buffer.items
        # Without the proxy flag only the load balancer's entry is read, so "unknown" before it is fine.
        assert client.post("/e", content=body, headers={"user-agent": UA, "x-forwarded-for": "unknown, 203.0.113.9"}).status_code == 202


def test_a_spoofed_proxy_cannot_use_up_another_ips_limit(collector):
    body = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        for _ in range(IP_LIMIT + 5):
            client.post("/e", content=body, headers={"user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": f"{IP}, 203.0.113.9"})
        assert client.post("/e", content=body, headers={"user-agent": UA, "x-forwarded-for": IP}).status_code == 202


def test_ipv6_is_limited_by_its_64(collector):
    assert limit_key("2001:db8:1:2:aaaa::1") == limit_key("2001:db8:1:2::ffff") == "2001:db8:1:2::/64"
    assert limit_key("203.0.113.9") == "203.0.113.9" and limit_key("::ffff:203.0.113.9") != limit_key("::ffff:203.0.113.10")
    body = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        codes = [client.post("/e", content=body, headers={"user-agent": UA, "x-forwarded-for": f"2001:db8:1:2::{i:x}"}).status_code
                 for i in range(1, IP_LIMIT + 2)]
        assert codes.count(202) == IP_LIMIT and codes[-1] == 429


def test_a_full_limiter_is_swept_once_a_second_not_on_every_request(monkeypatch):
    limiter = IpLimiter()
    monkeypatch.setattr(IpLimiter, "MAX_KEYS", 10)
    for i in range(50):
        assert limiter.allow(f"192.0.2.{i}")
    before = limiter.hits
    assert limiter.allow("198.51.100.1") and limiter.hits is before  # no rebuild within the second


async def test_a_hung_queue_gets_one_flush_with_a_deadline(collector, monkeypatch):
    monkeypatch.setattr("quickstatus_collector.app.SEND_SECONDS", 0.05)
    calls = 0

    async def hang(_batch):
        nonlocal calls
        calls += 1
        await asyncio.sleep(3600)

    collector.send = hang
    collector.buffer.add({"site": "k3x9mpq2wa"})
    results = await asyncio.gather(collector.flush_once(), collector.flush_once())
    assert results == [0, 0] and calls == 2 and len(collector.buffer.items) == 1


async def test_daily_salt_is_read_once_under_concurrency_and_gives_up_on_a_slow_store(monkeypatch):
    calls = 0

    async def slow(_day):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return b"d" * 32

    salt = DailySalt(slow)
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert set(await asyncio.gather(*(salt.get(now) for _ in range(20)))) == {b"d" * 32} and calls == 1

    monkeypatch.setattr("quickstatus_collector.app.SALT_LOAD_SECONDS", 0.05)

    async def hang(_day):
        await asyncio.sleep(3600)

    stuck = DailySalt(hang)
    assert len(await stuck.get(now)) == 32


async def test_a_salt_read_that_finishes_after_midnight_is_not_used_for_the_new_day():
    """Visitor ids must not link across days, even when midnight UTC falls during a slow read."""
    release = asyncio.Event()

    async def load(day):
        if day == date(2026, 1, 1):
            await release.wait()
        return day.isoformat().encode().ljust(32, b"-")

    salt = DailySalt(load)
    before = datetime(2026, 1, 1, 23, 59, 59, tzinfo=UTC)
    after = datetime(2026, 1, 2, 0, 0, 1, tzinfo=UTC)
    slow = asyncio.create_task(salt.get(before))
    await asyncio.sleep(0)
    new_day = asyncio.create_task(salt.get(after))
    await asyncio.sleep(0)
    release.set()
    await slow
    assert await new_day == b"2026-01-02".ljust(32, b"-")
    assert await salt.get(after) == b"2026-01-02".ljust(32, b"-")


@pytest.mark.parametrize("name", ["nginx.conf", "Caddyfile"])
def test_proxy_recipes_drop_cookies_on_both_routes(name):
    """The script route too: a session cookie has no business at quickstatus.dev."""
    text = (REPO / "examples" / name).read_text()
    assert text.lower().count("cookie") >= 2 and text.lower().count("authorization") >= 2


# --- POST /a: agent hits from an edge recipe --------------------------------------------------


def test_an_agent_hit_becomes_a_message_with_its_name_and_page_only(collector):
    with TestClient(create_app(collector)) as client:
        assert client.post("/a", json=[agent_hit(signature="s", future_field=1)], headers=AGENT_HEADERS).status_code == 202
        (item,) = collector.buffer.items
    assert isinstance(item.pop("ts"), int)
    assert item == {
        "site": "k3x9mpq2wa", "host": "www.example.com", "path": "/docs", "agent": "chatgpt-user", "bucket": "ai_agent",
        "confidence": "likely", "key": hashlib.sha256(b"a-site-key").hexdigest(),
    }


def test_agent_hits_drop_people_and_keep_bots_no_list_names(collector):
    hits = [agent_hit(UA), agent_hit("Mozilla/5.0 (compatible; NewThing-Bot/1.0; +https://example.com)")]
    with TestClient(create_app(collector)) as client:
        assert client.post("/a", json=[agent_hit(UA)], headers=AGENT_HEADERS).status_code == 202
        assert client.post("/a", json=[], headers=AGENT_HEADERS).status_code == 202
        assert not collector.buffer.items
        assert client.post("/a", json=hits, headers=AGENT_HEADERS).status_code == 202
        (item,) = collector.buffer.items
    assert (item["agent"], item["bucket"]) == ("", "other_bot")


@pytest.mark.parametrize(("status", "body", "headers"), [
    (401, [agent_hit()], {"X-QS-Key": ""}),
    (401, [agent_hit()], {"X-QS-Key": "  "}),
    (400, [agent_hit()], {"X-QS-Site": "NOT A SITE"}),
    (400, agent_hit(), {}),
    (400, ["x"], {}),
    (400, [agent_hit(), {"url": "https://example.com/"}], {}),
    (400, [agent_hit(url="ftp://example.com/")], {}),
    (400, [agent_hit(url="https://[bad/")], {}),
    (400, [agent_hit(url="https://example.com/\x00")], {}),
    (400, [agent_hit(url=f"https://{'a' * 254}/")], {}),
    (400, [agent_hit(ip=["203.0.113.7"])], {}),
    (400, [agent_hit(signature=5)], {}),
    (413, [agent_hit()] * 51, {}),
    (413, [agent_hit("x" * 200_000)], {}),
])
def test_a_refused_agent_request_queues_nothing(collector, status, body, headers):
    with TestClient(create_app(collector)) as client:
        assert client.post("/a", json=body, headers={**AGENT_HEADERS, **headers}).status_code == status
        for broken in ("", "{", "[" * 4000):
            assert client.post("/a", content=broken, headers=AGENT_HEADERS).status_code == 400
        assert not collector.buffer.items


def test_agent_hits_are_limited_by_hits_and_never_use_up_the_page_view_limits(collector):
    beacon = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        def post(site="k3x9mpq2wa", hits=50):
            return client.post("/a", json=[agent_hit()] * hits, headers={**AGENT_HEADERS, "X-QS-Site": site}).status_code

        assert [post() for _ in range(PROXY_IP_LIMIT // 50)] == [202] * (PROXY_IP_LIMIT // 50)
        assert post(hits=1) == 429 and post(site="othersite01") == 202
        assert client.post("/e", content=beacon, headers={
            "user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": f"{IP}, 203.0.113.9"}).status_code == 202


def test_one_sender_has_a_ceiling_across_made_up_sites(collector):
    beacon = json.dumps({"s": "k3x9mpq2wa", "u": "https://example.com/", "w": 1440})
    with TestClient(create_app(collector)) as client:
        def post(site, sender="203.0.113.9"):
            headers = {**AGENT_HEADERS, "X-QS-Site": site, "X-Forwarded-For": sender}
            return client.post("/a", json=[agent_hit()] * 50, headers=headers).status_code

        requests = PROXY_EDGE_LIMIT // 50
        assert [post(f"madeupsite{i}") for i in range(requests)] == [202] * requests
        assert post("onemoresite") == 429 and post("onemoresite", sender="203.0.113.10") == 202
        assert client.post("/e", content=beacon, headers={
            "user-agent": UA, "x-qs-proxy": "1", "x-forwarded-for": f"{IP}, 203.0.113.9"}).status_code == 202


async def test_a_huge_hostname_cannot_block_the_page_views_behind_it(collector):
    delivered: list[dict] = []

    async def queue_with_a_size_cap(batch):
        if len(json.dumps(batch)) > collector.max_message_bytes:
            raise ValueError("message too large")
        delivered.extend(batch)

    collector.send = queue_with_a_size_cap
    transport = httpx.ASGITransport(app=create_app(collector))
    async with httpx.AsyncClient(transport=transport, base_url="http://collector") as client:
        body = json.dumps([agent_hit(url=f"https://{'é' * 60_000}.com/")], ensure_ascii=False).encode()
        await client.post("/a", content=body, headers=AGENT_HEADERS)
        await client.post("/e", json={"s": "k3x9mpq2wa", "u": "https://example.com/"}, headers={"user-agent": UA, "x-forwarded-for": IP})
    await collector.flush_once()
    assert [item["name"] for item in delivered] == ["pageview"]


@pytest.mark.parametrize("extra", [{"ip": None, "signature": None}, {"ip": "203.0.113.7", "signature_agent": "https://a.example"}])
def test_optional_hit_fields_may_be_text_or_null(collector, extra):
    with TestClient(create_app(collector)) as client:
        assert client.post("/a", json=[agent_hit(**extra)], headers=AGENT_HEADERS).status_code == 202


def test_pages_cannot_call_the_agent_route(collector):
    """The key must stay on a server, so a browser gets no CORS permission."""
    with TestClient(create_app(collector)) as client:
        response = client.post("/a", json=[agent_hit()], headers={**AGENT_HEADERS, "Origin": "https://example.com"})
        assert "access-control-allow-origin" not in response.headers
        assert client.options("/a").status_code == 405


def test_the_prefilter_is_served_with_a_one_day_cache(collector):
    with TestClient(create_app(collector)) as client:
        response = client.get("/a/prefilter.json")
    assert response.json() == json.loads((REPO / "data" / "agents-prefilter.json").read_text())
    assert response.headers["cache-control"] == "public, max-age=86400"
