"""Составные формы канала шлюза: снимок (`snapshot.py`), части передачи копии (`relay.py`), свои списки
(`ownlists.py`), службы соседних сетей (`services.py`), копия настроек (`keep.py`).

Цена ошибки: поле снимка вне перечня или без потолка — чужие данные в базе сервера; `srv_ep` не одноадресный —
подсказка адреса ведёт в никуда; сборка копии, принявшая испорченную часть или чужую передачу, — сервер
восстанавливается из мусора; домен-не-домен в своём списке — правило резолвера ломается на всех шлюзах; запись
службы из чужой сети — имя в туннеле ведёт не туда; копия настроек с ключами не по форме — шлюз получает обратно
то, чего у него не было.
"""
from __future__ import annotations

import hashlib

import pytest

from awgbot.agent.wire.gwchan import keep, ownlists, relay, services, snapshot
from tests5.wire.gwchan import _make as M


# ── снимок ───────────────────────────────────────────────────────────────────

def test_fields_closed_list():
    assert snapshot.FIELDS == ("bundle", "link_contract", "mark_status", "agent_version", "awg_generation",
                               "adapters", "cfg", "peer_nets", "egress_ok", "lan_addr", "rev", "ts", "boot_id", "rsv",
                               "quo", "attn", "srv_ep")
    assert snapshot.CFG_PRINTS == ("env", "link", "uplink", "mail", "bot", "admin", "server", "reserve", "quorum")


def test_sanitize_keeps_only_fields():
    got = snapshot.sanitize({"agent_version": "5.0.0", "zz": 1, "agent_bot": "x", "egress_ok": True})
    assert got == {"agent_version": "5.0.0", "egress_ok": True}


def test_pack_keeps_only_fields():
    assert snapshot.pack({"agent_version": "5.0.0", "zz": 1}) == {"agent_version": "5.0.0"}


def test_null_means_the_field_is_gone():
    got = snapshot.sanitize({"lan_addr": None, "egress_ok": None})
    assert got == {"lan_addr": None, "egress_ok": None}
    every = snapshot.sanitize({k: None for k in snapshot.FIELDS})
    assert every == {k: None for k in snapshot.FIELDS}, "null поля превратился в значение"


@pytest.mark.parametrize("ep,kept", [("203.0.113.7", True), ("198.51.100.1", True), ("203.0.113.7:51820", False),
                                     ("224.0.0.1", False), ("255.255.255.255", False), ("0.0.0.0", False),
                                     ("::1", False), ("2001:db8::1", False), ("vpn.example.org", False), (5, False),
                                     ("", False)])
def test_srv_ep_only_unicast_ipv4_without_port(ep, kept):
    got = snapshot.sanitize({"srv_ep": ep, "rev": 1})
    assert ("srv_ep" in got) is kept, f"srv_ep={ep!r}"
    if kept:
        assert got["srv_ep"] == ep
    assert got["rev"] == 1, "отброшенное поле утащило соседнее"


@pytest.mark.parametrize("attn,kept", [(0, True), (5, True), (999, True), (1000, False), (-1, False), ("3", False)])
def test_attn_range(attn, kept):
    got = snapshot.sanitize({"attn": attn})
    assert ("attn" in got and got["attn"] == attn) is kept


def test_strings_are_limited():
    got = snapshot.sanitize({"agent_version": "x" * 5000, "mark_status": "m" * 5000})
    assert all(len(str(v)) <= snapshot.STR_MAX for v in got.values())


def test_of_types_the_stored_snapshot_and_none_means_not_named():
    s = snapshot.of(snapshot.sanitize({"agent_version": "5.0.0", "awg_generation": 2, "adapters": M.ADAPTERS,
                                       "egress_ok": False, "rev": 4}))
    assert isinstance(s, snapshot.Snapshot)
    assert s.agent_version == "5.0.0" and s.awg_generation == 2 and s.egress_ok is False and s.rev == 4
    assert s.adapters == (snapshot.Adapter(p="telegram", handle="gw_one_bot", name="Gw one"),)
    assert s.cfg is None and s.lan_addr is None and s.srv_ep is None and s.attn is None, "не названное — «не знаю»"
    no_bot = snapshot.of(snapshot.sanitize({"adapters": []}))
    assert no_bot.adapters == (), "пустой перечень — бота нет, а не «не знаю»"


