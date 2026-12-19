"""files.py — V-18 (файл поколения AWG), V-28, V-29: файлы выхода и настройки, прочитанные так, как их прочтёт 5.0.0."""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Final, Iterator

import yaml

from .. import target
from ..errors import SourceError
from ..source.files import Tree
from .frame import Diff, Seen, as_moment, is_stored
from .net import window

ETC: Final = "/etc/awg-bot"
CORE: Final = f"{ETC}/core/core.env"
FEEDS: Final = "/var/lib/awg-bot/lan-feeds.json"
_UNKNOWN: Final = f"{ETC}/agent/unknown-4.2.yaml"
_STATE: Final = f"{ETC}/awg.state"
_NO_SUCH: Final = (f"{ETC}/agent/secrets.env", f"{ETC}/bot/display.yaml")
_DNS: Final = ("app.client_config.dns1", "app.client_config.dns2")
# у 5.0.0 такой настройки нет или место ей другое, хотя раздел над ней объявлен
_GONE: Final = re.compile(r"app\.gateway\.(quorum|rf_block_minutes|guest_channel_port|reserve_probe_seconds|reserve_suspect_seconds|"
                          r"ipv4_only|link_alert_streak|link_alert_loud|conf_dir|unit|link_interface|client_subnet)(\..*)?")
_SECRET: Final = re.compile(r"password|token|secret|key|passphrase", re.IGNORECASE)


def _v6(value: object) -> bool:
    try:
        return ":" in str(value) and ipaddress.ip_interface(str(value).strip()).version == 6
    except ValueError:
        return False


def _flat(prefix: str, value: object) -> Iterator[tuple[str, object]]:
    if isinstance(value, dict) and value:
        for key, inner in value.items():
            yield from _flat(f"{prefix}.{key}", inner)
    else:
        yield prefix, value


def _declared(leaf: str, mine: frozenset[str]) -> bool:
    bits = leaf.split(".")
    return any(".".join(bits[:n]) in mine for n in range(1, len(bits) + 1)) and not _GONE.fullmatch(leaf)


def settings(s: Seen) -> Iterator[Diff]:
    """Каждая настройка роли — с прежним значением, кроме снятых IPv6 и «никогда»; новых настроек не появилось."""
    found, broken = target.held(s.root / ETC[1:], s.site.role)
    yield from (Diff(29, name) for name in broken)
    mine = target.declared(s.site.role)
    want: dict[str, object] = {}
    for leaf, value in s.site.conf.leaves.items():
        if not _declared(leaf, mine) or (leaf in _DNS and _v6(value)):
            continue
        if leaf == "updates.poll_schedule" and str(value).lower() == "never":
            value = "month"
        if leaf == "app.firewall.ssh_allow" and isinstance(value, list):
            value = [x for x in value if not _v6(x)]
        want[leaf] = value
    have = {leaf: value for key, held in found.items() for leaf, value in _flat(key, held)}
    for leaf in sorted(want.keys() | have.keys()):
        if leaf not in want or leaf not in have or (type(want[leaf]), want[leaf]) != (type(have[leaf]), have[leaf]):
            yield Diff(29, leaf)
    yield from _unknown(s)


def _unknown(s: Seen) -> Iterator[Diff]:
    """Незнакомое сохранено с прежними значениями, а похожее на секрет туда не попало."""
    try:
        text = Tree(s.root).text(_UNKNOWN) or "{}"
        kept = dict(x for stem, inner in yaml.safe_load(text).items() for x in _flat(stem, inner))
    except (yaml.YAMLError, AttributeError, ValueError):
        yield Diff(29, _UNKNOWN)
        return
    leaves = s.site.conf.leaves
    yield from (Diff(29, leaf) for leaf, value in sorted(kept.items())
                if _SECRET.search(leaf) or leaf not in leaves or leaves[leaf] != value)


def _env(text: str | None) -> dict[str, str]:
    return dict(x.partition("=")[::2] for x in (text or "").splitlines())


def parts(s: Seen) -> Iterator[Diff]:
    """Роль и каталог AWG службе хоста, токен бота — только серверу; владельцы — по перечню выхода."""
    out, role = Tree(s.root), s.site.role
    if out.text(CORE) != f"AWG_CORE_ROLE={role}\nAWG_CORE_AWG_DIR={s.site.awg_dir}\n":
        yield Diff(29, "core/core.env")
    token = out.text(f"{ETC}/core/bot.env")
    if token != (f"BOT_TOKEN={s.site.env.get('BOT_TOKEN')}\n" if role == "server" else None):
        yield Diff(28, "core/bot.env")
    yield from (Diff(28, path) for path in _NO_SUCH if out.raw(path) is not None)
    owners = dict((x.split(" ", 2)[2], x.split(" ", 2)[:2]) for x in (s.root.parent / "owners").read_text().splitlines())
    laid = {f"/{p.relative_to(s.root)}" for p in s.root.rglob("*") if not p.is_dir()}
    yield from (Diff(28, path) for path in sorted(laid ^ owners.keys()))
    for path, (owner, mode) in sorted(owners.items()):
        root = path.startswith((f"{ETC}/core/", "/etc/awg-gw/")) or path == _STATE
        if owner != ("root" if root else "agent") or mode != ("0644" if path.startswith("/etc/awg-gw/") else "0600"):
            yield Diff(28, path)


def generation(s: Seen) -> Iterator[Diff]:
    """V-18: цель переезда без окна — стоящее поколение; всё прочее в файле не тронуто. Файла в выходе нет — он и не менялся."""
    was, now = s.site.tree.text(_STATE), Tree(s.root).text(_STATE)
    if was is None:
        want: dict[str, str] = {}
    else:
        want = _env(was)
        if not window(s)[0] and "AWG_GENERATION_APPLIED" in want and "AWG_GENERATION_TARGET" in want:
            want["AWG_GENERATION_TARGET"] = want["AWG_GENERATION_APPLIED"]
    if _env(was if now is None else now) != want:
        yield Diff(18, "awg.state")


def feeds(s: Seen) -> Iterator[Diff]:
    """Собранные фиды локальной сети: те же домены и сети, момент — формой 5.0.0."""
    now = Tree(s.root).json(FEEDS)
    if now is None:
        return
    try:
        was = s.site.tree.json(FEEDS)
        good = isinstance(now, dict) and isinstance(was, dict) and now.keys() == {"hash", "domains", "nets", "at"} and \
            all(now[k] == was[k] for k in ("hash", "domains", "nets")) and is_stored(now["at"]) and \
            as_moment(now["at"]) == as_moment(was["fetched_at"])
    except (ValueError, KeyError, SourceError, json.JSONDecodeError):
        good = False
    if not good:
        yield Diff(29, FEEDS)


def own_lists(s: Seen) -> Iterator[Diff]:
    """V-27: свои списки шлюза — байт в байт: их отпечаток переехал вместе с ними."""
    for name in ("awg-gw-vpn-user.conf", "awg-gw-ru-user.conf"):
        if s.site.tree.raw(f"/etc/dnsmasq.d/{name}") != Tree(s.root).raw(f"/etc/awg-gw/dns/conf.d/{name}"):
            yield Diff(27, name)
