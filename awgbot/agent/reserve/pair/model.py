"""model.py — типы автоматов пары (`pair`) и администратора второго сервера (`peer_admin`): данные строк, снимки
фактов, закрытые перечни событий таблиц, отказы сопряжения, объекты вызова действий над линком пары и тела исходов.

События таблиц — имена словаря целевых таблиц (`<источник>:<имя>`): `button:` — действие человека (операция `ops`),
`word:` — слово канала пары или сопряжения (его передаёт сессия), `tick:` — такт, `effect:` — исход действия этого
же автомата. Развилка, которую целевая таблица пишет в скобках (`button:invite_cancel[why=code]`), — телом события,
не именем. События соседей — `fsm/views.py` (`PairEvent`); события самого движка (`agent_started`, `due`,
`host_rebooted`, `unpair`) в перечни не входят. Перечень автомата для движка (`MachineSpec.events`) — события таблицы
и события соседей: `get_args(PairTableEvent) + get_args(views.PairEvent)`; у `peer_admin` — только события таблицы.
Удаление пары у `peer_admin` (целевые `button:unpair | tick:pair_confirm | word:peer_gone`) — событие движка `unpair`
(`Engine.clear_pair` в транзакции перехода `pair`).

Строки целевых таблиц, которые в итог не идут: о прежней форме канала (`pair.T12` в части «сторона без новой формы»,
`pair.T20` — заменён словом `need_release`, `peer_admin.T03` — `st` без описателя); о номерах сообщений бота
(`pair.T04` — номер живого сообщения у бота, `pair.T36` — «итог отдан» живому сообщению: итог сопряжения —
`live_end` события `evt_reservePair_invite_progress`); «открыл бот» (`peer_admin.T09`, `T10`, `T10b` — отметка
`identity`, `Binding.seen_by`); ключи переезда (`pair.T41`…`T49` — подпакет `pair/keys`: первое поколение — той же
транзакцией, что строка пары; смена поколения по пути домой и отметки — действиями `Call(KeysAct)` автоматов `out`,
`back`, `in`; снимок шлюза с точкой — кворум; новый код — `ops.code_renew`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Final, Literal

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.reserve.fsm.views import JrnState, PairState, SessionView
from awgbot.agent.reserve.model import PeerName, Version
from awgbot.agent.reserve.pair.store.model import CloseWhy, Invitation, Peer
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.wire.pair.words import PairHello
from awgbot.core.link.model import PairLink
from awgbot.proto.types import Addr4, Max, Min, Moment, Port, SysText

# ── сроки и пределы ──────────────────────────────────────────────────────────
INVITE_S: Final = 3600                   # срок приглашения (кладётся в строку приглашения)
CONFIRM_S: Final = 10 * 60               # пара без первой сессии на новых ключах дольше — снимается (`unconfirmed`)
SESSIONS_MAX: Final = 10                 # сессий сопряжения на одно приглашение
CODE_TRIES: Final = 3                    # неверных кодов сопряжения — третий закрывает приглашение
INVITE_TICK_S: Final = 60                # такт `reserve.invite`: срок, подтверждение пары, снятие неподтверждённой

# ── автомат `pair` ───────────────────────────────────────────────────────────
PairTableEvent = Literal[
    "button:invite_issue",               # «📤 Пригласить» — после `link.pair_stage` (тело — `Staged`)
    "button:invite_cancel",              # «⬅️ Отменить» и закрытие по причине (тело — `Cancel`)
    "button:accept_go",                  # «🛟 Подключиться» — после `link.pair_join` (тело — `Joined`)
    "button:pair_code",                  # код сопряжения из чата пригласившего (тело — `CodeTry`)
    "button:unpair",                     # «🗑 Удалить резерв» и терминал (тело — `UnpairBy`)
    "word:pair_hello",                   # принявший начал сессию сопряжения (тело — `wire.pair.words.PairHello`)
    "word:need_release",                 # первое слово сопряжения другой линии: сессия ответила `need_release` и
                                         # закрылась (тело — `LineSeen`)
    "word:accept_eph",                   # принявшему — разовый ключ пригласившего (`pair_eph`)
    "word:accept_ok",                    # принявшему — `pair_ok` под ключом сопряжения
    "word:accept_commit",                # принявший отдал `pair_admin` — пара у него (тело — `Linked`)
    "word:accept_abort",                 # принявший: сопряжение сорвалось (тело — `Abort`)
    "word:accept_wrong",                 # принявшему — `pair_wrong`: код не подошёл (тело — `words.PairWrong`)
    "word:pair_ok_body",                 # пригласивший: сессия просит тело `pair_ok` (новые ключи линка)
    "word:pair_admin",                   # пригласивший: `pair_admin` принявшего — пара у него (тело — `Linked`)
    "word:st",                           # `st` второй стороны при паре (тело — `wire.pair.st.St`)
    "word:peer_gone",                    # слово `gone` второй стороны
    "tick:invite",                       # такт `reserve.invite`: срок приглашения
    "tick:pair_confirm",                 # такт `reserve.invite`: пара без первой сессии дольше `CONFIRM_S`
    "effect:link",                       # исход действия над линком пары (`LinkDone`)
    "effect:zone_ok",                    # исход действия над зоной при удалении пары (`zone.model.ZoneDone`)
    "effect:zone_failed",                # (`zone.model.ZoneFailed`)
]
PAIR_STATES: Final[tuple[PairState, ...]] = ("none", "waiting", "connected", "accepted", "closing", "linked")
DirName = Literal["out", "inn"]


@dataclass(frozen=True)
class PairData:
    """Данные строки `pair`: идущее приглашение или подключение (`invite`; пары нет и не сопрягаемся — `None`);
    когда пара встала (`linked`), была ли первая сессия на новых ключах (`confirmed` — снимает срок `CONFIRM_S`);
    «одна база» (база второго сервера — копия этой) — замечено и сказано; какие направления сказаны выключенными и
    по какой причине (`off` — по разу на расхождение: «выключено» и «снова готово» говорит автомат по смене);
    описание линка, поднятого под приглашение или подключение (`link`: интерфейс, подсеть, порт, номер приглашения
    — не секрет; у принявшего подсеть — из приглашения, не из настроек), а на шаге `gone` — линка снятой пары:
    строки пары к снятию линка уже нет, и повтор снятия по сроку берёт описание отсюда; при паре — `None` (линк
    описывает строка пары)."""
    invite: Invitation | None = None
    link: PairLink | None = None
    linked: Moment | None = None
    confirmed: bool = False
    same_base: bool = False
    same_base_told: bool = False
    off: Annotated[tuple[DirName, ...], Max(2)] = ()


@dataclass(frozen=True)
class PairFacts:
    """Снимок фактов `pair` в транзакции перехода: строка пары (`pair/store`), память сопряжения этого приглашения в
    процессе (`live`: разовый ключ, код и ключ сопряжения — секреты, только в памяти; после перезапуска её нет),
    срок приглашения вышел (`expired`), срок подтверждения пары вышел (`confirm_due`), сессия (`SessionView`),
    готовность (`reserve.ready`), собственный адрес сервера известен (`own_host`), у этого сервера есть шлюз своей
    линии (`gw`), Telegram этого сервера настроен (`tg`: адаптер и привязка администратора), направления сейчас
    (`out`, `inn` — `pair/compat`), идёт ли ход и где пользователи (`away` — мои у второго сервера, `hosting` —
    его у меня: удаление пары отказывает, `gone` второй стороны пару не снимает), роль журнала."""
    peer: Peer | None
    live: bool
    expired: bool
    confirm_due: bool
    session: SessionView
    ready: bool
    own_host: bool
    gw: bool
    tg: bool
    out: Direction
    inn: Direction
    away: bool
    hosting: bool
    jrn: JrnState


# ── тела событий `pair` ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Staged:
    """Тело `button:invite_issue`: приглашение выпущено — номер, срок, строка приглашения (секрет: показывается
    один раз) и закрытый ключ принимающей стороны (секрет; hex), ключи линка у службы хоста уже стоят
    (`link.pair_stage` прошёл)."""
    id: Annotated[str, Min(16), Max(16)]
    expires: Moment
    token: Annotated[str, Max(4096)]
    peer_priv: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Joined:
    """Тело `button:accept_go`: линк принявшего поднят на ключах приглашения (`link.pair_join` прошёл). `link` — его
    описание (подсеть — из приглашения, не из настроек): строка приглашения принявшего подсети не хранит, а снимать
    линк придётся и после перезапуска — описание ложится в данные строки (`PairData.link`)."""
    id: Annotated[str, Min(16), Max(16)]
    expires: Moment
    host: Annotated[str, Max(253)]
    port: Annotated[int, Min(1), Max(65535)]
    version: Version
    line: Version
    rf_via_mine: bool
    link: PairLink


@dataclass(frozen=True)
class Cancel:
    """Тело `button:invite_cancel`: номер приглашения из-под сообщения (пусто — любое) и причина закрытия."""
    id: Annotated[str, Max(16)] = ""
    why: CloseWhy = "cancel"


@dataclass(frozen=True)
class CodeTry:
    """Тело `button:pair_code`: сверка кода сопряжения с памятью сделана до перехода (за постоянное время):
    `ok` — совпал; `form` — не код по форме (попыткой не считается и до перехода не доходит)."""
    ok: bool


@dataclass(frozen=True)
class LineSeen:
    """Тело `word:need_release`: выпуск и линия, которые назвало первое слово второй стороны другой линии
    (`words.peek_line`), и имя приславшего, если первое слово несёт его читаемым (`words.peek_name`; пусто — не
    узнано)."""
    version: Version
    line: Version
    name: PeerName = ""


@dataclass(frozen=True)
class PairingLink:
    """Что нужно сеансу канала пары, чтобы вести сессию сопряжения, пока строки пары и ключа канала ещё нет: адрес
    пригласившего в /30 линка приглашения и порт канала (пригласивший на нём слушает, принявший к нему подключается),
    ключ подписи сессии сопряжения (секрет: не в журнал, не в события и не в `repr`), первое слово начавшего
    (`pair_hello` принявшего — собирает память сопряжения; у пригласившего `None`: он его принимает)."""
    addr: Addr4
    port: Port
    key: bytes = field(repr=False)
    hello: PairHello | None = None


@dataclass(frozen=True)
class Linked:
    """Тело `word:accept_commit` / `word:pair_admin`: что известно о второй стороне на момент сопряжения — имя,
    собственный адрес, бот, выпуск, линия, порт её линка. Строку пары, первое поколение ключей и роль
    администратора второго сервера пишет вызывающий в той же транзакции до `engine.send(…, cur=cur)`. У принявшего
    `peer_port` — порт из приглашения; пригласивший порта второй стороны не знает и кладёт свой порт линка (4.2.0
    при адресе руками тоже шла на свой `pair_port`: порт у серверов пары по умолчанию один)."""
    peer: PeerName
    host: Annotated[str, Max(253)]
    bot: Annotated[str, Max(64)]
    version: Version
    line: Version
    peer_port: Annotated[int, Min(1), Max(65535)]


AbortWhy = Literal["release", "same_base", "refused"]


@dataclass(frozen=True)
class Abort:
    """Тело `word:accept_abort`: почему сопряжение у принявшего сорвалось (`refused` — пригласивший прислал
    `pair_refused{code}`; `code` — его код)."""
    why: AbortWhy
    code: Annotated[str, Max(32)] = ""


UnpairBy = Literal["button", "terminal"]

# ── действия над линком пары: `Host(op=…)` автомата `pair`; исполнитель — `Pairing.execute` ──
@dataclass(frozen=True)
class LinkRollback:
    """Линк пары снят (`link.pair_rollback`): закрытие приглашения, срыв подключения, удаление пары. Какой линк
    снимать (`link`), называет само действие: оно лежит в очереди движка и исполняется, когда строки пары и
    приглашения уже нет, в том числе после перезапуска."""
    link: PairLink


@dataclass(frozen=True)
class LinkRekeyStage:
    """Пригласивший: новые ключи линка рядом с живым конфигом (`link.pair_rekey_stage`) и тело `pair_ok` под ключом
    сопряжения из памяти — сразу словом в сессию сопряжения (повторный `pair_ok` той же сессии — тем же телом по
    записанному `Invitation.rekey`)."""


@dataclass(frozen=True)
class LinkRekey:
    """Пригласивший после `pair_admin`: линк на новые ключи (`commit`) или новые прочь (`drop`)."""
    step: Literal["commit", "drop"]


@dataclass(frozen=True)
class LinkPeerPut:
    """Принявший после `pair_ok`: ключи линка из конверта (`link.pair_peer_put`; ключи — из памяти сопряжения, не из
    строки автомата)."""


LinkAct = LinkRollback | LinkRekeyStage | LinkRekey | LinkPeerPut
LinkOp = Literal["rollback", "rekey_stage", "rekey", "peer_put"]
EV_LINK: Final = "effect:link"


@dataclass(frozen=True)
class LinkDone:
    """Тело `effect:link`: какое действие; `ok` — прошло; иначе код исполнителя службы хоста (`code`) и текст
    системы отдельно (без ключей). У `rekey_stage` — открытый ключ своей стороны (`Invitation.rekey`)."""
    op: LinkOp
    ok: bool
    code: Annotated[str, Max(64)] = ""
    detail: SysText = ""
    pub: Annotated[str, Max(64)] = ""


# ── отказы сопряжения (`failed{why}` действий `ops`) ─────────────────────────
# paired — пара уже есть; no_telegram — Telegram этого сервера не настроен (адаптера нет или у администратора нет
# привязки Telegram: резерву нужен бот на обоих серверах); not_ready — «Готов быть резервом» выключено; no_host —
# собственный адрес сервера не задан; link — линк не поднялся (`step`, `code`); gone — приглашения нет; foreign —
# идёт другое (номер не тот); не приглашение и прочие отказы строки — `acts.model.AcceptRefusal`
IssueRefusal = Literal["paired", "no_telegram", "not_ready", "no_host", "link"]
CancelRefusal = Literal["gone", "foreign"]


class PairRefused(Exception):
    """Отказ действия сопряжения кодом и данными (`step`, `code` линка; `expires`, `peer`, `need`, `mine`, `theirs`
    строки приглашения) — без секретов и без слов."""

    def __init__(self, why: str, **data: object) -> None:
        super().__init__(why)
        self.why = why
        self.data = data


# ── автомат `peer_admin` ─────────────────────────────────────────────────────
PeerAdminTableEvent = Literal[
    "word:pair_admin",                   # сопряжение у пригласившего: описатель администратора принявшего
    "word:accept_commit",                # сопряжение у принявшего: описатель администратора пригласившего
    "word:st",                           # `st` второй стороны: её администратор описателем (`st.admin`)
]
PEER_ADMIN_STATES: Final[tuple[str, ...]] = ("none", "named")


@dataclass(frozen=True)
class PeerAdminData:
    """Данные строки `peer_admin`: отпечаток последнего применённого описателя администратора второй стороны
    (пусто — не назван), привязки, которыми она его называет (порт `identity.PeerNamed`), оба сервера ведёт один
    человек (`same`), отпечаток описателя, не применившегося из-за привязок у разных участников (`clash`; событие
    `evt_reservePair_admin_clash` — раз на значение)."""
    print: Annotated[str, Max(64)] = ""
    refs: Annotated[tuple[BindingRef, ...], Max(16)] = ()
    same: bool = False
    clash: Annotated[str, Max(64)] = ""


@dataclass(frozen=True)
class PeerAdminFacts:
    """Снимок фактов `peer_admin`: пара есть, роль журнала (в следовании смена администратора ждёт возврата эпохи:
    решения пишет второй сервер)."""
    paired: bool
    jrn: JrnState


# применение описателя `identity.peer_admin_put` делает вызывающий в той же транзакции, что переход (`cur`); исход —
# телом события: applied — роль назначена; elsewhere — привязки у разных участников (`clash`); over — сверх предела
# привязок; empty — описатель пуст (сторона без администратора)
AdminPut = Literal["applied", "elsewhere", "over", "empty"]


@dataclass(frozen=True)
class AdminSeen:
    """Тело `word:pair_admin` / `word:accept_commit` / `word:st` автомату `peer_admin`: отпечаток описателя, его
    привязки и исход применения (`same` — описатель называет администратора этого сервера)."""
    print: Annotated[str, Max(64)]
    refs: Annotated[tuple[BindingRef, ...], Max(16)]
    put: AdminPut
    same: bool


__all__ = ["Abort", "AbortWhy", "AdminPut", "AdminSeen", "CODE_TRIES", "CONFIRM_S", "Cancel", "CancelRefusal",
           "CodeTry", "DirName", "EV_LINK", "INVITE_S", "INVITE_TICK_S", "IssueRefusal", "Joined", "LineSeen",
           "LinkAct", "LinkDone", "LinkOp", "LinkPeerPut", "LinkRekey", "LinkRekeyStage", "LinkRollback", "Linked",
           "PAIR_STATES", "PEER_ADMIN_STATES", "PairData", "PairFacts", "PairRefused", "PairTableEvent", "PairingLink",
           "PeerAdminData", "PeerAdminFacts", "PeerAdminTableEvent", "SESSIONS_MAX", "Staged", "UnpairBy"]
