"""Форма кворума (`agent/wire/quorum`): слова `q*` на три канала, датаграмма пробы, имена узлов, адресный план
блока зондов, форма состава и цифр.

Цена ошибки: слово кворума, которое канал пары и гостевой канал разбирают по-разному, — голос шлюза о сервере
теряется на одном из путей; датаграмма длиннее 512 или принятый мусор — ответчик падает или считает подделку;
адрес узла, не совпадающий у сервера и шлюза, — ответчик не засчитывает пробу (узел ↔ адрес не сходится);
шлюз чужой стороны в составе — голос о чужом сервере (К5); цифры, прочитанные с лишним ключом, — шлюз
считает не теми сроками, что лидер.
"""
from __future__ import annotations

import dataclasses
import json
import typing

import pytest

from awgbot.agent.wire.quorum import addrs, members as mm, nodes, probe as pb, timing as qt, words as qw
from tests5.wire.pair import _make as PM

Q_SAMPLES = {**{k: v for k, v in PM.pair_words().items() if k in qw.QKINDS},
             **{k: v for k, v in PM.guest_words().items() if k in qw.QKINDS}}


# ── слова ────────────────────────────────────────────────────────────────────

def test_fifteen_kinds_with_samples():
    assert len(qw.QKINDS) == 15 and set(Q_SAMPLES) == set(qw.QKINDS)
    assert qw.VIEWS == ("see", "sus", "uns", "new", "held") and qw.ROLES == ("lead", "fenced", "follow")
    assert qw.DEFAULT_PORT == 8789


@pytest.mark.parametrize("kind", tuple(qw.QKINDS))
def test_every_quorum_word_round_trips(kind):
    word = Q_SAMPLES[kind]
    assert type(word).KIND == kind
    assert qw.decode(kind, qw.encode(word)) == word


@pytest.mark.parametrize("kind", tuple(qw.QKINDS))
def test_every_quorum_word_without_optional_fields(kind):
    word = PM.bare(Q_SAMPLES[kind])
    body = qw.encode(word)
    assert None not in body.values()
    assert qw.decode(kind, body) == word


def test_probe_info_rides_as_an_object():
    body = qw.encode(qw.QView(l="a", g=1, w="see", since=PM.AT, e=1, i=qw.ProbeInfo(hs=2, flow=True, at=PM.AT)))
    assert body["i"] == {"hs": 2, "flow": True, "at": PM.AT}
    assert "i" not in qw.encode(qw.QView(l="a", g=1, w="see", since=PM.AT, e=1))


def test_qview_target_travels_as_the_target_field():
    """Чей ответчик (`QView.t`) едет полем `target`: имя `t` занято видом слова конверта."""
    body = qw.encode(qw.QView(l="a", g=1, w="see", since=PM.AT, e=1, t="r"))
    assert body["target"] == "r" and "t" not in body
    assert qw.decode("qview", {**body, "t": "qview", "seq": 3}).t == "r", "вид конверта затёр поле цели"


def test_threshold_of_the_polynomial_is_thr_not_t():
    body = qw.encode(Q_SAMPLES["qkeys"])
    assert "thr" in body and "t" not in body


def test_qprobe_carries_probe_parameters_not_config_text():
    body = qw.encode(Q_SAMPLES["qprobe"])
    assert "[Interface]" not in json.dumps(body)
    assert qw.decode("qprobe", body).probe == PM.PROBE


def _qprobe_with_opt(value: str) -> qw.QProbe:
    probe = dataclasses.replace(PM.PROBE, opts=(qw.AwgOpt("I1", value),))
    return dataclasses.replace(Q_SAMPLES["qprobe"], probe=probe)


def test_qprobe_carries_a_protocol_parameter_as_long_as_the_interface_allows():
    """Цена ошибки: сервер с длинным `I1` не может отдать зонд второму серверу — слово не проходит разбор."""
    from awgbot.core.iface.model import OPT_VALUE
    assert OPT_VALUE == 8192, "предел параметра интерфейса сменился, а предел слова `qprobe` — нет"
    word = _qprobe_with_opt("f" * 8192)
    assert qw.decode("qprobe", qw.encode(word)) == word


