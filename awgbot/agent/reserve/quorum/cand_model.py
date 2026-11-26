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
прежнее). Путь по коду несёт своё «забираю»: ввод кода пишет решение со стадией `code` и узлы `CandFacts.gw_live` —
им тем же переходом идёт `qtake{how: code}` действием автомата (без условий и ответа, одной попыткой), срыв
открытия — `qrel{e}` тем же узлам следующим действием той же очереди: слово о срыве своё «забираю» не обгоняет.
Событие `button:code_in` шлёт `take`, не сторона: сторона по строке (решение в стадии `code` с отметкой «код
введён») держит своего голосующего поднятым до e + 1. Пока сессия пары закрыта словом `need_release`, кворум её
линии выключен причиной `release`: кандидат не решает, окна кода по голосам нет.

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
from awgbot.agent.reserve.pair.keys.model import Gen, HexSecret, MPrint
from awgbot.agent.reserve.res.model import CodeBy
from awgbot.agent.reserve.take.model import CodeIn, OpenBy
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, View
from awgbot.agent.wire.quorum.words import QMem, TakeWhy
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
    "word:quorum_pair",                  # слово второй стороны о её линии: `qmem` — её состав (тело —
                                         # `wire.quorum.words.QMem`), `qstate{holder: peer}` — её лидер следует и
                                         # ждёт моего слова (тело — `wire.quorum.words.QState`)
    "word:ask_no",                       # лидер отказал просьбе (тело — `wire.pair.words.AskNo`)
    "gw:qtake_ok",                       # шлюз основы подтвердил «забираю» (гостевой канал; тело — `TakeReply`)
    "gw:qtake_no",                       # шлюз основы отказал в подтверждении (тело — `TakeReply` с причиной)
    "gw:qshare",                         # точка ключа кворума от шлюза основы по гостевому каналу (тело — `ShareIn`)
    "take:input",                        # точек хватает, вход процесса открытия уже в памяти `take`
                                         # (`Take.open_input`) — запускать (тело — `OpenReady`)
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
    """Ничья кандидата: с какого момента она сложена (`since` — эпизод), сказана ли (своему администратору и
    администратору второго сервера); `over` — у сказанной: с какого момента ничьей нет (от него срок отбоя; ничья
    вернулась — снова `None`), у закрытой (`told` ложно) — когда закрыта; счёт последнего такта (`y`, `v`) — отбою
    «переехали». Не сказанная ничья в строке не лежит: срок до объявления считается по факту такта (`tie_since`)."""
    since: Moment
    told: bool
    over: Moment | None = None
    y: Annotated[int, Min(0)] | None = None
    v: Annotated[int, Min(0)] | None = None


@dataclass(frozen=True)
class CandData:
    """Данные строки `quorum_cand`: действующий состав линии второй стороны (`peer`) и предложенный ею (`peer_next` —
    из её `qmem`; на диск раньше ответа `qmem_ok`; действующим становится, когда её `st.quo` назвал его поколение:
    до того счёт идёт по обоим); отметка эпохи её линии (`line_e`: номер, который этот сервер назвал её лидеру
    словом `qstate{holder: peer}`; свой голосующий не ниже неё); решение «забираю» и его исполнение (`taking` —
    `views.Taking`: эпоха, узлы, стадия `confirm` / `ask` / `points` / `code` / `opened`, подтвердившие, номер
    круга, паузы, счёт `busy`; начало стадии `stage_at`, последний `qneed` — `need_at`, просьба ушла — `asked`,
    лидер согласился и отдаёт пользователей сам — `agreed_at`; начало большинства «нет» на момент решения —
    `no_since`: словам `ask`, `qneed` и событиям; решение принято при своём «не вижу» — `own_uns`: вид переезда
    `dead`, иначе `rf`); обязательства (`took`); почему автоматический переезд сюда не пойдёт (`auto_block`); эпизод
    «запись вручную»; окно кода; ничья; чем открыт состоявшийся приём (`moved_by`)."""
    peer: MembersForm | None = None
    peer_next: MembersForm | None = None
    line_e: Annotated[int, Min(0)] = 0
    taking: Taking | None = None
    stage_at: Moment | None = None
    need_at: Moment | None = None
    asked: bool = False
    agreed_at: Moment | None = None
    no_since: Moment | None = None
    own_uns: bool = False
    points: Annotated[tuple[int, ...], Max(64)] = ()     # номера `x` принятых точек шлюзов (сами точки — в памяти)
    took: Took | None = None
    auto_block: TakeBlock | None = None
    manual: Manual | None = None
    code: CodeWin = CodeWin(open=False)
    tie: CandTie | None = None
    moved_by: Literal["quorum", "code"] | None = None


