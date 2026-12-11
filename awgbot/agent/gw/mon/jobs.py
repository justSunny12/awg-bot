"""jobs.py — такты модуля gw.mon: такт монитора (`gw.mon.tick`) и снимок серверу (`gw.mon.push`).

Такт монитора — верх области: замер всех модулей шлюза и серии тревог (`collect.take`: шаги соседей своими
короткими транзакциями, запись монитора — одной в конце); после него — самолечение обвязки по тому, что такт увидел
разошедшимся (`gw.host.heal`), затем шаги нижних, которым нужен свежий замер и которые ждут службу хоста дольше
мгновения: переспрос бота шлюза о связи с мессенджером (`adapter_up` при включённом адаптере — бот замечает смену
связи сам, агент узнаёт её только вопросом; итог положенного токена выносится тем же ответом),
свои списки (`gw.own.tick` — сверка файлов, отправка правок, отложенный канон, просьба повтора), документ
(`gw.cfg.tick`) и копия настроек (`gw.keep.tick`) — в этом порядке (верхний зовёт нижних). Шаги после такта идут
при любом исходе замера: сорвавшийся замер (база занята, сбой соседа) не отменяет ни повтор документа, ни копию
настроек, ни свои списки; обхода не было — лечить нечего, `heal` не зовётся. Политика «Telegram → аплинк»,
пропавшая и перевыставленная, — одно событие на факт (обычно её снимает перезапуск systemd-networkd), а не серия.
Такт ходит в сеть (проба выхода наружу) — со сдвигом: строго периодический запрос выглядит маячком.

Первый такт после старта процесса ждёт обвязку: служба хоста идёт не после юнита обвязки (порядок держал бы
службу хоста, агента и бота всю попытку обвязки — а через них её и чинят), и замер до её таблицы первым сообщением
после перезагрузки сказал бы, что таблицы нет и шлюз открыт. Пока обвязка запускается (первый прогон идёт или запуск
ждёт очереди systemd — слово `activating` у `gw.host.unit()`) или её состояние не узнать, такт ничего не замеряет и
просит повтор не раньше `POLL_S`, со сдвигом сетевого такта (опрос, заставший обвязку готовой, и есть замер), поток не
держит; не дольше `FIRST_WAIT_S` от сборки по монотонным часам процесса (скачок стенных часов на загрузке срок не
сдвигает). Прогон после отказа (`retrying`) первый такт не ждёт: обвязка уже падала, и замер — та тревога, ради
которой он есть (падающая раз в минуту обвязка иначе держала бы первый такт весь `FIRST_WAIT_S`). Второй и следующие
такты судят как всегда.

Снимок серверу будят коммиты нижних (открытие сессии канала и просьба сервера о снимке — коммит `gw.channel`;
ответ на вопрос, показ ждущих событий — коммиты их модулей;
такт монитора и «обновить сейчас» — сам замер, в конце и при любом его исходе (`Timer.wake`: `health` замера к
этому моменту уже в базе); полная обвязка сопряжения встала — коммит `gw.join`: в снимке новый
отпечаток `env`, по нему сервер шлёт документ, отвергнутый до обвязки) и «🚑 Восстановить» (своим `Timer.wake`).
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.gw.host.model import Stale
from awgbot.agent.gw.mon import collect, snapshot
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import MONITOR_MINUTES, PUSH_JOB
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Every, Job, OnDemand, When
from awgbot.proto.errors import ApiError
from awgbot.proto.events import evt_gateway_tg_route_healed
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.mon")

TICK_JOB: Final = "gw.mon.tick"
FIRST_WAIT_S: Final = 15 * 60                    # первый такт ждёт обвязку не дольше срока её запуска (TimeoutStartSec)
POLL_S: Final = 5                                # повтор первого такта, пока обвязка запускается: не раньше, со сдвигом
JITTER_SHARE: Final = 0.4                        # сдвиг такта монитора — доля периода
# модули, чьи факты несёт снимок (поля снимка и отпечатки документа); коммиты прочих нижних его не меняют
# (факты `gw.host` пишет только замер, а снимок он будит сам, в конце: имя здесь собирало бы снимок дважды за такт,
# первый раз — с прошлым `health`)
PUSH_WAKE: Final = ("gw.cfg", "gw.keep", "gw.join", "gw.channel", "notify.eventq", "identity",
                    "channels.telegram")


def after(ctx: Ctx, stale: Stale | None, lan_mode: bool | None) -> None:
    """Шаги после замера такта: каждый сам по себе — отказ одного не отменяет следующих; `stale` — что разошлось по
    обходу (`None` — обхода не было: лечения нет); `lan_mode` — режим VPN-транзита по обходу (`None` — обхода не
    было или строки юнита не прочитаны: свои списки читают его сами)."""
    near = ctx.near
    bot = near.telegram
    try:
        if bot.adapter().on:
            bot.adapter_up()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: бот шлюза о связи с мессенджером не переспрошен: %s", e)
    if stale is not None:
        try:
            healed = near.gwhost.heal(stale)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: самолечение обвязки не прошло: %s", e)
        else:
            if healed.policy:
                ctx.events.emit(evt_gateway_tg_route_healed, "", {"rules": list(healed.policy)})
    def own() -> None:
        near.own.tick(lan_mode)

    for name, step in (("свои списки", own), ("документ", near.cfg.tick), ("копия настроек", near.keep.tick)):
        try:
            step()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: шаг «%s» после такта монитора не прошёл: %s", name, e)


def keep_tick(ctx: Ctx) -> None:
    """Реакция на свои ключи копии настроек: блок серверу сразу (монитор выше `gw.keep` — разбудить его такт не
    может, зовёт сам)."""
    try:
        ctx.near.keep.tick()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: копия настроек после правки монитора не ушла: %s", e)


def jobs(ctx: Ctx, *, monotonic: Callable[[], float]) -> tuple[Job, Job]:
    wait_until: float | None = monotonic() + FIRST_WAIT_S     # `None` — такт в этом процессе уже замерял

    def tick() -> Moment | None:
        nonlocal wait_until
        if wait_until is not None:
            if monotonic() < wait_until and ctx.near.gwhost.unit() in ("activating", "unknown"):
                return ctx.clock.after(POLL_S)
            wait_until = None
        walk = collect.Walk()
        try:
            collect.take(ctx, alerts=True, walk=walk)
        finally:
            after(ctx, walk.stale, walk.lan_mode)    # и при сорвавшемся замере: срыв уйдёт планировщику после них
        return None

    def push() -> Moment | None:
        snapshot.push(ctx)
        return None

    def when() -> When:
        return Every(int(ctx.conf.get(MONITOR_MINUTES)) * 60)

    period = int(ctx.conf.get(MONITOR_MINUTES)) * 60
    return (Job(TICK_JOB, when, tick, network=True, jitter=max(1, int(period * JITTER_SHARE)),
                rethink=(MONITOR_MINUTES,), at_start=True, acts="host"),
            Job(PUSH_JOB, OnDemand(), push, wake=PUSH_WAKE))


__all__ = ["FIRST_WAIT_S", "JITTER_SHARE", "POLL_S", "PUSH_WAKE", "TICK_JOB", "after", "jobs", "keep_tick"]
