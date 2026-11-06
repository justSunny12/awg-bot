"""sets.py — наборы адресов таблицы транзита."""

from __future__ import annotations

from typing import Optional

from . import backend, base

LEARNED = "hash:net"        # вид набора назначений: наполняет резолвер, бот состав не трогает
OWNED = "hash:ip"           # вид набора устройств: состав ведёт бот
# Названия видов остались от ipset: так вызывающие отличают набор, который
# наполняет резолвер, от набора, состав которого пишет бот. В таблице nftables
# оба — наборы адресов IPv4.


def ensure_set(name: str, kind: str, exists: bool = False) -> None:
    """Создать набор, если его нет. Содержимое НЕ трогает.

    Для наборов назначений это единственная допустимая операция со стороны бота:
    наполняет их резолвер по мере ответов, и любая перезапись стирала бы всё
    накопленное. Бот отвечает лишь за то, чтобы набор существовал к моменту,
    когда на него сошлётся правило или строка конфига резолвера.
    exists=True — вызывающий уже видел набор в снимке: обращение не нужно.
    """
    if exists:
        return
    if kind == LEARNED:
        backend.get().dst_ensure(name)
    elif name not in backend.get().seen().sets:
        backend.get().src_put(name, ())


def snapshot_sets(only: Optional[list[str]] = None) -> Optional[dict[str, set[str]]]:
    """Состав наборов; None — не смогли прочитать (тогда вызывающий пересобирает
    всё безусловно). С only — имена всех наборов и состав только перечисленных:
    вычитывать тысячи адресов наборов назначений ради имён незачем."""
    try:
        names = list(backend.get().seen().sets)
        wanted = names if only is None else [n for n in only if n in names]
        members = backend.get().members(wanted)
    except base.RoutingError:
        return None
    return {name: members.get(name, set()) for name in names}


def list_sets() -> list[str]:
    try:
        return sorted(backend.get().seen().sets)
    except base.RoutingError:
        return []


def replace_members(name: str, kind: str, members, current=None) -> None:
    """Заменить состав набора устройств — одной операцией ядра, без окна, в
    котором набор пуст (в это окно трафик ушёл бы мимо маршрута).

    current — состав набора из снимка (None — снимка нет или набора в нём нет).
    Совпадает с желаемым — обращение не нужно.
    """
    members = list(members)
    if current is not None and set(members) == set(current):
        return
    backend.get().src_put(name, members)


def destroy_set(name: str) -> None:
    try:
        backend.get().set_del(name)
    except base.RoutingError as e:
        base.log.info("routing: набор %s не снят: %s", name, e)