@dataclass(frozen=True)
class CandFacts:
    """Снимок фактов `quorum_cand`: пара есть; линия второй стороны (`side`), её состав (`members`, из `qmem` или
    `st.quo`), её кворум включён по её `st.quo` (`active`), почему он не включён (`off`: свои причины — цифры её
    лидера из `st.quo.tm` расходятся с моими: `timing` без правила; `release` при `SessionView.line_peer`, — затем
    названные ею в `st.quo.why`, какие разобрал `Off.parse`; одна причина — один раз),
    цифры её лидера (`timing`), я в составе (`me_in`), голосующих
    (`v`); приём второй стороны (`InView`: идёт ли он — `HOSTING`); почему приём сейчас не начнётся (`take.block`
    для `dead`/`rf` и `code`); свой взгляд на её бот, каким его получает машина (`own` — голосующий о её сервере:
    `see` / `sus` / `uns` / `held`; голосующего нет либо зонд слеп — `new`); свой зонд слеп (`blind`: пробы не уходят
    из сокета либо голосующего нет дольше предела `lead_moves.blind_limit` по своим цифрам; пока идёт приём её
    пользователей — не слеп); она на связи по линку и с какого момента нет; ящик кода её линии того же `M`, что её
    пакет у меня, есть (`code_box` — `cand_needs.PeerKeysRead`); машина кандидата в
    памяти процесса (`exists`). Полям событий и словам: имя своего сервера (`me`; пусто — не названо) и её имя
    (`peer`: как она назвала себя в `st`, иначе по строке пары); сессия канала пары открыта (`session_up` — поле
    `linked`); `peer_alive` — `Session.alive()`: сессия открыта и живость второй стороны не `down` (просьба `ask`
    идёт только такой). Эпоха своего голосующего о её линии (`own_e` — `OwnSeen.epoch`; голосующего нет — `None`:
    решения нет); поколение действующего состава её линии по её `st.quo` (`st_g`; не говорила — 0); срок ответа на
    просьбу (`ask_s` — настройка `reserve.ask_seconds`); она сама отдаёт пользователей (`peer_leaving` — её
    `st.out` — `leaving`). Окну кода: администратор второго сервера известен (`peer_admin`), оба сервера ведёт один
    человек (`same_admin`), кто-то из аккаунтов её администратора открывал бота этого сервера (`peer_admin_open` —
    ему можно сказать); с какого момента держится свой взгляд (`own_since` — `OwnSeen.since`); хотя бы один шлюз
    основы с живым гостевым каналом её видит (`gw_sees` — последнее слово `see` либо `held`; машины нет — ложь).
    Ключ её линии у этого сервера без секретов (`pq`; записи нет — `None`). Её пакет у этого сервера есть (`pkg` —
    `package.received`: запасному окну по линку ящик кода не нужен, а пакет нужен); шлюзы основы с живым гостевым
    каналом (`gw_live`: их пишет в решение ввод кода — им уходит `qtake{how: code}`; машины нет — пусто)."""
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
    me: str = ""
    peer: str = ""
    session_up: bool = False
    own_e: Annotated[int, Min(0)] | None = None
    st_g: Annotated[int, Min(0)] = 0
    ask_s: Annotated[int, Min(1)] = 10
    peer_leaving: bool = False
    peer_admin: bool = False
    same_admin: bool = False
    peer_admin_open: bool = False
    own_since: Moment | None = None
    gw_sees: bool = False
    pq: PeerQ | None = None
    pkg: bool = False
    gw_live: Annotated[tuple[Node, ...], Max(64)] = ()


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CandTick:
    """Тело `tick:quorum_candidate`: один шаг машины кандидата (`Rel`, `Confirm`, `Take` — по событию на шаг,
    в порядке шагов её `tick`; у события одна строка таблицы, поэтому шаги одного оборота идут отдельными событиями;
    шаг `Ask` событием не идёт — слово `qask` шлёт сторона (эпоха в нём — по фактам: при решении в строке — эпоха
    решения, иначе эпоха своего голосующего); шаг `Tie` тоже не идёт: сроки ничьей считают правила по
    фактам сверки — отметка «сказано» в строке переживает перезапуск, а объявление машины нет) либо сверка без шага
    (`step` — `None`: раз в такт `reserve.quorum`, после событий шагов). К шагу — счёт, начало большинства «нет»
    (`no_since` — часами стены), идёт ли в машине подтверждение (`confirming`: от первого `Confirm` до `Take`, `Rel`,
    `drop`, `reset`), решено ли (`decided`: от `Take`), ничья ли и с какого момента (`tie` — `Candidate.is_tie`;
    `tie_since` — `Candidate.tie_since` часами стены; ничья есть, а момента нет — срок не идёт) — всё после шага.
    Событию ничьей — справка о её трафике со слов видящего шлюза (`info` и чья она — `info_by`: выбор —
    `cand_tie.best` по `Candidate.infos()` и `tally.yes`; справки нет — `None`). Машина живёт в памяти процесса: в
    строке решение есть (`CandData.taking`, открытие не запущено), а в машине его нет (сверка: `confirming` и
    `decided` ложны) — процесс перезапущен либо машина создана заново: решение снимается, как при `Rel`."""
    step: CandidateStep | None
    tally: Tally
    no_since: Moment | None
    confirming: bool
    decided: bool
    tie: bool
    tie_since: Moment | None = None
    info: ProbeInfo | None = None
    info_by: Node | None = None