def test_peers_hand_out_a_parameter_no_longer_than_qprobe_carries():
    """Цена ошибки: сторона зондов параметры по длине не отсеивает — предел у `peers` вырос бы без предела слова, и
    сервер с длинным `I1` слал бы слово, которое вторая сторона не разберёт."""
    from awgbot.agent.peers.model import OptValue
    from awgbot.proto.types import Max

    def limit(tp: object) -> int:
        (found,) = [m.n for m in typing.get_args(tp)[1:] if isinstance(m, Max)]
        return found
    in_word = typing.get_type_hints(qw.AwgOpt, include_extras=True)["value"]
    assert limit(OptValue) == limit(in_word) == 8192


def test_qprobe_with_a_protocol_parameter_over_the_limit_is_long():
    # тело — с провода: длинное значение вписано в уже собранное слово, сборка его не видела
    text = json.dumps(qw.encode(_qprobe_with_opt("f" * 8192)))
    assert text.count("f" * 8192) == 1
    body = json.loads(text.replace("f" * 8192, "f" * 8193))
    with pytest.raises(qw.QuorumWireError) as e:
        qw.decode("qprobe", body)
    assert e.value.code == "long" and e.value.field.split(".")[0] == "probe"


def test_qneed_qf_and_qpause_dur_are_required():
    body = qw.encode(Q_SAMPLES["qneed"])
    body.pop("qf")
    with pytest.raises(qw.QuorumWireError) as e:
        qw.decode("qneed", body)
    assert e.value.code == "missing" and e.value.field == "qf"
    body = qw.encode(Q_SAMPLES["qpause"])
    body.pop("dur")
    with pytest.raises(qw.QuorumWireError) as e:
        qw.decode("qpause", body)
    assert e.value.code == "missing"


def test_unknown_kind_is_key_error():
    """Вызывающий канал решает, пропуск это или разрыв."""
    with pytest.raises(KeyError):
        qw.decode("qzz", {})


@pytest.mark.parametrize("kind", tuple(qw.QKINDS))
def test_extra_field_is_extra(kind):
    with pytest.raises(qw.QuorumWireError) as e:
        qw.decode(kind, {**qw.encode(Q_SAMPLES[kind]), "zz": 1})
    assert e.value.code == "extra"


@pytest.mark.parametrize("kind", tuple(qw.QKINDS))
def test_the_lax_reading_skips_unknown_fields_and_keeps_the_word(kind):
    """Канал шлюза читает слова кворума терпимо: поле, которого этот выпуск не знает (его может прислать
    шлюз более нового выпуска той же линии), пропускается — слово и голос шлюза не теряются."""
    body = {**qw.encode(Q_SAMPLES[kind]), "zz": 1, "zz_obj": {"a": 1}}
    assert qw.decode(kind, body, lax=True) == Q_SAMPLES[kind]


def test_the_lax_reading_skips_unknown_fields_inside_nested_records_too():
    nested = [k for k in qw.QKINDS if any(isinstance(v, dict) for v in qw.encode(Q_SAMPLES[k]).values())]
    assert nested, "среди слов кворума нет слова со вложенной записью — тест потерял смысл"
    for kind in nested:
        body = qw.encode(Q_SAMPLES[kind])
        grown = {k: ({**v, "zz": 1} if isinstance(v, dict) else v) for k, v in body.items()}
        assert qw.decode(kind, grown, lax=True) == Q_SAMPLES[kind]
        with pytest.raises(qw.QuorumWireError):
            qw.decode(kind, grown)


def test_the_lax_reading_still_refuses_a_known_field_out_of_form():
    kind = next(iter(qw.QKINDS))
    body = qw.encode(Q_SAMPLES[kind])
    field = next(iter(body))
    with pytest.raises(qw.QuorumWireError):
        qw.decode(kind, {**body, field: object()}, lax=True)


@pytest.mark.parametrize("kind,field,value,code", [
    ("qview", "w", "maybe", "value"), ("qview", "l", "c", "value"), ("qview", "e", -1, "value"),
    ("qview", "g", 2 ** 31, "value"), ("qview", "since", "x" * 33, "long"), ("qview", "target", "z", "value"),
    ("qpause", "dur", 86_401, "value"), ("qpause", "dur", -1, "value"), ("qshare", "x", 0, "value"),
    ("qshare", "x", 256, "value"), ("qkeys", "cbox", "a" * 257, "long"), ("qstate", "holder", "them", "value"),
    ("qstate", "r", "leader", "value"), ("qview", "e", "4", "type"), ("qmem", "members", "a,b", "type")])
