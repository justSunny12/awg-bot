"""inzone.py — исполнитель гостевого экземпляра (резерв: бот второй стороны в
сетевом пространстве зоны): таблица транзита, политика маршрутизации, таблица
адресов в туннеле, зонды и факты обвязки — своими руками, в зоне, тем же
устройством, что у core (общие образ, рендер и разбор из `core/route/*`).
К core хоста гость не ходит: core принял бы его за бота хоста, и наборы
резерва легли бы в таблицы самого хоста. Программы зоны он запускает только
исполнителем зоны (`infra/zonexec.py`, закрытый перечень программ), `systemctl`
среди них нет: юнит резолвера зоны виден по его файлу, а перезапуск резолвера
по новым спискам делает сам systemd (`feeds.write_dnsmasq_conf`). Выбирает
исполнителя `backend.get()` по `config.GUEST`.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Optional, Sequence

from awgbot.common import config
from awgbot.core.desired import Image as Held
from awgbot.core.desired import digest
from awgbot.core.os.host import Done, tail
from awgbot.core.route import lanmap as core_lanmap
from awgbot.core.route import lists as route_lists
from awgbot.core.route import probe as core_probe
from awgbot.core.route import table
from awgbot.core.route.model import DomainList, Facts, LanEntry
from awgbot.core.route.policy import PolicyOps
from awgbot.core.route.table import Image, View
from awgbot.infra import zonexec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Applied

from . import base
from .base import RoutingError, RoutingUnavailable
from .backend import Outcome, PolicySeen, Seen, _outcome, _policy_seen, _refused

# Где systemd ищет файлы юнитов (как `systemctl list-unit-files`): юнит резолвера зоны
# есть — есть его файл; гость их только читает (у его песочницы systemd хоста закрыт)
UNIT_DIRS = ("/etc/systemd/system", "/run/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system")


def _run(argv: Sequence[str], *, check: bool = True, stdin: Optional[bytes] = None,
         timeout: float = base.RUN_TIMEOUT):
    """Программа зоны — исполнителем зоны; отсутствие программы — `RoutingUnavailable`,
    срок и (при `check`) код не 0 — `RoutingError`."""
    return zonexec.run(argv, timeout=timeout, stdin=stdin, check=check, errors=base.ZONE)


def _ok(argv: Sequence[str]) -> bool:
    """Код возврата 0? Для проверок существования (ссылка, программа)."""
    return _run(argv, check=False, timeout=base._PROBE_TIMEOUT).returncode == 0


def _unit_file(unit: str) -> bool:
    return any(os.path.lexists(os.path.join(d, unit)) for d in UNIT_DIRS)


class ZoneHost:
    """Хост для кода core у гостя (политика, учёт РФ-трафика): программы зоны запускает этот же процесс тем
    же путём, что и остальные команды слоя (исполнитель зоны с переводом отсутствия
    программы и срока в ошибки слоя), а отвечает по договору `Host` core."""
    def run(self, argv, *, timeout: float, stdin: bytes | None = None, env=None, ok=(0,)) -> Done:
        try:
            proc = _run(list(argv), check=False, stdin=stdin, timeout=max(1, int(timeout)))
        except RoutingUnavailable as e:
            raise ApiError("unavailable", {"why": "program", "tail": tail(str(e))}) from None
        except RoutingError as e:
            raise ApiError("timeout", {"tail": tail(str(e))}) from None
        done = Done(proc.returncode, proc.stdout.decode(errors="replace"), proc.stderr.decode(errors="replace"))
        if done.code not in ok:
            raise ApiError("failed", {"cmd": argv[0], "code": done.code, "tail": tail(done.err or done.out)})
        return done


class _Memory:
    """Хранилище образа политики гостя — в памяти: по договору `Desired`
    (`get`, `put`), без диска. Перезапуск гостя образ теряет — первая правка
    заводит его заново, стоящее в ядре зоны при этом не трогается."""
    def __init__(self) -> None:
        self._held: dict[str, Held] = {}

    def get(self, resource: str) -> Held | None:
        return self._held.get(resource)

    def put(self, resource: str, body, gen: int, apply) -> Applied:
        apply(self._held.get(resource))
        self._held[resource] = Held(gen, body, digest(body))
        return Applied(True, gen)


class InZone:
    def __init__(self) -> None:
        self._lock = threading.Lock()              # образ правится и ставится одним шагом
        self._image: Image | None = None           # образ таблицы зоны; первый раз — из ядра
        self._policy: PolicyOps | None = None      # политика зоны: то же устройство, что у core, хост — сам процесс

    def _ops(self) -> PolicyOps:
        if self._policy is None:
            self._policy = PolicyOps(ZoneHost(), _Memory())   # type: ignore[arg-type]
        return self._policy

    def _own(self, what: str, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except ApiError as e:
            raise _refused(what, e) from None

    def _view(self) -> View | None:
        proc = _run(["nft", "-j", "list", "table", table.FAMILY, table.TABLE], check=False,
                    timeout=base._PROBE_TIMEOUT)
        if proc.returncode != 0:
            return None
        try:
            return table.parse(proc.stdout.decode(errors="replace"))
        except ValueError as e:
            raise RoutingError(f"таблица транзита зоны не читается: {e}") from None

    def _held(self) -> Image:
        if self._image is None:
            view = self._view()
            self._image = Image(mark=config.ROUTING_FWMARK) if view is None else view.image(config.ROUTING_FWMARK)
        return self._image

    def _edit(self, change: Callable[[Image], Image], gone: Sequence[str] = ()) -> bool:
        with self._lock:
            before = self._held()
            try:
                after = change(before)
            except ValueError as e:                # имя, адрес или подсеть не по форме — в текст правил не идёт
                raise RoutingError(f"таблица транзита: {e}") from None
            if after == before:
                return False
            why = after.problem()
            if why is not None:
                raise RoutingError(f"таблица транзита: правило на набор, которого нет ({why})")
            _run(["nft", "-f", "-"], stdin=table.render(after, have=gone).encode("ascii"))
            self._image = after
            return True

    def dst_ensure(self, name: str) -> bool:
        return self._edit(lambda image: image.with_dst(_named(name)))

    def src_put(self, name: str, addrs: Sequence[str]) -> bool:
        return self._edit(lambda image: image.with_src(_named(name), addrs))

    def set_del(self, name: str) -> bool:
        def drop(image: Image) -> Image:
            if image.uses(name):
                raise RoutingError(f"набор {name} под правилом маркировки — не снимается")
            return image.without(_named(name))
        return self._edit(drop, gone=[name])

    def rules_put(self, pairs: Sequence[tuple[str, str]], mark: int) -> bool:
        return self._edit(lambda image: image.with_rules(list(pairs), mark))

    def hooks_put(self, subnets: Sequence[str]) -> bool:
        return self._edit(lambda image: image.with_hooks(subnets))   # форму подсетей проверяет сам образ

    def clamp_add(self, link: str) -> bool:
        if not table.is_link(link):                # имя идёт в текст правил; у гостя оно — из базы второй стороны
            raise RoutingError(f"имя линка {link!r} не годится")
        return self._edit(lambda image: image.with_clamp(link))

    def domains_put(self, lists: Sequence[tuple[str, Sequence[str]]]) -> bool:
        """Конфиг резолвера зоны — тем же текстом, что собирает core (и с той же
        проверкой формы), в файл зоны; резолвер гостя перезапускает systemd по записи."""
        from . import feeds
        try:
            body = route_lists.body_of([DomainList(name, tuple(domains)) for name, domains in lists])
            text = route_lists.render(body)
        except (ApiError, ValueError) as e:        # имя набора или домен не по форме — в конфиг не идёт
            raise RoutingError(f"списки доменов резолвера: {getattr(e, 'name', '')} {getattr(e, 'data', e)}".strip()) from None
        return feeds.write_dnsmasq_conf(text)

    def seen(self) -> Seen:
        view = self._view()
        if view is None:
            return Seen(False, {}, 0, (), ())
        return Seen(True, {n: len(m) for n, m in view.sets.items()}, view.rules, view.hooks, view.clamps)

    def members(self, names: Sequence[str]) -> dict[str, set[str]]:
        view = self._view()
        return {} if view is None else {n: set(view.sets[n]) for n in names if n in view.sets}

    def rule_put(self, table: int, mark: int) -> Outcome:
        return _outcome(self._own("правило маршрутизации по метке", lambda: self._ops().rule_put(table, mark)))

    def active_put(self, table: int, link: str) -> Outcome:
        return _outcome(self._own(f"маршрут таблицы {table} в {link}", lambda: self._ops().active_put(table, link)))

    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> Outcome:
        return _outcome(self._own(f"политика слота {slot}", lambda: self._ops().slot_put(table, slot, link, via)))

    def slot_drop(self, table: int, slot: int) -> Outcome:
        return _outcome(self._own(f"снятие политики слота {slot}", lambda: self._ops().slot_drop(table, slot)))

    def rfpeer_put(self, table: int, peer4: str | None) -> Outcome:
        return _outcome(self._own("правило линка пары", lambda: self._ops().rfpeer_put(table, peer4)))

    def policy_seen(self) -> PolicySeen:
        return _policy_seen(self._own("состояние политики маршрутизации", lambda: self._ops().policy_state()))

    # ── адреса в туннеле: таблица зоны своими руками, рендер общий с core ──────
    _lanmap_text: str | None = None            # текст последней постановки этим процессом (None — не ставили)

    def lanmap_put(self, entries: Sequence[LanEntry], space: str, prefixes: dict[int, str]) -> bool:
        core_lanmap.check_shapes(entries, space, prefixes, RoutingError)
        text = core_lanmap.render(entries, space, prefixes)
        if text == self._lanmap_text and (text or not self.lanmap_present()):
            return False
        if not text:
            if self.lanmap_present():
                self._nft(["delete", "table", core_lanmap.TABLE_FAMILY, core_lanmap.TABLE_NAME])
            self._lanmap_text = ""
            return True
        for args in (["-c", "-f", "-"], ["-f", "-"]):          # проверка — отказ словами nft, таблица не тронута
            proc = self._nft(args, stdin=text)
            if proc.returncode != 0:
                raise RoutingError(f"nft {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()[:300]}")
        self._lanmap_text = text
        base.log.info("routing: таблица %s поставлена", core_lanmap.TABLE)
        return True

    def lanmap_present(self) -> bool:
        proc = self._nft(["list", "tables"])
        if proc.returncode != 0:
            raise RoutingError("nft list tables: " + proc.stderr.decode(errors="replace").strip()[:200])
        return f"table {core_lanmap.TABLE}" in proc.stdout.decode(errors="replace").splitlines()

    # ── зонды и факты: в зоне своими руками, разбор общий с core ─────────────
    def probe(self, targets: Sequence[tuple[str, int]], timeout: int, mark: int) -> tuple[bool, int | None]:
        got = core_probe.probe_any([(str(h), int(p)) for h, p in targets], float(timeout), int(mark))
        return got.ok, got.ms

    def ping(self, addr: str, count: int, timeout: int) -> int | None:
        proc = _run(core_probe.ping_argv(addr, count, timeout), check=False,
                    timeout=int(core_probe.ping_budget(count, timeout)))
        return core_probe.parse_ping(proc.stdout.decode(errors="replace"))

    def facts(self, link: str | None, subnets: Sequence[str]) -> Facts:
        import json
        ip_ok = _ok(["ip", "-V"]) or _ok(["ip", "--version"])
        try:
            ver = _run(["dnsmasq", "--version"], check=False, timeout=base._PROBE_TIMEOUT)
            dnsmasq, nftset = core_probe.dnsmasq_build(ver.stdout.decode(errors="replace"))
            present = True
        except RoutingUnavailable:
            dnsmasq, nftset, present = "", False, False
        unit_ok = _unit_file(f"{config.ROUTING_DNSMASQ_SERVICE}.service")
        link_ok = None if not link else _ok(["ip", "link", "show", link])
        routes = []
        for net in subnets:
            proc = _run(["ip", "-j", "route", "show", net], check=False, timeout=base._PROBE_TIMEOUT)
            try:
                got = json.loads(proc.stdout.decode(errors="replace") or "[]") if proc.returncode == 0 else []
            except ValueError:
                got = []
            routes.append(core_probe.subnet_route_of(got if isinstance(got, list) else []))
        return Facts(ip_ok, present, dnsmasq, nftset, unit_ok, link_ok, tuple(routes))

    def peers(self, iface: str) -> list[dict]:
        from awgbot.infra import awg
        proc = _run(["awg", "show", iface, "dump"], check=False, timeout=base._PROBE_TIMEOUT)
        if proc.returncode != 0:
            raise RoutingError(f"awg show {iface}: {proc.stderr.decode(errors='replace').strip()[:200]}")
        return awg.parse_dump(proc.stdout.decode(errors="replace"))

    def live_addrs(self, iface: str) -> list[str]:
        proc = _run(["ip", "-4", "-o", "addr", "show", "dev", iface], check=False, timeout=base._PROBE_TIMEOUT)
        if proc.returncode != 0:
            return []
        return [tok for tok in proc.stdout.decode(errors="replace").split() if "/" in tok and tok.count(".") == 3]

    def peer_allowed_live(self, iface: str, pub: str, allowed: Sequence[str]) -> None:
        _run(["awg", "set", iface, "peer", pub, "allowed-ips", ",".join(allowed)])

    @staticmethod
    def _nft(args: list[str], stdin: str = ""):
        """nft зоны — тем же запуском команд, что и остальной гость (исполнитель зоны):
        бинарника нет — RoutingUnavailable (таблицы нет и быть не может: хост
        без nftables), срок вышел — RoutingError; код возврата — вызывающему."""
        return _run(["nft", *args], check=False, stdin=stdin.encode() if stdin else None, timeout=15)


def _named(name: str) -> str:
    if not table.is_name(name):
        raise RoutingError(f"имя набора {name!r} не годится")
    return name
