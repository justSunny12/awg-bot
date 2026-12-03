"""starts.py — шаги старта модуля slots и такт `slots.links`.

Шаги — в этом порядке (порядок старта 4.2.0): фиксация незавершённой смены ключей (`slots.rekey_boot`), принятие и
сверка линков вместе с уборкой хвостов (`slots.links` — первым ходом такта), пересчёт состояния документов всех
слотов (`slots.settle`). Отказ шага — строка журнала, следующий шаг идёт (шаги не `fatal`).

Такт `slots.links` (`Every(3600)`, сдвиг 20 %; будится коммитом `devices` — уход записи устройства слота оставляет
хвост): линки частью линка (принять линк с конфигом без интерфейса, переезд юнита первого линка, сверка порта;
отказ — строка журнала, хвосты всё равно идут), затем хвосты слотов (`_tails.sweep`; токенная часть — по номеру
под замком переходов: побудка коммитом `devices` приходит и из транзакции верного кода, и такт не должен застать
код, ввод токена или перенос посреди шага). Прочие такты модуля
объявляет канал (`ChannelPart.jobs`).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Start
from awgbot.agent.slots import _tails
from awgbot.agent.slots._ctx import Ctx
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

REKEY_BOOT: Final = "slots.rekey_boot"
LINKS: Final = "slots.links"
SETTLE: Final = "slots.settle"
LINKS_EVERY_S: Final = 3600
LINKS_JITTER_S: Final = 720              # 20 %


def links(ctx: Ctx) -> Moment | None:
    try:
        ctx.parts.link.tidy()
    except Exception as e:                                # noqa: BLE001 — хвосты идут и без сверки линков
        log.warning("slots: сверка линков: %s", e)
    _tails.sweep(ctx)
    return None


def _start_links(ctx: Ctx) -> None:
    links(ctx)


def links_job(ctx: Ctx) -> Job:
    return Job(LINKS, Every(LINKS_EVERY_S), lambda: links(ctx), jitter=LINKS_JITTER_S, wake=("devices",),
               acts="host")


def starts(ctx: Ctx) -> tuple[Start, ...]:
    return (Start(REKEY_BOOT, lambda: ctx.parts.rekey.boot()),
            Start(LINKS, lambda: _start_links(ctx)),
            Start(SETTLE, lambda: ctx.parts.cfg.settle(None)))


__all__ = ["LINKS", "LINKS_EVERY_S", "LINKS_JITTER_S", "REKEY_BOOT", "SETTLE", "links", "links_job", "starts"]
