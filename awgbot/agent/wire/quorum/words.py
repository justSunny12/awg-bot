"""words.py — слова кворума `q*`: тела типами, одни на все три канала.

Канал называет, какие виды он возит и кто вправе их слать (`wire/pair/words.KINDS`, `wire/pair/guest.KINDS`,
`wire/gwchan/kinds.py` — поле `quorum` словаря шлюза берёт форму отсюда). Поле со значением `None` на провод не
кладётся; принятое слово без необязательного поля — `None`. Лишнее поле принятого слова — отказ разбора
(`QuorumWireError`): форма одна, стороны одной линии.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Callable, ClassVar, Final, Literal, Mapping, cast

from awgbot.agent.wire import _shape
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, Role, View
from awgbot.proto.types import Addr4, Max, Min, WgKey, WgPriv

# ── взгляды, роли, стороны (View, Role — `probe.py`; Side, Node — `nodes.py`) ──
Holder = Literal["self", "peer"]         # держатель эпохи линии со слов отправителя: он сам / вторая сторона
JrnRole = Literal["holder", "follower"]  # роль журнала отправителя (`qstate.r`)
Target = Literal["h", "r"]               # чей ответчик смотрит голосующий: свой сервер линии / его клон у второй стороны

DEFAULT_PORT: Final = 8789               # порт ответчика пробы внутри туннеля
VIEWS: Final[tuple[View, ...]] = ("see", "sus", "uns", "new", "held")
ROLES: Final[tuple[Role, ...]] = ("lead", "fenced", "follow")

Gen = Annotated[int, Min(0), Max(2 ** 31 - 1)]
Epoch = Annotated[int, Min(0), Max(2 ** 31 - 1)]
At = Annotated[str, Max(32)]             # момент отправителя ISO 8601 (часы сторон могут расходиться — см. `dur`)
Hex64 = Annotated[str, Max(64)]
Box = Annotated[str, Max(256)]           # конверт под ключом линии (шифротекст в hex)
Print = Annotated[str, Max(16)]          # отпечаток ключа (`mf`, `qf`)
Round = Annotated[int, Min(0), Max(2 ** 31 - 1)]   # номер круга опроса кандидата (начало случайное на процесс, дальше + 1)
TakeHow = Literal["vote", "code"]        # `qtake`: по голосам — ждёт ответа; по коду администратора — без условий и ответа
TakeWhy = Literal["seen", "lapsed", "epoch"]       # отказ `qtake_no`: вижу лидера / обязательства нет / знаю эпоху больше

FaultCode = Literal["missing", "type", "long", "value", "extra"]


class QuorumWireError(ValueError):
    """Тело слова не по форме. `code` — что не так, `kind` и `field` — где. Текста нет."""

    def __init__(self, code: FaultCode, kind: str, field: str = "") -> None:
        super().__init__(code, kind, field)
        self.code: FaultCode = code
        self.kind = kind
        self.field = field


# ── пара серверов: состав, конфиг зонда, ключи ───────────────────────────────
@dataclass(frozen=True)
class QMem:
    """Состав линии `l` поколения `g` — второму серверу (он голосует о моём сервере и кладёт состав в раздел
    `quorum` документов своих шлюзов-кандидатов)."""
    KIND: ClassVar = "qmem"
    l: Side
    g: Gen
    members: Annotated[tuple[Node, ...], Max(64)]


@dataclass(frozen=True)
class QMemOk:
    KIND: ClassVar = "qmem_ok"
    l: Side
    g: Gen


@dataclass(frozen=True)
class AwgOpt:
    """Параметр протокола AWG (`Jc`, `H1`, `I1`…) как в конфиге интерфейса. Предел значения — как у параметра
    интерфейса (`core.iface.model.OPT_VALUE`, 8192): `I1` — длинная строка байтов."""
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(8192)]


@dataclass(frozen=True)
class ProbeParams:
    """Зонд к ответчику — параметрами: свой адрес, закрытый ключ, параметры
    протокола интерфейса пользователей, открытый ключ и общий ключ пира, адрес ответчика, `хост:порт`."""
    addr: Addr4
    priv: WgPriv
    opts: Annotated[tuple[AwgOpt, ...], Max(32)]
    peer_pub: WgKey
    psk: WgPriv | None
    allowed: Addr4
    endpoint: Annotated[str, Max(64)]


@dataclass(frozen=True)
class QProbe:
    """Зонд второго сервера к моему ответчику: сервер линии собирает его сам и отдаёт по каналу пары (внутри
    туннеля линка пары)."""
    KIND: ClassVar = "qprobe"
    l: Side
    g: Gen
    probe: ProbeParams


@dataclass(frozen=True)
class QKeys:
    """Ящики ключей переезда второму серверу: точка кода (`x`, `cy`, `cbox`) и, пока кворум линии решает,
    точка многочлена (`q_gen`, `thr`, `y`, `qbox`); `mf`, `qf` — отпечатки ключа пакета и ключа кворума.
    Порог многочлена — `thr` (имя `t` занято конвертом)."""
    KIND: ClassVar = "qkeys"
    l: Side
    m_gen: Gen
    x: Annotated[int, Min(1), Max(255)]
    c_gen: Gen
    cy: Hex64
    cbox: Box
    mf: Print
    q_gen: Gen | None = None
    thr: Annotated[int, Min(1), Max(255)] | None = None
    y: Hex64 | None = None
    qbox: Box | None = None
    qf: Print | None = None


@dataclass(frozen=True)
class QKeysOk:
    KIND: ClassVar = "qkeys_ok"
    l: Side
    m_gen: Gen
    c_gen: Gen
    mf: Print
    q_gen: Gen | None = None
    qf: Print | None = None


# ── взгляды и решения: пара серверов и гостевой канал ────────────────────────
@dataclass(frozen=True)
class QView:
    """Взгляд узла на лидера линии: с какого момента, известная эпоха, справка ответчика (`i`), чей ответчик (`t`; на
    проводе — поле `target`: имя `t` занято видом слова конверта). `n` — номер круга опроса `qask{n}`, на который это
    ответ: голос, годный у кандидата `vote_seconds` от отправки опроса; без `n` — слово по смене взгляда: повод
    кандидату открыть эпизод опроса, не голос. Взгляд в ответе — как есть: пропуск ответа лидера — `sus`, не `uns`."""
    KIND: ClassVar = "qview"
    l: Side
    g: Gen
    w: View
    since: At
    e: Epoch
    t: Target = "h"
    i: ProbeInfo | None = None
    n: Round | None = None


@dataclass(frozen=True)
class QState:
    """Эпоха линии, кто её держит и роль журнала отправителя. Лидер линии `l`, принявший чужую эпоху, — второй
    стороне: `holder: peer` — «следую за эпохой `e`, держатель — ты» (сразу и повтором, пока следует). Вторая сторона
    — лидеру линии `l`: `holder: self` — «эпоху `e` линии держу я» (лидер с меньшей эпохой следует); `holder: peer`
    с `e` больше названной лидером — «эпоха `e` линии твоя»: ответ на его слово, когда решения о линии и приёма у
    неё нет; эпоху она записала себе на диск раньше слова, и её решения о линии идут под эпохой не меньше."""
    KIND: ClassVar = "qstate"
    l: Side
    e: Epoch
    holder: Holder
    r: JrnRole


@dataclass(frozen=True)
class QPause:
    """Плановая пауза лидера: молчание до `until` (секунд — `dur`: часы сторон могут расходиться) — не отказ."""
    KIND: ClassVar = "qpause"
    l: Side
    until: At
    dur: Annotated[int, Min(0), Max(86_400)]


# ── шлюзы: опрос кандидата, решение, точки ───────────────────────────────────
@dataclass(frozen=True)
class QAsk:
    """Кандидат — голосующему: «как ты видишь лидера линии `l`?» — круг `n` (ответ — `qview{n}`). Шлётся всем
    шлюзам линии с открытой сессией, только в эпизоде: вне эпизода опроса нет. `e` — эпоха линии по фактам, как её
    знает кандидат (0 — не знает): номер, который он сам назвал лидеру (`qstate{holder: peer}`), лидер мог не
    успеть донести до голосующих — голосующий, знающий меньшую, принимает её фактом раньше ответа, и его «нет»
    ложится обязательством уже под ней (иначе `qtake{e}` кандидата встретил бы обязательство под прежней эпохой и
    подтверждений не собрал). Эпоху, поднятую своим «забираю» (e + 1 до состоявшегося приёма), кандидат здесь не
    называет: фактом у голосующих она отменила бы откат по `qrel`."""
    KIND: ClassVar = "qask"
    l: Side
    g: Gen
    e: Epoch
    n: Round


@dataclass(frozen=True)
class QTake:
    """«Забираю» под эпохой `e`, круг `n`. `how: vote` — просьба подтвердить: голосующий, чьё обязательство «нет»
    под `e` действует и чей взгляд не `see`, пишет эпоху e + 1 на диск и только потом отвечает `qtake_ok`; иначе
    `qtake_no{why}`. Повтор слова тому, кто уже записал e + 1, — снова `qtake_ok`. `how: code` — открытие по коду
    администратора: эпоха e + 1 без условий и без ответа, круга нет (`n` — 0). Поднятая не фактом эпоха откатывается
    словом `qrel{e}` и словом `state{idle}` гостевого канала."""
    KIND: ClassVar = "qtake"
    l: Side
    e: Epoch
    n: Round
    how: TakeHow


@dataclass(frozen=True)
class QTakeOk:
    """Голосующий — кандидату: эпоха e + 1 записана на диск (ответ на `qtake{e, n, how: vote}`). С этого момента
    лидеру под `e` он «вижу» не скажет — без срока, через любые перезапуски."""
    KIND: ClassVar = "qtake_ok"
    l: Side
    e: Epoch
    n: Round


@dataclass(frozen=True)
class QTakeNo:
    """Голосующий — кандидату: не подтверждаю `qtake{e, n}`: `seen` — вижу лидера, `lapsed` — обязательства «нет»
    под `e` нет, `epoch` — знаю эпоху больше."""
    KIND: ClassVar = "qtake_no"
    l: Side
    e: Epoch
    n: Round
    why: TakeWhy


@dataclass(frozen=True)
class QRel:
    """Решение снято: эпоха, поднятая `qtake{e}` до e + 1 без факта, — назад к факту. Обязательство «нет» слово не
    трогает: оно кончается только сроком."""
    KIND: ClassVar = "qrel"
    l: Side
    e: Epoch


@dataclass(frozen=True)
class QNeed:
    """Кандидат просит точку ключа кворума поколения `q_gen` (с какого момента лидера не видят)."""
    KIND: ClassVar = "qneed"
    l: Side
    q_gen: Gen
    since: At
    qf: Print


@dataclass(frozen=True)
class QShare:
    """Точка ключа кворума от шлюза."""
    KIND: ClassVar = "qshare"
    l: Side
    q_gen: Gen
    x: Annotated[int, Min(1), Max(255)]
    y: Hex64
    qf: Print


QWord = (QMem | QMemOk | QProbe | QKeys | QKeysOk | QView | QState | QPause | QAsk | QTake | QTakeOk | QTakeNo | QRel
         | QNeed | QShare)
# имя на проводе → тип: 15 видов
QKINDS: Final[Mapping[str, type]] = {"qmem": QMem, "qmem_ok": QMemOk, "qprobe": QProbe, "qkeys": QKeys,
                                    "qkeys_ok": QKeysOk, "qview": QView, "qstate": QState, "qpause": QPause,
                                    "qask": QAsk, "qtake": QTake, "qtake_ok": QTakeOk, "qtake_no": QTakeNo,
                                    "qrel": QRel, "qneed": QNeed, "qshare": QShare}


def encode(word: QWord) -> dict[str, object]:
    """Тело для конверта: поля `None` опущены, `ProbeInfo` — объектом `{hs, flow, at}`."""
    return cast("dict[str, object]", _shape.dump(word))


def decode(kind: str, body: Mapping[str, object], *, lax: bool = False) -> QWord:
    """Тело принятого слова — типом. Незнакомый вид — `KeyError` (вызывающий канал решает, пропуск это или
    разрыв); не по форме — `QuorumWireError`. Лишнее поле — отказ `extra` (канал пары: обе стороны одной
    линии говорят одной формой); `lax` — незнакомые поля пропускаются молча, в глубину (канал шлюза: шлюз
    более нового выпуска той же линии может прислать поле, которого сервер не знает, — его голос от этого
    не теряется)."""
    cls = QKINDS[kind]
    try:
        raw: object = dict(body)
        if lax:
            raw = _shape.prune(cls, {k: v for k, v in dict(body).items() if k not in _shape.ENVELOPE})
        return cast(QWord, _shape.build(cls, raw, "", skip=_shape.ENVELOPE))
    except _shape.Bad as e:
        raise QuorumWireError(cast(FaultCode, e.code), kind, e.field) from None


def pause_seconds(dur: int, until: str, now: datetime, parse: Callable[[str], datetime]) -> float:
    """Срок паузы: `dur`; `dur = 0` — по `until` своими часами; не разобралось — 0."""
    if dur > 0:
        return float(dur)
    try:
        return max(0.0, (parse(until) - now).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 0.0
