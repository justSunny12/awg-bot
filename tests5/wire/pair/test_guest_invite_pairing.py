"""Гостевой канал шлюз ↔ резерв (`wire/pair/guest.py`), приглашение `AWGP1` (`invite.py`), конверты сопряжения
(`pairing.py`), часть `vpn` пакета (`pkg.py`).

Цена ошибки: шлюз другой линии, вошедший в гостевой канал, — голоса о сервере в урезанной форме (Н-Р11); слово
шлюза, принятое от резерва (или наоборот), — подложный взгляд кворума; приглашение без линии — принимающий не
узнаёт заранее, что нужен выпуск, и сопряжение рвётся посреди; конверт сопряжения с лишним полем, принятый
молча, — ключи линка пары не те; часть `vpn` с IPv6 или чужими параметрами — клоны второго сервера не поднимаются.
"""
from __future__ import annotations

import base64
import dataclasses

import pytest

from awgbot.agent.wire import token as tw
from awgbot.agent.wire.pair import guest as g, invite as inv, pairing as pr, pkg, words as w
from tests5.wire.pair import _make as M

GW = M.guest_words()


# ── гостевой канал ───────────────────────────────────────────────────────────

def test_guest_dictionary():
    assert len(g.KINDS) == 16 and set(g.KINDS) == set(g.SENDER) == set(GW)
    assert g.PROTO == "rsv"
    assert {k for k, v in g.SENDER.items() if v == "gateway"} == {"hello", "qview", "qtake_ok", "qtake_no",
                                                                           "qshare"}
    assert {k for k, v in g.SENDER.items() if v == "both"} == {"ping", "pong"}
    assert g.KINDS["need_release"] is w.NeedRelease


def _side(kind: str) -> str:
    s = g.SENDER[kind]
    return "reserve" if s == "both" else s


@pytest.mark.parametrize("kind", tuple(GW))
def test_every_guest_kind_round_trips(kind):
    k, body = g.encode(GW[kind])
    assert k == kind and g.decode(k, body, _side(kind)) == GW[kind]


@pytest.mark.parametrize("kind", tuple(GW))
def test_every_guest_kind_round_trips_bare(kind):
    word = M.bare(GW[kind])
    k, body = g.encode(word)
    assert None not in body.values()
    assert g.decode(k, body, _side(kind)) == word


@pytest.mark.parametrize("kind", [k for k in GW if g.SENDER[k] != "both"])
def test_a_guest_word_from_the_wrong_side(kind):
    k, body = g.encode(GW[kind])
    other = "reserve" if g.SENDER[kind] == "gateway" else "gateway"
    with pytest.raises(w.WireError) as e:
        g.decode(k, body, other)
    assert e.value.code == "side"


@pytest.mark.parametrize("kind", tuple(GW))
def test_a_guest_word_with_an_extra_field_is_refused(kind):
    k, body = g.encode(GW[kind])
    with pytest.raises(w.WireError) as e:
        g.decode(k, {**body, "zz": 1}, _side(kind))
    assert e.value.code == "extra"


def test_unknown_guest_kind():
    with pytest.raises(w.WireError) as e:
        g.decode("zz", {}, "gateway")
    assert e.value.code == "unknown"


def test_no_guest_extra_forms():
    for name in ("GUEST_EXTRA", "GUEST_EXTRA_KINDS"):
        assert not hasattr(g, name) and not hasattr(w, name)
    assert "le" not in {f.name for f in dataclasses.fields(g.KINDS["qview"])}, "поле le кворума снято"


@pytest.mark.parametrize("ip", ["203.0.113.9", "198.51.100.1"])
def test_addr_word_carries_an_ipv4(ip):
    k, body = g.encode(g.GwAddr(ip=ip))
    assert (k, body) == ("addr", {"ip": ip})


@pytest.mark.parametrize("ip", ["203.0.113.9:51820", "2001:db8::1", "vpn.example.org", ""])
def test_addr_not_an_ipv4_is_refused(ip):
    with pytest.raises(w.WireError) as e:
        g.decode("addr", {"ip": ip}, "reserve")
    assert e.value.code in ("value", "type")


def test_guest_hello_peek_line_before_decode():
    _, body = g.encode(GW["hello"])
    assert w.peek_line("hello", dict(body, line="5.1.0")) == ("5.0.0", "5.1.0")


# ── приглашение ──────────────────────────────────────────────────────────────

