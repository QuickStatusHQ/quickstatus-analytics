# Security

Please report vulnerabilities privately to support@quickstatus.dev (subject "security"), or
through GitHub's private vulnerability reporting on this repository, rather than in a public
issue.

## What the script is designed to guarantee

**Nothing stored on the device except one setting.** No cookies, no `sessionStorage`, no
IndexedDB. The only storage access is `localStorage.qs_ignore`, which stops counting one browser.
The script reads it on every page. It writes or removes it only when a page is opened with
`#qs-ignore` or `#qs-count` in its address, and shows a message when it does. Anyone can send a
visitor such a link; all it can do is leave that browser out of the count, or put it back.

**No fingerprinting.** The script reads the URL, `document.referrer`, the viewport width,
visibility and scroll position. It does not read canvas, WebGL, audio, fonts, plugins, screen
size, hardware or battery information.

**Minimal URL.** The query string is reduced to `utm_*`, `ref` and `source` in the browser, and
the referrer to its origin. The fragment is sent only when the site opts in with
`data-hash="true"`, and then only a `#/route` with its query filtered the same way; fragments
such as `#access_token=…` are never sent.

**No reads of the response.** Beacons are fire-and-forget, and the script never evaluates
anything it receives. The `fetch` fallback uses `credentials: "omit"`, but `navigator.sendBeacon`
always sends the cookies the browser has for the collector's host. `a.quickstatus.dev` sets none
and the collector reads none. Behind a first-party proxy on your own domain, your site's cookies
reach your proxy: the nginx, Caddy, Cloudflare and Next.js recipes drop them (and any
`Authorization` header) before forwarding, for the script as well as for beacons; Netlify's proxy
redirects can't, so there they reach quickstatus.dev and the collector, which ignore them.

**Pinned releases.** Each release publishes `SHA256SUMS` and an `SRI` file with the
`integrity=` values. Load `qs@X.Y.Z.js` with
`integrity=` in production so a changed file can't run on your site. Releases are not signed.
