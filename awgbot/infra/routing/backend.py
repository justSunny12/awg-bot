"""backend.py — кто держит таблицу транзита: core на хосте или сам процесс у гостя.

Маркировка транзита — таблица nftables `inet awg_bot_route` (устройство — в
`core/route/table.py`). На хосте её образ держит и ставит core: команды этого
слоя — правки образа через его сокет. Гостевой экземпляр (резерв: бот второй
стороны в зоне) к core хоста не ходит — у него своя таблица в сетевом
пространстве зоны, и ставит он её сам, тем же образом и тем же текстом
операции; образ при первом обращении читается из ядра зоны, так что
перезапуск гостя маркировку не сбрасывает.

Оба исполнителя отвечают одинаково: правка — изменился ли образ; отказ —
`RoutingError`, нет инструментов или core — `RoutingUnavailable`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

from awgbot.common import config
from awgbot.core.route import lists as route_lists
from awgbot.core.route import table
from awgbot.core.route.model import DomainList, Rule
from awgbot.core.route.table import Image, View
from awgbot.infra import coreclient
from awgbot.proto.errors import ApiError, RemoteError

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


# ─────────────────────────────────────────────────────────────────────────────
# Гость: таблица в пространстве зоны — своими руками
# ─────────────────────────────────────────────────────────────────────────────

class InZone:
    def __init__(self) -> None:
        self._lock = threading.Lock()              # образ правится и ставится одним шагом
        self._image: Image | None = None           # образ таблицы зоны; первый раз — из ядра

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


def _named(name: str) -> str:
    if not table.is_name(name):
        raise RoutingError(f"имя набора {name!r} не годится")
    return name


_core = ViaCore()
_zone = InZone()


def get() -> Backend:
    """Исполнитель этого процесса: у гостя — свой, в остальных случаях — core."""
    return _zone if config.GUEST else _core
