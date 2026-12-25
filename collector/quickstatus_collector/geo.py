"""IP -> (country code, region, city) from an MMDB city database (DB-IP "IP to City Lite" or
MaxMind GeoLite2-City), and IP -> network number from an ASN database (DB-IP "IP to ASN Lite" or
GeoLite2-ASN). None may be bundled here, so you bring the files. The IP is looked up and not
kept. Without a file or the `maxminddb` package, every lookup returns (None, None, None) or None."""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger("quickstatus_collector.geo")

Geo = tuple[str | None, str | None, str | None]
EMPTY: Geo = (None, None, None)


def _name(node: Any) -> str | None:
    if not isinstance(node, dict):
        return None
    names = node.get("names")
    if isinstance(names, dict) and isinstance(names.get("en"), str):
        return names["en"][:120]
    return None


def from_record(record: Any) -> Geo:
    if not isinstance(record, dict):
        return EMPTY
    country = record.get("country") or {}
    code = country.get("iso_code") if isinstance(country, dict) else None
    subdivisions = record.get("subdivisions") or []
    region = _name(subdivisions[0]) if subdivisions else None
    return (code if isinstance(code, str) else None, region, _name(record.get("city")))


def _open(path: str | None, without_it: str) -> Any:
    if not path or not path.strip():
        return None
    try:
        import maxminddb  # type: ignore[import-not-found]

        return maxminddb.open_database(path.strip())
    except Exception:
        log.warning("database not available at %s; %s", path, without_it)
        return None


def mmdb_lookup(path: str | None) -> Callable[[str], Geo]:
    """A lookup function for the city file at `path`, opened once."""
    reader = _open(path, "locations will be Unknown")

    def lookup(ip: str) -> Geo:
        if reader is None or not ip:
            return EMPTY
        try:
            return from_record(reader.get(ip))
        except Exception:
            return EMPTY

    return lookup


def asn_lookup(path: str | None) -> Callable[[str], int | None]:
    """A lookup function for the ASN file at `path`, opened once: the number of an IP's network."""
    reader = _open(path, "networks will be unknown")

    def lookup(ip: str) -> int | None:
        if reader is None or not ip:
            return None
        try:
            return reader.get(ip)["autonomous_system_number"]
        except Exception:
            return None

    return lookup