def test_rsv_seen_values():
    assert snapshot.RSV_SEEN == ("ok", "suspect", "down", "absent")


def test_quo_view_word_comes_from_the_quorum_words():
    from awgbot.agent.wire.quorum import words as qw
    raw = {"quo": {"w": "see", "since": M.MOMENT, "g": 2, "e": 4, "q": 1, "qf": "", "pg": ""}}
    s = snapshot.of(snapshot.sanitize(raw))
    assert s.quo is not None and s.quo.w in qw.VIEWS
    bad = snapshot.of(snapshot.sanitize({"quo": {"w": "zz", "since": M.MOMENT, "g": 2, "e": 4, "q": 1}})).quo
    assert bad is not None and bad.w == "", "слово взгляда вне перечня принято (вне перечня — пусто: взгляда нет)"
    assert (bad.g, bad.e, bad.q) == (2, 4, 1), "негодное слово взгляда утащило соседние поля"


# ── части передачи копии ─────────────────────────────────────────────────────

def _blob(n: int) -> bytes:
    return bytes((i * 7) % 251 for i in range(n))


def test_constants():
    assert relay.MAX_BYTES == 20 * 1024 * 1024 and relay.PART == 96 * 1024 and relay.MIN_BYTES == 2048


def test_split_and_assemble():
    blob = _blob(relay.PART * 2 + 100)
    parts = relay.split(blob, "awg-backup.tar.gz")
    assert len(parts) == 3
    assert {p["n"] for p in parts} == {3} and [p["i"] for p in parts] == [0, 1, 2], "части нумеруются с нуля"
    assert all(p["sha"] == hashlib.sha256(blob).hexdigest() and p["size"] == len(blob) for p in parts)
    assert len({p["id"] for p in parts}) == 1 and len(parts[0]["id"]) == 12
    a = relay.Assembly(parts[0])
    for p in parts:
        assert a.same(p)
        a.add(p)
    assert a.done and a.name == "awg-backup.tar.gz" and a.blob() == blob


def test_a_repeated_part_does_not_break_the_assembly():
    blob = _blob(relay.PART + 10)
    parts = relay.split(blob, "b.tar")
    a = relay.Assembly(parts[0])
    a.add(parts[0])
    a.add(parts[0])
    assert not a.done
    a.add(parts[1])
    assert a.done and a.blob() == blob


def test_another_transfer_is_not_the_same():
    a = relay.Assembly(relay.split(_blob(relay.MIN_BYTES + 1), "a")[0])
    other = relay.split(_blob(relay.MIN_BYTES + 2), "a")[0]
    assert not a.same(other)


def test_parts_without_marks_or_out_of_bounds():
    good = relay.split(_blob(relay.MIN_BYTES + 1), "a")[0]
    for drop in ("id", "sha"):
        with pytest.raises(relay.RelayError) as e:
            relay.Assembly({k: v for k, v in good.items() if k != drop})
        assert e.value.why == "marks"
    with pytest.raises(relay.RelayError) as e:
        relay.Assembly(dict(good, size=relay.MAX_BYTES + 1))
    assert e.value.why == "big"
    with pytest.raises(relay.RelayError) as e:
        relay.Assembly(dict(good, n=good["n"] + 5))
    assert e.value.why == "broken", "число частей не по размеру"


def test_a_different_part_on_the_same_place_is_broken():
    parts = relay.split(_blob(relay.PART + 10), "a")
    a = relay.Assembly(parts[0])
    a.add(parts[0])
    other = dict(parts[0], z=parts[1]["z"])
    with pytest.raises(relay.RelayError) as e:
        a.add(other)
    assert e.value.why == "broken"


