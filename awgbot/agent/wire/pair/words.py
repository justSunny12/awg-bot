"""words.py — слова канала пары серверов: тип на вид, кто вправе слать, потолки, разбор и сборка.

Правила формы (одни на все виды):
- каждый вид — замороженный датакласс с константой `KIND` (имя на проводе); кто вправе слать — `SENDER[kind]`;
  поле со значением `None` на провод не кладётся; принятое слово без необязательного поля — `None`;
- первое слово сессии — `hello` (обычная сессия) либо `pair_hello` (сопряжение); выпуск и линия совместимости в нём
  обязательны. Первое слово КАЖДОЙ стороны несёт её нонс сессии полем конверта `nonce` (base64url,
  `envelope.nonce_b64`): словарь поля не знает, кладёт и снимает сеанс; все следующие слова подписаны нонсом
  получателя. Линия не та — ответ `need_release{need, line}` и закрытие сессии (`decode` линий не сверяет: это
  делает сеанс `reserve/session/link`, ему нужна своя линия). Поля `version` и `line` первого слова и форма
  `need_release` — постоянная часть провода всех линий 5.x: сеанс сначала берёт из первого слова только их (`peek_line`)
  и при другой линии отвечает `need_release`, не разбирая остального; при своей — `decode` целиком. Пара при этом не
  рвётся: строка пары и линк остаются, клиент повторяет подключение своим сроком;
- `decode(kind, body, sender)`: незнакомый вид, вид не с той стороны, нет обязательного поля, лишнее поле, не тот
  тип, длиннее потолка — `WireError(code)`: сессия рвётся (стороны одной линии знают одни и те же слова, незнакомое
  слово — порча, а не «сторона новее»). Текста в исключении нет;
- эпизодные слова (`EPISODE`) несут `ep` (16 hex) и `n` (номер слова отправителя в эпизоде, с 1); получатель после
  фиксации своего перехода отвечает `ack{ep, n}`; слово чужого эпизода игнорируется.
  Слова журнала (`JRN`), кворума и `ask*` — не эпизодные.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, ClassVar, Final, Literal, Mapping, cast

from awgbot.agent.wire import _shape, ident
from awgbot.agent.wire.gwchan.link import link_hosts
from awgbot.agent.wire.pair.jrn import Blob, JAck, JC9None, JCAck, JCnt, JEv, JNeed, JStale, JTail, JTailOk, JrnLine
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk, QMem, QMemOk, QPause, QProbe, QState, QView
from awgbot.proto.types import Max, Min, SysText

PROTO: Final = "pair"
DEFAULT_PORT: Final = 8788               # порт канала пары в /30 линка
CHUNK_BYTES: Final = 64 * 1024
MAX_CHUNKS: Final = 256                  # 256 × 64 КБ = 16 МБ — потолок пакета и реплики
MAX_LINE: Final = 256 * 1024
MAX_BLOB: Final = CHUNK_BYTES * 2        # часть шифротекста в hex
MAX_LIST: Final = 64

Side = Literal["inviter", "acceptor"]
Sender = Literal["inviter", "acceptor", "both"]
Name = Annotated[str, Max(64)]           # имя сервера, бота, записи DNS
Host = Annotated[str, Max(253)]
Version = Annotated[str, Max(24)]        # выпуск «5.0.0» или «5.0.0.1»; линия совместимости — та же форма
Hex16 = Annotated[str, Min(16), Max(16)]
Hex32 = Annotated[str, Max(32)]
Hex64 = Annotated[str, Max(64)]
Ports = Annotated[tuple[int, ...], Max(4)]
Episode = Hex16                          # эпизод переезда или возврата
N = Annotated[int, Min(1)]               # номер эпизодного слова у отправителя
Code = Annotated[str, Max(32)]           # код причины из перечня договора отправителя (`reserve.model`)
MoveKind = Literal["button", "dead", "rf", "code"]

WireFault = Literal["unknown", "side", "missing", "extra", "type", "long", "value"]


class WireError(Exception):
    """Слово не по форме — сессия рвётся. `code` — что не так, `kind` и `field` — где."""

    def __init__(self, code: WireFault, kind: str, field: str = "") -> None:
        super().__init__(code, kind, field)
        self.code: WireFault = code
        self.kind, self.field = kind, field


# ── начало сессии ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Hello:
    """Первое слово обычной сессии (принявший → пригласивший): выпуск и линия отправителя. Нонс сессии едет в нём
    полем конверта `nonce` (как в первом слове каждой стороны любой сессии) — его кладёт и снимает сеанс."""
    KIND: ClassVar = "hello"
    version: Version
    line: Version


@dataclass(frozen=True)
class NeedRelease:
    """Ответ на первое слово стороны другой линии; после него сессия закрывается. Единственное слово, которое уходит
    стороне другой линии. `line` — линия отправителя этого слова; `need` — старшая из двух линий (линия названа своим
    первым выпуском, той же формы, что выпуск): выпуск не ниже `need` нужен той стороне, чья линия младше, — обе
    стороны выводят это одинаково из `need` и своей линии."""
    KIND: ClassVar = "need_release"
    need: Version
    line: Version


@dataclass(frozen=True)
class PairHello:
    """Первое слово сессии сопряжения (принявший приглашение): номер приглашения, разовый ключ, о себе."""
    KIND: ClassVar = "pair_hello"
    pair: Hex16
    eph: Hex64
    name: Name
    version: Version
    line: Version
    gen: int                              # поколение AmneziaWG
    ports: Ports                          # порты AWG пользователей
    bot: Name                             # имя бота (пусто — не назвал)
    gw: bool                              # есть шлюз со своим агентом


@dataclass(frozen=True)
class PairEph:
    """Ответ пригласившего: его разовый ключ и о себе."""
    KIND: ClassVar = "pair_eph"
    eph: Hex64
    name: Name
    version: Version
    line: Version
    gen: int
    ports: Ports
    bot: Name
    gw: bool


@dataclass(frozen=True)
class PairWrong:
    KIND: ClassVar = "pair_wrong"
    left: int                             # сколько попыток кода осталось


# expired — приглашение истекло; own — приглашение этого же сервера; not_ready — готовность выключена; awg_gen —
# разные поколения AmneziaWG; same_base — база второго сервера — копия этой; form — сопряжение не по форме; busy —
# идёт другое сопряжение или ход; cancel — приглашение отменено; code — третий неверный код сопряжения; nogw — шлюза
# нет ни у одной стороны
PairRefusal = Literal["expired", "own", "not_ready", "awg_gen", "same_base", "form", "busy", "cancel", "code",
                      "nogw"]


@dataclass(frozen=True)
class PairRefused:
    """Пары не будет: причина кодом (слова строит получатель)."""
    KIND: ClassVar = "pair_refused"
    code: PairRefusal


@dataclass(frozen=True)
class PairOk:
    KIND: ClassVar = "pair_ok"
    sealed: Annotated[str, Max(4096)]    # конверт под ключом сопряжения — тело `pairing.PairOkBox`


@dataclass(frozen=True)
class PairAdmin:
    KIND: ClassVar = "pair_admin"
    sealed: Annotated[str, Max(4096)]    # тело `pairing.PairAdminBox`


# ── обычная сессия ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Ping:
    KIND: ClassVar = "ping"
    n: Hex32


@dataclass(frozen=True)
class Pong:
    KIND: ClassVar = "pong"
    n: Hex32


@dataclass(frozen=True)
class Ack:
    """Эпизодное слово `n` эпизода `ep` принято и зафиксировано переходом получателя."""
    KIND: ClassVar = "ack"
    ep: Episode
    n: N


@dataclass(frozen=True)
class ZoneAsk:
    """Линк шлюза основы к зоне резерва: слот у основы, открытый ключ и общий ключ стороны шлюза."""
    slot: int
    pub: Annotated[str, Max(44)]
    psk: Annotated[str, Max(44)]


@dataclass(frozen=True)
class AwgParam:
    """Параметр протокола AWG (`Jc`, `S1`, `H1`… до `ContentPaddingAddition`) стороны зоны или интерфейса."""
    key: Annotated[str, Max(24)]
    value: Annotated[str, Max(64)]


@dataclass(frozen=True)
class ZoneSide:
    """Сторона зоны резерва для линка шлюза основы: открытый ключ, адрес и порт зоны, /30 линка, порт канала,
    параметры протокола."""
    slot: int
    pub: Annotated[str, Max(44)]
    host: Host
    port: int
    cidr: Annotated[str, Max(18)]
    chan: int
    obf: Annotated[tuple[AwgParam, ...], Max(16)]


@dataclass(frozen=True)
class Slots:
    """Основа — резерву: линки её шлюзов к его зоне (полный перечень; слота нет — линк снимается)."""
    KIND: ClassVar = "slots"
    slots: Annotated[tuple[ZoneAsk, ...], Max(MAX_LIST)]


@dataclass(frozen=True)
class SlotsOk:
    """Резерв — основе: стороны зоны по слотам."""
    KIND: ClassVar = "slots_ok"
    slots: Annotated[tuple[ZoneSide, ...], Max(MAX_LIST)]


@dataclass(frozen=True)
class Blocks:
    """Держатель — серверу, где остались сессии его пользователей: адреса, которые закрыть."""
    KIND: ClassVar = "blocks"
    addrs: Annotated[tuple[str, ...], Max(4096)]


@dataclass(frozen=True)
class Gone:
    """Пара снята второй стороной."""
    KIND: ClassVar = "gone"


# ── пакет ────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PkgJrn:
    """Журнал в пакете: линия базы, эпоха, номер последнего события, номер строки счётчиков, сброс."""
    line: JrnLine
    e: int
    i: int
    cb: int
    reset: bool


@dataclass(frozen=True)
class Pkg:
    """Часть `i` из `n` пакета поколения `gen` (отпечаток `fp`, отпечаток ключа пакета `mf`, размер базы)."""
    KIND: ClassVar = "pkg"
    gen: int
    fp: Hex64
    i: int
    n: int
    blob: Blob
    mf: Annotated[str, Max(16)]
    db_size: int
    jrn: PkgJrn | None = None


@dataclass(frozen=True)
class PkgOk:
    KIND: ClassVar = "pkg_ok"
    gen: int
    fp: Hex64


# почему пакет не принят; `busy` — зона принявшего занята чужими пользователями (пакет придёт снова, когда освободится)
PkgFault = Literal["parts", "size", "print", "format", "store", "busy", "other"]


@dataclass(frozen=True)
class PkgBad:
    KIND: ClassVar = "pkg_bad"
    gen: int
    code: PkgFault


# ── переезд и возврат: эпизодные слова ───────────────────────────────────────
@dataclass(frozen=True)
class GoReq:
    """Основа — резерву: «готовься принять» (вид переезда, поколение пакета, срок ожидания ключа)."""
    KIND: ClassVar = "go_req"
    ep: Episode
    n: N
    gen: int
    kind: MoveKind
    ttl: int


@dataclass(frozen=True)
class OpenEph:
    """Резерв — основе: разовый ключ процесса открытия `oid`."""
    KIND: ClassVar = "open_eph"
    ep: Episode
    n: N
    gen: int
    eph: Hex64
    oid: Hex16


@dataclass(frozen=True)
class Go:
    """Основа — резерву: ключ пакета конвертом к разовому ключу."""
    KIND: ClassVar = "go"
    ep: Episode
    n: N
    gen: int
    kind: MoveKind
    sealed: Annotated[str, Max(384)]
    oid: Hex16
    ttl: int


@dataclass(frozen=True)
class Up:
    """Резерв — основе: профили подняты."""
    KIND: ClassVar = "up"
    ep: Episode
    n: N
    oid: Hex16


@dataclass(frozen=True)
class Down:
    """Приём сорвался. `code` — `reserve.model.MoveFail` отправителя; `sub` — уточняющий код (`TakeBlock` к
    `blocked`, `OpenFail` к `open_failed`); `detail` — текст системы отдельной строкой; `rec` — запись уже указывает на
    отправителя: верни её себе."""
    KIND: ClassVar = "down"
    ep: Episode
    n: N
    code: Code
    sub: Code | None = None
    detail: SysText | None = None
    rec: bool = False


@dataclass(frozen=True)
class Released:
    """Конец переезда кнопкой (основа отдаёт бота) и ответ резерва в возврате: реплика частями (`i` из `parts`) или
    право записи журналом (`epoch`, `last`, `parts = 0`); `unmoved` — записей хвоста из открытия гость не перенёс."""
    KIND: ClassVar = "released"
    ep: Episode
    n: N
    gen: int
    i: int
    parts: int
    blob: Blob
    epoch: int | None = None
    last: int | None = None
    unmoved: int | None = None


@dataclass(frozen=True)
class Taken:
    KIND: ClassVar = "taken"
    ep: Episode
    n: N
    oid: Hex16


@dataclass(frozen=True)
class BackReq:
    KIND: ClassVar = "back_req"
    ep: Episode
    n: N


@dataclass(frozen=True)
class Back:
    KIND: ClassVar = "back"
    ep: Episode
    n: N


@dataclass(frozen=True)
class Relay:
    """Резерв пересылает хвост соединений пользователей до `until`."""
    KIND: ClassVar = "relay"
    ep: Episode
    n: N
    until: Annotated[str, Max(32)]


@dataclass(frozen=True)
class Wiped:
    KIND: ClassVar = "wiped"
    ep: Episode
    n: N


@dataclass(frozen=True)
class Evict:
    """Резерв просит основу забрать своих пользователей и бота."""
    KIND: ClassVar = "evict"
    ep: Episode
    n: N


@dataclass(frozen=True)
class Resume:
    """Слияние у основы не прошло: резерв поднимает гостя снова."""
    KIND: ClassVar = "resume"
    ep: Episode
    n: N


@dataclass(frozen=True)
class PultBack:
    """Основа отдаёт Telegram своего бота второй стороне (пульт закрыт)."""
    KIND: ClassVar = "pult_back"
    ep: Episode
    n: N
    at: Annotated[str, Max(32)]


# ── решение кворума ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Ask:
    """Кандидат — лидеру: «по кворуму отдай пользователей» (`since` — с какого момента его не видят)."""
    KIND: ClassVar = "ask"
    since: Annotated[str, Max(32)]
    kind: Literal["dead", "rf"]


# quorum — у лидера большинство «да»: ответ окончательный; busy — занят ходом: кандидат переспросит
AskNoCode = Literal["quorum", "busy"]


@dataclass(frozen=True)
class AskNo:
    KIND: ClassVar = "ask_no"
    reason: AskNoCode


Word = (Hello | NeedRelease | PairHello | PairEph | PairWrong | PairRefused | PairOk | PairAdmin | St | Ping | Pong
        | Ack | Slots | SlotsOk | Blocks | Gone | Pkg | PkgOk | PkgBad | GoReq | OpenEph | Go | Up | Down | Released
        | Taken | BackReq | Back | Relay | Wiped | Evict | Resume | PultBack | Ask | AskNo | QMem | QMemOk | QProbe
        | QKeys | QKeysOk | QView | QState | QPause | JEv | JAck | JNeed | JStale | JCnt | JCAck | JTail | JTailOk
        | JC9None)

# имя на проводе → тип: 52 вида
KINDS: Final[Mapping[str, type]] = {"hello": Hello, "need_release": NeedRelease, "pair_hello": PairHello,
                                   "pair_eph": PairEph, "pair_wrong": PairWrong, "pair_refused": PairRefused,
                                   "pair_ok": PairOk, "pair_admin": PairAdmin, "st": St, "ping": Ping, "pong": Pong,
                                   "ack": Ack, "slots": Slots, "slots_ok": SlotsOk, "blocks": Blocks, "gone": Gone,
                                   "pkg": Pkg, "pkg_ok": PkgOk, "pkg_bad": PkgBad, "go_req": GoReq, "open_eph": OpenEph,
                                   "go": Go, "up": Up, "down": Down, "released": Released, "taken": Taken,
                                   "back_req": BackReq, "back": Back, "relay": Relay, "wiped": Wiped, "evict": Evict,
                                   "resume": Resume, "pult_back": PultBack, "ask": Ask, "ask_no": AskNo, "qmem": QMem,
                                   "qmem_ok": QMemOk, "qprobe": QProbe, "qkeys": QKeys, "qkeys_ok": QKeysOk,
                                   "qview": QView, "qstate": QState, "qpause": QPause, "jev": JEv, "jack": JAck,
                                   "jneed": JNeed, "jstale": JStale, "jcnt": JCnt, "jcack": JCAck, "jtail": JTail,
                                   "jtail_ok": JTailOk, "jc9none": JC9None}
# кто вправе слать: `hello`, `pair_hello`, `pair_admin` — принявший; `pair_eph`, `pair_wrong`, `pair_ok` —
# пригласивший; прочие — обе
SENDER: Final[Mapping[str, Sender]] = {"hello": "acceptor", "need_release": "both", "pair_hello": "acceptor",
                                       "pair_eph": "inviter", "pair_wrong": "inviter", "pair_refused": "both",
                                       "pair_ok": "inviter", "pair_admin": "acceptor", "st": "both", "ping": "both",
                                       "pong": "both", "ack": "both", "slots": "both", "slots_ok": "both",
                                       "blocks": "both", "gone": "both", "pkg": "both", "pkg_ok": "both",
                                       "pkg_bad": "both", "go_req": "both", "open_eph": "both", "go": "both",
                                       "up": "both", "down": "both", "released": "both", "taken": "both",
                                       "back_req": "both", "back": "both", "relay": "both", "wiped": "both",
                                       "evict": "both", "resume": "both", "pult_back": "both", "ask": "both",
                                       "ask_no": "both", "qmem": "both", "qmem_ok": "both", "qprobe": "both",
                                       "qkeys": "both", "qkeys_ok": "both", "qview": "both", "qstate": "both",
                                       "qpause": "both", "jev": "both", "jack": "both", "jneed": "both",
                                       "jstale": "both", "jcnt": "both", "jcack": "both", "jtail": "both",
                                       "jtail_ok": "both", "jc9none": "both"}
EPISODE: Final[frozenset[str]] = frozenset({"go_req", "open_eph", "go", "up", "down", "released", "taken", "back_req",
                                            "back", "relay", "wiped", "evict", "resume", "pult_back"})
JRN: Final[frozenset[str]] = frozenset({"jev", "jcnt", "jack", "jneed", "jstale", "jcack", "jtail", "jtail_ok",
                                        "jc9none"})


def encode(word: Word) -> tuple[str, dict[str, object]]:
    """Вид и тело для конверта: поля `None` опущены, имена провода (`from`, `in`, `self`) подставлены."""
    kind = str(getattr(word, "KIND"))
    return kind, cast("dict[str, object]", _shape.dump(word, {"host": "self"} if kind == "st" else None))


def decode(kind: str, body: Mapping[str, object], sender: Side) -> Word:
    """Тело принятого слова — типом. Отказ — `WireError`."""
    try:                                        # собственный адрес в `st` на проводе — `self`
        word = cast(Word, _shape.word(KINDS, SENDER, kind, body, sender, {"host": "self"} if kind == "st" else None))
        if isinstance(word, St):
            ident.check_descriptor([dict(x) for x in word.admin])   # описатель администратора — строго
        return word
    except _shape.Bad as e:
        raise WireError(cast(WireFault, e.code), kind, e.field) from None
    except ident.IdWireError:
        raise WireError("value", kind, "admin") from None


def pair_hosts(cidr: str) -> tuple[str, str]:
    """(адрес принявшего, адрес пригласившего) в /30 линка пары; не /30 IPv4 — два пустых."""
    return link_hosts(cidr)                     # первый и второй хост /30 — так их раздаёт скрипт линка пары


def chunks(blob_hex: str) -> list[str]:
    """Шифротекст частями по `MAX_BLOB`; больше `MAX_CHUNKS` частей — `WireError("long", …)`."""
    if len(blob_hex) > MAX_BLOB * MAX_CHUNKS:
        raise WireError("long", "pkg", "blob")
    return [blob_hex[i:i + MAX_BLOB] for i in range(0, len(blob_hex), MAX_BLOB)] or [""]


def peek_line(kind: str, body: Mapping[str, object]) -> tuple[Version, Version] | None:
    """Выпуск и линия отправителя из первого слова сессии — `hello`, `pair_hello` или `hello` гостевого канала
    (`guest.GwHello`) — без разбора остальных полей: постоянная часть провода всех линий 5.x. Сеанс зовёт её до
    `decode`: линия другая — `need_release`, своя — `decode` целиком. Вид не первого слова или поля `version`, `line`
    не по форме `Version` — `None` (сессия рвётся как от порчи)."""
    version, line = body.get("version"), body.get("line")
    ok = kind in ("hello", "pair_hello") and _shape.short(version, 24) and _shape.short(line, 24)
    return (cast(Version, version), cast(Version, line)) if ok else None


def peek_name(body: Mapping[str, object]) -> str:
    """Имя отправителя из первого слова сессии другой линии — чтобы назвать человеку, кто пытался подключиться. В
    постоянную часть провода имя не входит: берётся, только если поле `name` — короткая строка, иначе пусто."""
    name = body.get("name")
    return cast(str, name) if _shape.short(name, 64) else ""
