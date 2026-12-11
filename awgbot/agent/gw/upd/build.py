"""build.py — сборка модуля gw.upd: команда обновления шлюза с сервера (только шлюз).

    upd = gw_upd_build.build(base, updates=updates.api, rekey=rekey.api, channel=gw_channel.api)
    gw_parts — (…, gw_upd_serves.Part(upd.api), …)             # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `updates` — договор `updates`: `installed().version` (поле `version` ответа, сверка цели), `install()` (`busy` —
  установщик занят, `jobs` — идут задания службы хоста, `guard` — сторож взведён: `done` только после его снятия и
  свободы установщика; не узнать — занят), `check()` (свежий
  список выпусков; `failed` — отказ `fetch`), `gate(tag)`, `releases()`, `pick()` (ступень к цели при `requires`),
  `apply(target, hold, goal)` (`goal` — тег цели команды всегда; `hold` — номер команды, если сервер просил держать
  прежнее), `rolled_take()`, `commit()`, `revert(to)`, `revert_ready(to)` (`to` — версия из слова сервера);
- `rekey` — договор `gw.rekey`: `busy()` — переход готов к переключению, в переключении или поиске: ждать, затем
  отказ `busy`;
- `channel` — договор `gw.channel`: `queue("upd_ack", …)` — каждый ответ; `server().version` — только строка журнала;
- `wait` — ожидание с побудкой (`wait(event, timeout_s) -> bool`: `True` — событие поставлено, `False` — срок вышел;
  не назван — `event.wait(timeout_s)`): через него идут опрос занятости (`model.BUSY_POLL_S`, всего не дольше
  `updates.model.BUSY_WAIT_S`),
  пауза перед установкой (`START_DELAY_S`), опрос сторожа (`run.SETTLE_POLL_S`, не дольше `run.SETTLE_MAX_S`); событие —
  остановка процесса (ожидание прерывается, ход бросается). Счёт ожиданий — суммой запрошенных сроков: тест, чей
  `wait` сразу отвечает «срок вышел», проходит ожидания мгновенно;
- `jitter` — пауза перед установкой: `jitter(20.0, 120.0)` → секунды (не назван — `random.uniform`); тесту — постоянная.
Из `base`: ядро (ключ `st_gw_upd.cmd`), часы (моменты шагов, «возраст» ступени тем же процессом — секунды эпохи по
часам ядра), выпуск событий `events.EMITS`.

Модуль объявляет ядру долгую задачу `gw.upd.run` (`Task.run(stop)`: ждёт побудки событием без срока — новая команда,
открытая сессия; остановка процесса будит её). Своих тактов и шагов старта нет: новый процесс доводит команду по
первому слову сервера (`Part.opened`). Порт `gw.channel.Part` исполняет `serves.Part` — строится только над `Api`
этой сборки. Метка процесса — своя на каждую сборку (ступень, поставленная этим процессом, «ещё в работе»).

`done` — только при снятом стороже; сторож не снялся за `run.SETTLE_MAX_S` — ответа нет (ход остаётся `applying`).
Отказ установщика «цель старше установленного» (`older`) — `refused{older}`; временный отказ службы хоста при
установке — то же ожидание свободы в том же сроке, исход не узнан — суд факта (ответа нет, пока он не узнан),
прочие — `failed`.
Вариант события о неудаче — по команде: `fleet`; догон — `retry`, пока прошлых неудач меньше `model.RETRY_STEPS`,
иначе `final`; поле `state` события — состояние команды.

Ответы `upd_ack` (поле `state` — `model.AckState`; `why` — код провода `UpdWhy` с `k`, `n`, `d`): `accepted` (ступень
названа, `step`), `done`, `refused` (`version`, `older{k: установленный}`, `not_release`, `no_release`, `meta`,
`line{k: линия}`, `barrier{k: выпуск}`, `digest`, `generation{n}`, `no_step{k: минимум}`, `busy` — занят или идёт
другая команда `{k: её цель}`), `failed` (`fetch`, `signature{k: проверка}`, `generation`, `install{k}`, `host`,
`not_applied`), `rolled_back` (`silent`, `not_applied`), `reverted`, `revert_failed` (`revert`, `host`). Та же
команда повторно — текущий ответ (проверки и установка — `accepted`).
"""
from __future__ import annotations

import random
import threading
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.upd import run
from awgbot.agent.gw.upd.api import Api
from awgbot.agent.gw.upd.ctx import Ctx, Wait
from awgbot.agent.gw.upd.ops import GwUpd
from awgbot.agent.gw.upd.store import MODULE, Store
from awgbot.agent.kernel.sched import Task
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.updates import api as updates_api

NAME: Final = MODULE
RUN_TASK: Final = "gw.upd.run"


def _wait(event: threading.Event, timeout_s: float) -> bool:
    return event.wait(timeout_s)


def build(base: Base, *, updates: updates_api.Api, rekey: rekey_api.Api, channel: channel_api.Api,
          wait: Wait = _wait, jitter: Callable[[float, float], float] = random.uniform) -> Built[Api]:
    ctx = Ctx(store=Store(base.kernel, clock=base.clock, strict=base.strict), updates=updates, rekey=rekey,
              channel=channel, clock=base.clock, events=base.events, wait=wait, jitter=jitter)

    def task(stop: threading.Event) -> None:
        run.loop(ctx, stop)

    return Built[Api](NAME, Api, GwUpd(ctx), tasks=(Task(RUN_TASK, task),))


__all__ = ["NAME", "RUN_TASK", "build"]
