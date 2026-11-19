"""model.py — типы строки `guest` бота резерва (`guest/host`): данные строки, снимок фактов, закрытый перечень
событий таблицы, тела событий, сроки «✍️ Вернуть запись гостю».

Бот резерва держит о гостевом экземпляре на своём сервере только два факта: гость уступил эпоху основе и не пишет
(`ro` — по его слову `jro{e, at}`; основа взяла эпоху после него и снова пропала) и идёт «✍️ Вернуть запись гостю»
(`rearm_ask` — слово `takeover{rearm}` ушло, ждём ответа; `rearm_tg` — гостю возвращён и Telegram, ждём
подтверждения вебхука). Режима «гость только читает» после открытия аварийным кодом нет: гость, открытый кодом,
пишет сразу (держатель эпохи основы + 1), граница решений основы — `cut` (`GuestJrn.cut`, строка эпохи гостя).

Строки целевой таблицы `guest` о режиме «только читает» и решении `allow` (`T01b`, `T13b`, `T16c`, `T33`, `T34a`,
`T34b`, `T35`, `T35b`, `T36`, `T36b`, `T37`, `T38`, `T39`, `T39b`, `T39c`, `T39d`, `T41`) в итог не идут; удаление пары
(`T10b`, `button:unpair`) — событие движка `unpair`; петли без действий (`T03`, `T04b`, `T05b`, `T06c`, `T10`, `T40`)
— «не мой переход». Перечень автомата для движка — `get_args(GuestHostTableEvent) + get_args(views.GuestEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.fsm.views import GuestReading, InState
from awgbot.agent.reserve.guest.ctl.model import WebhookState
from awgbot.proto.types import Min, Moment

REARM_WAIT_S: Final = 10                 # «✍️ Вернуть запись гостю»: ответ гостя ждём в одном вызове не дольше
HOSTING: Final[frozenset[InState]] = frozenset({"opening", "cloning", "serving_wait", "holding", "record_unknown",
                                                "serving", "releasing"})   # приём идёт: факты гостя живут

GuestHostTableEvent = Literal[
    "guest:ro_in",                       # слово гостя `jro{e, at}` (`e = 0` — снова пишет; тело — `RoIn`)
    "button:guest_rearm_take",           # «да» администратора резерва: проверка и снятие факта одним замком
    "button:guest_rearm_undo",           # слово `takeover{rearm}` не ушло или ответа нет за `REARM_WAIT_S`
    "guest:rearm_done",                  # ответ гостя `jro{e: 0, rearm}` (тело — `RearmDone`)
    "guest:webhook_in",                  # слово гостя `webhook{state}` (тело — `WebhookIn`)
    "guest:rearm_tg_pending",            # `hello` гостя, а вебхук после возврата Telegram ещё не подтверждён
]


@dataclass(frozen=True)
class GuestHostData:
    """Данные строки `guest` бота резерва: факт уступки (`ro`), прежний факт на время «✍️ Вернуть запись гостю»
    (`ro_was` — вернуть, если слово не ушло или ответа нет), когда слово ушло (`rearm_ask`), когда гостю возвращён
    Telegram (`rearm_tg`; снимает слово гостя «вебхук снова мой»)."""
    ro: GuestReading | None = None
    ro_was: GuestReading | None = None
    rearm_ask: Moment | None = None
    rearm_tg: Moment | None = None


@dataclass(frozen=True)
class GuestHostFacts:
    """Снимок фактов строки `guest`: состояние приёма (`InView.state`), второй сервер на связи (сессия или живость
    линка — «вернуть запись» только пока его нет), основа забирала Telegram (вебхук у неё по слову гостя, её
    `st.tg_pult` без отдачи или Telegram взят ею за время приёма — `RightView`): тогда «вернуть запись» возвращает и
    Telegram (`rearm_tg`, слово гостю `tg_retake`)."""
    inn: InState
    peer_seen: bool
    peer_took_tg: bool


@dataclass(frozen=True)
class RoIn:
    """Тело `guest:ro_in`: эпоха, под которой гость уступил (`e = 0` — снова пишет), и момент уступки."""
    e: Annotated[int, Min(0)]
    at: Moment | None


@dataclass(frozen=True)
class RearmDone:
    """Тело `guest:rearm_done`: правок хвоста гостя заменено более поздними решениями второго сервера."""
    superseded: Annotated[int, Min(0)]


@dataclass(frozen=True)
class WebhookIn:
    """Тело `guest:webhook_in`: что гость говорит о своём вебхуке (`stalled`, `foreign`, `ours`)."""
    state: WebhookState


# «✍️ Вернуть запись гостю» отказал (`reserve.model.RearmRefusal`): not_serving, not_ro, peer_seen, stale, no_link
RearmWhy = Literal["not_serving", "not_ro", "peer_seen", "stale", "no_link"]


class RearmRefused(Exception):
    def __init__(self, why: RearmWhy) -> None:
        super().__init__(why)
        self.why: RearmWhy = why


__all__ = ["GuestHostData", "GuestHostFacts", "GuestHostTableEvent", "HOSTING", "REARM_WAIT_S", "RearmDone",
           "RearmRefused", "RearmWhy", "RoIn", "WebhookIn"]