OBF = tw.Obf(jc=4, jmin=40, jmax=70, s=(10, 20, 30, 40), h=((100, 200), (300, 400), (500, 600), (700, 800)))
INVITE = inv.Invite(version="5.0.0.1", line="5.0.0", pair_id="0123456789abcdef", expires=1_800_000_000,
                    host="vpn.example.org", pair_port=51821, peer_addr="10.99.1.2", inviter_pub=b"\x0a" * 32,
                    peer_priv=b"\x0b" * 32, obf=OBF, awg_gen=2)


def test_invite_round_trip_with_line():
    text = inv.encode(INVITE)
    assert text.startswith(inv.PREFIX) and inv.PREFIX == "AWGP1."
    assert inv.decode(text) == INVITE


@pytest.mark.parametrize("line", ["5.0.0", "5.1.0", "6.0.0", "5.0.0.2"])
def test_invite_carries_any_line_and_does_not_compare_it(line):
    """«Нужен выпуск X» решает принимающий по `Invite.line`; разбор линию не сверяет."""
    tok = dataclasses.replace(INVITE, line=line)
    assert inv.decode(inv.encode(tok)).line == line


def test_invite_is_framed_by_the_common_token_frame():
    text = inv.encode(INVITE)
    body = tw.unwrap(inv.PREFIX, text, min_body=1)
    assert body[0] == tw.FORMAT
    assert tw.version_bytes("5.0.0.1") in body and tw.version_bytes("5.0.0") in body, "выпуск или линия не 4 байтами"


def test_invite_refusals_by_code():
    with pytest.raises(inv.InviteError) as e:
        inv.decode("AWGJ1.AAAA")
    assert e.value.code == "not_token"
    text = inv.encode(INVITE)
    broken = text[:-3] + ("AAA" if text[-3:] != "AAA" else "BBB")
    with pytest.raises(inv.InviteError) as e:
        inv.decode(broken)
    assert e.value.code == "sum"
    short = tw.wrap(inv.PREFIX, bytes([1, 5, 0]))
    with pytest.raises(inv.InviteError) as e:
        inv.decode(short)
    assert e.value.code == "sum", "кадр короче своего — повреждён, как сумма"
    body = tw.unwrap(inv.PREFIX, text, min_body=1)
    bad_host = tw.wrap(inv.PREFIX, body[:21] + bytes([200]) + body[22:])   # длина хоста за концом тела
    with pytest.raises(inv.InviteError) as e:
        inv.decode(bad_host)
    assert e.value.code == "form", "кадр цел, поля не по форме"
    newer = tw.wrap(inv.PREFIX, bytes([tw.FORMAT + 1]) + body[1:])
    with pytest.raises(inv.InviteError) as e:
        inv.decode(newer)
    assert e.value.code == "form"


def test_invite_find():
    text = inv.encode(INVITE)
    assert inv.find(f"Приглашение:\n{text}\n") == text
    assert inv.find("nothing") is None


# ── конверты сопряжения ──────────────────────────────────────────────────────

KEY = base64.b64encode(b"\x02" * 32).decode()
OBF11 = tuple(w.AwgParam(k, v) for k, v in (("jc", "4"), ("jmin", "40"), ("jmax", "70"), ("s1", "10"), ("s2", "20"),
                                             ("s3", "30"), ("s4", "40"), ("h1", "100-200"), ("h2", "300-400"),
                                             ("h3", "500-600"), ("h4", "700-800")))
OK_BOX = pr.PairOkBox(psk=KEY, priv=KEY, peer_pub=KEY, obf=OBF11, admin=M.ADMIN, self_host="vpn.example.org",
                      line="la")
ADMIN_BOX = pr.PairAdminBox(admin=M.ADMIN, self_host="")


def test_pairing_boxes_round_trip():
    assert pr.parse_pair_ok(pr.pack_pair_ok(OK_BOX)) == OK_BOX
    assert pr.parse_pair_admin(pr.pack_pair_admin(ADMIN_BOX)) == ADMIN_BOX


def test_pairing_box_admin_is_a_descriptor_not_a_number():
    raw = pr.pack_pair_admin(ADMIN_BOX)
    assert raw["admin"] == [dict(e) for e in M.ADMIN] or list(raw["admin"]) == list(M.ADMIN)


@pytest.mark.parametrize("mutate,code", [
    (lambda d: "x", "not_dict"), (lambda d: {**d, "zz": 1}, "extra_key"),
    (lambda d: {k: v for k, v in d.items() if k != "psk"}, "missing"), (lambda d: {**d, "psk": "short"}, "key"),
    (lambda d: {**d, "obf": d["obf"][:10]}, "obf"), (lambda d: {**d, "self_host": "bad host!"}, "host"),
    (lambda d: {**d, "admin": [{"p": "telegram", "s": "0"}]}, "admin"), (lambda d: {**d, "line": "x" * 17}, "line")])
