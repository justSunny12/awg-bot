"""build.py — сборка модуля gw.ask (только шлюз).

    gw_askers: Bind[tuple[gw_ask_needs.Asker, ...]] = Bind("gw.ask.askers")
    ask = gw_ask_build.build(base, askers=gw_askers, queue=events)      # events — очередь процесса (kernel.events)
    …
    gw_askers.put((rekey_serves.Asker(rekey.api), cfg_serves.Asker(cfg.api), keep_serves.Asker(keep.api)))

Аргументы (договор сборки сверх общего вида):
- `askers` — место порта `needs.Asker`: владельцы вопросов, кортежем; ставится после сборки владельцев и до старта,
  берётся при каждом вызове (не при сборке). Раздел у двух владельцев — `AssemblyError` на первом вызове, который
  раздаёт разделы (`questions`, `answer`, `announce`); порядок владельцев в кортеже на порядок вопросов не влияет —
  порядок держит `model.ORDER`;
- `queue` — чтение очереди событий процесса (`said.Said`: `recent(last, area="", before=0) -> tuple[Row, ...]`,
  строки по порядку выпуска; исполняет `kernel.events.Events`): по последней строке нити раздела модуль узнаёт,
  говорит ли очередь о вопросе. Тесту — свой объект с тем же методом: строки `kernel.events.Row` с `kind`
  (`evt_gateway_question_pending`/`_closed`), `thread` (`gateway_question:<раздел>`) и `state`
  (`new`/`acked`/`failed`/…). Модуль зовёт `recent(200, "gateway_question")`.
Из `base`: ядро (транзакция шага старта под именем `gw.ask`), выпуск событий `events.EMITS`. Своих таблиц, ключей
состояния и настроек нет.

Модуль объявляет ядру шаг старта `gw.ask.announce` (после подъёма сокета агента: `announce()` без `again`).
Действий «после доставки», тактов и отметок «один раз» нет: повтор после смены бота зовёт `gw.cfg`
(`announce(again=True)`).

Что модуль делает с очередью событий (договор для тестов):
- `asked(section)` — всегда событие «ждёт»; раздел копии настроек (`keep`, `keep_dev`, `keep_same`) сначала снимает
  событием «снят» с `how = superseded` прочие разделы копии, о которых очередь говорит;
- `closed(section, how)` — событие «снят» только если последняя строка нити раздела — «ждёт» (иначе ничего);
- `announce(again)` — «ждёт» о висящем разделе, если последняя строка его нити — не «ждёт» либо «ждёт» в
  состоянии вне `new`/`acked`/`failed` (`again` — вне `new`); ответ — разделы в порядке `ORDER`;
- `answer` — к владельцу раздела по одному за раз в пределах раздела (три раздела копии настроек — один вопрос);
  ответы на разные разделы друг друга не ждут; владельца раздела нет — `failed{why: stale}` без вызова.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.ask.api import Api
from awgbot.agent.gw.ask.needs import Asker
from awgbot.agent.gw.ask.events import ONCE
from awgbot.agent.gw.ask.ops import MODULE, Ask
from awgbot.agent.gw.ask.said import Said
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start

NAME: Final = MODULE
ANNOUNCE: Final = "gw.ask.announce"


def build(base: Base, *, askers: Bind[tuple[Asker, ...]], queue: Said) -> Built[Api]:
    ops = Ask(kernel=base.kernel, events=base.events, askers=askers, queue=queue)

    def announce() -> None:
        ops.announce()

    return Built[Api](NAME, Api, ops, starts=(Start(ANNOUNCE, announce, after_listen=True),), once=ONCE)


__all__ = ["ANNOUNCE", "NAME", "build"]
