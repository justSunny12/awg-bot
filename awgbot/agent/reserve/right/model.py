"""model.py — типы права отвечать в Telegram при переезде (`right`, автомат `right`): данные строки, снимок фактов,
закрытый перечень событий таблицы, тела событий от канала и тела событий соседям, сроки пульта и захвата.

Право отвечать — у кого очередь сообщений бота: на основе бот опрашивает Telegram сам (`want = poll`), у гостевого
экземпляра на резерве — вебхук на адрес резерва. Механизм канала — модуль `channels.telegram` (`check`, `prepare`,
`hand`, `take`, `want_put`); кому канал положен сейчас — этот автомат. Действия — `Tg(op=…)` движка, их исходы —
события этому же автомату (`effect:tg_hand`, `effect:tg_take`, `effect:tg_check`, `effect:tg_prepare`,
`effect:tg_want`); соседям автомат говорит `right:handed`, `right:verdict` (`out`), `right:taken`, `right:refused`
(`back`), `right:ready` (`in`) — тела ниже.

Основа: `mine` → `handing` (передача по `out:hand{epoch}`: `want = off`, пачка подтверждена) → `handed` (ждём
подтверждения переезда; перепроверка по `out:check`) → `away`; возврат и рычаг — `taking` (`back:take{epoch, forced,
policy}`: адрес приёма снят → слово паре → опрос); пульт — `pult` (бот на резерве не принимает сообщения, а линк
пары молчит дольше `PULT_AFTER_S`: канал забран сюда без возврата пользователей; «📤 Вернуть бота на …» отдаёт его
снова). Резерв: `idle` → `preparing` (`in:prepare`: пул адресов, подача зоны, файервол) → `ready` (`right:ready` —
гостю можно ставить вебхук) → `told` (гостю сказано `tg{go, foreign}`) → `guest_holds` (вебхук поставлен).

Правила: «Telegram не ответил» — не отказ и не вердикт (`unknown`); счёт попыток взятия — поле строки по ключу
(эпоха, политика), порог «сказать» — у политики `return`; вторая сторона законно держит канал (`peer_st.in =
serving` под эпохой не меньше, вебхук стоит, очередь не растёт) — `take{forced: false}` отказывается (`refused`);
слово Telegram «вебхук у второй стороны» дома — вердикт `peer` автомату `out` (он уходит в отъезд по факту).

События таблицы — словарь целевой таблицы (`fsm/target/right.tsv`) в итоговой форме: исходы прежнего порта канала
(`effect:set_poll`, `effect:release_build`, `seed:rsv_update`, `effect:tg_taken_mark`, `effect:stuck_home`,
`effect:pult_taken`, `effect:pult_probe_in`, `call:poll`, `call:pult_webhook_back`) — исходами `Tg` и событиями
порта `channels.telegram.Pair` (`tg:poll_said`, `tg:took`); шаги `out` и `back` (`effect:tg_epoch`, `tick:out`,
`button:force_home`, `tick:quorum_back`, `start:return_after_restart`) — события соседей; такты пульта, зависшего
вебхука и перепроверки — сроком строки (`due`). Строки недостижимых исходов (`T02`, `T04`, `T13a`, `T13b`, `T21`,
`T22`) — как ближайший достижимый исход того же шага. Удаление пары (`T32`) — событие движка `unpair`. Перечень
автомата для движка — `get_args(RightTableEvent) + get_args(views.RightEvent) + get_args(RightExtraEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.channels.telegram.model import (HandedState, HandedWhy, Owner, PollWhy, PollWord, ReadyState,
                                                  ReadyWhy, TakenState)
from awgbot.agent.reserve.fsm.views import InState, OutState, RightState
from awgbot.agent.reserve.guest.ctl.model import WebhookState
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Max, Min, Moment

# ── сроки и пороги ───────────────────────────────────────────────────────────
HOOK_PENDING_MAX: Final = 5              # очередь у адреса второй стороны не больше — Telegram ей доставляет
HOOK_ERR_S: Final = 10 * 60              # ошибка доставки свежее — бот на второй стороне не отвечает
PULT_AFTER_S: Final = 5 * 60             # столько подряд бот на резерве не отвечает, а линк молчит — пульт сюда
PULT_PROBE_S: Final = 60                 # проба Telegram в `away` при молчащем линке — не чаще, разброс вверх до 40 %
PULT_GIVE_WAIT_S: Final = 3 * 60         # «отдаю Telegram», пока гость не поставил вебхук, — не дольше
RECHECK_S: Final = 300                   # в `away` — перепроверка Telegram, ± 40 %
STUCK_PROBE_S: Final = 120               # зависший вебхук: проверка условий раз в столько, ± 40 %
STUCK_IDLE_S: Final = 10 * 60            # запись на мне, а живой резерв моих не несёт столько — вебхук зависший
STUCK_PAIR_S: Final = 30 * 60            # пары нет на связи столько, запись на мне — вебхук резерва зависший
TAKE_TELL: Final = 100                   # политика `return`: на этой попытке взятия подряд — сказать человеку
FORCE_RETRY_S: Final = 60                # рычаг: повтор взятия, ± 20 %
FORCE_TELL_S: Final = 5 * 60             # рычаг: столько отказов взятия — сказать один раз
GUEST_RETRY_S: Final = 60                # резерв: повтор `tg{go}` гостю, пока VPN здесь без бота

RIGHT_STATES: Final[tuple[RightState, ...]] = ("mine", "handing", "handed", "away", "taking", "pult",
                                               "idle", "preparing", "ready", "told", "guest_holds")

RightTableEvent = Literal[
    "effect:tg_hand",                    # исход `Tg(hand)` (тело — `HandOut`)
    "effect:tg_take",                    # исход `Tg(take)` (тело — `TakeOut`)
    "effect:tg_check",                   # исход `Tg(check)` (тело — `CheckOut`)
    "effect:tg_prepare",                 # исход `Tg(prepare)` (тело — `PrepareOut`)
    "effect:tg_want",                    # исход `Tg(want)`: желаемое названо (тело — `WantOut`)
    "effect:guest_tg",                   # исход `GuestSay(tg)`: гостю сказано «можно ставить вебхук» (тело — `GuestTold`)
    "word:taken",                        # резерв: основа забрала Telegram вне переезда (её возврат)
    "word:pult_back",                    # резерв: основа отдаёт Telegram обратно (тело — `PultBackIn`)
    "word:st",                           # резерв: `st` основы — отметка пульта `tg_pult` (тело — `wire.pair.st.St`)
    "button:pult_give",                  # основа: «📤 Вернуть бота на …»
]
# события соседей, которых нет в `views.RightEvent` (сверить с каркасом): итог переезда `out` (подтверждён /
# сорвался после передачи бота и «забираю» кворума сорвалось — `out.T20`) и вебхук гостя поставлен (`guest/host`)
RightExtraEvent = Literal["out:confirmed", "out:abort", "guest:tg_taken"]

# политика взятия канала: return — шаг возврата; force — рычаг «вернуть без второго сервера» и аварийный возврат
# по кворуму; stuck — зависший вебхук второй стороны; pult — пульт (бот на резерве не принимает сообщения)
TakePolicy = Literal["return", "force", "stuck", "pult"]


@dataclass(frozen=True)
class TakeCount:
    """Счёт попыток взятия подряд по ключу (эпоха, политика): другая эпоха той же политики начинает заново, эпоха 0
    (не прочиталась) счёта не стирает, удачная попытка снимает; сказано ли «не удаётся забрать»."""
    epoch: Annotated[int, Min(0)]
    policy: TakePolicy
    tries: Annotated[int, Min(0)]
    told: bool = False
    first: Moment | None = None


@dataclass(frozen=True)
class Pult:
    """Пульт у основы: Telegram моего бота здесь, пользователи у второй стороны — с какого момента, кто взял
    (`auto` — проба, `cli` — терминал перед рычагом), отдаётся ли сейчас (`giving` — `pult_back` ушёл, ждём 409)."""
    at: Moment
    by: Literal["auto", "cli"] = "auto"
    giving: Moment | None = None


@dataclass(frozen=True)
class GuestMarks:
    """Резерв: что известно о вебхуке гостя основы — «не здесь» (`foreign`), застой доставки (`stalled`), основа
    забрала Telegram вне переезда (`peer_taken`), основа отдала пульт обратно (`pult_back`), отметка пульта основы
    сказана (`pult_told` — момент её `tg_pult`), гостю возвращён Telegram после «✍️ Вернуть запись гостю»
    (`rearm`)."""
    foreign: bool = False
    stalled: bool = False
    peer_taken: bool = False
    pult_back: Moment | None = None
    pult_told: Moment | None = None
    rearm: bool = False


@dataclass(frozen=True)
class RightData:
    """Данные строки `right`: эпоха передачи или взятия (`epoch`), политика идущего взятия и `forced`; счёт попыток;
    пульт; слово Telegram, по которому сейчас решено (`word`, `why`, когда — `word_at`); проба пульта — подряд «не
    принимает» с момента (`probe_since`); перепроверок без вердикта (`checks`); резерв — отметки гостя."""
    epoch: Annotated[int, Min(0)] = 0
    policy: TakePolicy | None = None
    forced: bool = False
    count: TakeCount | None = None
    pult: Pult | None = None
    word: PollWord | None = None
    why: PollWhy = ""
    word_at: Moment | None = None
    probe_since: Moment | None = None
    checks: Annotated[int, Min(0), Max(16)] = 0
    guest: GuestMarks = GuestMarks()


@dataclass(frozen=True)
class RightFacts:
    """Снимок фактов `right`: пара есть, вторая сторона на связи (сессия и живость) и с какого момента нет; её
    последнее `st` (её `inn`, эпоха гостя и `tg_pult`); мои пользователи (`OutView.state`), рычаг ждёт слияния
    (`BackView.forced`); приём второй стороны у меня (`InView.state`); эпоха журнала этого сервера; запись
    указывает на мой адрес (по последней пробе авторитетного сервера, `record.facts`; не узнать — `None`); линк пары
    молчит (живость не `up`)."""
    paired: bool
    peer_alive: bool
    down_since: Moment | None
    peer_st: St | None
    out: OutState
    forced: bool
    inn: InState
    epoch: Annotated[int, Min(0)]
    record_mine: bool | None
    link_silent: bool


# ── тела исходов `Tg(op=…)`: исполнитель — `Right.execute` над `channels.telegram` ──
@dataclass(frozen=True)
class HandOut:
    """Тело `effect:tg_hand`: `channels.telegram.hand(epoch)` — `handed` (пачка подтверждена), `idle` (опрос и не
    шёл — как `handed`), `failed` (`no_adapter`, `poll_stop`)."""
    epoch: Annotated[int, Min(0)]
    state: HandedState
    why: HandedWhy = ""


@dataclass(frozen=True)
class TakeOut:
    """Тело `effect:tg_take`: `channels.telegram.take(epoch, forced, step, tell_at)` — `taken`, `retry` (попытка
    подряд `tries`, `stuck` — на попытке порога политики), `refused` (вторая сторона законно держит); политика —
    чья попытка."""
    epoch: Annotated[int, Min(0)]
    policy: TakePolicy
    state: TakenState
    tries: Annotated[int, Min(0)] = 0
    stuck: bool = False


@dataclass(frozen=True)
class CheckOut:
    """Тело `effect:tg_check`: `channels.telegram.check()` — чей канал (`mine`, `peer`, `none`, `unknown` — Telegram
    или интерфейс не ответили: не вердикт), очередь у адреса и последняя ошибка доставки (пульт: «не принимает»)."""
    owner: Owner
    pending: Annotated[int, Min(0)] | None = None
    error_at: Moment | None = None


@dataclass(frozen=True)
class PrepareOut:
    """Тело `effect:tg_prepare`: `channels.telegram.prepare(peer)` — `ready`, `wait{pool}` (как `ready`), `failed`
    (`firewall` — подача зоны не принята, `peer` — гостю не сказано)."""
    state: ReadyState
    why: ReadyWhy | None = None


@dataclass(frozen=True)
class WantOut:
    """Тело `effect:tg_want`: какое желаемое названо (`want_put`)."""
    mode: Literal["poll", "webhook", "off"]


@dataclass(frozen=True)
class GuestTold:
    """Тело `effect:guest_tg`: гостю сказано `tg{go, foreign}` (локальный канал ответил)."""
    go: bool
    foreign: bool


# ── тела событий порта и слов ────────────────────────────────────────────────
@dataclass(frozen=True)
class PollSaid:
    """Тело `tg:poll_said` (порт `channels.telegram.Pair.poll_said`): слово интерфейса об опросе — «отвечаю я»
    (`mine`) или «не я» (`away`: 409 опроса — `webhook`, вопрос перед опросом — `webhook_info`)."""
    word: PollWord
    why: PollWhy = ""
    url: Annotated[str, Max(120)] = ""


@dataclass(frozen=True)
class PultBackIn:
    """Тело `word:pult_back`: основа отдаёт Telegram — отметка её пульта."""
    at: Moment


@dataclass(frozen=True)
class GuestWebhook:
    """Тело `guest:webhook` (от `guest/host` по слову гостя): что гость говорит о своём вебхуке."""
    state: WebhookState
    since: Moment | None = None


# ── тела событий соседей автомату `right` (`views.RightEvent`) ───────────────
@dataclass(frozen=True)
class HandAsk:
    """Тело `out:hand`: передать канал под эпохой журнала этого сервера."""
    epoch: Annotated[int, Min(0)]


@dataclass(frozen=True)
class TakeAsk:
    """Тело `back:take`: забрать канал под эпохой; `forced` — без проверки «вторая сторона законно держит»."""
    epoch: Annotated[int, Min(0)]
    forced: bool
    policy: Literal["return", "force"]


# ── тела событий автомата `right` соседям ────────────────────────────────────
@dataclass(frozen=True)
class Handed:
    """Тело `right:handed` автомату `out`: передача прошла (`ok`) или нет (пачка не подтверждена — шаг передачи
    заново)."""
    ok: bool
    epoch: Annotated[int, Min(0)]


@dataclass(frozen=True)
class Verdict:
    """Тело `right:verdict` автомату `out`: чей канал по слову Telegram после передачи или дома (`peer` — вебхук у
    второй стороны, `mine` — адреса нет); `by = stuck` — зависший вебхук снят здесь (`out` из отъезда домой без
    возврата)."""
    owner: Literal["mine", "peer", "unknown"]
    by: Literal["check", "poll", "stuck"] = "check"


@dataclass(frozen=True)
class Taken:
    """Тело `right:taken` автомату `back`: канал забран; счёт попыток подряд и «сказано: не удаётся» — при `retry`."""
    ok: bool
    tries: Annotated[int, Min(0)] = 0
    stuck: bool = False


@dataclass(frozen=True)
class Ready:
    """Тело `right:ready` автомату `in`: гостю можно ставить вебхук (`ok`) или подача зоны не принята."""
    ok: bool


__all__ = ["CheckOut", "FORCE_RETRY_S", "FORCE_TELL_S", "GUEST_RETRY_S", "GuestMarks", "GuestTold", "GuestWebhook",
           "HOOK_ERR_S", "HOOK_PENDING_MAX", "HandAsk", "HandOut", "Handed", "PULT_AFTER_S", "PULT_GIVE_WAIT_S",
           "PULT_PROBE_S", "PollSaid", "PrepareOut", "Pult", "PultBackIn", "RECHECK_S", "RIGHT_STATES", "Ready",
           "RightData", "RightExtraEvent", "RightFacts", "RightTableEvent", "STUCK_IDLE_S", "STUCK_PAIR_S",
           "STUCK_PROBE_S", "TAKE_TELL", "TakeAsk", "TakeCount", "TakeOut", "TakePolicy", "Taken", "Verdict",
           "WantOut"]
