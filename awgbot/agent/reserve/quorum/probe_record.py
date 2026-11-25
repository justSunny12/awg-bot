"""probe_record.py — запись зондов кворума в состоянии (`rsv_probes`): форма и строгий разбор.

Одна строка JSON (ключи по алфавиту, без пробелов): своя линия (`l`), зонды узлов её состава (`nodes`: узел, адрес по
плану блока зондов, закрытый и открытый ключи интерфейса зонда, общий ключ, когда заведён), свой зонд к ответчику
второго сервера (`mine`: её линия, поколение её состава, когда принят, параметры зонда; `null` — не присылала).

Запись — секрет и в копию не идёт: её потеря — новые ключи зондов, а не отказ. Поэтому разбор строгий и прежних форм
нет: незнакомое или пропавшее поле, значение не того вида — `ProbeBad`; в его тексте только имя поля, значений нет.
Литерал имени ключа — только здесь.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Final, cast

from awgbot.agent.reserve.quorum.probe_model import NODES_MAX, OwnProbe, ProbeNode, ProbesState
from awgbot.agent.wire.quorum import addrs
from awgbot.agent.wire.quorum.nodes import Side, parse_node
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams
from awgbot.proto.types import SHAPES, Addr4, Moment, WgKey, WgPriv

KEY: Final = "rsv_probes"

_FIELDS: Final = frozenset({"l", "nodes", "mine"})
_NODE: Final = frozenset({"node", "addr", "priv", "pub", "psk", "created"})
_MINE: Final = frozenset({"l", "g", "at", "probe"})
_PROBE: Final = frozenset({"addr", "priv", "opts", "peer_pub", "psk", "allowed", "endpoint"})
_SIDES: Final = ("a", "b")
_NODE_MAX: Final = 3
_MOMENT_MAX: Final = 40
_OPTS_MAX: Final = 32
_OPT_KEY_MAX: Final = 32
_OPT_VALUE_MAX: Final = 8192
_ENDPOINT_MAX: Final = 64


class ProbeBad(Exception):
    """Запись не по форме; `field` — имя поля (значений в тексте нет: запись — секрет)."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field: Final = field


def _str(v: object, field: str, limit: int) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise ProbeBad(field)
    return v


def _obj(v: object, field: str, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or set(v) != keys:
        raise ProbeBad(field)
    return cast(dict[str, object], v)


def _list(v: object, field: str, limit: int) -> list[object]:
    if not isinstance(v, list) or len(v) > limit:
        raise ProbeBad(field)
    return cast(list[object], v)


def _side(v: object, field: str) -> Side:
    if not isinstance(v, str) or v not in _SIDES:
        raise ProbeBad(field)
    return cast(Side, v)


def _addr(v: object, field: str) -> Addr4:
    if not isinstance(v, str) or not SHAPES[Addr4](v) or not addrs.is_probe(v):
        raise ProbeBad(field)
    return Addr4(v)


def _priv(v: object, field: str) -> WgPriv:
    if not isinstance(v, str) or not SHAPES[WgPriv](v):
        raise ProbeBad(field)
    return WgPriv(v)


def _pub(v: object, field: str) -> WgKey:
    if not isinstance(v, str) or not SHAPES[WgKey](v):
        raise ProbeBad(field)
    return WgKey(v)


def _moment(v: object, field: str) -> Moment:
    s = _str(v, field, _MOMENT_MAX)
    try:
        datetime.fromisoformat(s)
    except ValueError:
        raise ProbeBad(field) from None
    return Moment(s)


def _node(v: object) -> ProbeNode:
    d = _obj(v, "nodes", _NODE)
    node = _str(d["node"], "nodes.node", _NODE_MAX)
    try:
        parse_node(node)
    except ValueError:
        raise ProbeBad("nodes.node") from None
    return ProbeNode(node=node, addr=_addr(d["addr"], "nodes.addr"), priv=_priv(d["priv"], "nodes.priv"),
                     pub=_pub(d["pub"], "nodes.pub"), psk=_priv(d["psk"], "nodes.psk"),
                     created=_moment(d["created"], "nodes.created"))


def _opt(v: object) -> AwgOpt:
    if not isinstance(v, list) or len(v) != 2:
        raise ProbeBad("mine.probe.opts")
    return AwgOpt(key=_str(v[0], "mine.probe.opts", _OPT_KEY_MAX), value=_str(v[1], "mine.probe.opts", _OPT_VALUE_MAX))


def _probe(v: object) -> ProbeParams:
    d = _obj(v, "mine.probe", _PROBE)
    psk = d["psk"]
    return ProbeParams(
        addr=_addr(d["addr"], "mine.probe.addr"), priv=_priv(d["priv"], "mine.probe.priv"),
        opts=tuple(_opt(o) for o in _list(d["opts"], "mine.probe.opts", _OPTS_MAX)),
        peer_pub=_pub(d["peer_pub"], "mine.probe.peer_pub"),
        psk=None if psk is None else _priv(psk, "mine.probe.psk"),
        allowed=_addr(d["allowed"], "mine.probe.allowed"),
        endpoint=_str(d["endpoint"], "mine.probe.endpoint", _ENDPOINT_MAX))


def _mine(v: object) -> OwnProbe:
    d = _obj(v, "mine", _MINE)
    g = d["g"]
    if not isinstance(g, int) or isinstance(g, bool) or g < 0:
        raise ProbeBad("mine.g")
    return OwnProbe(l=_side(d["l"], "mine.l"), g=g, probe=_probe(d["probe"]), at=_moment(d["at"], "mine.at"))


def load(raw: str | None) -> ProbesState | None:
    """Запись из строки состояния; ключа нет — `None`; не по форме — `ProbeBad`."""
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise ProbeBad("json") from None
    d = _obj(parsed, "json", _FIELDS)
    nodes = tuple(_node(n) for n in _list(d["nodes"], "nodes", NODES_MAX))
    if len({n.node for n in nodes}) != len(nodes):
        raise ProbeBad("nodes.node")                     # зонд на узел один: по повтору не узнать, чей ключ пир
    mine = d["mine"]
    return ProbesState(l=_side(d["l"], "l"), nodes=nodes, mine=None if mine is None else _mine(mine))


def _dump_mine(m: OwnProbe) -> dict[str, object]:
    p = m.probe
    return {"l": str(m.l), "g": int(m.g), "at": str(m.at),
            "probe": {"addr": str(p.addr), "priv": str(p.priv), "opts": [[str(o.key), str(o.value)] for o in p.opts],
                      "peer_pub": str(p.peer_pub), "psk": None if p.psk is None else str(p.psk),
                      "allowed": str(p.allowed), "endpoint": str(p.endpoint)}}


def dump(rec: ProbesState) -> str:
    """Строка `rsv_probes`."""
    nodes = [{"node": str(n.node), "addr": str(n.addr), "priv": str(n.priv), "pub": str(n.pub), "psk": str(n.psk),
              "created": str(n.created)} for n in rec.nodes]
    return json.dumps({"l": str(rec.l), "nodes": nodes, "mine": None if rec.mine is None else _dump_mine(rec.mine)},
                      separators=(",", ":"), sort_keys=True)


__all__ = ["KEY", "ProbeBad", "dump", "load"]
