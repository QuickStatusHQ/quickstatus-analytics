/*! QuickStatus.dev analytics v0.2.0 | MIT | github.com/QuickStatusHQ/quickstatus-analytics */
// No cookies, no ids in storage, no fingerprinting. PAYLOAD.md lists every field sent, PRIVACY.md
// what the server does with it.
(function () {
  "use strict";

  var w = window;
  var d = document;
  var nav = navigator;
  var loc = location;
  var script = d.currentScript;
  // Loaded twice: only the first tag counts, with its data-site.
  if (w.qs && w.qs.loaded) return;
  function attr(name) {
    return script ? script.getAttribute("data-" + name) : null;
  }

  var site = attr("site");
  var api = attr("api") || "https://a.quickstatus.dev/e";
  var hashMode = attr("hash") === "true";
  var manual = attr("manual") === "true";
  var allowLocal = attr("local") === "true";
  var exclude = (attr("exclude") || "")
    .split(",")
    .map(function (p) { return p.trim(); })
    .filter(Boolean)
    .map(function (p) {
      // Globs: * matches anything except "/", ** anything.
      var re = p.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*\*/g, "\u0000").replace(/\*/g, "[^/]*").replace(/\u0000/g, ".*");
      return new RegExp("^" + re + "$");
    });
  // Only these query parameters leave the browser.
  var KEEP = /^(utm_(source|medium|campaign|content|term)|ref|source)$/;

  function ignored() {
    if (!site) return "missing data-site";
    if (loc.protocol === "file:") return "file";
    if (!allowLocal && /^(localhost|127(\.\d+){3}|\[::1\])$|\.(localhost|local|test)$/.test(loc.hostname)) return "localhost";
    if (nav.webdriver || w.__nightmare || w._phantom || w.Cypress) return "automation";
    try {
      if (w.localStorage && w.localStorage.getItem("qs_ignore") === "1") return "qs_ignore";
    } catch (e) { /* storage blocked */ }
    for (var i = 0; i < exclude.length; i++) if (exclude[i].test(loc.pathname)) return "excluded";
    return null;
  }

  function kept(search) {
    var query = (search || "").split("&").filter(function (pair) { return KEEP.test(pair.split("=")[0]); });
    return query.length ? "?" + query.join("&") : "";
  }

  function pageUrl() {
    var base = loc.protocol + "//" + loc.host + loc.pathname;
    // Hash routers only: "#/route", query filtered. Other fragments are never sent.
    var route = hashMode && /^#(!?\/[^?#]*)(?:\?([^#]*))?/.exec(loc.hash);
    var hash = route ? "#" + route[1] + kept(route[2]) : "";
    var url = base + kept(loc.search.replace(/^\?/, "")) + hash;
    // Up to 2000 characters: drop the query, then cut.
    return url.length > 2000 ? (base + hash).slice(0, 2000) : url;
  }

  // Only the referrer's origin is sent, never its path or query.
  function referrer() {
    var m = /^[a-z][a-z0-9+.-]*:\/\/[^\/?#]+/i.exec(d.referrer || "");
    return m ? m[0] + "/" : null;
  }

  function send(name, body, url) {
    body.s = site;
    body.n = name;
    body.u = url || pageUrl();
    body.r = referrer();
    body.w = w.innerWidth;
    var data = JSON.stringify(body);
    // A string goes out as text/plain, so without a CORS preflight.
    if (nav.sendBeacon) {
      try {
        if (nav.sendBeacon(api, data)) return;
      } catch (e) { /* fall through */ }
    }
    if (w.fetch) {
      w.fetch(api, { method: "POST", body: data, keepalive: true, credentials: "omit", headers: { "Content-Type": "text/plain" } })
        .catch(function () {});
    }
  }

  // --- engaged time and scroll depth -----------------------------------------------------
  var engaged = 0;
  var visibleSince = d.visibilityState === "visible" ? Date.now() : 0;
  var maxScroll = 0;
  var currentPage = null;
  var currentIgnored = false;

  function scrollDepth() {
    var root = d.documentElement;
    var height = Math.max(root.scrollHeight, d.body ? d.body.scrollHeight : 0);
    if (!height) return 0;
    return Math.min(100, Math.round(((w.scrollY || root.scrollTop) + w.innerHeight) / height * 100));
  }

  // For the page being left. `live` is false once the address is the next page's.
  function flushEngagement(live) {
    if (visibleSince) {
      engaged += Date.now() - visibleSince;
      visibleSince = d.visibilityState === "visible" ? Date.now() : 0;
    }
    if (currentPage && engaged >= 1000 && !currentIgnored) {
      send("engage", { e: engaged, d: live ? Math.max(maxScroll, scrollDepth()) : maxScroll }, currentPage);
    }
    engaged = 0;
  }

  d.addEventListener("visibilitychange", function () {
    if (d.visibilityState === "hidden") flushEngagement(true);
    else visibleSince = Date.now();
  });
  w.addEventListener("pagehide", function () { flushEngagement(true); });
  w.addEventListener("scroll", function () {
    var depth = scrollDepth();
    if (depth > maxScroll) maxScroll = depth;
  }, { passive: true });

  // --- page views ------------------------------------------------------------------------
  // Calls made before load (README, Custom events) or while prerendered wait here.
  var held = (w.qs && w.qs.q) || [];

  // #qs-ignore in the address stops counting this browser, #qs-count undoes it. The only write to
  // storage, and the message shows only if it worked.
  function ownVisits() {
    var stop = loc.hash === "#qs-ignore";
    if (!stop && loc.hash !== "#qs-count") return;
    try {
      // So a copied address doesn't opt visitors out.
      history.replaceState(history.state, "", loc.href.split("#")[0]);
      if (stop) w.localStorage.setItem("qs_ignore", "1");
      else w.localStorage.removeItem("qs_ignore");
      // For a page that was already open.
      currentPage = null;
      w.alert("QuickStatus.dev " + (stop ? "no longer " : "") + "counts this browser on " + loc.host + ".");
    } catch (e) { /* storage blocked */ }
  }

  function pageview() {
    if (held) return;
    ownVisits();
    var page = pageUrl();
    if (page === currentPage) return;
    if (currentPage) flushEngagement(false);
    currentPage = page;
    currentIgnored = !!ignored();
    engaged = 0;
    maxScroll = scrollDepth();
    visibleSince = d.visibilityState === "visible" ? Date.now() : 0;
    if (!currentIgnored) send("pageview", {}, page);
  }

  function track(name, options) {
    if (held) return held.push(arguments);
    if (typeof name !== "string" || !(name = name.replace(/\s+/g, " ").trim())) return;
    if (name === "pageview") return pageview();
    // "engage" is reserved for engaged time.
    if (name === "engage" || ignored()) return;
    var extra = {};
    // Value × 100: 49 sends 4900. A negative value or bad currency is left out, not the event.
    if (options && typeof options.value === "number" && isFinite(options.value) && options.value >= 0) {
      extra.v = Math.round(options.value * 100);
      var c = typeof options.currency === "string" ? options.currency.toUpperCase() : "";
      if (/^[A-Z]{3}$/.test(c)) extra.c = c;
    }
    send(name, extra);
  }

  if (!manual) {
    var push = history.pushState;
    if (push) {
      history.pushState = function () {
        // Engaged time belongs to the page being left.
        flushEngagement(true);
        push.apply(this, arguments);
        pageview();
      };
      w.addEventListener("popstate", pageview);
    }
    if (hashMode) w.addEventListener("hashchange", pageview);
  }

  function start() {
    var calls = held;
    held = null;
    if (!manual) pageview();
    for (var i = 0; i < calls.length; i++) track.apply(null, calls[i]);
  }

  track.loaded = true;
  w.qs = track;
  if (d.prerendering) d.addEventListener("prerenderingchange", start);
  else start();

  var reason = ignored();
  if (reason && w.console && attr("debug") === "true") w.console.info("[qs] not counting: " + reason);
})();