def test_field_not_of_its_form(kind, field, value, code):
    body = qw.encode(Q_SAMPLES[kind])
    body[field] = value
    with pytest.raises(qw.QuorumWireError) as e:
        qw.decode(kind, body)
    assert e.value.code == code and e.value.field.split(".")[0] == field


@pytest.mark.parametrize("dur,until,now_s,want", [(120, "", 0, 120.0), (0, "2026-11-19T12:05:00+00:00", 0, 300.0),
                                                  (0, "garbage", 0, 0.0), (0, "2026-11-19T11:00:00+00:00", 0, 0.0)])
def test_pause_seconds(dur, until, now_s, want):
    from datetime import datetime, timezone
    now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)
    got = qw.pause_seconds(dur, until, now, datetime.fromisoformat)
    assert got == pytest.approx(want) or (want == 0.0 and got <= 0.0), got


def test_le_is_gone():
    assert "le" not in {f.name for f in dataclasses.fields(qw.QView)}


# ── датаграмма пробы ─────────────────────────────────────────────────────────

PROBE_DOC = b'{"q":5, "l":"a", "g":4, "n":"a1", "e":12, "w":"see", "s":48213}'
REPLY_DOC = (b'{"q":5, "l":"a", "g":4, "e":12, "r":"lead", "s":48213, "y":2, "v":3, '
             b'"i":{"hs":37, "flow":true, "at":"2026-11-02T14:07:10+03:00"}}')


def test_the_documented_datagrams_parse():
    assert pb.Probe.parse(PROBE_DOC) == pb.Probe(l="a", g=4, n="a1", e=12, w="see", s=48213)
    assert pb.Reply.parse(REPLY_DOC) == pb.Reply(l="a", g=4, e=12, r="lead", s=48213, y=2, v=3,
                                                 i=pb.ProbeInfo(hs=37, flow=True, at="2026-11-02T14:07:10+03:00"))


@pytest.mark.parametrize("w", qw.VIEWS)
def test_probe_round_trip(w):
    p = pb.Probe(l="b", g=1, n="b58", e=2 ** 31 - 1, w=w, s=1)
    data = p.encode()
    assert len(data) <= pb.MAX_DGRAM and data.isascii()
    assert json.loads(data)["q"] == pb.Q == 5
    assert pb.Probe.parse(data) == p


@pytest.mark.parametrize("r", qw.ROLES)
def test_reply_round_trip(r):
    rep = pb.Reply(l="a", g=3, e=4, r=r, s=9, y=1, v=2, i=pb.ProbeInfo(hs=0, flow=False, at=""))
    data = rep.encode()
    assert len(data) <= pb.MAX_DGRAM and pb.Reply.parse(data) == rep


@pytest.mark.parametrize("data", [
    b"", b"garbage", b"[]", b'{"q":1,"l":"a","g":4,"n":"a1","e":12,"w":"see","s":48213}',
    b'{"q":5,"l":"c","g":4,"n":"a1","e":12,"w":"see","s":48213}',
    b'{"q":5,"l":"a","g":4,"n":"a1","e":12,"w":"maybe","s":48213}',
    b'{"q":5,"l":"a","g":"4","n":"a1","e":12,"w":"see","s":48213}',
    b'{"q":5,"l":"a","g":4,"n":"a1","e":12,"w":"see","s":48213}xx',
    b'{"q":5,"l":"a","g":4,"n":"a1","e":12,"w":"see"}',
    b'{"q":5,"l":"a","g":4,"n":"a1","e":12,"w":"see","s":48213,"pad":"' + b"x" * 600 + b'"}',
    b"\xff\xfe"])
def test_garbage_probe_is_none(data):
    """Мусор, лишние байты, чужая метка формы (в том числе `q=1` 4.2.0) — `None`, не исключение."""
    assert pb.Probe.parse(data) is None


