"""backend.py — кто держит таблицу транзита и политику маршрутизации: core на
хосте или сам процесс у гостя.

Маркировка транзита — таблица nftables `inet awg_bot_route` (устройство — в
`core/route/table.py`); политика — правила выбора таблиц и маршруты таблиц
фичи и слотов (`core/route/policy.py`). На хосте их образы держит и ставит
core: команды этого слоя — правки образов через его сокет (`ViaCore`).
Гостевой экземпляр (резерв: бот второй стороны в зоне) к core хоста не ходит —
у него своя таблица и своя политика в сетевом пространстве зоны, и ставит он
их сам, тем же устройством (`inzone.InZone`).

Оба исполнителя отвечают одинаково: правка — изменился ли образ; отказ —
`RoutingError`, нет инструментов или core — `RoutingUnavailable`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

from awgbot.common import config
from awgbot.core.route.model import DomainList, Facts, LanEntry, LanPrefix, ProbeTarget, Rule
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError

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
    def probe(self, targets: Sequence[tuple[str, int]], timeout: int, mark: int) -> tuple[bool, int | None]: ...
    def ping(self, addr: str, count: int, timeout: int) -> int | None: ...
    def facts(self, link: str | None, subnets: Sequence[str]) -> Facts: ...
    def peers(self, iface: str) -> list[dict]: ...
    def live_addrs(self, iface: str) -> list[str]: ...
    def peer_allowed_live(self, iface: str, pub: str, allowed: Sequence[str]) -> None: ...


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
    # перегрузка и срок — «не узнать», как и недоступность: зонд не должен читать их как
    # молчание шлюза и вести счёт к переключению на резервный слот
    unknown = name in ("unavailable", "busy", "timeout") or (name == "failed" and why == "timeout")
    return (RoutingUnavailable if unknown else RoutingError)(text)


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

    # ── зонды и факты обвязки: core отвечает фактом ──────────────────────────
    def probe(self, targets: Sequence[tuple[str, int]], timeout: int, mark: int) -> tuple[bool, int | None]:
        got = self._call("зонд наружу", lambda: coreclient.route().probe(
            tuple(ProbeTarget(str(h), int(p)) for h, p in targets), int(timeout), int(mark)))
        return bool(got.ok), got.ms   # type: ignore[attr-defined]

    def ping(self, addr: str, count: int, timeout: int) -> int | None:
        got = self._call(f"пинг {addr}", lambda: coreclient.route().ping(addr, int(count), int(timeout)))
        return int(got) if got is not None else None   # type: ignore[arg-type]

    def facts(self, link: str | None, subnets: Sequence[str]) -> Facts:
        return self._call("обвязка транзита", lambda: coreclient.route().facts(link or None, tuple(subnets)))   # type: ignore[return-value]

    def peers(self, iface: str) -> list[dict]:
        got = self._call(f"пиры {iface}", lambda: coreclient.iface().show(iface))
        return [{"public_key": p.pub, "endpoint": p.endpoint, "allowed_ips": ",".join(p.allowed),
                 "last_handshake": p.handshake, "rx": p.rx, "tx": p.tx} for p in got]   # type: ignore[attr-defined]

    def live_addrs(self, iface: str) -> list[str]:
        return [str(a) for a in self._call(f"адреса {iface}", lambda: coreclient.iface().live_addrs(iface))]   # type: ignore[attr-defined]

    def peer_allowed_live(self, iface: str, pub: str, allowed: Sequence[str]) -> None:
        self._call(f"AllowedIPs пира {iface}", lambda: coreclient.iface().peer_allowed_live(iface, pub, tuple(allowed)))


def _outcome(res) -> Outcome:
    return bool(res.changed), tuple(str(x) for x in res.failed)


def _policy_seen(st) -> PolicySeen:
    return PolicySeen(bool(st.rule), st.route, {int(s.slot): (bool(s.rule), s.route) for s in st.slots}, st.rfpeer)

from .inzone import InZone  # noqa: E402 — исполнитель гостя: таблица, политика и зонды в пространстве зоны


_core = ViaCore()
_zone = InZone()


def get() -> Backend:
    """Исполнитель этого процесса: у гостя — свой, в остальных случаях — core."""
    return _zone if config.GUEST else _core
