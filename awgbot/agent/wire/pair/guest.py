"""guest.py — гостевой канал (шлюз основы ↔ резерв) внутри постоянного линка шлюза к зоне резерва.

Шлюз второго сервера называет в `hello` свой слот, выпуск и линию; другая линия (поля берёт `words.peek_line` до разбора)
— `need_release` (`words.NeedRelease`) и закрытие сессии. Резерв говорит шлюзу, что с приёмом его пользователей (`state`), подсказывает адрес его сервера (`addr`:
адрес — подсказка, доказательство — ключи линка шлюза; правила свежести — `awgbot/common/srvaddr.py`) и ведёт
кворум линии основы, пока её пользователи у резерва (слова `q*` — `wire/quorum/words.py`). Подпись — ключом из PSK
постоянного линка (`wire/keys.guest_key`). Первое слово каждой стороны (`hello` шлюза; `state`, `addr` либо
`need_release` резерва) несёт её нонс сессии полем конверта `nonce` — словарь его не знает, кладёт и снимает сеанс
(`envelope.nonce_b64`, `envelope.nonce_from`); следующие слова подписаны нонсом получателя. Разбор строгий: лишнее поле, не тот тип, не та сторона — `WireError`,
сессия рвётся. Незнакомый вид — тоже `WireError` (код `unknown`), но сессия цела: это слово выпуска новее той же
линии, получатель пропускает его строкой журнала раз на вид за сессию — иначе каждое новое слово рвало бы сессию у
стороны прежнего выпуска на каждом подъёме.

Поля `qf`, `dur` и слово `addr` — части единственной формы.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, ClassVar, Final, Literal, Mapping, cast

from awgbot.agent.wire import _shape
from awgbot.agent.wire.pair.words import NeedRelease, Version, WireError, WireFault
from awgbot.agent.wire.quorum.words import (QAsk, QNeed, QPause, QRel, QShare, QState, QTake, QTakeNo, QTakeOk,
                                            QView)
from awgbot.proto.types import Addr4, Max

PROTO: Final = "rsv"
GwSender = Literal["reserve", "gateway", "both"]
InState = Literal["idle", "taking", "serving", "releasing", "relaying"]
MoveKind = Literal["button", "dead", "rf", "code"]


@dataclass(frozen=True)
class GwHello:
    KIND: ClassVar = "hello"
    slot: int                             # слот шлюза у его сервера
    version: Version
    line: Version


@dataclass(frozen=True)
class GwState:
    """Резерв — шлюзу: что с приёмом пользователей его сервера; `move` — номер переезда (растёт с каждым приёмом);
    `reason` — вид переезда; `e` — эпоха линии у резерва; `why` — код срыва приёма (`reserve.model.MoveFail`) —
    шлюзу, отдавшему точку, когда открытие не состоялось. Пока у резерва живо решение «забираю» (строка `taking`
    кандидата: подтверждение и исполнение до открытия приёма), он говорит `taking`, а не `idle`: по `idle` шлюз
    откатывает эпоху, поднятую `qtake`, — на записи этой эпохи стоит подтверждение, и слово «моих у него нет»
    посреди решения сняло бы её. `idle` — когда ни приёма, ни решения нет; эпоху, поднятую не фактом, шлюз
    откатывает только по `idle` и по `qrel`."""
    KIND: ClassVar = "state"
    state: InState
    move: int
    reason: MoveKind | None = None
    e: int | None = None
    why: Annotated[str, Max(32)] | None = None


@dataclass(frozen=True)
class GwPing:
    KIND: ClassVar = "ping"
    n: Annotated[str, Max(32)]


@dataclass(frozen=True)
class GwPong:
    KIND: ClassVar = "pong"
    n: Annotated[str, Max(32)]


@dataclass(frozen=True)
class GwAddr:
    """Резерв — шлюзу: адрес сервера основы, с которого линк пары видит её сейчас (по смене, первым словом сессии,
    повтором раз в 10 мин ± 40 %)."""
    KIND: ClassVar = "addr"
    ip: Addr4


GwWord = (GwHello | NeedRelease | GwState | GwPing | GwPong | GwAddr | QView | QAsk | QTake | QTakeOk | QTakeNo | QRel
          | QNeed | QShare | QPause | QState)
# имя на проводе → тип: 16 видов
KINDS: Final[Mapping[str, type]] = {"hello": GwHello, "need_release": NeedRelease, "state": GwState, "ping": GwPing,
                                   "pong": GwPong, "addr": GwAddr, "qview": QView, "qask": QAsk, "qtake": QTake,
                                   "qtake_ok": QTakeOk, "qtake_no": QTakeNo, "qrel": QRel, "qneed": QNeed,
                                   "qshare": QShare, "qpause": QPause, "qstate": QState}
# hello, qview, qtake_ok, qtake_no, qshare — шлюз; need_release, state, addr, qask, qtake, qrel, qneed, qpause,
# qstate — резерв; ping, pong — обе стороны
SENDER: Final[Mapping[str, GwSender]] = {"hello": "gateway", "need_release": "reserve", "state": "reserve",
                                         "ping": "both", "pong": "both", "addr": "reserve", "qview": "gateway",
                                         "qask": "reserve", "qtake": "reserve", "qtake_ok": "gateway",
                                         "qtake_no": "gateway", "qrel": "reserve", "qneed": "reserve",
                                         "qshare": "gateway", "qpause": "reserve", "qstate": "reserve"}


def encode(word: GwWord) -> tuple[str, dict[str, object]]:
    return str(getattr(word, "KIND")), cast("dict[str, object]", _shape.dump(word))


def decode(kind: str, body: Mapping[str, object], sender: Literal["reserve", "gateway"]) -> GwWord:
    """Отказ — `words.WireError`."""
    try:
        return cast(GwWord, _shape.word(KINDS, SENDER, kind, body, sender))
    except _shape.Bad as e:
        raise WireError(cast(WireFault, e.code), kind, e.field) from None


__all__ = ["GwAddr", "GwHello", "GwPing", "GwPong", "GwSender", "GwState", "GwWord", "InState", "KINDS", "PROTO",
           "SENDER", "decode", "encode"]
