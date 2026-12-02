"""_exits.py — выходы переезда: отмена и завершение (смена основного интерфейса — `_promote`).

Отмена безопасна в любой момент: это путь отката всей затеи и страховка первого включения, когда администратор
проверяет переезд на себе, — но не поверх идущего включения или завершения (рычаг).
Переезд, затеянный сменой ядра, не отменяется. Связь двойников отмена не роняет: люди на них сидят прямо сейчас,
и рвать связь ради отката — ровно тот вред, которого отмена должна избежать. Двойники и их пиры остаются, выдача
возвращается к старым записям (окно закрыто — `devices` показывает людям первую запись пары), невыбранный код
передачи возвращается старой записи, второй интерфейс остаётся поднятым, старый — основным. Двойники, на которых
успели подключиться, — сироты (`orphans`): администратор решает по каждому; повторное включение берёт живых
двойников как есть и досоздаёт только недостающих. Ответ отмены — переехавшие устройства людей: двойник шлюза —
не устройство человека (как в `moved_devices`, чьё число показывает подтверждение).

Завершение: не переехавшие теряют связь — это цена завершения, и подтверждение называет их поимённо до нажатия
(тем же расчётом, что и само завершение: подтверждение не может разойтись с тем, что произойдёт). Шлюз среди них не
называется: он не человек, о шлюзе на прежнем аплинке говорит `slots.old_uplink`. Потеря не
навсегда: двойники живы, вернуть человека значит выдать ему конфиг. Устройству без двойника (рождение сорвалось
при включении) двойник рождается сейчас, до закрытия пар: иначе повышение погасило бы интерфейс, на котором оно
живёт, а на новом его нет. Пара закрывается старой записью (`devices.twin_keep`: старая запись и её пир прочь,
двойник — единственная запись на своём интерфейсе; расход месяца уходящей записи переносит `traffic` сам).
Слот шлюза, чья строка — старая запись, сначала переезжает к двойнику (настройки шлюза — за новым ключом).
Не закрытая пара (служба хоста отказала) и не рождённый двойник — в `failed`: повтор завершения доберёт только
их (закрытые пар больше не имеют), а пока не закрыты все, повышения нет и переезд остаётся идущим. Закрыты все —
переезд выключен до повышения; повышение не удалось — интерфейс окна остаётся поднятым, и следующие включение и
завершение (пар уже нет) повысят его.
"""
from __future__ import annotations

import logging

from awgbot.agent.devices.model import Device
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _promote, _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._start import birth
from awgbot.agent.migration._view import (Names, Pairs, failed, handshakes, migratable, moved_people,
                                         pairs, window)
from awgbot.agent.migration.model import (BLOCKED, NOT_RUNNING, DeviceName, Finished, FinishPreview, Orphan)
from awgbot.agent.peers.model import Iface
from awgbot.proto.errors import ApiError
from awgbot.proto.types import WgKey

log = logging.getLogger("awgbot.agent.migration")


def cancel(c: Ctx) -> int:
    target = _state.driven(c)
    if target is not None:
        raise failed(BLOCKED, blocked="generation", generation=target)
    with c.lever("cancelling"):
        p = pairs(c)
        moved = len(moved_people(c, p))
        for origin, twin in sorted(p.twins.items()):
            # невыбранный код передачи при рождении перешёл к двойнику — теперь обратно: двойник прячется, и
            # предъявление ссылки включило бы невидимую запись, а владелец видел бы устройство непереданным
            c.identity.code_retarget("holder", twin, origin)
        with c.store.tx():
            c.store.running_put(False)
        c.store.cohort_drop()
        c.resolver.moving_cancel()
        return moved


def _plan(c: Ctx, p: Pairs, win: Iface | None,
          names: Names) -> tuple[list[tuple[Device, Device]], list[DeviceName], list[Device]]:
    """Пары к закрытию, кто из людей ещё не переехал (поимённо) и старые записи без двойника. Имена — кэшем
    вызывающего: на один вызов операции имя профиля читается один раз."""
    hs = handshakes(c, p.twins.values())
    closing: list[tuple[Device, Device]] = []
    dropped: list[DeviceName] = []
    for origin in sorted(p.twins):
        old, twin = p.by_id.get(origin), p.twin(origin)
        if old is None or twin is None:
            continue
        closing.append((old, twin))
        if hs.get(int(twin.id)) is None and not old.gateway:
            dropped.append(names.of(old))
    twinless = [d for d in migratable(c, p, win) if int(d.id) not in p.twins]
    return closing, dropped, twinless


