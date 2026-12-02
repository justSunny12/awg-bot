"""model.py — типы договора gw.upd: команда обновления шлюза с сервера AWG (своих проверок обновлений у шлюза нет).

Ступень, ход, ответ серверу, фиксация и откат набора — по командам сервера (`upd`, `upd_commit`, `upd_revert`); саму
установку ведёт `updates` (`apply`, `commit`, `revert`, `rolled_take`, `install`, `gate`). Порядок набора решает сервер
(в 5.x — шлюзы, затем сервер); шлюз исполняет команду, которую получил. Причина неудачи — код провода
`wire.gwchan.reasons.UpdWhy` (этот модуль дополняет перечень: понижение — `older`,
другая линия — `line`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.wire.gwchan.reasons import UpdWhy
from awgbot.proto.types import Max, Min, SysText

Version = Annotated[str, Max(24)]
# состояние команды на шлюзе
State = Literal["idle", "checking", "accepted", "applying", "reverting", "done", "failed", "rolled_back", "refused",
                "reverted", "revert_failed"]
# состояния ответа `upd_ack.state` (перечень даёт отправитель; `wire.gwchan.kinds.UPD_STATE` дополняется ими)
AckState = Literal["accepted", "done", "refused", "failed", "rolled_back", "reverted", "revert_failed"]
# почему пришла команда: ход набора / догон, сервер повторит (прошлых неудач `tries` меньше `RETRY_STEPS`) / догон
# последний (повторов у сервера больше нет)
Cause = Literal["fleet", "retry", "final"]


@dataclass(frozen=True)
class Upd:
    """Команда обновления: состояние, цель, прежняя версия (установленная при приёме команды —
    `updates.installed().version`), причина неудачи кодом и её данные, сколько было попыток, текст системы.
    Версии — без буквы «v». Данные причины: `need` — версия при коде (`older` — установленная; `barrier` —
    пропущенный выпуск; `no_step` — минимум, с которого цель ставится; `line` — линия цели; пусто — нет); при коде
    `generation` — `release_generation` (поколение AmneziaWG выпуска-цели) и `generation` (поколение AmneziaWG
    шлюза, с которым цель сверялась); 0 — нет (поколения считаются с 1). Событие о неудаче
    (`evt_gateway_update_failed`) несёт те же поля и `state` — состояние команды (`failed`, `rolled_back`,
    `refused`)."""
    state: State
    target: Version
    prev: Version
    why: Literal[UpdWhy, ""] = ""
    need: Version = ""
    generation: Annotated[int, Min(0)] = 0
    release_generation: Annotated[int, Min(0)] = 0
    cause: Cause = "fleet"
    tries: Annotated[int, Min(0)] = 0
    detail: SysText = ""


BUSY_POLL_S: Final = 15                          # установщик занят — опрос
BUSY_WAIT_S: Final = 600                         # и не дольше
START_DELAY_S: Final = (20, 120)                 # пауза перед установкой: шлюзы одного сервера не стартуют разом
RETRY_STEPS: Final = 3                           # повторов догона у сервера (30 мин, 2 ч, 6 ч): дальше — «последний»
SETTINGS: Final = ()

__all__ = ["AckState", "BUSY_POLL_S", "BUSY_WAIT_S", "Cause", "RETRY_STEPS", "SETTINGS", "START_DELAY_S", "State",
           "Upd", "Version"]