def test_pair_ok_box_refusals_by_code(mutate, code):
    with pytest.raises(pr.PairFormError) as e:
        pr.parse_pair_ok(mutate(pr.pack_pair_ok(OK_BOX)))
    assert e.value.code == code


def test_pair_admin_box_is_strict():
    raw = pr.pack_pair_admin(ADMIN_BOX)
    with pytest.raises(pr.PairFormError) as e:
        pr.parse_pair_admin({**raw, "admin_id": 100000001})
    assert e.value.code == "extra_key"


# ── часть vpn пакета ─────────────────────────────────────────────────────────

PEER = pkg.VpnPeer(pub=KEY, psk=None, ip="10.8.0.5")
# параметры протокола интерфейса — именами конфига (`Jc`, `S1`, `H1`…)
IFACE_OBF = (w.AwgParam("Jc", "4"), w.AwgParam("Jmin", "40"), w.AwgParam("H1", "100-200"),
             w.AwgParam("ContentPaddingAddition", "0"))
IFACE = pkg.VpnIface(name="awg0", addr="10.8.0.1/24", port=51820, priv=KEY, obf=IFACE_OBF, peers=(PEER,), mtu=1380,
                     probe_resp="169.254.88.1/26", probes=(pkg.VpnPeer(pub=KEY, psk=KEY, ip="169.254.88.10"),))
PART = pkg.VpnPart(ifaces=(IFACE,), admin=("10.8.0.2",), dns=("10.8.0.1",), upstreams=("192.0.2.53",),
                   tz="Europe/Moscow")


def test_pkg_constants():
    assert pkg.PKG_FORMAT == 1
    assert pkg.PARTS == ("vpn", "conf.agent", "conf.bot", "app_guest", "lists", "ui", "db", "jrn")
    assert pkg.PARTS_OPTIONAL == {"jrn", "ui"}


def test_vpn_part_round_trip():
    assert pkg.vpn_decode(pkg.vpn_encode(PART)) == PART
    bare = dataclasses.replace(PART, ifaces=(dataclasses.replace(IFACE, mtu=None, probe_resp=None, probes=()),))
    assert pkg.vpn_decode(pkg.vpn_encode(bare)) == bare


def test_vpn_part_has_no_text_config():
    raw = pkg.vpn_encode(PART)
    flat = repr(raw)
    for word in ("[Interface]", "PostUp", "Table", "DNS ="):
        assert word not in flat


@pytest.mark.parametrize("mutate,code", [
    (lambda p: dataclasses.replace(p, ifaces=()), "no_ifaces"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(IFACE, addr="fd00::1/64"),)), "addr"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(
        IFACE, peers=(dataclasses.replace(PEER, ip="2001:db8::5"),)),)), "addr"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(
        IFACE, peers=(dataclasses.replace(PEER, ip="10.9.0.5"),)),)), "addr"),
    (lambda p: dataclasses.replace(p, dns=("2001:db8::53",)), "ipv6"),
    (lambda p: dataclasses.replace(p, admin=("fd00::2",)), "ipv6"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(IFACE, obf=(w.AwgParam("PostUp", "1"),)),)), "obf"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(IFACE, obf=(w.AwgParam("Jc", "4; rm"),)),)), "obf"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(IFACE, priv="short"),)), "key"),
    (lambda p: dataclasses.replace(p, ifaces=(dataclasses.replace(IFACE, port=0),)), "port")])
def test_vpn_part_refusals_by_code(mutate, code):
    bad = mutate(PART)
    try:
        raw = pkg.vpn_encode(bad)
    except (pkg.VpnPartError, ValueError):
        return                                       # отправитель отказал сам — тоже по договору
    with pytest.raises(pkg.VpnPartError) as e:
        pkg.vpn_decode(raw)
    assert e.value.code == code


def test_vpn_part_not_of_shape():
    for raw in ("x", None, {}, {"ifaces": "x"}):
        with pytest.raises(pkg.VpnPartError):
            pkg.vpn_decode(raw)


@pytest.mark.parametrize("tz", ["Europe/Moscow\r", "UTC\x00", "Europe/ Moscow", "\tUTC", "UTC\n"])
def test_a_time_zone_with_a_control_or_a_space_is_refused(tz):
    """Имя зоны времени ляжет строкой настроек гостевого экземпляра: управляющий знак или пробел — отказ формы."""
    raw = pkg.vpn_encode(dataclasses.replace(PART, tz="UTC"))
    with pytest.raises(pkg.VpnPartError):
        pkg.vpn_decode({**raw, "tz": tz})