def finish_preview(c: Ctx) -> FinishPreview:
    names = Names(c)
    closing, dropped, twinless = _plan(c, pairs(c), window(c), names)
    return FinishPreview(pairs=len(closing), dropped=dropped, twinless=[names.of(d) for d in twinless])


def _keys(c: Ctx) -> dict[int, WgKey]:
    return {int(w.device): w.public_key for w in c.devices.wire()}


def _close(c: Ctx, old: Device, twin: Device, keys: dict[int, WgKey]) -> None:
    """Пара — к одной записи: слот шлюза старой записи — двойнику, затем старая запись и её пир прочь. Старая
    запись не ушла (служба хоста не сняла пир) — слот возвращается на неё: пара остаётся как была, и отмена
    переезда не оставит слот на спрятанном двойнике."""
    slot = c.slots.by_device(int(old.id))
    old_pub, new_pub = keys.get(int(old.id)), keys.get(int(twin.id))
    if slot is not None:
        c.slots.device_put(slot, int(twin.id))
        if old_pub is not None and new_pub is not None:
            c.slots.keep_device_moved(slot, old_pub, new_pub)
    try:
        c.devices.twin_keep(int(old.id))
    except (ApiError, HostRefused):
        if slot is not None:
            try:
                c.slots.device_put(slot, int(old.id))
                if old_pub is not None and new_pub is not None:
                    c.slots.keep_device_moved(slot, new_pub, old_pub)
            except (ApiError, HostRefused) as e:
                log.warning("переезд: слот %s не возвращён на прежнюю запись устройства: %s", slot, e)
        raise


def finish(c: Ctx) -> Finished:
    if not _state.running(c):
        raise failed(NOT_RUNNING)
    with c.lever("finishing"):
        win = window(c)
        assert win is not None                                # переезд идёт — окно есть
        names = Names(c)
        left: list[DeviceName] = []
        closing, dropped, twinless = _plan(c, pairs(c), win, names)
        for dev in twinless:
            try:
                birth(c, int(dev.id), win)
            except (ApiError, HostRefused) as e:
                log.warning("переезд: двойник устройства %s не создан, завершение без повышения: %s", dev.id, e)
                left.append(names.of(dev))
        if twinless:
            closing, dropped, _ = _plan(c, pairs(c), win, names)   # рождённые — тоже пары к закрытию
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
        # все пары закрыты — переезд кончился, что бы ни ответило повышение (как в выпуске 4.2.0: не повышенный
        # интерфейс окна остаётся поднятым, и переезд с ним можно начать и завершить снова)
        with c.store.tx():
            c.store.running_put(False)
        c.store.cohort_drop()
        done = _promote.promote(c, win)
        if done is None:
            return Finished(pairs=closed, dropped=dropped, failed=left)
        return Finished(pairs=closed, dropped=dropped, failed=left, promoted=done.iface, restart_at=done.restart_at,
                        generation_next=done.generation_next)


def orphans(c: Ctx) -> list[Orphan]:
    """Двойники, пережившие отмену, на которых успели подключиться: из пользовательских списков они скрыты, и
    администратору иначе негде о них вспомнить, чтобы решать по каждому. Пока переезд идёт, сиротой не считается
    никто."""
    if _state.running(c):
        return []
    p = pairs(c)
    twins = [d for d in p.by_id.values() if d.twin_of is not None]
    hs = handshakes(c, [int(d.id) for d in twins])
    names = Names(c)
    return [Orphan(device=int(d.id), profile=names.profile(int(d.profile)), name=str(d.name),
                   gateway=bool(d.gateway))
            for d in sorted(twins, key=lambda d: int(d.id)) if hs.get(int(d.id)) is not None]


__all__ = ["cancel", "finish", "finish_preview", "orphans"]