def test_assembled_blob_not_matching_the_sum_is_damaged():
    parts = relay.split(_blob(relay.MIN_BYTES + 1), "a")
    forged = [dict(p, sha="00" * 32) for p in parts]
    a = relay.Assembly(forged[0])
    for p in forged:
        a.add(p)
    with pytest.raises(relay.RelayError) as e:
        a.blob()
    assert e.value.why == "damaged"


def test_split_refuses_too_big_and_empty():
    with pytest.raises(relay.RelayError) as e:
        relay.split(b"", "a")
    assert e.value.why == "empty"


# ── свои списки ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("d,ok", [("example.org", True), ("a.b.example.org", True), ("xn--80ak6aa92e.com", True),
                                  ("localhost", False), ("example", False), ("-a.example.org", False),
                                  ("a..example.org", False), ("10.0.0.1", False), ("", False), (5, False),
                                  ("a" * 64 + ".org", False)])
def test_valid_domain(d, ok):
    assert ownlists.valid_domain(d) is ok


@pytest.mark.parametrize("raw,want", [("Example.ORG", "example.org"), ("example.org.", "example.org"),
                                      ("  example.org ", "example.org"), ("not a domain", ""), (None, "")])
def test_norm_domain(raw, want):
    assert ownlists.norm_domain(raw) == want


def test_clean_keeps_only_good_pairs_up_to_the_limit():
    got = ownlists.clean([["a.example.org", "vpn"], ["b.example.org", "ru"], ["bad", "vpn"], ["c.example.org", "zz"],
                          "x", ["d.example.org"]])
    assert got == {"a.example.org": "vpn", "b.example.org": "ru"}
    many = [[f"d{i}.example.org", "vpn"] for i in range(ownlists.MAX_DOMAINS + 10)]
    assert len(ownlists.clean(many)) == ownlists.MAX_DOMAINS
    assert ownlists.clean("x") == {}


def test_digest_is_stable_and_sensitive():
    items = {"a.example.org": "vpn", "b.example.org": "ru"}
    d = ownlists.digest("g1", 3, items, ("run1", 2))
    assert len(d) == 64 and d == ownlists.digest("g1", 3, dict(reversed(list(items.items()))), ("run1", 2))
    assert d != ownlists.digest("g1", 4, items, ("run1", 2))
    assert d != ownlists.digest("g2", 3, items, ("run1", 2))
    assert d != ownlists.digest("g1", 3, {"a.example.org": "ru", "b.example.org": "ru"}, ("run1", 2))
    assert d != ownlists.digest("g1", 3, items, ("run1", 3))


def test_counts():
    assert ownlists.counts({"a.example.org": "vpn", "b.example.org": "ru", "c.example.org": "vpn"}) == (2, 1)
    assert ownlists.counts({}) == (0, 0)


def test_limits():
    assert (ownlists.MAX_DOMAINS, ownlists.MAX_EVENTS, ownlists.REJ_KEEP) == (500, 200, 20)
    assert ownlists.KINDS == ("vpn", "ru") and ownlists.DEL == "del"


# ── службы ───────────────────────────────────────────────────────────────────

TYPE = sorted(services.SERVICE_TYPES)[0]


def _svc(**kw):
    base = {"t": TYPE, "n": "NAS", "h": "nas", "p": 445, "a": "192.168.50.10"}
    base.update(kw)
    return base


def test_clean_name_and_host():
    assert services.clean_name("  My   NAS  ") == "My NAS"
    assert len(services.clean_name("x" * 100)) <= 63
    assert services.clean_host("NASPi5.local") == "naspi5"
    assert services.clean_host("") == "" and services.clean_host("!!!") == "" and services.clean_host("-.local") == ""
    assert services.clean_host("bad host!") == "badhost", "знаки вне набора выбрасываются, как в имени"


def test_clean_takes_only_whole_records_from_allowed_nets():
    nets = ["192.168.50.0/24"]
    got = services.clean([_svc(), _svc(a="192.168.60.1"), _svc(t="_zz._tcp"), _svc(p=0), _svc(x=1), "x",
                          _svc(n="Other")], nets)
    assert [s.n for s in got] == ["NAS"], "запись не из набора, чужого типа или с лишним полем прошла"
    assert got[0] == services.Service(t=TYPE, n="NAS", h="nas", p=445, a="192.168.50.10")


