# Changelog

## Unreleased

- The collector looks for two signs of a script behind an ordinary user agent: browser headers that
  don't fit it, and an address that belongs to a company that rents servers. For now it only logs the
  sign, the site and the time, and still counts the visit. **PRIVACY.md changes with it:** see "AI
  agents and bots". `Collector` takes an optional `asn` lookup, and `geo.asn_lookup()` makes one from a
  DB-IP or MaxMind file. The script doesn't change.

## 0.2.0 (2026-12-25)

- Opening a page with `#qs-ignore` in its address stops counting that browser, and `#qs-count` undoes
  it. Both show a message. Before, this took a command in the developer console. The setting is the
  only thing the script writes to storage: README, PAYLOAD.md, PRIVACY.md and SECURITY.md say so.

## 0.1.0 (unreleased)

- First version: page views (including single-page apps and hash routers), engaged time and
  scroll depth, custom events with value, `data-exclude`, owner opt-out, queued calls.
- Payload v1 (`schema/event.v1.json`), PRIVACY.md with visitor id test vectors, proxy recipes.
- `collector/`: the server code that sees IP addresses and user agents (beacon validation, the
  daily visitor id, bot and browser detection, the queue message), with tests against
  `data/visitor-id-vectors.json`.
- Before release, from review: engaged time on SPA navigation goes to the page that was left;
  prerendered pages count when opened (`document.prerendering`); the referrer is sent as its
  origin only; long URLs are cut instead of rejected; a bad currency or negative value is left
  out instead of losing the event; the script counts once when loaded twice; `engage` is
  reserved; hash routes keep their route as the path; the rate limit applies to bots and to the
  proxy address of `X-QS-Proxy` requests; `GET /e` lists POST in `Allow`; look-alike
  `google.*` hosts and CUBOT phones are no longer misread. Docs: status codes, value × 100,
  cookies with `sendBeacon`, SRI file.
- Second review: hash mode sends only `#/route` fragments, with their query filtered like the
  page's, and the collector stores the route without its query (and reads its UTM tags); calls
  made during prerender wait until the page is opened; event names are trimmed before the
  reserved-name check; the proxy limit is per proxy address and site; `google.xyz`-style
  hosts are no longer Google; README says a second tag's `data-site` is ignored.
- Third review: a proxy address also has a 5000-per-10-seconds ceiling across all sites (made-up
  site ids no longer get past the per-site limit); a hash route ends at a second `#`
  (`#/callback#access_token=…`); `pushState` and `popstate` during prerender send nothing, and
  opening the page counts the current URL once.
- Fourth review: rate limits record only accepted requests, so a site over its proxy limit no
  longer blocks other sites on the same proxy address; through a proxy, the client IP gets a
  limiter entry only after the per-site and per-address checks pass; the limiter is also swept
  when it holds many keys.
- Security review: control characters and lone surrogates in the event name or URL are a `400`
  (and are removed from UTM values), so one beacon can't fail a database batch downstream;
  `X-Forwarded-For` entries must be IP addresses, IPv6 is limited by its /64, a full limiter is
  swept once a second instead of on every request, and a client IP named through
  `X-QS-Proxy` no longer shares a limit with that IP's direct requests; deeply nested JSON is
  a `400`, not a `500`; one flush and one salt read at a time, each with a deadline; a salt read
  that finishes after midnight UTC is no longer used for the new day. Recipes: nginx, Caddy and
  Next.js drop `Cookie` and `Authorization` on the script route too (Next.js serves the script
  from a route handler instead of a rewrite, and answers `502`, uncached, when the script can't
  be fetched). The release workflow runs the
  tests in a separate job with a read-only token.
- A visit with no referrer whose `utm_source` (or `ref` or `source`) is an AI assistant's host
  (`chatgpt.com`) gets that assistant as its source, instead of counting as direct.
- Bot and AI agent lists (`data/agents.json`, `data/agents-prefilter.json`), built by
  `tools/build_agents.py` from pinned commits of ai.robots.txt, botscent, PostHog and isbot, with
  their licenses in `data/licenses/`. `quickstatus_collector.agents.classify()` names the agent
  behind a user agent. `POST /e` doesn't use it yet: bots are still only counted.
- `POST /a` takes page requests by AI agents and bots from a site's own server or CDN, and
  `GET /a/prefilter.json` serves the list that says which requests to report. Only the agent's
  name and the page go on the queue. **PRIVACY.md changes with it:** see "AI agents and bots" for
  what is sent and kept.
