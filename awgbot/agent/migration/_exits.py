"""_exits.py — выходы переезда: отмена и завершение (смена основного интерфейса — `_promote`).

Отмена безопасна в любой момент идущего переезда: это путь отката всей затеи и страховка первого включения, когда
администратор проверяет переезд на себе, — но не поверх идущего включения или завершения (рычаг); переезд не идёт —
`not_running`. Возврат кодов передачи, выключение и состав — одной транзакцией; резолвер не трогается: адрес DNS
двойников остаётся слушаться (повторное включение поставит его же).
Переезд, затеянный сменой ядра, не отменяется. Связь двойников отмена не роняет: люди на них сидят прямо сейчас,
и рвать связь ради отката — ровно тот вред, которого отмена должна избежать. Двойники и их пиры остаются, выдача
возвращается к старым записям (окно закрыто — `devices` показывает людям первую запись пары), невыбранный код
передачи возвращается старой записи, второй интерфейс остаётся поднятым, старый — основным. Двойники, на которых
успели подключиться, — сироты (`orphans`): администратор решает по каждому; повторное включение берёт живых
двойников как есть и досоздаёт только недостающих. Ответ отмены — переехавшие устройства людей: двойник шлюза —
не устройство человека (как в `Progress.moved`, чьё число показывает подтверждение).

Завершение: не переехавшие теряют связь — это цена завершения, и подтверждение называет их поимённо до нажатия
(тем же расчётом, что и само завершение: подтверждение не может разойтись с тем, что произойдёт). Кто переехал,
судится по отметкам связи в базе; такт опроса пишет их раз в несколько минут, и устройство, подключившееся к новому
интерфейсу только что, иначе было бы названо среди тех, кто перестанет работать. План — чтение и базу не пишет:
свежесть его — забота вызывающего (бот зовёт `traffic.poll_now` перед чтением плана). Завершение само зовёт тот же
опрос перед судом; опрос не удался — суд по отметкам, что уже есть в базе, без отказа. Шлюз среди них не
называется: он не человек, о шлюзе на прежнем аплинке говорит `slots.old_uplink`. Потеря не
навсегда: двойники живы, вернуть человека значит выдать ему конфиг. Устройству без двойника (рождение сорвалось
при включении) двойник рождается сейчас, до закрытия пар: иначе повышение погасило бы интерфейс, на котором оно
живёт, а на новом его нет. Пара закрывается старой записью (`devices.twin_keep`: старая запись и её пир прочь,
двойник — единственная запись на своём интерфейсе; расход месяца уходящей записи переносит `traffic` сам).
Слот шлюза, чья строка — старая запись, сначала переезжает к двойнику (настройки шлюза — за новым ключом).
Не закрытая пара (служба хоста отказала) и не рождённый двойник — в `failed`: повтор завершения доберёт только
их (закрытые пар больше не имеют), а пока не закрыты все, повышения нет и переезд остаётся идущим. Устройство,
родившееся на прежнем основном после плана (пока пары закрывались), ловит сверка по базе в транзакции повышения: оно
тоже в `failed`, повышения нет. Закрыты все —
переезд выключен той же транзакцией, что ставит отметки повышения (`_promote`); повышение не удалось (или файл
поколения не прочитан) — интерфейс окна остаётся поднятым, и следующие включение и завершение (пар уже нет) повысят
его.
"""
from __future__ import annotations

import logging

from awgbot.agent.devices.model import Device
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _promote, _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._start import birth
from awgbot.agent.migration._view import (Pairs, failed, handshakes, migratable, moved_people, on_former, pairs,
                                          window, window_name)
from awgbot.agent.migration.model import BLOCKED, NOT_RUNNING, Finished, FinishPlan
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, WgKey

log = logging.getLogger("awgbot.agent.migration")


def cancel(c: Ctx) -> int:
    if not _state.running(c):
        raise failed(NOT_RUNNING)
    target = _state.driven(c)
    if target is not None:
        raise failed(BLOCKED, blocked="generation", generation=target)
    with c.lever("cancelling"):
        p = pairs(c)
        moved = len(moved_people(c, p))
        # одной транзакцией: отказ посреди не оставляет полуотменённого переезда. Резолвер не трогается —
        # двойники с людьми живут дальше, и адрес их DNS должен отвечать
        with c.store.tx():
            for origin, twin in sorted(p.twins.items()):
                # невыбранный код передачи при рождении перешёл к двойнику — теперь обратно: двойник прячется, и
                # предъявление ссылки включило бы невидимую запись, а владелец видел бы устройство непереданным
                c.identity.code_retarget("holder", twin, origin)
            c.store.running_put(False)
            c.store.cohort_drop()
        return moved


