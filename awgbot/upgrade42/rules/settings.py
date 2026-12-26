"""settings.py — настройки 4.2.0 (`conf/*.yaml`) → файлы настроек агента.

Переносится то, что читает эта роль; умолчания не вписываются: чего не было в прежнем файле, нет и в новом. Лист, которого
программа не знает, сохраняется рядом отдельным файлом, а похожий именем на секрет — только называется.
"""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Final, Literal, Mapping, NamedTuple

from .. import target
from ..catalog import Role
from ..errors import MoveError
from ..move.files import Out
from ..source.conf import Conf, Leaf

ETC: Final = "/etc/awg-bot"
UNKNOWN: Final = f"{ETC}/agent/unknown-4.2.yaml"
# moved — как есть; changed — с преобразованием; left — 5.0.0 не нужен; host — забирает установщик; other — читает только
# другая роль; unknown — незнаком, сохранён в `UNKNOWN`; secret — незнаком и похож на секрет, не сохранён
Fate = Literal["moved", "changed", "left", "host", "other", "unknown", "secret"]

_RESERVE: Final = ("reserve", "app.reserve", "app.guest", "app.gateway.quorum", "app.gateway.rf_block_minutes",
                   "app.gateway.guest_channel_port", "app.gateway.reserve_probe_seconds", "app.gateway.reserve_suspect_seconds")
_LEFT: Final = (*_RESERVE, "bot_identity", "app.missing_sweeps_threshold", "app.history.purge_hour", "app.history.purge_batch_size",
                "app.scheduler.watcher_debounce_seconds", "app.awg.migration_interface", "app.awg.migration_subnet_prefix",
                "app.gateway.ipv4_only", "app.gateway.link_alert_streak", "app.gateway.link_alert_loud",
                "app.routing.smb_tunnel", "app.routing.client_subnet")
_HOST: Final = ("app.role", "app.awg.conf_dir", "app.routing.dnsmasq_conf", "app.routing.dnsmasq_service", "app.gateway.conf_dir",
                "app.gateway.unit", "app.gateway.link_interface", "app.gateway.client_subnet")
_SECRET: Final = re.compile(r"password|token|secret|key|passphrase", re.IGNORECASE)
_DNS: Final = ("app.client_config.dns1", "app.client_config.dns2")
_ALLOW: Final = "app.firewall.ssh_allow"
# пустое значение 4.2.0 читала как умолчание, а 5.0.0 — как «ничего»: листа нет — умолчание то же
_EMPTY: Final = ("app.routing.lists_home_urls", "app.routing.link_ports", "app.routing.link_cidrs", "app.awg.protocol_id")
# адрес не задан: 5.0.0 пустое за адрес не берёт и предупреждала бы о нём на каждом старте, а листа нет — тоже «не задан»
_BLANK: Final = ("app.network.self_host", "app.network.server_host")


class Settings(NamedTuple):
    """`fates` — каждый лист 4.2.0; `closed` — из списка адресов входа ушли все: в нём были только IPv6."""
    files: tuple[Out, ...]
    fates: dict[str, Fate]
    closed: bool


def _under(leaf: str, names: tuple[str, ...] | frozenset[str]) -> bool:
    """Назван ли сам лист или раздел над ним."""
    parts = leaf.split(".")
    return any(".".join(parts[:n]) in names for n in range(1, len(parts) + 1))


def _v6(value: object) -> bool:
    try:
        return ipaddress.ip_interface(str(value).strip()).version == 6
    except ValueError:
        return False


def _changed(leaf: str, value: Leaf) -> tuple[bool, Leaf]:
    """Значение для 5.0.0 и писать ли лист вообще: IPv6 ей не нужен, слова «никогда» в расписании у неё
    нет, пустое она умолчанием не считает."""
    if leaf == "updates.poll_schedule" and str(value).lower() == "never":
        return True, "month"
    if (leaf in _DNS and _v6(value)) or (leaf in _EMPTY and not value):
        return False, None
    if leaf == _ALLOW and isinstance(value, list):
        return True, [v for v in value if not _v6(v)]
    return True, value


def required_v6(conf: Conf, role: Role) -> tuple[str, ...]:
    """Настройки роли, где адрес IPv6 стоит там, где 5.0.0 без адреса IPv4 не обойдётся: убрать их, как прочие, нельзя."""
    mine = target.declared(role)
    return tuple(leaf for leaf, value in conf.leaves.items()
                 if _under(leaf, mine) and not _under(leaf, _LEFT) and leaf not in (*_DNS, _ALLOW)
                 and any(map(_v6, value if isinstance(value, list) else (value,))))


def _text(value: Leaf, leaf: str) -> str:
    """Значение — записью JSON: она же и YAML, и правила 1.1 и 1.2 читают её одинаково (`on`, `1e3`, `0o17` — строки)."""
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise MoveError(leaf, "value") from None


def _yaml(tree: Mapping[str, object], depth: int = 0) -> str:
    """Разделы — отступами, как в поставке; значения уже записаны."""
    out = ""
    for key, inner in tree.items():
        head = f"{'  ' * depth}{key if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) else json.dumps(key, ensure_ascii=False)}:"
        out += f"{head}\n{_yaml(inner, depth + 1)}" if isinstance(inner, dict) else f"{head} {inner}\n"
    return out


def _set(tree: dict[str, object], path: str, value: str) -> None:
    *above, last = path.split(".")
    for part in above:
        inner = tree.setdefault(part, {})
        if not isinstance(inner, dict):
            raise MoveError(path, "value")
        tree = inner
    tree[last] = value


def settings(conf: Conf, role: Role) -> Settings:
    mine, others = target.declared(role), target.declared("gateway" if role == "server" else "server")
    trees: dict[str, dict[str, object]] = {}
    fates: dict[str, Fate] = {}
    closed = False
    for leaf, value in conf.leaves.items():
        if _under(leaf, _LEFT) or leaf in _BLANK and not value:
            fates[leaf] = "left"
        elif _under(leaf, _HOST):
            fates[leaf] = "host"
        elif _under(leaf, mine):
            write, now = _changed(leaf, value)
            fates[leaf] = "moved" if write and now == value else "changed"
            closed |= leaf == _ALLOW and now == [] and value != []
            if write:
                name, path = target.place(leaf)
                _set(trees.setdefault(f"{ETC}/{name}", {}), path, _text(now, leaf))
        elif _under(leaf, others):
            fates[leaf] = "other"
        elif value in (None, {}) and any(k.startswith(f"{leaf}.") for k in (*mine, *others, *_LEFT, *_HOST)):
            fates[leaf] = "left"                               # пустой заголовок раздела
        elif _SECRET.search(leaf):
            fates[leaf] = "secret"
        else:
            fates[leaf] = "unknown"
            stem, _, path = leaf.partition(".")
            _set(trees.setdefault(UNKNOWN, {}), f"{stem}.{path}", _text(value, leaf))
    return Settings(tuple(Out(path, _yaml(tree).encode(), "agent") for path, tree in sorted(trees.items())), fates, closed)