def test_the_hold_mark_rides_only_when_set():
    """Отметка удержания — ключ `h` только у пробы с отметкой: проба шлюза и проба без отметки байт в байт прежние.
    Цена ошибки: отметка, принятая из мусора, держит лидера с правом записи, когда кандидат уже забирает."""
    plain = pb.Probe(l="a", g=4, n="b", e=12, w="see", s=7)
    held = dataclasses.replace(plain, h=True)
    assert b'"h"' not in plain.encode() and json.loads(held.encode())["h"] == 1
    assert pb.Probe.parse(held.encode()) == held and pb.Probe.parse(plain.encode()) == plain
    assert pb.Probe.parse(PROBE_DOC.replace(b"}", b', "h":0}')) == pb.Probe.parse(PROBE_DOC)
    for bad in (b'"h":2', b'"h":true', b'"h":"1"', b'"h":null'):
        assert pb.Probe.parse(PROBE_DOC.replace(b"}", b", " + bad + b"}")) is None, bad


def test_a_vote_names_its_round_and_a_view_change_does_not():
    """`qview` с `n` — голос на круг опроса, без `n` — слово по смене взгляда; `qtake` называет круг и способ."""
    vote = qw.QView(l="a", g=1, w="uns", since=PM.AT, e=1, n=41)
    assert qw.encode(vote)["n"] == 41 and qw.decode("qview", qw.encode(vote)).n == 41
    change = qw.QView(l="a", g=1, w="uns", since=PM.AT, e=1)
    assert "n" not in qw.encode(change) and qw.decode("qview", qw.encode(change)).n is None
    body = qw.encode(qw.QTake(l="a", e=5, n=41, how="vote"))
    for field in ("n", "how"):
        with pytest.raises(qw.QuorumWireError):
            qw.decode("qtake", {k: v for k, v in body.items() if k != field})
    with pytest.raises(qw.QuorumWireError):
        qw.decode("qtake", {**body, "how": "maybe"})
    with pytest.raises(qw.QuorumWireError):
        qw.decode("qtake_no", {**qw.encode(qw.QTakeNo(l="a", e=5, n=41, why="seen")), "why": "tired"})


def test_garbage_reply_is_none():
    for data in (b"", b"{}", PROBE_DOC, b'{"q":1,"l":"a","g":4,"e":12,"r":"lead","s":1,"y":2,"v":3}',
                 REPLY_DOC.replace(b'"lead"', b'"boss"')):
        assert pb.Reply.parse(data) is None


# ── узлы ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("node,want", [("a", ("a", 0)), ("b", ("b", 0)), ("a1", ("a", 1)), ("b58", ("b", 58))])
def test_parse_node(node, want):
    assert nodes.parse_node(node) == want


@pytest.mark.parametrize("node", ["", "c", "a0", "a59", "a01", "A1", "a-1", "ab", "a1 "])
def test_parse_node_refuses_garbage_and_slots_beyond_the_plan(node):
    with pytest.raises(ValueError):
        nodes.parse_node(node)


def test_node_helpers():
    assert nodes.MAX_SLOT == 58
    assert nodes.is_server("a") and nodes.is_server("b") and not nodes.is_server("a3")
    assert nodes.gateway_node("b", 12) == "b12" and nodes.server_node("a") == "a"
    assert nodes.other_side("a") == "b" and nodes.other_side("b") == "a"


# ── адресный план ────────────────────────────────────────────────────────────

def test_probe_net_halves_are_the_42_plan():
    """План 4.2.0 (`util/probenet.line_net`, `node_addr`): линия `a` — 169.254.88.0/26, `b` — .64/26; ответчик —
    первый адрес линии, клон — второй; узлы по слоту. Адреса зондов стоят в конфигах серверов и шлюзов: перенос
    плана не меняет."""
    import ipaddress
    assert str(addrs.PROBE_NET) == "169.254.88.0/24"
    a, b = addrs.line_net("a"), addrs.line_net("b")
    assert (str(a), str(b)) == ("169.254.88.0/26", "169.254.88.64/26")
    assert ipaddress.ip_address(addrs.responder_addr("a")) in a
    assert ipaddress.ip_address(addrs.responder_addr("b")) in b
    assert (addrs.responder_addr("a"), addrs.responder_addr("a", clone=True), addrs.responder_cidr("a")) == \
        ("169.254.88.1", "169.254.88.2", "169.254.88.1/26")
    assert addrs.responder_cidr("b") == "169.254.88.65/26"
    assert [addrs.node_addr("a", n) for n in ("b", "a1", "a58")] == ["169.254.88.4", "169.254.88.5", "169.254.88.62"]
    assert [addrs.node_addr("b", n) for n in ("a", "b1")] == ["169.254.88.68", "169.254.88.69"]