@dataclass(frozen=True)
class ShareIn:
    """Тело `gw:qshare`: шлюз основы `slot` прислал свою точку `x` многочлена поколения `q_gen` с отпечатком `qf`;
    сама точка — в памяти подпакета до запуска процесса (в строку, событие и очередь действий она не идёт)."""
    slot: Annotated[int, Min(1), Max(253)]
    x: Annotated[int, Min(1), Max(254)]
    q_gen: Annotated[int, Min(0)]
    qf: Annotated[str, Max(16)]


@dataclass(frozen=True)
class PeerQ:
    """Ключ кворума её линии у этого сервера (сторона резерва) без секретов — снимку фактов: поколение и отпечаток
    многочлена (их несут `qneed` и `qshare`), порог (части многочлена нет — 0, иначе не меньше 2), есть ли своя
    точка (в сбор идёт только при своём «не вижу»), есть ли ящик кворума. Пока пакет у меня прежнего поколения `M`,
    а ключи уже нового — это ключи поколения пакета."""
    q_gen: Annotated[int, Min(0)]
    qf: Annotated[str, Max(16)]
    thr: Annotated[int, Min(0), Max(255)]
    own: bool
    box: bool


@dataclass(frozen=True)
class PeerKeys:
    """Ключи линии второй стороны у этого сервера (сторона резерва) одного поколения `M` — принятое слово `qkeys`:
    точка этого сервера на её прямой кода и ящик кода (`cy`, `cbox`), поколение прямой кода (`c_gen`); пока её кворум
    решает — точка этого сервера на многочлене (`y`), ящик кворума, порог, поколение и отпечаток многочлена (части
    многочлена в слове не было — `q_gen` и `thr` нули, `qf`, `y`, `qbox` пусты); когда принято. Секрет: точки и ящики
    идут только входам процесса открытия (`take.model.CodeSecret`, `SharesSecret`)."""
    l: Side
    m_gen: Gen
    mf: MPrint
    c_gen: Gen
    cy: HexSecret
    cbox: HexSecret
    at: Moment
    q_gen: Gen = 0
    thr: Annotated[int, Min(0), Max(255)] = 0
    qf: MPrint = ""
    y: HexSecret = ""
    qbox: HexSecret = ""


@dataclass(frozen=True)
class PeerKeysState:
    """Запись `rsv_qkeys_in` (секрет; в копию не идёт; удаление пары снимает по реестру): последние принятые ключи
    её линии (`cur`) и ключи прежнего поколения `M` (`prev` — пока её пакет у меня прежнего поколения, открывать его
    нужно ими). Слово другого `M` (другой номер либо тот же номер с другим отпечатком — основа восстановлена из
    копии) сдвигает `cur` в `prev`; слово того же `M` заменяет `cur` на месте, `prev` цел. Записи нет — вторая сторона
    повторяет `qkeys`, пока не получит `qkeys_ok`."""
    cur: PeerKeys
    prev: PeerKeys | None = None


@dataclass(frozen=True)
class OpenReady:
    """Тело `take:input`: вход процесса открытия по точкам положен в память `take` под номером `oid`
    (`Take.open_input` — раньше события)."""
    oid: Annotated[str, Max(16)]


@dataclass(frozen=True)
class TakeReply:
    """Тело `gw:qtake_ok` и `gw:qtake_no`: ответ шлюза основы `node` на `qtake{e, n, how: vote}` — эпоха и номер
    круга из слова; у отказа — причина (`seen` — видит лидера, `lapsed` — обязательства нет, `epoch` — знает эпоху
    больше); у подтверждения `why` — `None`. Правило сверяет узел и эпоху с записью решения (ответ под другую эпоху
    либо от узла вне `Taking.nodes` — петля); номер круга сверяет машина кандидата (`take_ok`, `take_no`): ей ответ
    отдаёт сторона после перехода."""
    node: Node
    e: Annotated[int, Min(0)]
    n: Annotated[int, Min(0)]
    why: TakeWhy | None = None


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
           "OpenReady", "PeerKeys", "PeerKeysState", "PeerQ", "QMem", "ShareIn", "TakeReply", "Took"]
