# What QuickStatus.dev does with analytics data

This is the exact processing behind QuickStatus.dev website analytics. The script that runs in
your visitors' browsers is in `src/qs.js`; every field it sends is in [PAYLOAD.md](PAYLOAD.md).
The collector that receives it, the only server code that sees an IP address or user agent, is
[`collector/`](collector/) (`events.py` for the processing, `app.py` for the request handling).

## Summary

- No cookies, no `localStorage` or `sessionStorage` ids, no fingerprinting (canvas, fonts,
  audio, hardware).
- The script stores one thing, and only in a browser that opens a page with `#qs-ignore` in its
  address: `qs_ignore` = `1` in `localStorage`, which stops counting that browser. `#qs-count` removes
  it. The value is the same for everyone, so it identifies nobody, and it is never sent.
- The visitor's IP address and user agent are used in memory by the collector to make a daily
  anonymous id, a country/region/city, and a browser, OS and device name, and to
  [recognise bots](#ai-agents-and-bots). They are then discarded. They are never written to the
  queue, the database or logs (the web server's access log is switched off, because it would print
  the client address).
- If the site owner reports AI agents and bots from their server or CDN, the same holds for the
  addresses and user agents of those requests: see [AI agents and bots](#ai-agents-and-bots).
- The anonymous id changes every day and can't be linked across days, because the salt that
  makes it is deleted after two days.
- The URL query is reduced in the browser to `utm_*`, `ref` and `source` before anything is
  sent, and the referrer to its origin. Paths are stored without the query and fragment. With
  `data-hash="true"` (hash routers), a `#/route` fragment is sent with its query filtered the
  same way and stored without that query; other fragments are never sent.

## The visitor id

```
visitor_id = first 16 bytes of SHA-256(
    len(salt) ‖ salt ‖ len(site) ‖ site ‖ len(ip) ‖ ip ‖ len(user_agent) ‖ user_agent
)
```

- `len(x)` is the byte length of `x` as a 4-byte big-endian integer (so fields can't run into
  each other).
- `salt` is 32 random bytes, one per UTC day, shared by every collector. It is deleted two days
  later. After that, nobody (including us) can recompute a visitor id from an IP and user agent,
  or tell that two days' ids belong to the same person.
- `site` is the site id from the script tag, so the same person gets different ids on
  different sites.
- `ip` is the client address as text; `user_agent` is the `User-Agent` header.

More cases, including IPv6 and another site, are in
[`data/visitor-id-vectors.json`](data/visitor-id-vectors.json), which the collector's tests run.

Test vectors (`salt` = bytes 0x00…0x1f, `site` = `k3x9mpq2wa`,
`user_agent` = `Mozilla/5.0 (X11; Linux x86_64) Firefox/132.0`):

| ip | visitor_id (hex) |
| --- | --- |
| `203.0.113.7` | `fc0f1012c053ff86d8b7edb9ab3c8ce5` |
| `203.0.113.8` | `55ce4476359220751b9d8bace0cfed64` |

If the collector can't read the shared salt (salt store unreachable at midnight), it uses a random
salt kept only in its own memory, and tries the shared one again every minute. Once it can read
it, it switches back, so a visitor seen before and after the switch is counted twice that day.
Visitors may be counted more than once; nothing is less private.

## Sessions

A session is one visitor id with no more than 30 minutes between events. Sessions are kept in
the ingester's memory and stored as: start and end time, entry and exit path, page count,
engaged time, and the referrer, UTM tags, country, device, browser and OS of the first event.
Sessions end at midnight UTC because the visitor id changes.

## What is stored per event

Site, time, visitor id, session id, event name, hostname, path, referrer host (not the full
referrer URL), source name (from the referrer host, or, when there is no referrer, from
`utm_source`, `ref` or `source` in the page URL if it names an AI assistant, such as
`chatgpt.com`), UTM tags, country, region, city,
device type, OS, browser, and for custom events a value and currency. See `schema/` and
PAYLOAD.md for the browser side.

## AI agents and bots

**From the script.** When a browser that runs our script has a user agent that looks automated
(crawlers, previews, HTTP libraries, headless browsers, uptime monitors), it is counted as a
number per site per day and nothing else is kept.

**From a script that drives an ordinary browser.** Its user agent looks like a person's, so the
filter above misses it. We are testing two signs. A visit that shows one is still counted like any
other:

- **Its headers don't fit its user agent.** Chrome and Edge send `Sec-CH-UA`, `Sec-CH-UA-Mobile` and
  `Sec-CH-UA-Platform` with every request. The collector checks that they are there, that they name
  the same operating system as the user agent, and that a browser calling itself Firefox or Safari
  doesn't send Chrome's.
- **Its IP address belongs to a company that rents servers.** The collector looks the address up in a
  file on its own disk and compares the network's number with the list in
  [`bot_rules.py`](collector/quickstatus_collector/bot_rules.py).

Both happen in memory. For a visit that shows a sign we log the sign's name, the site id and the time,
which lets us find the stored event and check that the signs don't catch people. We don't log the
IP address, its network, the user agent or the headers. The log is deleted after 14 days.

**From an edge recipe, if the site owner installs one.** Most agents never run a script, so the
site's own server or CDN can report their page requests to `POST /a`:

- It reports a request only when its user agent matches a public list of bot names and words
  ([`data/agents-prefilter.json`](data/agents-prefilter.json)). A request from an ordinary browser
  doesn't match and is not reported.
- For each reported request it sends the page URL without its query, the user agent, the IP address,
  and the `Signature`, `Signature-Input` and `Signature-Agent` headers if the agent sent them.
- The collector uses the user agent to find the agent's name in
  [`data/agents.json`](data/agents.json). If it turns out to be a person's browser or app, nothing
  is counted. The IP address and signatures are not used today; they are sent so that a later
  version can check that an agent is who it says it is.
- The IP address, user agent and signatures are then discarded. Like a visitor's, they are never
  written to the queue, the database or logs. We log how many requests carried a signature, not
  the signatures.

What is kept is a count per site, day, page path (without query and fragment), agent name, kind of
agent (such as AI agent, AI crawler or search engine) and how sure we are of the name. There is no
row per request, no time of day and no visitor id. After 90 days the paths are removed and only the
day's count per agent is left. On a day with very many different pages, some are counted without
their path.

## Retention

Raw events and sessions are kept for at most 90 days (deleted by dropping whole days), and less
on plans with shorter retention. Daily totals per page, referrer, country and so on are kept for
the plan's retention, and so are the counts of AI agents and bots from edge recipes (their page
paths for at most 90 days). Deleting a site deletes its events, sessions, totals and agent counts.

## Where it runs

The collector, queue and database run in the United States (AWS us-west-1). There is no EU-only
processing yet.

## Consent

Because no cookies are used, nothing is stored on the device of anyone who hasn't opened the
`#qs-ignore` link, and no personal data is stored, many site owners run this without a consent
banner. That is a legal judgement for you and your counsel; this document is the technical
description to give them.
