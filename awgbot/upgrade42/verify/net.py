"""net.py — V-18, V-19, V-23, V-24: слоты, окно переезда, доступ через шлюзы, живость, источники списков, счётчики номеров."""
from __future__ import annotations

from hashlib import sha256
from typing import Final, Iterator

from ..source.interfaces import setting
from .frame import Diff, Seen, as_moment, is_stored, lines, table

_SLOT: Final = ("id", "device_id", "link_if", "link_port", "link_cidr", "lan_subnets", "label", "lan_mode")
_RAW: Final = "https://raw.githubusercontent.com"
_LISTS: Final = (f"{_RAW}/itdoginfo/allow-domains/main/Russia/outside-dnsmasq-ipset.lst", f"{_RAW}/UnRKN/ru-blocklist/main/ru-blocklist.txt")
_TROUBLE: Final = ("down", "gone", "empty")


def window(s: Seen) -> tuple[str, str]:
    """Второй интерфейс окна переезда и три октета его подсети; окна нет — пусто."""
    conf = s.site.conf
    return (setting(conf, "app.awg.migration_interface", ""), setting(conf, "app.awg.migration_subnet_prefix", "").rstrip("."))


def slots(s: Seen) -> Iterator[Diff]:
    was, now = s.was("gateways"), s.now("gateways", *_SLOT, "created_at")
    yield from lines(18, "gateways", _SLOT, now, (tuple(g[c] for c in _SLOT) for g in was))
    if not all(is_stored(g["created_at"]) for g in now) or \
            {g["id"]: as_moment(g["created_at"]) for g in now} != {g["id"]: as_moment(g["created_at"]) for g in was}:
        yield Diff(18, "gateways.created_at")
    name, prefix = window(s)
    yield from table(s, 18, "peer_iface", ("name", "role", "subnet_prefix", "defined_at"), [(name, "moving", prefix, s.at)] if name else [])
    last, next_ = s.old.sequences(), s.new.sequences()
    for one in sorted(last.keys() & s.new.shape().tables.keys()):
        if next_.get(one, 0) < max((last[one], *(int(str(r["id"])) for r in s.was(one, "id")))):
            yield Diff(18, f"sqlite_sequence.{one}")


def access(s: Seen) -> Iterator[Diff]:
    yield from table(s, 19, "routing_grant", ("profile_id", "granted_at"),
                     ((c["id"], s.at) for c in s.was("clients") if c["routing_allowed"] == 1))
    yield from table(s, 19, "routing_device", ("device_id", "is_on"), ((d["id"], d["routing_on"]) for d in s.was("devices")))
    yield from table(s, 19, "routing_domain", ("profile_id", "domain", "added_at"),
                     ((d["client_id"], d["domain"], d["added_at"]) for d in s.was("client_routing_domains")))


def alive(s: Seen) -> Iterator[Diff]:
    """Живость у 4.2.0 — непустые ключи `routing_gw_<N>_*` и `rt_src_*:<отпечаток адреса>`."""
    keys = {str(k["key"]): str(k["value"]) for k in s.was("server_state") if k["value"]}

    def of(n: int) -> tuple[str, ...]:
        return tuple(keys.get(f"routing_gw_{n}_{what}", "") for what in ("up_streak", "announced", "down_since"))
    yield from table(s, 23, "routing_slot", ("slot_id", "up_streak", "announced", "down_since"), (
        (n, int(up or 0), "0", down if down.strip("0") else "") for n in s.slots() for up, _said, down in [of(n)] if any(of(n))))

    found = s.site.conf.get("app.routing.lists_home_urls")
    urls = {u for u in found if isinstance(u, str) and u} if isinstance(found, list) else set()

    def source(url: str) -> dict[str, str]:
        tail = f":{sha256(url.encode()).hexdigest()[:12]}"
        return {k[len("rt_src_"):-len(tail)]: v for k, v in keys.items() if k.startswith("rt_src_") and k.endswith(tail)
                and k != f"rt_src_bad{tail}"}                  # след прежнего выпуска
    yield from table(s, 24, "routing_source", ("url", "last_count", "bad", "err", "fails", "said"), (
        (url, int(got.get("n", 0)), got.get("bad2", "") if got.get("bad2") in _TROUBLE else "", "", int(got.get("fails", 0)),
         got.get("said", "") if got.get("said") in _TROUBLE else "") for url in urls or _LISTS for got in [source(url)] if got))
