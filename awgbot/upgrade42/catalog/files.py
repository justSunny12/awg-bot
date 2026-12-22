"""files.py — файлы 4.2.0 в каталогах установки: что программа знает по имени.

Незнакомое — не отказ сам по себе: его называет отчёт, а мешает ли оно, решает допуск. `*` — любой хвост имени, `/` в
конце — каталог целиком, внутрь не смотрим. Копии базы, которые бросил убитый процесс (`.snap-*.db`), и хвосты
оборванного восстановления (`*.restore-old`) намеренно не знакомые: в них секреты, человек должен о них узнать. Ссылка на месте файла или каталога — тоже незнакомое: 4.2.0 ссылок не кладёт.
"""
from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Final, Mapping

from . import Role
from ..source.files import Tree

_ETC: Final = {
    "/etc/awg-bot": ("env", "awg.state", "conf/"),
    "/etc/awg-bot/conf": tuple(f"{stem}.yaml{end}" for end in ("", ".tmp") for stem in (
        "app", "bot_identity", "email", "grace", "limits", "notifications", "pause", "quiet_hours", "reserve",
        "resource_alerts", "subscription", "updates")),
}
_DATA: Final = ("bot.db", "bot.db-wal", "bot.db-shm", "bot.db-journal", "awg-src/", "installed-digest",
                "update-guard", "update-guard.lock", "update-ok", "update-running", "update-rolled-back", "update-hold",
                ".preflight_write_test", ".tz-adopted")      # последнее — след 4.0.x: читать его некому
_SERVER: Final = ("backups/", "reserve/", "quorum/", "lan-feeds.json", "lan-feeds.tmp", "routing-tun_domains.lst",
                  "routing-home_domains.lst", "routing-tun_domains.tmp", "routing-home_domains.tmp", "restore-done.json", "restore-failed.json", ".restore-prune",
                  "routing-domains.lst", "routing-subnets.lst")     # кэши прежних выпусков: 4.2.0 их не читает и не убирает
_TMP: Final = ".*.tmp"                          # недописанное атомарной записью, в любом каталоге
_EMPTY: Final = "/var/lib/awg-bot/backups"       # пустой каталог прежнего выпуска есть и у шлюза; с копиями — незнакомый
KNOWN: Final[Mapping[Role, Mapping[str, tuple[str, ...]]]] = {
    "server": {**_ETC, "/var/lib/awg-bot": _DATA + _SERVER},
    "gateway": {
        **_ETC, "/var/lib/awg-bot": _DATA,
        "/etc/awg-gw": ("firewall.env", "gateway.status", "issued_at", "join.json", "join.nft", "link.txn", "link.prev",
                        "link.next", "rekey.next", "rekey.prev", "uplink.pending", "uplink.txn", "uplink.next",
                        "uplink.new", "uplink.render", "guard.nft", "lan.nft", "dnsmasq.installed", "awgrsv.conf",
                        "firewall.env.bak", "*.nft.tmp"),
        "/var/lib/awg-gw": ("uplink-pin.json", "reserve.json", "quorum.json", "quorum/", "rsv.status", "lists.status",
                            "feed/", "vpn-feed.src", "*.nft", "own-lists.new", "own-fill.new", "peer-services.conf.new",
                            "restore/", "rollback/", "lists.lock", "lists.status.tmp", "*.nft.tmp",
                            "vpn-feed.src.tmp", "lan_vpn4.nft.*", "dnsmasq.*", "migrated/"),                       # след прежнего выпуска, есть на живых шлюзах
    },
}


def unknown(tree: Tree, role: Role) -> tuple[str, ...]:
    """Пути, которых в описи роли нет; у каталога — `/` в конце."""
    out = []
    for where, known in KNOWN[role].items():
        for name, kind in (tree.names(where) or {}).items():
            shown = f"{name}/" if kind == "dir" else name
            if kind == "dir" and f"{where}/{name}" == _EMPTY and not tree.names(_EMPTY):
                continue
            if kind not in ("file", "dir") or not any(fnmatchcase(shown, k) for k in (*known, _TMP)):
                out.append(f"{where}/{shown}")
    return tuple(sorted(out))