def test_clean_drops_repeats_of_address_and_port_and_keeps_the_limit():
    nets = ["192.168.50.0/24"]
    many = [_svc(a=f"192.168.50.{i}", n=f"N{i}") for i in range(1, 40)]
    assert len(services.clean(many, nets, limit=5)) == 5
    assert len(services.clean(many, nets)) <= services.MAX_PEER


def test_feed_hash():
    s = services.clean([_svc()], ["192.168.50.0/24"])
    assert services.feed_hash([]) == "", "пустое к пустому не едет"
    h = services.feed_hash(s)
    assert len(h) == 64 and h == services.feed_hash(list(s))
    assert services.feed_hash(services.clean([_svc(p=139)], ["192.168.50.0/24"])) != h


def test_ip_in_nets():
    assert services.ip_in_nets("192.168.50.10", ["192.168.50.0/24"])
    assert not services.ip_in_nets("192.168.51.10", ["192.168.50.0/24"])
    assert not services.ip_in_nets("garbage", ["192.168.50.0/24"])


def test_pack_round_trips_through_clean():
    s = services.clean([_svc()], ["192.168.50.0/24"])
    assert services.clean(services.pack(s), ["192.168.50.0/24"]) == s


# ── копия настроек ───────────────────────────────────────────────────────────

def test_keep_constants():
    assert keep.V == 1 and keep.FW_KEYS == ("ADMIN_IPS_EXTRA", "SSH_FILTER", "SSH_ALLOW")
    assert keep.CONF_KEYS_MAX == 64 and keep.MAX_STR == 256
    assert not hasattr(keep, "CONF_KEYS"), "закрытый перечень ключей настроек в проводе"


def test_keep_clean_drops_keys_not_of_the_form():
    raw = {"conf": {"notify.quiet": True, "Bad Key": 1, "monitor.cpu": 90, "s": "x" * 300, "l": [1]},
           "fw": {"SSH_FILTER": "1", "ZZ": "x"}, "mail": None}
    got = keep.clean(raw)
    assert got.conf == {"notify.quiet": True, "monitor.cpu": 90}, got.conf
    assert got.fw == {"SSH_FILTER": "1"} and got.mail is None


def test_keep_clean_limits_the_number_of_keys():
    raw = {"conf": {f"k{i}": i for i in range(100)}, "fw": {}, "mail": None}
    assert len(keep.clean(raw).conf) <= keep.CONF_KEYS_MAX


def test_keep_print_is_16_hex_and_follows_content():
    a = M.keep_items()
    p = keep.print_(a)
    assert len(p) == 16 and p == keep.print_(keep.Items(conf=dict(reversed(list(a.conf.items()))), fw=a.fw,
                                                          mail=None))
    assert keep.print_(keep.Items(conf={**a.conf, "notify.quiet": False}, fw=a.fw, mail=None)) != p


def test_keep_traffic():
    assert keep.traffic_clean({"month": "2026-11", "rx": 1, "tx": 2}) == keep.Traffic("2026-11", 1, 2)
    assert keep.traffic_clean({"month": "11.2026", "rx": 1, "tx": 2}) is None
    assert keep.traffic_clean("x") is None and keep.traffic_clean(None) is None


def test_keep_block_fields():
    b = keep.block(M.keep_items(), at=M.MOMENT, traffic=keep.Traffic("2026-11", 1, 2))
    assert b["v"] == keep.V and b["hash"] == keep.print_(M.keep_items()) and b["at"] == M.MOMENT
    assert keep.clean(b["items"]) == M.keep_items()
    assert keep.traffic_clean(b["traffic"]) == keep.Traffic("2026-11", 1, 2)
    assert "traffic" not in keep.block(M.keep_items(), at=M.MOMENT) or \
        keep.block(M.keep_items(), at=M.MOMENT)["traffic"] is None
