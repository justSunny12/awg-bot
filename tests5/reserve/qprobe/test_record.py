"""Запись зондов кворума (`rsv_probes`): форма строки и строгий разбор.

Цена ошибки: запись с чужим или испорченным полем принята, и пир-зонд встаёт с адресом вне блока зондов либо с ключом
не по форме; ключ зонда попадает в текст отказа разбора и с ним в журнал.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import replace
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum import probe_record
from awgbot.agent.reserve.quorum.probe_model import NODES_MAX, OwnProbe, ProbeNode, ProbesState
from awgbot.agent.reserve.quorum.probe_record import ProbeBad, dump, load
from awgbot.agent.wire.quorum import addrs
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams
from tests5.kit import FakeClock

AT = "2026-11-05T14:05:00+03:00"


def key(n: int) -> str:
    return base64.b64encode(bytes([n]) * 32).decode()


def node(name: str, n: int) -> ProbeNode:
    return ProbeNode(node=name, addr=addrs.node_addr("a", name), priv=key(n), pub=key(n + 1), psk=key(n + 2),
                     created=AT)


PARAMS = ProbeParams(addr=addrs.node_addr("b", "a"), priv=key(0x40), opts=(AwgOpt("Jc", "4"), AwgOpt("H1", "123")),
                     peer_pub=key(0x41), psk=key(0x42), allowed=addrs.responder_addr("b"),
                     endpoint="203.0.113.7:51820")
MINE = OwnProbe(l="b", g=4, probe=PARAMS, at=AT)
FULL = ProbesState(l="a", nodes=(node("a", 0x10), node("b", 0x20), node("a1", 0x30)), mine=MINE)
KEYS = [key(n) for n in (0x10, 0x11, 0x12, 0x20, 0x21, 0x22, 0x30, 0x31, 0x32, 0x40, 0x41, 0x42)]


def _bad(mutate: Callable[[dict[str, Any]], None]) -> ProbeBad:
    doc = json.loads(dump(FULL))
    mutate(doc)
    with pytest.raises(ProbeBad) as e:
        load(json.dumps(doc))
    return e.value


# ── запись и чтение ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("rec", [FULL, replace(FULL, mine=None), ProbesState(l="b"),
                                 replace(FULL, mine=replace(MINE, probe=replace(PARAMS, psk=None, opts=())))],
                         ids=["full", "no_mine", "empty", "no_psk"])
def test_a_dumped_record_loads_equal_and_dumps_the_same_line(rec):
    line = dump(rec)
    assert load(line) == rec
    assert dump(load(line)) == line
    assert "\n" not in line and ": " not in line and ", " not in line


def test_the_key_name_is_the_state_key_of_probes():
    assert probe_record.KEY == "rsv_probes"


def test_no_key_is_no_record():
    assert load(None) is None


# ── отказы разбора ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", ["", "{", "[]", "7", "null"])
def test_not_a_json_object_is_bad(raw):
    with pytest.raises(ProbeBad):
        load(raw)


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    """Правка поля по пути: `nodes.0.addr`, `mine.probe.psk`."""
    def mutate(doc: dict[str, Any]) -> None:
        at: Any = doc
        *head, last = path.split(".")
        for part in head:
            at = at[int(part)] if part.isdigit() else at[part]
        at[last] = value
    return mutate


def _del(path: str) -> Callable[[dict[str, Any]], None]:
    def mutate(doc: dict[str, Any]) -> None:
        at: Any = doc
        *head, last = path.split(".")
        for part in head:
            at = at[int(part)] if part.isdigit() else at[part]
        del at[last]
    return mutate


def _nodes(doc: dict[str, Any], count: int) -> None:
    """`count` разных узлов: серверы, шлюзы линии `a` до предела слота, дальше шлюзы линии `b`."""
    names = (["a", "b"] + [f"a{i}" for i in range(1, 59)] + [f"b{i}" for i in range(1, 59)])[:count]
    assert len(names) == count
    doc["nodes"] = [dict(doc["nodes"][0], node=n) for n in names]


def _many_nodes(doc: dict[str, Any]) -> None:
    _nodes(doc, NODES_MAX + 1)


BAD = {
    "extra_top": _set("extra", 1),
    "extra_node": _set("nodes.0.extra", 1),
    "extra_mine": _set("mine.extra", 1),
    "extra_probe": _set("mine.probe.extra", 1),
    "missing_top": _del("mine"),
    "missing_node": _del("nodes.1.psk"),
    "missing_mine": _del("mine.at"),
    "missing_probe": _del("mine.probe.endpoint"),
    "l_not_a_line": _set("l", "c"),
    "mine_l_not_a_line": _set("mine.l", "ab"),
    "nodes_not_a_list": _set("nodes", {}),
    "node_repeated": lambda doc: doc["nodes"].append(dict(doc["nodes"][0])),
    "node_slot_too_big": _set("nodes.2.node", "a59"),
    "node_unknown_side": _set("nodes.2.node", "c1"),
    "node_not_a_string": _set("nodes.2.node", 7),
    "node_addr_outside": _set("nodes.0.addr", "192.0.2.5"),
    "node_addr_shape": _set("nodes.0.addr", "169.254.88.300"),
    "probe_addr_outside": _set("mine.probe.addr", "198.51.100.5"),
    "probe_allowed_outside": _set("mine.probe.allowed", "203.0.113.5"),
    "probe_allowed_with_prefix": _set("mine.probe.allowed", "169.254.88.65/32"),
    "node_priv": _set("nodes.0.priv", "DUMMY"),
    "node_psk": _set("nodes.0.psk", "DUMMY"),
    "node_pub": _set("nodes.0.pub", "DUMMY"),
    "probe_priv": _set("mine.probe.priv", "DUMMY"),
    "probe_peer_pub": _set("mine.probe.peer_pub", "DUMMY"),
    "probe_psk": _set("mine.probe.psk", "DUMMY"),
    "node_psk_null": _set("nodes.0.psk", None),
    "created_not_a_moment": _set("nodes.0.created", "DUMMY"),
    "at_not_a_moment": _set("mine.at", 5),
    "created_date_only": _set("nodes.0.created", "2026-11-05"),
    "created_without_zone": _set("nodes.0.created", "2026-11-05T14:05:00"),
    "created_compact": _set("nodes.0.created", "20261105T140500+0300"),
    "at_date_only": _set("mine.at", "2026-11-05"),
    "at_without_zone": _set("mine.at", "2026-11-05T14:05:00"),
    "at_compact": _set("mine.at", "20261105T140500+0300"),
    "g_negative": _set("mine.g", -1),
    "g_true": _set("mine.g", True),
    "g_text": _set("mine.g", "4"),
    "opts_not_a_list": _set("mine.probe.opts", "Jc=4"),
    "opts_not_pairs": _set("mine.probe.opts", [["Jc"]]),
    "opts_value_not_text": _set("mine.probe.opts", [["Jc", 4]]),
    "opts_too_many": _set("mine.probe.opts", [[f"K{i}", "1"] for i in range(33)]),
    "opts_key_long": _set("mine.probe.opts", [["K" * 33, "1"]]),
    "opts_value_long": _set("mine.probe.opts", [["I1", "f" * 8193]]),
    "endpoint_long": _set("mine.probe.endpoint", "h" * 59 + ":51820"),
    "endpoint_not_text": _set("mine.probe.endpoint", 51820),
    "nodes_over_the_limit": _many_nodes,
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_record_out_of_form_is_bad_and_names_no_key(case):
    e = _bad(BAD[case])
    assert e.field and e.field == str(e), "текст отказа — не только имя поля"
    assert not any(k in str(e) or k in e.field or k in repr(e) for k in KEYS), "ключ записи вышел в текст отказа"


def test_the_limits_themselves_are_accepted():
    doc = json.loads(dump(FULL))
    doc["mine"]["probe"]["opts"] = [[f"K{i}".ljust(32, "k"), "f" * 8192] for i in range(32)]
    doc["mine"]["probe"]["endpoint"] = "h" * 58 + ":51820"
    doc["mine"]["g"] = 0
    _nodes(doc, NODES_MAX)
    rec = load(json.dumps(doc))
    assert rec is not None and rec.mine is not None and len(rec.mine.probe.opts) == 32
    assert len(rec.nodes) == NODES_MAX


# ── момент — одной формой ────────────────────────────────────────────────────

@pytest.mark.parametrize("path,field", [("nodes.0.created", "nodes.created"), ("mine.at", "mine.at")])
@pytest.mark.parametrize("moment", ["2026-11-05", "2026-11-05T14:05:00", "20261105T140500+0300"],
                         ids=["date_only", "without_zone", "compact"])
def test_a_moment_out_of_the_one_form_is_bad_by_its_field(path: str, field: str, moment: str) -> None:
    assert _bad(_set(path, moment)).field == field


def test_a_moment_written_from_the_clock_is_accepted() -> None:
    now = FakeClock().moment()
    rec = replace(FULL, nodes=tuple(replace(n, created=now) for n in FULL.nodes), mine=replace(MINE, at=now))
    line = dump(rec)
    assert now in line
    assert load(line) == rec


# ── почти по форме ───────────────────────────────────────────────────────────

MORE = {
    "opts_triple": _set("mine.probe.opts", [["Jc", "4", "5"]]),
    "opts_pair_is_text": _set("mine.probe.opts", ["Jc"]),
    "probe_psk_empty": _set("mine.probe.psk", ""),
    "probe_psk_zero": _set("mine.probe.psk", 0),
    "probe_psk_false": _set("mine.probe.psk", False),
}
NAME_ONLY = re.compile(r"[a-z_]+(\.[a-z_]+)*")


@pytest.mark.parametrize("case", sorted(MORE))
def test_a_near_miss_of_the_form_is_bad(case: str) -> None:
    _bad(MORE[case])


@pytest.mark.parametrize("case", sorted(BAD | MORE))
def test_a_refusal_is_a_field_name_and_nothing_of_the_value(case: str) -> None:
    e = _bad((BAD | MORE)[case])
    assert NAME_ONLY.fullmatch(e.field) and str(e) == e.field, "в тексте отказа не только имя поля"


@pytest.mark.parametrize("path", ["nodes.0.priv", "nodes.0.pub", "nodes.0.psk", "mine.probe.priv",
                                  "mine.probe.peer_pub", "mine.probe.psk"])
def test_a_key_cut_short_is_bad_and_does_not_show_in_the_refusal(path: str) -> None:
    cut = key(0x55)[:-5]
    e = _bad(_set(path, cut))
    assert cut not in str(e) and cut not in repr(e) and cut not in e.field, "обрезанный ключ вышел в текст отказа"


@pytest.mark.parametrize("raw", ["", "{", "[]", "7", "null", dump(FULL)[:-1]],
                         ids=["empty", "brace", "list", "number", "null", "cut"])
def test_text_that_is_not_a_record_is_refused_without_quoting_it(raw: str) -> None:
    with pytest.raises(ProbeBad) as e:
        load(raw)
    assert NAME_ONLY.fullmatch(e.value.field) and str(e.value) == e.value.field
    assert not any(k in repr(e.value) for k in KEYS), "ключ записи вышел в текст отказа"


def test_the_line_has_its_keys_sorted_at_every_level() -> None:
    def check(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        names = [k for k, _ in pairs]
        assert names == sorted(names), "ключи записи не по алфавиту: строка одной записи выходит разной"
        return dict(pairs)

    json.loads(dump(FULL), object_pairs_hook=check)
    assert dump(ProbesState(l="b")) == '{"l":"b","mine":null,"nodes":[]}'
