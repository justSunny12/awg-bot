"""cand_model.py — типы автомата `quorum_cand` (кандидат линии второй стороны): данные строки, снимок фактов, закрытый
перечень событий таблицы, тела событий, сроки окна аварийного кода. Общие типы кворума — `quorum/model.py`.

Кандидат — этот сервер в линии второй стороны (она — лидер своей линии): машина `agent/quorum.Candidate` считает «нет»
голосующих о её боте (свой зонд и взгляды шлюзов основы `qview` по гостевому каналу). «Нет» большинством дольше
`T_up` (`T_up_rf`, когда сам вижу её) — решение «забираю»: `qtake{e}` голосующим, просьба лидеру (`ask` — переезд по
её ключу), без ответа — точки ключа кворума (`qneed`), без точек — окно аварийного кода. Решение и обязательства
голосующих переживают перезапуск полем строки (`taking`, `took`); окно кода — тоже (`code`).

Правило окна кода: открывает кандидат (в ходе решения точек не хватило; вне решения — свой «не вижу», никто не видит,
большинства «нет» нет), ничья — тихо, запасной сигнал по линку (линия второй стороны без кворума, а она не на связи
дольше `T_up`); закрывается, когда кто-то видит, «нет» набрало большинство, связь вернулась, приём состоялся, — и
ДО запуска процесса открытия по коду (`button:code_in`). Три попытки в час (`CODE_TRIES`): «код не подошёл» — попытка
в счёт, не код по форме — нет (`take.code_in` до перехода). Отказ процесса по коду снова открывает окно (поведение
прежнее; `qtake`/`qrel` пути по коду нет). Пока сессия пары закрыта словом `need_release`, кворум её линии выключен
причиной `release`: кандидат не решает, окна кода по голосам нет.

События таблицы — словарь целевой таблицы (`fsm/target/quorum_cand.tsv`) в итоговой форме: такт машины —
`tick:quorum_candidate` (шаги машины посчитаны до перехода, `CandTick`), точка шлюза основы по гостевому каналу —
`gw:qshare` (было `guest:in`; сама точка — в памяти подпакета до запуска процесса, в событии только её `x`), исход
процесса открытия по коду и срыв приёма — события соседа `in:failed` (было `tick:in`). Удаление пары (`T36a`…`T36c`) —
событие движка `unpair`; петли без перемен (`T90`, чтение имени второй стороны) — «не мой переход». Перечень автомата
для движка — `get_args(CandTableEvent) + get_args(views.CandEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.quorum.model import CandidateStep, Members, Off, Tally, Timing
from awgbot.agent.reserve.fsm.views import CandState, InView, Taking
from awgbot.agent.reserve.model import MoveFail, OpenFail, TakeBlock
from awgbot.agent.reserve.res.model import CodeBy
from awgbot.agent.reserve.take.model import CodeIn, OpenBy
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import QMem
from awgbot.agent.wire.pair.words import AskNo
from awgbot.proto.types import Max, Min, Moment

# ── сроки и пределы ──────────────────────────────────────────────────────────
NEED_RETRY_S: Final = 30                 # точка не пришла — `qneed` следующему «не вижу»
ASK_BUSY_MAX: Final = 3                  # `ask_no{busy}` лидера подряд — дальше к точкам без ожидания
CODE_TRIES: Final = 3                    # попыток кода в окне за `CODE_WINDOW_S`
CODE_WINDOW_S: Final = 3600              # окно счёта попыток кода

CAND_STATES: Final[tuple[CandState, ...]] = ("off", "quiet", "tie", "code")

CandTableEvent = Literal[
    "tick:quorum",                       # такт `reserve.quorum`: `refresh`, `code_link_watch` (тело — `model.QuoTick`)
    "tick:quorum_candidate",             # такт машины кандидата (тело — `CandTick`)
    "word:quorum_pair",                  # `qmem` основы второй линии (тело — `wire.quorum.words.QMem`)
    "word:ask_no",                       # лидер отказал просьбе (тело — `wire.pair.words.AskNo`)
    "gw:qshare",                         # точка ключа кворума от шлюза основы по гостевому каналу (тело — `ShareIn`)
    "button:code_in",                    # аварийный код принят к открытию: окно закрыть до запуска (тело —
                                         # `take.model.CodeIn`)
]

# почему окно кода закрыто: taken — «нет» набрало большинство или приём состоялся; seen — кто-то видит её (v = 1 —
# свой зонд); quorum — кворум её линии включился и «нет» ушло; link — связь по линку вернулась; used — код введён
# (процесс открытия пошёл); tie_over — ничья кончилась
CodeClosed = Literal["taken", "seen", "quorum", "link", "used", "tie_over"]


@dataclass(frozen=True)
class CodeWin:
    """Окно аварийного кода: открыто ли, с какого момента, эпизод (момент первого открытия: повторное открытие в том
    же эпизоде уведомление резерву не повторяет), почему открыто (`by`), сказано ли, почему и когда закрыто, код
    введён и процесс идёт (`pending`), моменты попыток в окне счёта (`tries`)."""
    open: bool
    since: Moment | None = None
    episode: Moment | None = None
    by: CodeBy | None = None
    told: bool = False
    closed: CodeClosed | None = None
    closed_at: Moment | None = None
    pending: bool = False
    tries: Annotated[tuple[Moment, ...], Max(CODE_TRIES)] = ()


@dataclass(frozen=True)
class Took:
    """Кому ушёл `qtake{e}` (обязательство «нет» у голосующих): линия, эпоха, узлы — им же `qrel{e}`, если решение
    снято или приём не состоялся."""
    l: Side
    e: Annotated[int, Min(0)]
    nodes: Annotated[tuple[Node, ...], Max(64)]


@dataclass(frozen=True)
class Manual:
    """Эпизод «запись вручную» (решение «забираю» не прошло предусловие `manual_dns`): сказано ли, с какого момента."""
    told: bool
    since: Moment


@dataclass(frozen=True)
class CandTie:
    """Ничья кандидата: эпизод, сказана ли (своему администратору и администратору второго сервера), кончилась;
    счёт последнего такта до приёма (`y`, `v`) — для «ничья кончилась переездом»."""
    since: Moment
    told: bool
    over: Moment | None = None
    y: Annotated[int, Min(0)] | None = None
    v: Annotated[int, Min(0)] | None = None


@dataclass(frozen=True)
class CandData:
    """Данные строки `quorum_cand`: состав линии второй стороны из её `qmem` (`peer`); решение «забираю» и его
    исполнение (`taking` — `views.Taking`: эпоха, узлы, стадия `ask` / `points` / `code`, паузы, счёт `busy`; начало
    стадии `stage_at`, последний `qneed` — `need_at`, просьба ушла — `asked`); обязательства (`took`); почему
    автоматический переезд сюда не пойдёт (`auto_block`); эпизод «запись вручную»; окно кода; ничья; чем открыт
    состоявшийся приём (`moved_by`)."""
    peer: MembersForm | None = None
    taking: Taking | None = None
    stage_at: Moment | None = None
    need_at: Moment | None = None
    asked: bool = False
    took: Took | None = None
    auto_block: TakeBlock | None = None
    manual: Manual | None = None
    code: CodeWin = CodeWin(open=False)
    tie: CandTie | None = None
    moved_by: Literal["quorum", "code"] | None = None


@dataclass(frozen=True)
class CandFacts:
    """Снимок фактов `quorum_cand`: пара есть; линия второй стороны (`side`), её состав (`members`, из `qmem` или
    `st.quo`), её кворум включён по её `st.quo` (`active`), причины выключения со своей стороны (`off`: цифры не
    сходятся, `release` при `SessionView.line_peer`), цифры её лидера (`timing`), я в составе (`me_in`), голосующих
    (`v`); приём второй стороны (`InView`: идёт ли он — `HOSTING`); почему приём сейчас не начнётся (`take.block`
    для `dead`/`rf` и `code`); свой взгляд на её бот (голосующий второго сервера: `see` / `sus` / `uns`), свой зонд
    слеп; она на связи по линку и с какого момента нет; ящик кода поколения её пакета есть; машина кандидата в
    памяти процесса (`exists`)."""
    paired: bool
    side: Side | None
    members: Members | None
    active: bool
    off: tuple[Off, ...]
    timing: Timing | None
    me_in: bool
    v: Annotated[int, Min(0)]
    inn: InView
    block: TakeBlock | None
    code_block: TakeBlock | None
    own: View
    blind: bool
    peer_alive: bool
    down_since: Moment | None
    code_box: bool
    exists: bool


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CandTick:
    """Тело `tick:quorum_candidate`: шаги машины кандидата этого такта в порядке исполнения (`Ask`, `Rel`, `Take`,
    `Tie`), счёт, начало большинства «нет» (`no_since`), решено ли, ничья ли, «нет» без её «вижу» снова (`seen_again`
    — их обязательство зря: `qrel`)."""
    steps: Annotated[tuple[CandidateStep, ...], Max(8)]
    tally: Tally
    no_since: Moment | None
    decided: bool
    tie: bool
    seen_again: Annotated[tuple[Node, ...], Max(64)] = ()


@dataclass(frozen=True)
class ShareIn:
    """Тело `gw:qshare`: шлюз основы `slot` прислал свою точку `x` многочлена поколения `q_gen` с отпечатком `qf`;
    сама точка — в памяти подпакета до запуска процесса (в строку, событие и очередь действий она не идёт)."""
    slot: Annotated[int, Min(1), Max(253)]
    x: Annotated[int, Min(1), Max(254)]
    q_gen: Annotated[int, Min(0)]
    qf: Annotated[str, Max(16)]


CodeTaken = CodeIn                       # тело `button:code_in`: то же, что у автомата `in` (номер открытия, момент
                                         # запуска — граница `cut`); код проверен по форме и правам до перехода


# ── тела событий соседей автомату `quorum_cand` (`views.CandEvent`) ──────────
@dataclass(frozen=True)
class InFailed:
    """Тело `in:failed` (шлёт `in` при срыве приёма): код срыва, чем открывали; срыв процесса по коду — его код
    (`reserve.model.CODE_WRONG` — «код не подошёл»: попытка в счёт, окно снова открыто). `in:serving`, `in:idle` —
    без тела. Сверить: тела событий `in` соседям у `take` не объявлены."""
    why: MoveFail
    by: OpenBy | None = None
    fail: OpenFail | None = None


AskNoIn = AskNo                          # тело `word:ask_no`


__all__ = ["ASK_BUSY_MAX", "AskNoIn", "CAND_STATES", "CODE_TRIES", "CODE_WINDOW_S", "CandData", "CandFacts",
           "CandTableEvent", "CandTick", "CandTie", "CodeClosed", "CodeTaken", "CodeWin", "InFailed", "Manual", "NEED_RETRY_S",
           "QMem", "ShareIn", "Took"]
