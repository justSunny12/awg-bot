"""server.py — причины отказа сервера и их порядок."""
from __future__ import annotations

import re
from typing import Final, Iterator

from awgbot.proto.types import bot_token

from .. import target
from ..site import Site
from ..source import host, interfaces
from ..source.env import ENV
from ..source.interfaces import AWG_STATE, Iface, Server, setting
from . import dns
from .common import About, conf, moves, recovery, space, table, unknown
from .frame import Check, Code

SLOTS: Final = 15                                       # слотов с локальной сетью у 5.0.0
TABLE_SPARE: Final = 30                                 # за номером таблицы — по одной на слот
_GEN_MAX: Final = 1000
_KEY_SHOWN: Final = 8                                   # знаков открытого ключа: пира по ним узнают
_PREFIX: Final = re.compile(r"(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?!$)|$)){3}", re.ASCII)


def admin(site: Site) -> int | None:
    """Номер администратора; `None` — его нет или он не число."""
    raw = site.env.get("ADMIN_ID") or ""
    return int(raw) if raw.isascii() and raw.isdecimal() and 0 < int(raw) < 2 ** 63 else None


def fw_trial(a: About) -> Iterator[str]:
    if a.units[host.FW_TRIAL].active not in ("inactive", "failed"):
        yield host.FW_TRIAL


def phrase(a: About) -> Iterator[str]:
    if not list(a.state.of("backup_passphrase")):
        yield "backup_passphrase"


def bot(a: About) -> Iterator[str]:
    if not bot_token(a.site.env.get("BOT_TOKEN") or ""):
        yield f"{ENV}: BOT_TOKEN"
    if admin(a.site) is None:
        yield f"{ENV}: ADMIN_ID"


def tables(a: About) -> Iterator[str]:
    found = a.site.conf.get("app.routing.table")
    if found is not None and not table(found, TABLE_SPARE):
        yield str(found) if isinstance(found, int) else "app.routing.table"


def _generation(found: Server) -> Iterator[str]:
    def number(raw: str | None) -> int | None:
        return int(raw) if raw and raw.isascii() and raw.isdecimal() and 0 < int(raw) <= _GEN_MAX else None
    applied, target = number(found.gen_applied), number(found.gen_target)
    if applied is None:
        yield f"{AWG_STATE}: AWG_GENERATION_APPLIED"
    # цели нет — окно готовили руками
    elif found.window_name and found.gen_target is not None and (target is None or target <= applied):
        yield f"{AWG_STATE}: AWG_GENERATION_TARGET"


def _window(a: About, found: Server, main: Iface | None) -> Iterator[str]:
    """Окно переезда: задано целиком, со своим файлом, портом, ключом и подсетью /24."""
    name, prefix = found.window_name, found.window_prefix.rstrip(".")
    if not name and not prefix:
        return
    if not name or name == found.name:
        yield "app.awg.migration_interface"
    if not _PREFIX.fullmatch(prefix) or prefix == setting(a.site.conf, "app.network.subnet_prefix", "10.8.1").rstrip("."):
        yield "app.awg.migration_subnet_prefix"
    if name and found.window is None:
        yield f"{a.site.awg_dir}/{name}.conf"
    if found.window and main:
        if not any(x.startswith(f"{prefix}.") and x.endswith("/24") for x in found.window.addresses):
            yield f"{found.window.path}: Address"
        if found.window.port is None or found.window.port == main.port:
            yield f"{found.window.path}: ListenPort"
        if found.window.key_print == main.key_print:
            yield f"{found.window.path}: PrivateKey"


def _peers(a: About, found: Server) -> Iterator[str]:
    """Пиры, которых 5.0.0 на интерфейсе не оставит: взять она может только один свой `/32`, а у пира вне базы он ещё и
    должен быть свободен. Без них не сошлось бы и число пиров после переключения."""
    taken = {str(d["address"]): str(d["public_key"]) for d in a.base.rows("devices", ("address", "public_key"))}
    known = set(taken.values())
    for one in found.own():
        name = one.path.rpartition("/")[2].removesuffix(".conf")
        for peer in one.peers:
            if peer.probe():
                continue
            address = target.peer_address(one.addresses, peer.allowed)
            if address is None or (peer.public not in known and taken.setdefault(address, peer.public) != peer.public):
                yield f"peer:{name}/{peer.public[:_KEY_SHOWN]}"


def iface(a: About) -> Iterator[str]:
    """Интерфейсы, поколение и линки: настройки, файлы и база об одном и том же."""
    found = interfaces.server(a.site.conf, a.base, a.site.tree)
    if found.main is None:
        yield f"{a.site.awg_dir}/{found.name}.conf"
    yield from _generation(found)
    yield from _window(a, found, found.main)
    if found.main and (found.window or not found.window_name):      # без файла «нет пира» у каждого устройства
        yield from (f"device:{n}" for n in found.strays)
        yield from _peers(a, found)
    for slot in found.slots:
        # обвязки маршрутизации нет — имя линка первого слота настройкой не названо
        link = (found.gw_interface or interfaces.LINK_IF) if slot.id == 1 else f"{interfaces.LINK_IF}{slot.id}"
        if not 1 <= slot.id <= SLOTS or slot.link_if != link:
            yield f"slot:{slot.id}"
        elif not target.link_named(slot.link_if):
            yield f"link:{slot.link_if}"


def waiting(a: About) -> tuple[str, ...]:
    """Шлюзы, не закончившие обновление: не отказ, иначе молчащий шлюз запер бы перенос навсегда."""
    return tuple(m.where.rpartition("_")[2] for m in a.moves if m.code == "slot_update" and m.stage != "done")


def restore(a: About) -> Iterator[str]:
    """`running` — идёт прямо сейчас; иначе — что осталось от недоведённого."""
    marks = [*moves("restore")(a)]
    yield from ("running",) if marks and _running(a) else marks


def _running(a: About) -> bool:
    return any(m.where.endswith("/update-running") and m.stage == "active" for m in a.moves)


def update(a: About) -> Iterator[str]:
    """Тот же замок держит и восстановление: его метки рядом — значит, идёт оно, и назовёт его `restore`."""
    by_restore = any(moves("restore")(a))
    yield from (w for w in moves("update")(a) if not (by_restore and w.endswith("/update-running")))


# `moving` раньше `pair`: посреди переезда 4.2.0 удалить резерв не даёт, и совет «удалите» был бы впустую
CHECKS: Final[tuple[tuple[Code, Check[About]], ...]] = (
    ("moving", moves("moving")), ("pair", moves("pair")), ("fw_trial", fw_trial), ("update", update), ("restore", restore),
    ("join", moves("join")), ("rekey", moves("rekey")), ("generation", moves("generation")), ("phrase", phrase),
    ("space", space), ("unknown", unknown), ("conf", conf), ("bot", bot), ("table", tables), ("iface", iface),
    ("dns_busy", dns.busy), ("recovery", recovery))
