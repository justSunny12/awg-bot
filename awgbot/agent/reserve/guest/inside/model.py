"""model.py — типы гостевого экземпляра изнутри (`guest/inside`, автомат `guest` в базе гостя): данные строки,
снимок фактов, закрытый перечень событий таблицы, тела событий, сроки.

Гостевой экземпляр — агент основы, поднятый процессом открытия в гостевой зоне второго сервера на базе основы (по
журналу или по реплике). Он отвечает пользователям основы и её боту, ведёт журнал как держатель эпохи (или
следует за основой, уступив эпоху), говорит с ботом резерва по локальному каналу (`guest/ctl`). Открытый аварийным
кодом — пишет сразу (держатель эпохи основы + 1 с правом записи); граница решений основы `cut` — момент запуска
процесса открытия по коду по часам этого хоста: её кладёт процесс открытия в строку эпохи гостя, гость сообщает её
боту резерва (`GuestJrn.cut`), а бывшая основа отбрасывает свои решения не раньше неё. Режима «только читает» нет.

Строки целевой таблицы `guest` о режиме «только читает» (`T13b`, `T16c`, `T38`, `T39`, `T39b`, `T39c`, `T39d`, `T41`)
в итог не идут; строки бота резерва — `guest/host`. Перечень автомата для движка — `GuestInTableEvent` (событий
соседей у гостя нет: с журналом гостя автомат говорит событиями `Send` автомату `jrn_meta` своей базы).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.fsm.views import GuestReading, JrnState
from awgbot.agent.reserve.guest.ctl.model import HostedState, WebhookState
from awgbot.proto.types import Max, Min, Moment

JRN_TICK_S: Final = 1                    # такт `reserve.guest_jrn`
CTL_TICK_S: Final = 5                    # такт `reserve.guest_ctl`
SNAPSHOT_S: Final = 30                   # такт `reserve.guest_snapshot` (снимок базы на диск зоны), сдвиг 5 с
RESEND_S: Final = 30                     # отказ базы в переносе хвоста — повтор не чаще
JRN_DRAIN_S: Final = 20                  # возврат (`stop`) с журналом: досылка событий не дольше, затем `released`
EPOCH_SPAN: Final = 1000                 # чужая эпоха дальше своей больше чем на столько — не принимается (порча)

GuestInTableEvent = Literal[
    "start:guest",                       # старт процесса гостя после открытия (окно до первого такта журнала)
    "start:guest_hook_foreign_load",     # старт: отметка «вебхук не здесь» прошлого запуска лежит в хранилище
    "start:guest_signal",                # сигнал юнита без команды: снимок на диск, выход
    "tick:guest_jrn",                    # такт журнала гостя (заказ вебхука, перенос хвоста, уступка)
    "tick:guest_ctl",                    # такт канала (постановка вебхука, слова хозяину)
    "guest:webhook_foreign",             # надзор вебхука: адрес не мой
    "guest:webhook_ours",                # адрес вебхука снова мой (надзор, явное `tg{go, foreign}`, повтор после
                                         # пульта)
    "guest:released",                    # передача бота журналом (`released{epoch, last}` моей линии), догнал
    "guest:takeover",                    # слово хозяина `takeover` (основа не передала бота и не на связи)
    "guest:takeover_rearm",              # слово хозяина `takeover{rearm}` («✍️ Вернуть запись гостю»)
    "guest:jstale",                      # `jstale` держателя основы (эпоха больше моей)
    "guest:release",                     # возврат (`stop`) с журналом: эпоха — основе
    "guest:tg_retake",                   # слово хозяина `tg_retake`
    "guest:state",                       # слово хозяина `state` (тело — `guest.ctl.model.HostedState`)
    "guest:stop",                        # команда `stop` локального канала (возврат)
    "word:quorum_probe",                 # проба кворума с эпохой больше моей
    "word:quorum_pair",                  # слово кворума `qstate` с эпохой больше моей
]


@dataclass(frozen=True)
class OpenYield:
    """Уступка ждёт переноса хвоста из открытия (иначе затёрла бы его номера): чем вызвана (`jstale` держателя или
    проба кворума — `probe`), эпоха и точка `fork` (у `jstale`), кто прислал (узел пробы), когда, огорожен ли я ею."""
    kind: Literal["jstale", "probe"]
    e: Annotated[int, Min(0)]
    fork: Annotated[int, Min(0)] = 0
    who: Annotated[str, Max(16)] = ""
    at: Moment | None = None
    fenced: bool = False


@dataclass(frozen=True)
class GuestInData:
    """Данные строки `guest` в базе гостя: уступил эпоху (`yielded` — под какой и когда); вебхук прошлого запуска
    или надзор — «не здесь» (`hook_foreign`; файл-отметка в хранилище — у тела); заказ вебхука (`take_tg`, один раз
    тактом); хвост из открытия ещё не перенесён (`open_tail`) и уступка, ждущая его (`open_yield`); своё ограждение
    («хвост не перенесён», `own_fence`); идёт «вернуть запись» (`rearm`: эпоха взята, хвост переносится); последнее
    состояние от бота резерва (`state`: основа, рычаг, `tg_hold`); граница решений основы (`cut` — из строки эпохи
    гостя; открыт не кодом — `None`)."""
    yielded: GuestReading | None = None
    hook_foreign: bool = False
    take_tg: bool = False
    open_tail: bool = False
    open_yield: OpenYield | None = None
    own_fence: bool = False
    rearm: bool = False
    state: HostedState | None = None
    cut: Moment | None = None


@dataclass(frozen=True)
class GuestInFacts:
    """Снимок фактов гостя: роль и эпоха журнала (`JrnView` своей базы), последний применённый номер, хвост из
    открытия лежит (`jrn_tail` в `open`), первый такт журнала прошёл (память процесса), вебхук (`ours`, `foreign`,
    `stalled`; не ставился — `None`), закладка «ставить вебхук» есть (`ctl.take_tg` или отметка `tg_take` зоны),
    хозяин разрешил (`tg{go}`; при «не здесь» — `tg{go, foreign}`; пульт основы — нет), канал к хозяину открыт."""
    jrn: JrnState
    epoch: Annotated[int, Min(0)]
    holder: Literal["self", "peer"]
    applied: Annotated[int, Min(0)]
    tail_open: bool
    first_tick: bool
    webhook: WebhookState | None
    take_mark: bool
    tg_may: bool
    ctl: bool


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class EpochSeen:
    """Тело `guest:jstale`, `word:quorum_probe`, `word:quorum_pair`, `guest:released`: эпоха второй стороны, точка
    расхождения (у `jstale`), последний номер (у `released`), кто (узел пробы)."""
    e: Annotated[int, Min(0)]
    fork: Annotated[int, Min(0)] = 0
    last: Annotated[int, Min(0)] = 0
    who: Annotated[str, Max(16)] = ""


@dataclass(frozen=True)
class Takeover:
    """Тело `guest:takeover`, `guest:takeover_rearm`: `rearm` — слово «✍️ Вернуть запись гостю» (эпоха + 1 и
    перенос хвоста уступки), иначе — взять эпоху, когда основа не передала бота."""
    rearm: bool


__all__ = ["CTL_TICK_S", "EPOCH_SPAN", "EpochSeen", "GuestInData", "GuestInFacts", "GuestInTableEvent", "JRN_DRAIN_S",
           "JRN_TICK_S", "OpenYield", "RESEND_S", "SNAPSHOT_S", "Takeover"]
