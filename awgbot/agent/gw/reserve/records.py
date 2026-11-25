"""records.py — записи состояния gw.reserve (`st_gw_reserve`) типами и их форма в базе (JSON).

Пять ключей, у каждого свой писатель и свой смысл:
- `section` (секрет) — раздел `reserve` документа, как принят: конфиг линка к резерву, слово своего сервера, имена,
  запись, адрес резерва, порт гостевого канала, флаг обхода Telegram, адреса устройств администратора, с которыми
  поднят линк, адрес стороны зоны;
- `progress` — свои отметки хода (слово резерва, открытие пересылки, отданная точка, объявленный переезд, ждущий
  подъём линка, повод перерезолва аплинка, момент выученного по подсказке адреса своего сервера). Новый документ их
  не стирает: лежат отдельным ключом;
- `tgvia` — обход Telegram через резерв: включён ли и с какого момента;
- `quorum` (секрет) — раздел `quorum` документа: линия, поколение, состав, порог, порт, эпоха, конфиги зондов,
  точка ключа кворума и точка прежнего поколения;
- `votes` (секрет) — что голосующий держит между перезапусками: взгляды, обязательства «нет», известная эпоха
  (`e_known` — факт) и поднятая по `qtake` (`e_take` — отдельно), отданная кандидату точка.

Отметки монотонных часов в базу не идут: после перезагрузки они бессмысленны (память процесса). Разбор терпимый:
значение не той формы — умолчание поля (запись прежнего выпуска той же линии с лишним полем читается).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, is_dataclass
from typing import Final, Literal, Mapping, cast

from awgbot.agent.wire.gwchan.doc import LinkConf, QuorumPoint, QuorumSection, ReserveSection

SECTION: Final = "section"
PROGRESS: Final = "progress"
TGVIA: Final = "tgvia"
QUORUM: Final = "quorum"
VOTES: Final = "votes"

Why = Literal["away", "back"]                    # повод перерезолва аплинка: переезд на резерв / возврат на основу


def _i(v: object, default: int = 0) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else default


def _oi(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _s(v: object) -> str:
    return v if isinstance(v, str) else ""


def _d(v: object) -> Mapping[str, object]:
    return cast("Mapping[str, object]", v) if isinstance(v, dict) else {}


def load(raw: str | None) -> Mapping[str, object]:
    """Строка базы → словарь; нет ключа или не JSON-объект — пусто."""
    if not raw:
        return {}
    try:
        got = json.loads(raw)
    except ValueError:
        return {}
    return _d(got)


def dump(obj: object) -> str:
    """Запись → строка базы (ключи по порядку: та же запись — та же строка, повтор не пишется)."""
    assert is_dataclass(obj) and not isinstance(obj, type)
    return json.dumps(asdict(obj), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass
class Section:
    conf: str
    state: str
    move: int
    self_host: str
    name: str
    peer_name: str
    slot: int
    record: str
    peer_host: str
    chan: int
    tg: bool
    admins: list[str]
    peer_addr: str
    applied_at: str

    def reserve_name(self) -> str:
        """Как назвать резерв человеку: имя второго сервера из раздела (`name` — имя своего сервера); имени нет —
        адрес второго сервера, но никогда не своё имя."""
        return (self.peer_name or self.peer_host)[:64]

    def doc(self) -> ReserveSection:
        """Раздел в форме документа — для отпечатка стоящего."""
        return ReserveSection(self=self.self_host, state=self.state, move=self.move, name=self.name, slot=self.slot,
                              record=self.record, peer_host=self.peer_host, chan=self.chan, tg=self.tg,
                              peer_name=self.peer_name, link=LinkConf(conf=self.conf))

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "Section | None":
        if not _s(d.get("conf")):
            return None
        admins = d.get("admins")
        return cls(conf=_s(d.get("conf")), state=_s(d.get("state")) or "idle", move=_i(d.get("move")),
                   self_host=_s(d.get("self_host")), name=_s(d.get("name")), peer_name=_s(d.get("peer_name")),
                   slot=_i(d.get("slot")), record=_s(d.get("record")), peer_host=_s(d.get("peer_host")),
                   chan=_i(d.get("chan")), tg=d.get("tg") is True,
                   admins=[a for a in admins if isinstance(a, str)] if isinstance(admins, list) else [],
                   peer_addr=_s(d.get("peer_addr")), applied_at=_s(d.get("applied_at")))


@dataclass
class Reresolve:
    """Повод перерезолва аплинка по записи у авторитетного сервера: имя записи, ожидаемый адрес, повод, номер."""
    name: str
    expect: str
    why: Why
    move: int


@dataclass
class Progress:
    reserve_state: str = "idle"                  # слово резерва `state`
    reserve_move: int = 0
    reserve_state_at: str = ""
    open_at: str = ""                            # пересылка открыта с
    moved_told: int | None = None                # номер переезда, о котором выпущено событие
    share_given_at: str = ""                     # отдана точка ключа кворума кандидату
    share_move: int | None = None                # попытка, взявшая точку (первый `serving` после неё)
    link_pending: str = ""                       # подъём линка ждёт повтора: код и текст отказа
    down_at: str = ""                            # резерв перестал отвечать
    up_at: str = ""                              # резерв снова на связи
    reresolve: Reresolve | None = None
    done_away: int = 0                           # переезд, по которому повод перерезолва уже ставился
    done_back: int = 0                           # возврат, по которому повод перерезолва уже ставился
    addr_learned_at: str = ""                    # адрес своего сервера выучен по подсказке (сам адрес — только в памяти)

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "Progress":
        r = _d(d.get("reresolve"))
        why = _s(r.get("why"))
        rr = Reresolve(_s(r.get("name")), _s(r.get("expect")), cast(Why, why), _i(r.get("move"))) \
            if r and why in ("away", "back") and _s(r.get("expect")) else None
        return cls(reserve_state=_s(d.get("reserve_state")) or "idle", reserve_move=_i(d.get("reserve_move")),
                   reserve_state_at=_s(d.get("reserve_state_at")), open_at=_s(d.get("open_at")),
                   moved_told=_oi(d.get("moved_told")), share_given_at=_s(d.get("share_given_at")),
                   share_move=_oi(d.get("share_move")), link_pending=_s(d.get("link_pending")),
                   down_at=_s(d.get("down_at")), up_at=_s(d.get("up_at")), reresolve=rr,
                   done_away=_i(d.get("done_away")), done_back=_i(d.get("done_back")),
                   addr_learned_at=_s(d.get("addr_learned_at")))


@dataclass
class TgMark:
    on: bool = False
    since: str = ""

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "TgMark":
        return cls(on=d.get("on") is True, since=_s(d.get("since")))


@dataclass
class Point:
    x: int = 0
    y: str = ""
    q_gen: int = 0
    qf: str = ""

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "Point":
        return cls(x=_i(d.get("x")), y=_s(d.get("y")), q_gen=_i(d.get("q_gen")), qf=_s(d.get("qf")))


@dataclass
class Quorum:
    l: str
    g: int
    members: list[str]
    t: int
    port: int
    e: int
    probes: dict[str, str]
    point: Point
    point_prev: Point | None
    timing: dict[str, int]
    applied_at: str

    def doc(self) -> QuorumSection:
        p = self.point
        return QuorumSection(l=self.l, g=self.g, members=tuple(self.members), t=self.t, port=self.port, e=self.e,
                             probes={cast(Literal["h", "r"], k): v for k, v in self.probes.items() if k in ("h", "r")},
                             point=QuorumPoint(x=p.x, y=p.y, q_gen=p.q_gen, qf=p.qf), timing=dict(self.timing))

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "Quorum | None":
        if not _s(d.get("l")):
            return None
        members = d.get("members")
        prev = _d(d.get("point_prev"))
        return cls(l=_s(d.get("l")), g=_i(d.get("g")),
                   members=[m for m in members if isinstance(m, str)] if isinstance(members, list) else [],
                   t=_i(d.get("t")), port=_i(d.get("port")), e=_i(d.get("e")),
                   probes={k: v for k, v in _d(d.get("probes")).items() if isinstance(v, str) and v},
                   point=Point.of(_d(d.get("point"))), point_prev=Point.of(prev) if _s(prev.get("y")) else None,
                   timing={k: v for k, v in _d(d.get("timing")).items() if isinstance(v, int) and not isinstance(v, bool)},
                   applied_at=_s(d.get("applied_at")))


@dataclass
class ViewMark:
    w: str
    since: str
    target: str


@dataclass
class Pledge:
    e: int                                       # момента нет: срок — в памяти машины, по монотонным часам


@dataclass
class Given:
    q: int
    at: str
    qf: str = ""


@dataclass
class Votes:
    views: dict[str, ViewMark] = field(default_factory=dict)
    pledges: dict[str, Pledge] = field(default_factory=dict)
    e_known: int = 0
    e_take: int = 0
    point_given: Given | None = None

    @classmethod
    def of(cls, d: Mapping[str, object]) -> "Votes":
        views = {k: ViewMark(_s(_d(v).get("w")), _s(_d(v).get("since")), _s(_d(v).get("target")))
                 for k, v in _d(d.get("views")).items() if isinstance(v, dict)}
        pledges = {k: Pledge(_i(_d(v).get("e")))
                   for k, v in _d(d.get("pledges")).items() if isinstance(v, dict)}
        g = _d(d.get("point_given"))
        given = Given(_i(g.get("q")), _s(g.get("at")), _s(g.get("qf"))) if _i(g.get("q")) else None
        return cls(views=views, pledges=pledges, e_known=_i(d.get("e_known")), e_take=_i(d.get("e_take")),
                   point_given=given)


__all__ = ["Given", "PROGRESS", "Pledge", "Point", "Progress", "QUORUM", "Quorum", "Reresolve", "SECTION", "Section",
           "TGVIA", "TgMark", "VOTES", "ViewMark", "Votes", "Why", "dump", "load"]
