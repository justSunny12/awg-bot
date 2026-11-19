"""_exits.py — выходы переезда: отмена и завершение (смена основного интерфейса — `_promote`).

Отмена безопасна в любой момент: это путь отката всей затеи и страховка первого включения, когда администратор
проверяет переезд на себе, — но не поверх идущего включения или завершения (рычаг) и не пока пара мешает.
Переезд, затеянный сменой ядра, не отменяется. Двойники снимаются (`devices.twin_drop` старой записью: код
передачи, выданный в окне, возвращается ей), старый интерфейс остаётся основным.

Завершение: не переехавшие теряют связь — это цена завершения, и подтверждение называет их поимённо до нажатия
(тем же расчётом, что и само завершение: подтверждение не может разойтись с тем, что произойдёт). Потеря не
навсегда: двойники живы, вернуть человека значит выдать ему конфиг. Устройству без двойника (рождение сорвалось
при включении) двойник рождается сейчас, до закрытия пар: иначе повышение погасило бы интерфейс, на котором оно
живёт, а на новом его нет. Пара закрывается старой записью (`devices.twin_keep`: старая запись и её пир прочь,
двойник — единственная запись на своём интерфейсе; расход месяца уходящей записи переносит `traffic` сам).
Слот шлюза, чья строка — старая запись, сначала переезжает к двойнику (настройки шлюза — за новым ключом).
Не закрытая пара (служба хоста отказала) и не рождённый двойник — в `failed`: повтор завершения доберёт только
их (закрытые пар больше не имеют), а пока не закрыты все, повышения нет и переезд остаётся идущим.
"""
from __future__ import annotations

import logging

from awgbot.agent.devices.model import Device
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _promote, _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._start import birth
from awgbot.agent.migration._view import Names, Pairs, failed, handshakes, hold, migratable, pairs, window
from awgbot.agent.migration.model import (BLOCKED, NOT_RUNNING, DeviceName, Finished, FinishPreview, Orphan)
from awgbot.agent.peers.model import Iface
from awgbot.proto.errors import ApiError
from awgbot.proto.types import WgKey

log = logging.getLogger("awgbot.agent.migration")


def cancel(c: Ctx) -> int:
    hold(c)
    target = _state.driven(c)
    if target is not None:
        raise failed(BLOCKED, blocked="generation", generation=target)
    with c.lever("cancelling"):
        p = pairs(c)
        dropped = 0
        for origin in sorted(p.twins):
            try:
                if c.devices.twin_drop(origin):
                    dropped += 1
            except HostRefused as e:
                log.warning("переезд: двойник устройства %s не снят при отмене: %s", origin, e)
        with c.store.tx():
            c.store.running_put(False)
        c.store.cohort_drop()
        c.resolver.moving_cancel()
        return dropped


def _plan(c: Ctx, p: Pairs, win: Iface | None) -> tuple[list[tuple[Device, Device]], list[DeviceName], list[Device]]:
    """Пары к закрытию, кто ещё не переехал (поимённо) и старые записи без двойника."""
    hs = handshakes(c, p.twins.values())
    names = Names(c)
    closing: list[tuple[Device, Device]] = []
    dropped: list[DeviceName] = []
    for origin in sorted(p.twins):
        old, twin = p.by_id.get(origin), p.twin(origin)
        if old is None or twin is None:
            continue
        closing.append((old, twin))
        if hs.get(int(twin.id)) is None:
            dropped.append(names.of(old))
    twinless = [d for d in migratable(c, p, win) if int(d.id) not in p.twins]
    return closing, dropped, twinless


def finish_preview(c: Ctx) -> FinishPreview:
    closing, dropped, twinless = _plan(c, pairs(c), window(c))
    names = Names(c)
    return FinishPreview(pairs=len(closing), dropped=dropped, twinless=[names.of(d) for d in twinless])


def _keys(c: Ctx) -> dict[int, WgKey]:
    return {int(w.device): w.public_key for w in c.devices.wire()}


def _close(c: Ctx, old: Device, twin: Device, keys: dict[int, WgKey]) -> None:
    """Пара — к одной записи: слот шлюза старой записи — двойнику, затем старая запись и её пир прочь."""
    slot = c.slots.by_device(int(old.id))
    if slot is not None:
        c.slots.device_put(slot, int(twin.id))
        old_pub, new_pub = keys.get(int(old.id)), keys.get(int(twin.id))
        if old_pub is not None and new_pub is not None:
            c.slots.keep_device_moved(slot, old_pub, new_pub)
    c.devices.twin_keep(int(old.id))


def finish(c: Ctx) -> Finished:
    hold(c)
    if not _state.running(c):
        raise failed(NOT_RUNNING)
    with c.lever("finishing"):
        win = window(c)
        assert win is not None                                # переезд идёт — окно есть
        names = Names(c)
        left: list[DeviceName] = []
        closing, dropped, twinless = _plan(c, pairs(c), win)
        for dev in twinless:
            try:
                birth(c, int(dev.id), win)
            except (ApiError, HostRefused) as e:
                log.warning("переезд: двойник устройства %s не создан, завершение без повышения: %s", dev.id, e)
                left.append(names.of(dev))
        if twinless:
            closing, dropped, _ = _plan(c, pairs(c), win)   # рождённые — тоже пары к закрытию
        keys = _keys(c)
        closed = 0
        for old, twin in closing:
            try:
                _close(c, old, twin, keys)
                closed += 1
            except (ApiError, HostRefused) as e:
                log.warning("переезд: пара устройства %s не закрыта — доберёт повтор: %s", old.id, e)
                left.append(names.of(old))
        if left:
            return Finished(pairs=closed, dropped=dropped, failed=left)
        done = _promote.promote(c, win)
        if done is None:
            return Finished(pairs=closed, dropped=dropped, failed=left)
        return Finished(pairs=closed, dropped=dropped, failed=left, promoted=done.iface, restart_at=done.restart_at,
                        generation_next=done.generation_next)


def orphans(c: Ctx) -> list[Orphan]:
    """Двойники, пережившие переезд (отмена не смогла их снять, старая запись ушла мимо переезда), на которых
    успели подключиться: из пользовательских списков они скрыты, и администратору иначе негде о них вспомнить.
    Пока переезд идёт, сиротой не считается никто."""
    if _state.running(c):
        return []
    p = pairs(c)
    twins = [d for d in p.by_id.values() if d.twin_of is not None]
    hs = handshakes(c, [int(d.id) for d in twins])
    names = Names(c)
    return [Orphan(device=int(d.id), profile=names.profile(int(d.profile)), name=str(d.name))
            for d in sorted(twins, key=lambda d: int(d.id)) if hs.get(int(d.id)) is not None]


__all__ = ["cancel", "finish", "finish_preview", "orphans"]