def test_responder_and_clone():
    import ipaddress
    for side in ("a", "b"):
        net = addrs.line_net(side)
        assert addrs.responder_addr(side) == str(net.network_address + 1), "ответчик — первый адрес половины"
        assert addrs.responder_addr(side, clone=True) == str(net.network_address + 2)
        cidr = addrs.responder_cidr(side)
        assert cidr.endswith("/26") and cidr.split("/")[0] == addrs.responder_addr(side)
        assert ipaddress.ip_interface(addrs.responder_cidr(side, clone=True)).ip == \
            ipaddress.ip_address(addrs.responder_addr(side, clone=True))


@pytest.mark.parametrize("side", ["a", "b"])
def test_node_address_and_back_for_every_slot(side):
    seen = set()
    for slot in range(1, nodes.MAX_SLOT + 1):
        node = nodes.gateway_node(side, slot)
        ip = addrs.node_addr(side, node)
        assert ip not in seen and addrs.is_probe(ip)
        assert ip not in (addrs.responder_addr(side), addrs.responder_addr(side, clone=True))
        seen.add(ip)
        assert addrs.node_of_addr(side, ip) == node, "узел ↔ адрес не сходится"
    other = nodes.server_node(nodes.other_side(side))
    assert addrs.node_of_addr(side, addrs.node_addr(side, other)) == other


def test_node_of_a_foreign_address_is_empty():
    assert addrs.node_of_addr("a", "10.0.0.1") == ""
    assert addrs.node_of_addr("a", addrs.responder_addr("a")) == ""
    assert addrs.node_of_addr("a", "garbage") == ""


@pytest.mark.parametrize("ip,want", [("169.254.88.5", True), ("169.254.88.5/32", True), ("169.254.88.200", True),
                                     ("169.254.89.1", False), ("10.8.0.1", False), ("fe80::1", False),
                                     ("garbage", False), ("", False)])
def test_is_probe(ip, want):
    assert addrs.is_probe(ip) is want


def test_in_block():
    assert addrs.in_block("169.254.88.5/32")
    assert addrs.in_block(["169.254.88.5/32", "169.254.88.128/25"])
    assert not addrs.in_block(["169.254.88.5/32", "10.8.0.5/32"])
    assert not addrs.in_block("169.254.0.0/16"), "маршрут шире блока"
    assert not addrs.in_block([])


# ── форма состава и цифр ─────────────────────────────────────────────────────

def test_members_form_round_trip():
    f = mm.MembersForm(l="a", g=3, members=("a", "b", "a1", "a12"))
    assert mm.MembersForm.from_dict(f.to_dict()) == f


@pytest.mark.parametrize("d", [{}, {"l": "a", "g": 0, "members": ["a", "b"]},
                               {"l": "c", "g": 1, "members": ["a", "b"]},
                               {"l": "a", "g": 1, "members": ["a", "b", "b1"]},
                               {"l": "a", "g": 1, "members": ["a", "b", "a1", "a1"]},
                               {"l": "a", "g": 1, "members": ["a", "b", "a99"]},
                               {"l": "a", "g": 1, "members": "a,b"}])
def test_members_form_refusals(d):
    with pytest.raises(ValueError):
        mm.MembersForm.from_dict(d)


def test_timing_digits_round_trip_and_strict():
    d = PM.TD.to_dict()
    assert set(d) == {f.name for f in dataclasses.fields(qt.TimingDigits)}
    assert all(isinstance(v, int) for v in d.values())
    assert qt.TimingDigits.from_dict(d) == PM.TD
    assert qt.TimingDigits.from_dict({**d, "zz": 1}) is None, "лишний ключ"
    missing = dict(d)
    missing.pop("probe_seconds")
    assert qt.TimingDigits.from_dict(missing) is None
    assert qt.TimingDigits.from_dict({**d, "probe_seconds": "15"}) is None
    assert qt.TimingDigits.from_dict({**d, "probe_seconds": 15.5}) is None


def test_views_and_roles_literals():
    assert set(typing.get_args(pb.View)) == set(qw.VIEWS) and set(typing.get_args(pb.Role)) == set(qw.ROLES)
