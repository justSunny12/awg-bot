"""backend.py — кто держит таблицу транзита и политику маршрутизации: core на
хосте или сам процесс у гостя.

Маркировка транзита — таблица nftables `inet awg_bot_route` (устройство — в
`core/route/table.py`); политика — правила выбора таблиц и маршруты таблиц
фичи и слотов (`core/route/policy.py`). На хосте их образы держит и ставит
core: команды этого слоя — правки образов через его сокет. Гостевой экземпляр
(резерв: бот второй стороны в зоне) к core хоста не ходит — у него своя
таблица и своя политика в сетевом пространстве зоны, и ставит он их сам, тем
же устройством: образ таблицы при первом обращении читается из ядра зоны, так
что перезапуск гостя маркировку не сбрасывает; образ политики живёт в памяти
гостя, и первая правка после перезапуска ставит недостающее (стоящее не
трогается).

Оба исполнителя отвечают одинаково: правка — изменился ли образ; отказ —
`RoutingError`, нет инструментов или core — `RoutingUnavailable`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

from awgbot.common import config
from awgbot.core.desired import Image as Held
from awgbot.core.desired import digest
from awgbot.core.os.host import Done, tail
from awgbot.core.route import lanmap as core_lanmap
from awgbot.core.route import lists as route_lists
from awgbot.core.route import table
from awgbot.core.route.model import DomainList, LanEntry, LanPrefix, Rule
from awgbot.core.route.policy import PolicyOps
from awgbot.core.route.table import Image, View
from awgbot.infra import coreclient
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.types import Applied

from . import base
from .base import RoutingError, RoutingUnavailable


@dataclass(frozen=True)
class Seen:
    """Таблица транзита со слов ядра."""
    table: bool
    sets: dict[str, int]                           # набор → сколько в нём адресов
    rules: int
    hooks: tuple[str, ...]
    clamps: tuple[str, ...]


@dataclass(frozen=True)
class PolicySeen:
    """Политика маршрутизации со слов ядра."""
    rule: bool                                     # правило «метка → таблица фичи» стоит
    route: str | None                              # линк маршрута по умолчанию таблицы фичи; None — маршрута нет
    slots: dict[int, tuple[bool, str | None]]      # слот → (правило стоит, линк маршрута его таблицы)
    rfpeer: str | None                             # адрес второй стороны, чьё правило линка пары стоит; нет — None


Outcome = tuple[bool, tuple[str, ...]]             # правка политики: (образ изменился, что не встало)


class Backend(Protocol):
    def dst_ensure(self, name: str) -> bool: ...
    def src_put(self, name: str, addrs: Sequence[str]) -> bool: ...
    def set_del(self, name: str) -> bool: ...
    def rules_put(self, pairs: Sequence[tuple[str, str]], mark: int) -> bool: ...
    def hooks_put(self, subnets: Sequence[str]) -> bool: ...
    def clamp_add(self, link: str) -> bool: ...
    def domains_put(self, lists: Sequence[tuple[str, Sequence[str]]]) -> bool: ...
    def seen(self) -> Seen: ...
    def members(self, names: Sequence[str]) -> dict[str, set[str]]: ...
    def rule_put(self, table: int, mark: int) -> Outcome: ...
    def active_put(self, table: int, link: str) -> Outcome: ...
    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> Outcome: ...
    def slot_drop(self, table: int, slot: int) -> Outcome: ...
    def rfpeer_put(self, table: int, peer4: str | None) -> Outcome: ...
    def policy_seen(self) -> PolicySeen: ...
    def lanmap_put(self, entries: Sequence[LanEntry], space: str, prefixes: dict[int, str]) -> bool: ...
    def lanmap_present(self) -> bool: ...


# ─────────────────────────────────────────────────────────────────────────────
# Хост: образ держит core
# ─────────────────────────────────────────────────────────────────────────────

def _refused(what: str, e: Exception) -> RoutingError:
    name = getattr(e, "name", type(e).__name__)
    data = getattr(e, "data", {})
    why, cmd, tail = data.get("why"), data.get("cmd"), data.get("tail")
    text = f"{what}: core отказал ({name}{', ' + str(why) if why else ''})"
    if cmd:
        text += f" — {cmd}" + (f": {tail}" if tail else "")
    return (RoutingUnavailable if name == "unavailable" else RoutingError)(text)


class ViaCore:
    def _call(self, what: str, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except RemoteError as e:
            raise _refused(what, e) from None
        except ValueError as e:                    # аргумент не по договору — до core не дошёл
            raise RoutingError(f"{what}: {e}") from None

    def dst_ensure(self, name: str) -> bool:
        return bool(self._call(f"набор {name}", lambda: coreclient.route().dst_ensure(name)))

    def src_put(self, name: str, addrs: Sequence[str]) -> bool:
        return bool(self._call(f"набор {name}", lambda: coreclient.route().src_put(name, tuple(addrs))))

    def set_del(self, name: str) -> bool:
        return bool(self._call(f"снятие набора {name}", lambda: coreclient.route().set_del(name)))

    def rules_put(self, pairs: Sequence[tuple[str, str]], mark: int) -> bool:
        rules = tuple(Rule(s, d) for s, d in pairs)
        return bool(self._call("правила маркировки", lambda: coreclient.route().rules_put(rules, mark)))

    def hooks_put(self, subnets: Sequence[str]) -> bool:
        return bool(self._call("рубильник маркировки", lambda: coreclient.route().hooks_put(tuple(subnets))))

    def clamp_add(self, link: str) -> bool:
        return bool(self._call(f"подрезка MSS на {link}", lambda: coreclient.route().clamp_add(link)))

    def domains_put(self, lists: Sequence[tuple[str, Sequence[str]]]) -> bool:
        items = tuple(DomainList(name, tuple(domains)) for name, domains in lists)
        return bool(self._call("списки доменов резолвера", lambda: coreclient.route().domains_put(items)))

    def seen(self) -> Seen:
        st = self._call("состояние транзита", lambda: coreclient.route().state())
        return Seen(st.table, {s.name: s.count for s in st.sets}, st.rules, tuple(st.hooks), tuple(st.clamps))   # type: ignore[attr-defined]

    def members(self, names: Sequence[str]) -> dict[str, set[str]]:
        got = self._call("состав наборов", lambda: coreclient.route().members(tuple(names)))
        return {m.name: set(m.addrs) for m in got}   # type: ignore[attr-defined]

    def rule_put(self, table: int, mark: int) -> Outcome:
        return _outcome(self._call("правило маршрутизации по метке", lambda: coreclient.route().rule_put(table, mark)))

    def active_put(self, table: int, link: str) -> Outcome:
        return _outcome(self._call(f"маршрут таблицы {table} в {link}", lambda: coreclient.route().active_put(table, link)))

    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> Outcome:
        return _outcome(self._call(f"политика слота {slot}", lambda: coreclient.route().slot_put(table, slot, link, via)))

    def slot_drop(self, table: int, slot: int) -> Outcome:
        return _outcome(self._call(f"снятие политики слота {slot}", lambda: coreclient.route().slot_drop(table, slot)))

    def rfpeer_put(self, table: int, peer4: str | None) -> Outcome:
        return _outcome(self._call("правило линка пары", lambda: coreclient.route().rfpeer_put(table, peer4)))

    def policy_seen(self) -> PolicySeen:
        return _policy_seen(self._call("состояние политики маршрутизации", lambda: coreclient.route().policy_state()))

    def lanmap_put(self, entries: Sequence[LanEntry], space: str, prefixes: dict[int, str]) -> bool:
        pref = tuple(LanPrefix(int(s), p) for s, p in sorted(prefixes.items()))
        return bool(self._call("таблица адресов в туннеле",
                               lambda: coreclient.route().lanmap_put(tuple(entries), space, pref)))

    def lanmap_present(self) -> bool:
        return bool(self._call("таблица адресов в туннеле", lambda: coreclient.route().lanmap_present()))


def _outcome(res) -> Outcome:
    return bool(res.changed), tuple(str(x) for x in res.failed)


def _policy_seen(st) -> PolicySeen:
    return PolicySeen(bool(st.rule), st.route, {int(s.slot): (bool(s.rule), s.route) for s in st.slots}, st.rfpeer)


# ─────────────────────────────────────────────────────────────────────────────
# Гость: таблица в пространстве зоны — своими руками
# ─────────────────────────────────────────────────────────────────────────────

class _ZoneHost:
    """Хост для политики гостя: программы зоны запускает этот же процесс тем
    же путём, что и остальные команды слоя (`base._host`: перевод отсутствия
    программы и срока в ошибки слоя), а отвечает по договору `Host` core."""
    def run(self, argv, *, timeout: float, stdin: bytes | None = None, env=None, ok=(0,)) -> Done:
        try:
            proc = base._host(list(argv), check=False, input_data=stdin, timeout=max(1, int(timeout)))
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
            self._policy = PolicyOps(_ZoneHost(), _Memory())   # type: ignore[arg-type]
        return self._policy

    def _own(self, what: str, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except ApiError as e:
            raise _refused(what, e) from None

    def _view(self) -> View | None:
        proc = base._host(["nft", "-j", "list", "table", table.FAMILY, table.TABLE], check=False,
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
            base._host(["nft", "-f", "-"], input_data=table.render(after, have=gone).encode("ascii"))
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
        проверкой формы), в файл зоны и с рестартом резолвера гостя."""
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

    @staticmethod
    def _nft(args: list[str], stdin: str = ""):
        """nft зоны — тем же запуском команд, что и остальной гость (`base._host`):
        бинарника нет — RoutingUnavailable (таблицы нет и быть не может: хост
        без nftables), срок вышел — RoutingError; код возврата — вызывающему."""
        return base._host(["nft", *args], check=False, input_data=stdin.encode() if stdin else None, timeout=15)


def _named(name: str) -> str:
    if not table.is_name(name):
        raise RoutingError(f"имя набора {name!r} не годится")
    return name


_core = ViaCore()
_zone = InZone()


def get() -> Backend:
    """Исполнитель этого процесса: у гостя — свой, в остальных случаях — core."""
    return _zone if config.GUEST else _core
