"""model.py — типы кворума стороны сервера (`quorum`): автомат `quorum_lead` (лидер своей линии и ограждение) — данные
строки, снимок фактов, закрытый перечень событий таблицы, тела событий; ключи кворума (`rsv_qkeys`) — объекты вызова
действий и тело их исхода; раздел `quorum` документа слота; сроки. Автомат `quorum_cand` — `quorum/cand_model.py`.

Линия `l` — сторона пары (`a` — пригласивший, `b` — принявший). Лидер своей линии — хост, несущий её пользователей:
дома — этот сервер (ответчик считает «да» по пробам голосующих), в отъезде — машина отъезда (`q2`: ответчик дома
считает «да» для возврата «сразу», решений и старта нет), у гостевого экземпляра — лидер линии основы. Счёт и правило —
чистые машины `agent/quorum` (их память — память процесса); что обязано пережить перезапуск (ограждение, принятая
эпоха, «большинство под эпохой по решению было», «ничья сказана», состав, ключи) — поля строки и ключ `rsv_qkeys`.

Цифры связки — `agent/quorum.model.Timing`, `TimingRule`. Лишение кворума — один срок `down_s` от момента, когда
кворума не стало (срок отдаёт машина — `Leader.deadline`; исполняет побудка по сроку, такт — запасной путь); кворум —
«да» не меньше половины в каждом ансамбле счёта либо свежая отметка удержания в пробе второго сервера.
Уведомление о несказанном ограждении (старт, возврат эпохи) — тактом машины лидера: срока строки (`Row.due`) у
автомата нет — событие движка `due` тела не несёт, а уведомлению нужен счёт «да».

Смена состава — совместное большинство. Новое поколение — только дома, без хода и без набора обновлений; иначе ждёт.
Предложение (`mine.g > active.g`) пишется на диск (`Kernel.to_disk()`) раньше слова `qmem`, и с этой записи машина
лидера считает по двум ансамблям — действующему и предложенному — до `qmem_ok` предложенного поколения; тогда
предложенный становится действующим и единственным. Предложение не отзывается, только заменяется новым; номер нового
больше всех выданных (`mine.g`) и больше всякого, названного второй стороной; `qmem_ok` другого поколения не
принимается. `st.quo` несёт действующий состав.

Принятая эпоха. Проба голосующего или слово `qstate{holder: self}` с эпохой больше моей — следование: держатель —
вторая сторона (`adopted`; журнал — код `adopt`), машина лидера — под принятой эпохой и ограждена. Право записи
после этого возвращает только слово второй стороны `qstate{l — моя линия, holder: peer, e больше моей}`: решения о
моей линии и приёма у неё нет, а эпоху `e` она записала себе на диск раньше, чем назвала, — её следующие решения
идут под эпохой не меньше `e`, гость открывается выше. Эпоха берётся названная (`granted`; журнал — код `back`:
держатель под ней), с ограждением кворума, пока правило лидера в силе: право записи вернёт обычное правило возврата.
Кворум «да» под принятой эпохой сам права записи не даёт (строка «жду её слова» раз на эпизод принятия). Пока следую,
`qstate{holder: peer}` уходит второй стороне сразу и дальше не реже `QSTATE_RESEND_S`. Сам лидер номер эпохи себе не
выбирает: взятая своим счётом эпоха + 1 — тот самый номер, до которого узлы поднимаются следующим «забираю», и их
пробы после решения шли бы в счёт «да» под моей эпохой (мир трёх машин: нарушитель `selfpass`,
`tests5/reserve/quorum/test_world.py`).

События таблицы — имена словаря целевой таблицы (`fsm/target/quorum_lead.tsv`) в итоговой форме: шаги такта
`reserve.quorum` — телом `tick:quorum` (`QuoTick.step`), такт машины лидера — `tick:quorum_leader` (её шаг посчитан
до перехода, `LeadTick`), слово кворума канала пары (`qmem_ok`, `qstate`) — `word:quorum_pair`, проба голосующего с
эпохой больше моей — `word:quorum_probe`, состав гостю от бота резерва — `word:quorum_guest`. Строки, которые в итог
не идут: `T05a`, `T05b` (ящик кода при сопряжении — первое поколение ключей той же транзакцией, что строка пары,
`pair/keys.init`), `T22` (сторона без новой формы канала), `T13b`, `T27b`, `T33b`, `T54` (режим «только читает»),
`T52` (запись при чтении экрана — слепота зонда пишется тактом пробы, `tick:quorum_probe`); удаление пары (`T50a`…
`T50c`) — событие движка `unpair`; переходы соседей (`T42`…`T44`) — события `views.LeadEvent`. Правило лидера гостя по
аварийному коду — «без вооружения» (`T13`): право записи без голосов до первого большинства «да» под эпохой по решению.
Пока сессия пары закрыта словом `need_release`, кворум выключен причиной `Off{code: release}`: лидер не огораживается.
Перечень автомата для движка — `get_args(LeadTableEvent) + get_args(views.LeadEvent)`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.quorum.model import LeaderStep, Members, Off, Timing
from awgbot.agent.reserve.fsm.views import Fenced, JrnView, LeadState, OutState
from awgbot.agent.reserve.pair.keys.model import Gen, HexSecret, MPrint
from awgbot.agent.wire.gwchan.doc import Print, QuorumSection
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import QMemOk, QState
from awgbot.proto.types import Max, Min, Moment

# ── сроки и пределы ──────────────────────────────────────────────────────────
TICK_S: Final = 5                        # такт `reserve.quorum`: состав, ключи, причины, машины, окно кода
PROBE_JITTER: Final = 0.4                # такт `reserve.quorum_probe` — `probe_s` ± 40 % (не маячок)
QMEM_RESEND_S: Final = 30                # предложенный состав без `qmem_ok` — повтор `qmem` не чаще
QKEYS_RESEND_S: Final = 60               # ключи без подтверждения держателя — повтор `qkeys` не чаще
QSTATE_RESEND_S: Final = 30              # следую за принятой эпохой — повтор `qstate{holder: peer}` не чаще
QF_MAX: Final = 32                       # отпечатков многочленов одного поколения `M` (смены порога) — не больше
QKEYS_DONE_KEEP: Final = 32              # исходов действий над ключом кворума по ключу идемпотентности — последние столько
PROBE_APPLY_S: Final = 300               # свои зонды: повтор `quo_up` (идемпотентно) не чаще
PROBE_SOCK_RETRY_S: Final = 30           # сокет зонда не открылся — повтор не чаще (до него зонд слеп)
PEERS_SYNC_S: Final = 60                 # второй адрес ответчика и пиры-зонды: сверка не чаще
INFO_EVERY_S: Final = 30                 # справка ответчика (устройств на связи — `traffic.live()`) — не чаще
EPOCH_SPAN: Final = 1000                 # чужая эпоха дальше своей больше чем на столько — не принимается (порча)

LEAD_STATES: Final[tuple[LeadState, ...]] = ("off", "leading", "fenced", "tie")

# шаг такта `reserve.quorum` (тело `tick:quorum`): refresh — состав по фактам (новое поколение, снятие без пары);
# keys_ensure — ящика кода нет (восстановление из копии): новое поколение с кодом; wanted — причины выключения и
# отметка «ключи подтверждены хоть раз»; keys_sync — многочлен ключа кворума под порог (включение, смена порога,
# выключение); unfence_unpaired — пары нет, а журнал огорожен; qmem — повтор предложенного состава; adopted — в
# отъезде по принятой эпохе: несёт ли вторая сторона моих после принятия; qstate — следую за принятой эпохой: слово
# `qstate{holder: peer}` второй стороне (первое — ближайшим тактом, повтор — `QSTATE_RESEND_S`); code_link_watch —
# запасное окно кода по линку (кандидат)
QuoStep = Literal["refresh", "keys_ensure", "wanted", "keys_sync", "unfence_unpaired", "qmem", "adopted", "qstate",
                  "code_link_watch"]

LeadTableEvent = Literal[
    "tick:quorum",                       # такт `reserve.quorum` (тело — `QuoTick`)
    "tick:quorum_leader",                # такт машины лидера: её шаг и счёт посчитаны до перехода (тело — `LeadTick`)
    "tick:quorum_probe",                 # такт пробы голосующего второго сервера: ушла ли проба (тело — `ProbeSent`)
    "start:quorum_leader_start",         # шаг старта модуля: ограждение старта до первого большинства «да»
    "start:quorum_guest_start",          # сборка гостя: старт без состава или с огороженным журналом
    "word:quorum_pair",                  # `qmem_ok` / `qstate` о моей линии по каналу пары (тело — `QMemOk | QState`)
    "word:quorum_probe",                 # проба голосующего на ответчике с эпохой больше моей (тело — `ProbeEpoch`)
    "word:quorum_guest",                 # гость: состав и цифры линии основы от бота резерва (тело — `GuestMembers`)
    "effect:keys",                       # исход `Call(KeysRenew)` (`pair.keys.model.KeysDone`)
    "effect:qkeys",                      # исход действия над ключом кворума (`QKeysDone`)
]


@dataclass(frozen=True)
class QuoTick:
    """Тело `tick:quorum`: какой шаг такта."""
    step: QuoStep


@dataclass(frozen=True)
class LeadTick:
    """Тело `tick:quorum_leader`: машина лидера своей линии в памяти процесса (`agent/quorum.Leader`) — шаг (`hold`,
    `fence`, `unfence`; правило — по обоим ансамблям счёта и отметке удержания; шаг, чьё событие не прошло,
    повторяется следующим событием), счёт «да» из `v` действующего
    ансамбля, ничья (v чётно, «да» = «нет» = v/2 без молчащих), аварийный возврат «сразу» (в отъезде: бот у второго
    сервера не видят больше половины дольше `T_up`; считает сторона кандидата о своём клоне — у стороны лидера
    всегда `False`), машина новая (`fresh`: создана дома, и это первое её событие автомату — ограждение старта
    первым тактом; у машины, созданной в отъезде, признака нет), ограждена ли машина и «старт» ли это,
    большинство ещё возможно за счёт
    неслышанных голосующих; событию ничьей — кто «да» и кто «нет» (`see`, `no` — `Leader.tally`) и справка своего
    ответчика на этот момент (`info`; `None` — нет). Событие приходит тактом `reserve.quorum` и побудкой по сроку
    машины."""
    step: LeaderStep
    yes: Annotated[int, Min(0)]
    v: Annotated[int, Min(0)]
    tie: bool
    back: bool
    fresh: bool
    fenced: bool
    starting: bool
    hopeful: bool
    see: tuple[Node, ...] = ()
    no: tuple[Node, ...] = ()
    info: ProbeInfo | None = None


@dataclass(frozen=True)
class ProbeSent:
    """Тело `tick:quorum_probe`: проба голосующего второго сервера ушла из своего сокета (`False` — моя слепота, не
    молчание лидера: момент «зонда нет» — в строку, строка журнала — раз на эпизод)."""
    sent: bool


@dataclass(frozen=True)
class ProbeEpoch:
    """Тело `word:quorum_probe`: эпоха пробы голосующего больше моей — эпоха, узел, у гостя ли (уступка)."""
    e: Annotated[int, Min(0)]
    who: Node
    guest: bool = False


@dataclass(frozen=True)
class GuestMembers:
    """Тело `word:quorum_guest`: линия основы, состав и цифры её лидера, порт ответчика, включён ли кворум линии
    (слово хозяина `quorum`); `l` пусто — состава нет: ответчик гостя снят, `active` тогда не читается."""
    l: Side | None
    members: Annotated[tuple[Node, ...], Max(64)]
    timing: TimingDigits | None
    port: Annotated[int, Min(0), Max(65535)]
    active: bool = True


PairQuo = QMemOk | QState                # тело `word:quorum_pair`


# ── данные строки `quorum_lead` ──────────────────────────────────────────────
@dataclass(frozen=True)
class Adopted:
    """Принятая по пробе или `qstate{holder: self}` чужая эпоха (держатель — вторая сторона): эпоха, когда, от кого;
    после принятия вторая сторона несла моих (`hosting_seen` — выхода домой по `idle` больше нет) или сказала, что не
    несёт (`idle_seen` — отъезд по принятой эпохе кончается дома; права записи это не возвращает: его возвращает её
    слово `qstate{holder: peer}`); `kept` — сказанный эпизод ограждения кворума, закрытый принятием: возврат эпохи
    его продолжает (правило лидера в силе) либо закрывает событием; несказанный не хранится."""
    e: Annotated[int, Min(0)]
    at: Moment
    who: Node
    hosting_seen: bool = False
    idle_seen: bool = False
    kept: Fenced | None = None


@dataclass(frozen=True)
class Armed:
    """Под эпохой по решению о переезде было первое большинство «да» — правило лидера в силе (гость)."""
    e: Annotated[int, Min(0)]
    at: Moment


@dataclass(frozen=True)
class TieMark:
    """Ничья: эпизод (момент начала), сказана ли, когда кончилась (отбой — `tie_clear_s`); счёт «да» из `v`
    последнего такта дома при сказанной ничьей (`yes`, `v` — отбою «переехали»: к нему машину лидера уже сменила
    машина отъезда; `v` = 0 — счёта нет, отбой без уведомления)."""
    since: Moment
    told: bool
    over: Moment | None = None
    yes: Annotated[int, Min(0)] = 0
    v: Annotated[int, Min(0)] = 0


@dataclass(frozen=True)
class LeadData:
    """Данные строки `quorum_lead`: свой предложенный состав (`mine`) и действующий (`active`, подтверждён `qmem_ok`
    второй стороны; когда) — пока `mine.g > active.g`, счёт идёт по обоим; когда ушёл последний `qmem`; ограждение
    кворума (`fenced` — единственный носитель, его читает положение сервера); принятая эпоха (`adopted`); эпоха,
    под которой право записи вернула вторая сторона своим словом (`granted` — её читает писатель роли журнала кодом
    `back`; новое принятие обнуляет); большинство под эпохой по решению (`armed`); ничья; «жду её слова» после
    принятия сказано под этой эпохой (`adopt_told`); когда ушёл последний `qstate{holder: peer}` при принятой эпохе
    (`qstate_at`; принятие обнуляет — первое слово ближайшим тактом); ключи кворума подтверждены хоть раз
    (`keys_ok`); свой зонд пробы не уходит с момента (`blind_since`), слеп ли он дольше предела — строка журнала
    сказана (`blind_told`; предел — `max(up_s, 2 · PROBE_SOCK_RETRY_S)`)."""
    mine: MembersForm | None = None
    active: MembersForm | None = None
    acked_at: Moment | None = None
    qmem_at: Moment | None = None
    fenced: Fenced | None = None
    adopted: Adopted | None = None
    granted: Annotated[int, Min(0)] = 0
    armed: Armed | None = None
    tie: TieMark | None = None
    adopt_told: Annotated[int, Min(0)] = 0
    qstate_at: Moment | None = None
    keys_ok: bool = False
    blind_since: Moment | None = None
    blind_told: bool = False


@dataclass(frozen=True)
class LeadFacts:
    """Снимок фактов `quorum_lead`: пара есть и своя линия (`side`); состав по фактам (`members` — `Slot.usable` шлюзы
    своей линии и оба сервера; `None` — не собрать) и подтверждён ли (`acked`); причины выключения (`off`, в том числе
    `release` при `SessionView.line_peer`; причины `keys` нет, когда в составе нет шлюзов, ключи подтверждены сейчас
    либо были подтверждены хоть раз — `LeadData.keys_ok`); цифры (`timing`; связка не сходится — причина `timing` в
    `off`); отъезд (`q2`: своим шлюзам сказано, что пользователи у второго сервера, — `OutView.state` из `pointing`,
    `handing`, `confirming`, `away`, кроме пересылки возврата: `BackView.state` из `releasing_peer`, `relaying`;
    ответчик дома считает «да» для возврата «сразу»), лидер ли я своей линии (`leader`: у сервера — пара есть и не
    отъезд; у гостя — он лидер линии основы), мои пользователи дома (`OutView.state`), идёт ли ход (`busy`:
    `OutView.state` не `home` и не `away`, `BackView.state` не `idle` либо `InView.state` не `idle` и не `serving`),
    набор обновлений (`updates.running`); журнал (`JrnView`); сборка гостя (`guest`), гость ждёт состав
    (`waiting`), вебхук гостя не здесь (`hook_foreign`), хвост из открытия перенесён (`tail_moved`); последнее `st`
    второй стороны и на связи ли она (`peer_alive`; `peer_idle` — в её `st`, пришедшем после принятия эпохи, моих
    нет: слово приёма `idle`; пока сессия закрыта словом `need_release`, её `st` устарело — ложь); ящик кода есть
    (`code_box`);
    ключи кворума у держателей подтверждены (`keys_confirmed`: многочлен есть и каждый держатель подтвердил); ключ
    кворума таков, каким должен быть (`qkeys_fit`: в составе по фактам есть шлюз — многочлен есть, к нынешнему
    поколению `M`, под порог этого состава и с его держателями; шлюзов нет — многочлена нет); имя своего сервера
    (`me` — полям событий; не названо — буква своей линии) и имя второго по строке пары (`peer` — полям событий,
    пока она не сказала `st`; пары нет — пусто); имена шлюзов состава по строкам слотов (`gw_names`: слот и имя —
    ссылкам на слоты в полях событий; у гостя пусто)."""
    paired: bool
    side: Side | None
    members: Members | None
    acked: bool
    off: tuple[Off, ...]
    timing: Timing
    leader: bool
    q2: bool
    out: OutState
    busy: bool
    fleet: bool
    jrn: JrnView
    guest: bool
    waiting: bool
    hook_foreign: bool
    tail_moved: bool
    peer_st: St | None
    peer_alive: bool
    peer_idle: bool
    code_box: bool
    keys_confirmed: bool
    qkeys_fit: bool
    me: str
    peer: str = ""
    gw_names: tuple[tuple[int, str], ...] = ()


# ── ключ кворума (`rsv_qkeys`): многочлен `Mq` порога t текущего `M` ─────────
@dataclass(frozen=True)
class Holder:
    """Держатель точки ключа кворума: узел (второй сервер или шлюз), её `x`, подтвердил ли держатель (`qkeys_ok` /
    отпечаток в снимке шлюза), когда нынешний многочлен сказан ему впервые (шлюзу — канал слота принял смену
    документа, второму серверу — слово `qkeys` ушло; повторы слова отметку не двигают, не сказано — `None`)."""
    node: Node
    x: Annotated[int, Min(1), Max(254)]
    ok: bool = False
    said_at: Moment | None = None


@dataclass(frozen=True)
class QKeysState:
    """Ключ кворума (`rsv_qkeys`, секрет; в копию не идёт — после восстановления заново): поколение `M`, к которому
    многочлен, порог `t` (0 — многочлена нет: голосование выключено), поколение многочлена и его отпечаток, ящик
    кворума и точки держателей (секрет: только словам `qkeys` и разделу `quorum` документа своего шлюза), держатели,
    отпечатки прежних многочленов того же `M` (держатель с прежним — ещё не сменил; не больше `QF_MAX`), исходы
    последних действий автомата по ключу идемпотентности (`done`; не больше `QKEYS_DONE_KEEP` — повтор действия,
    в том числе после перезапуска процесса, отдаёт прежний исход и многочлена не меняет).

    Держатели — ровно точки `xs` действия `QKeysSync`, в его порядке: `x == RESERVE_X` — узел второго сервера
    (буква второй линии), иначе шлюз своей линии со слотом `x - GATEWAY_X0`; новый многочлен — все `ok` заново.
    Номер `q_gen` — прежний + 1 (записи не было — 1). После `QKeysDrop` запись остаётся: `t` = 0, `qf`, `box` пусты,
    точек и держателей нет, `q_gen` и `m_gen` прежние, отпечаток снятого многочлена — в `old_qf`. Новое поколение
    `M` (`m_gen` действия больше записанного) — `old_qf` заново."""
    m_gen: Gen
    t: Annotated[int, Min(0), Max(254)]
    q_gen: Gen
    qf: MPrint
    box: HexSecret
    points: Annotated[tuple[tuple[Annotated[int, Min(1), Max(254)], HexSecret], ...], Max(254)]
    holders: Annotated[tuple[Holder, ...], Max(254)]
    old_qf: Annotated[tuple[MPrint, ...], Max(QF_MAX)] = ()
    done: Annotated[tuple[tuple[str, QKeysDone], ...], Max(QKEYS_DONE_KEEP)] = ()


@dataclass(frozen=True)
class QKeysInfo:
    """Ключ кворума без секретов — чтениям и снимку фактов: поколение `M`, порог, поколение и отпечаток многочлена,
    держатели и их подтверждения."""
    m_gen: Gen
    t: Annotated[int, Min(0), Max(254)]
    q_gen: Gen
    qf: MPrint
    holders: Annotated[tuple[Holder, ...], Max(254)]


# ── действия над ключом кворума: `Call(op=…)` автомата `quorum_lead`; исполнитель — `Quorum.execute` ──
@dataclass(frozen=True)
class QKeysSync:
    """Новый многочлен под порог `t` для держателей `xs` (`pair/keys.shares`) — в `rsv_qkeys`; разделы `quorum`
    шлюзов сменились — `slots.channel_touch(slot)`, второму серверу — `qkeys` словом сессии."""
    t: Annotated[int, Min(2), Max(254)]
    xs: Annotated[tuple[Annotated[int, Min(1), Max(254)], ...], Min(2), Max(254)]


@dataclass(frozen=True)
class QKeysDrop:
    """Голосование выключено (шлюзов в составе нет) — многочлен и ящик кворума прочь; разделы сменились."""


QKeysAct = QKeysSync | QKeysDrop
EV_QKEYS: Final = "effect:qkeys"


@dataclass(frozen=True)
class QKeysDone:
    """Тело `effect:qkeys`: какое действие, прошло ли; новое поколение и отпечаток многочлена (секретов нет);
    `first` — многочлена до действия не было: голосование включилось (смена порога — нет). `ok` ложно — писать
    нечего: пары либо ключей переезда нет (`KeysError("none")`); действие закрыто, отказом это не служит. Снятие
    при отсутствующем многочлене — `ok` истинно."""
    op: Literal["sync", "drop"]
    ok: bool
    q_gen: Gen = 0
    qf: MPrint = ""
    first: bool = False


# ── раздел `quorum` документа слота (порт `slots.Sections`) ──────────────────
@dataclass(frozen=True)
class QuoSection:
    """Раздел `quorum` документа шлюза своей линии: состав, порог, порт ответчика, эпоха, параметры зондов к серверу
    (`h`; хост — `slots.channel(slot).srv_ep`, нет — собственный адрес) и к клону у второй стороны (`r`), точка шлюза
    ключа кворума (секрет), цифры; отпечаток раздела."""
    body: QuorumSection
    print: Print


__all__ = ["Adopted", "Armed", "EPOCH_SPAN", "EV_QKEYS", "GuestMembers", "Holder", "INFO_EVERY_S", "LEAD_STATES",
           "LeadData", "LeadFacts", "LeadTableEvent", "LeadTick", "PEERS_SYNC_S", "PROBE_APPLY_S", "PROBE_JITTER",
           "PROBE_SOCK_RETRY_S", "PairQuo", "ProbeEpoch", "ProbeSent", "QF_MAX", "QKEYS_DONE_KEEP", "QKEYS_RESEND_S", "QKeysAct",
           "QKeysDone", "QKeysDrop", "QKeysInfo", "QKeysState", "QKeysSync", "QMEM_RESEND_S", "QSTATE_RESEND_S",
           "QuoSection", "QuoStep", "QuoTick",
           "TICK_S", "TieMark"]
