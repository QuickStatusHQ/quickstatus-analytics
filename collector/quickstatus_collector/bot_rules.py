"""Signs that a script drives the browser behind an ordinary user agent.

For now the collector only logs a match and still counts the visit. PRIVACY.md ("AI agents and
bots") says what is read and what is logged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from .events import browser_and_os

# Chrome and Edge send all three with every request, but a site can switch each of them off with
# a Permissions-Policy header.
HINTS = ("sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform")
HINTS_SINCE = 90
# Other browsers and apps built on Chromium name themselves in the user agent, and some don't
# send the hints.
PLAIN_CHROME_RE = re.compile(r"\(KHTML, like Gecko\) Chrome/(\d+)[\d.]* Safari/537\.36(?: Edg/[\d.]+)?$")
DESKTOP = ("Windows", "macOS", "Linux", "ChromeOS")

# Sec-CH-UA-Platform -> the systems the user agent may name. Chrome on an Android laptop calls
# itself Linux or ChromeOS there.
SYSTEMS = {
    "Windows": ("Windows",),
    "macOS": ("macOS",),
    "Linux": ("Linux",),
    "Chrome OS": ("ChromeOS",),
    "Chromium OS": ("ChromeOS",),
    "Android": ("Android", "Linux", "ChromeOS"),
}

# Networks (ASNs) of companies that rent servers. Not here, because people browse through them:
# Cloudflare, Fastly and Akamai's own networks (iCloud Private Relay), M247 and Datacamp (VPNs),
# and AS15169 (Google's own).
HOSTING_ASNS = frozenset({
    8987, 14618, 16509, 214101,  # Amazon
    396982,  # Google Cloud
    8075,  # Microsoft
    14061,  # DigitalOcean
    24940, 212317, 213230, 215859,  # Hetzner
    16276, 35540,  # OVH
    20473,  # Vultr
    63949,  # Linode, which is Akamai's but carries no Private Relay
    31898,  # Oracle
    12876,  # Scaleway
    8560,  # IONOS
    40021, 51167, 141995,  # Contabo
    7203, 27411, 28753, 30633, 60781, 395954, 396190, 396362,  # Leaseweb
    47583,  # Hostinger
    37963, 45102,  # Alibaba
    45090, 132203,  # Tencent
    55990, 136907,  # Huawei
})


def matches(user_agent: str, headers: Mapping[str, str], *, proxied: bool, asn: int | None) -> list[str]:
    """The names of the rules a visit matches. `asn` is the network of the visitor's address."""
    names = []
    if any(headers.get(hint) for hint in HINTS):
        if _hints_contradict(user_agent, headers):
            names.append("contradicting-headers")
    elif not proxied and _sends_hints(user_agent):
        # A proxy may have dropped them.
        names.append("missing-headers")
    if asn in HOSTING_ASNS:
        names.append("hosting-network")
    return names


def _hints_contradict(user_agent: str, headers: Mapping[str, str]) -> bool:
    browser, system = browser_and_os(user_agent)
    if browser in ("Firefox", "Safari"):
        return "Chromium" in (headers.get("sec-ch-ua") or "")
    systems = SYSTEMS.get((headers.get("sec-ch-ua-platform") or "").strip('"'))
    return systems is not None and system != "Other" and system not in systems


def _sends_hints(user_agent: str) -> bool:
    chrome = PLAIN_CHROME_RE.search(user_agent)
    return chrome is not None and int(chrome[1]) >= HINTS_SINCE and browser_and_os(user_agent)[1] in DESKTOP