def _plan(c: Ctx, p: Pairs, win: str | None) -> tuple[list[tuple[Device, Device]], list[int], list[Device]]:
    """Пары к закрытию, кто из людей ещё не переехал (номерами двойников — после завершения это единственная
    запись устройства) и старые записи без двойника."""
    hs = handshakes(c, p.twins.values())
    closing: list[tuple[Device, Device]] = []
    dropped: list[int] = []
    for origin in sorted(p.twins):
        old, twin = p.by_id.get(origin), p.twin(origin)
        if old is None or twin is None:
            continue
        closing.append((old, twin))
        if hs.get(int(twin.id)) is None and not old.gateway:
            dropped.append(int(twin.id))
    twinless = [d for d in migratable(c, p, win) if int(d.id) not in p.twins]
    return closing, dropped, twinless


def _fresh(c: Ctx) -> None:
    """Связь перечитывается до суда о переехавших (опрос моложе порога трафика — не повторяется); отказ любого
    рода — суд по отметкам базы."""
    try:
        c.traffic.poll_now()
    except Exception as e:                                  # noqa: BLE001 — суд по базе, как без опроса
        log.warning("переезд: связь не перечитана — суд по отметкам последнего опроса: %s", e)


def finish_plan(c: Ctx) -> FinishPlan:
    p, name = pairs(c), window_name(c)
    closing, dropped, twinless = _plan(c, p, name)
    return FinishPlan(pairs=len(closing), dropped=dropped, twinless=[int(d.id) for d in twinless],
                      stay=sorted(int(d.id) for d in on_former(c, p, name)))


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
        left: list[int] = []
        _fresh(c)
        closing, dropped, twinless = _plan(c, pairs(c), str(win.name))
        for dev in twinless:
            try:
                birth(c, int(dev.id), win)
            except (ApiError, HostRefused) as e:
                log.warning("переезд: двойник устройства %s не создан, завершение без повышения: %s", dev.id, e)
                left.append(int(dev.id))
        if twinless:
            closing, dropped, _ = _plan(c, pairs(c), str(win.name))   # рождённые — тоже пары к закрытию
        keys = _keys(c)
        closed = 0
        for old, twin in closing:
            try:
                _close(c, old, twin, keys)
                closed += 1
            except (ApiError, HostRefused) as e:
                log.warning("переезд: пара устройства %s не закрыта — доберёт повтор: %s", old.id, e)
                left.append(int(twin.id))
        if left:
            return Finished(pairs=closed, dropped=dropped, failed=left)
        # все пары закрыты — переезд кончился, что бы ни ответило повышение (как в выпуске 4.2.0: не повышенный
        # интерфейс окна остаётся поднятым, и переезд с ним можно начать и завершить снова); выключение ложится
        # одной транзакцией с отметками повышения
        done = _promote.promote(c, win)
        if isinstance(done, _promote.Left):
            # родились после плана: повтор завершения родит им двойников и закроет пары
            return Finished(pairs=closed, dropped=dropped, failed=done.ids)
        if done is None:
            return Finished(pairs=closed, dropped=dropped, failed=left)
        return Finished(pairs=closed, dropped=dropped, failed=left,
                        promoted=IfName(str(done.iface)) if done.iface else None, restart_at=done.restart_at,
                        generation_next=done.generation_next)


def orphans(c: Ctx) -> list[int]:
    """Двойники, пережившие отмену, на которых успели подключиться: из пользовательских списков они скрыты, и
    администратору иначе негде о них вспомнить, чтобы решать по каждому. Пока переезд идёт, сиротой не считается
    никто."""
    if _state.running(c):
        return []
    p = pairs(c)
    twins = [d for d in p.by_id.values() if d.twin_of is not None]
    hs = handshakes(c, [int(d.id) for d in twins])
    return sorted(int(d.id) for d in twins if hs.get(int(d.id)) is not None)


__all__ = ["cancel", "finish", "finish_plan", "orphans"]
