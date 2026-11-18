"""Модель кворума (`agent/quorum/model.py`): порог и большинство, состав, причины выключения кодом, связка цифр
времени, правило зондов, объявления настроек.

Цена ошибки: порог не от того ансамбля — переезд без большинства или ни одного переезда при нём; чётный ансамбль
без ничьей — линия молча стоит; причина «выключен» текстом — каждая сторона показывает чужие слова; связка
цифр, пропустившая «лидер останавливается позже, чем кандидат начинает», — два писателя одной линии; пир-зонд,
принятый за устройство, — карантин с тревогой; устройство, принятое за зонд, — сверка его не видит.
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import DEFAULT_PORT


# ── порог ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("v,t", [(1, 1), (2, 2), (3, 2), (4, 3), (5, 3), (6, 4), (7, 4)])
def test_threshold_is_a_strict_majority(v, t):
    assert qm.threshold(v) == t == v // 2 + 1
    assert qm.majority(t, v) and not qm.majority(t - 1, v)


@pytest.mark.parametrize("v", range(1, 8))
def test_majority_and_half_or_more_by_definition(v):
    """«Нет» кандидата — строго больше половины; «да» лидера — не меньше половины; при чётном v ровно половина —
    лидер держится, кандидат не забирает (ничья)."""
    for k in range(0, v + 1):
        assert qm.majority(k, v) is (2 * k > v), (k, v)
        assert qm.half_or_more(k, v) is (2 * k >= v), (k, v)
        if v % 2 == 0 and k == v // 2:
            assert qm.half_or_more(k, v) and not qm.majority(k, v), "чётный ансамбль: половина — ничья"
        assert not (qm.majority(k, v) and not qm.half_or_more(k, v))


@pytest.mark.parametrize("v", range(2, 8))
def test_leader_and_candidate_never_both_win(v):
    """«Да» лидера (≥ v/2) и «нет» кандидата (> v/2) при одном ансамбле не сходятся никогда: k «да» и v − k «нет»."""
    for yes in range(0, v + 1):
        no = v - yes
        assert not (qm.half_or_more(yes, v) and qm.majority(no, v)), (yes, no, v)


# ── состав ───────────────────────────────────────────────────────────────────

def _m(l, g, nodes):
    return qm.Members(MembersForm(l=l, g=g, members=tuple(nodes)))


@pytest.mark.parametrize("n", range(2, 8))
def test_voters_v_and_t_for_ensembles_of_2_to_7(n):
    """n узлов (два сервера и n − 2 шлюза): лидер не голосует, v = n − 1, t = ⌊v/2⌋ + 1."""
    nodes = ["a", "b"] + [f"a{i}" for i in range(1, n - 1)]
    m = _m("a", 1, nodes)
    assert m.gateways == tuple(nodes[2:])
    assert m.voters("a") == tuple(nodes[1:]), "голосующие о лидере «a» — все, кроме него"
    assert m.voters("b") == ("a",) + tuple(nodes[2:]), "в отъезде лидер — «b», голосует «a»"
    assert m.v("a") == n - 1 and m.t("a") == (n - 1) // 2 + 1
    assert m.enabled is (m.v("a") >= 2)


def test_a_leader_outside_the_members_is_a_value_error():
    with pytest.raises(ValueError):
        _m("a", 1, ["a", "b", "a1"]).voters("a3")


def test_two_servers_without_gateways_are_v_1_without_decisions_not_off():
    m = _m("a", 1, ["a", "b"])
    assert not m.enabled and m.v("a") == 1
    assert qm.off_reasons(m, acked=True) == (), "без шлюзов — признак v < 2, а не причина «выключен»"


# ── причины выключения ───────────────────────────────────────────────────────

def test_off_codes():
    assert set(typing.get_args(qm.OffCode)) == {"no_gateways", "not_acked", "keys", "timing", "overlap", "slot",
                                                "release"}


def test_off_reasons_empty_when_everything_holds():
    assert qm.off_reasons(_m("a", 1, ["a", "b", "a1"]), acked=True) == ()


def test_off_reasons_without_members_is_no_gateways():
    assert qm.off_reasons(None, acked=True) == (qm.Off("no_gateways"),)


def test_off_reasons_names_every_problem():
    fault = qm.TimingFault(rule="up", key="up_seconds", have=50, need=80)
    got = qm.off_reasons(_m("a", 1, ["a", "b", "a1"]), acked=False, timing=fault, overlaps=("10.0.0.0/8",),
                         big_slots=(60,), keys_ok=False, line_differs=True)
    assert got == (qm.Off("not_acked"), qm.Off("keys"), qm.Off("timing", rule="up"),
                   qm.Off("overlap", net="10.0.0.0/8"), qm.Off("slot", slot=60), qm.Off("release")), got


def test_off_reasons_order_is_the_42_order_with_release_last():
    got = qm.off_reasons(None, acked=False, overlaps=("10.0.0.0/8", "172.16.0.0/12"), big_slots=(60, 61),
                         line_differs=True)
    assert got == (qm.Off("no_gateways"), qm.Off("not_acked"), qm.Off("overlap", net="10.0.0.0/8"),
                   qm.Off("overlap", net="172.16.0.0/12"), qm.Off("slot", slot=60), qm.Off("slot", slot=61),
                   qm.Off("release")), got


def test_line_differs_alone_turns_the_quorum_off_with_release():
    """Сессия пары закрыта словом `need_release`: кворум обеих линий выключен этой причиной."""
    assert qm.off_reasons(_m("a", 1, ["a", "b", "a1"]), acked=True, line_differs=True) == (qm.Off("release"),)
    assert qm.Off("release").wire() == "release"


@pytest.mark.parametrize("off,wire", [(qm.Off("not_acked"), "not_acked"), (qm.Off("keys"), "keys"),
                                      (qm.Off("timing", rule="up"), "timing:up"),
                                      (qm.Off("timing", rule="below_tick"), "timing:below_tick"),
                                      (qm.Off("overlap", net="10.0.0.0/8"), "overlap:10.0.0.0/8"),
                                      (qm.Off("slot", slot=60), "slot:60"), (qm.Off("release"), "release"),
                                      (qm.Off("no_gateways"), "no_gateways")])
def test_off_wire_and_parse(off, wire):
    assert off.wire() == wire
    assert qm.Off.parse(wire) == off
    assert len(wire) <= 40, "причина не помещается в поле st.quo.why"


@pytest.mark.parametrize("word", ["", "zz", "timing:", "timing:zz", "slot:x", "overlap:garbage", "release:1",
                                  "peer_old", "overlap:", "overlap:10.0.0.1/8", "overlap:fd00::/8", "keys:1"])
def test_off_parse_of_garbage_is_none(word):
    assert qm.Off.parse(word) is None


# ── связка цифр ──────────────────────────────────────────────────────────────

def test_default_timing_holds_and_derived_values():
    t = qm.Timing()
    assert t.fault() is None, t.fault()
    assert t.fresh_s == 21 and t.start_quiet_s == 300 and t.down_rf_s == 820
    assert t.port == DEFAULT_PORT and t.tick_s == 5


@pytest.mark.parametrize("change,rule", [
    (dict(up_s=79), "up"), (dict(yes_window_s=35), "yes_window"), (dict(rf_block_s=100), "rf_block"),
    (dict(no_s=29), "no"),
    (dict(tie_s=100), "tie"), (dict(probe_s=4), "probe_port"), (dict(port=0), "probe_port"),
    (dict(port=65536), "probe_port"), (dict(grace_s=23), "grace"), (dict(pledge_s=59), "pledge"),
    (dict(unfence_s=4), "below_tick"), (dict(ask_repeat_s=4), "below_tick"), (dict(pause_s=4), "below_tick"),
    (dict(tie_clear_s=4), "below_tick")])
def test_each_of_the_ten_rules_is_named(change, rule):
    f = dataclasses.replace(qm.Timing(), **change).fault()
    assert f is not None and f.rule == rule, (change, f)
    assert isinstance(f.have, int) and isinstance(f.need, int)


@pytest.mark.parametrize("change", [dict(up_s=80), dict(yes_window_s=36), dict(no_s=30), dict(tie_s=101),
                                    dict(probe_s=5, yes_window_s=40, no_s=45), dict(grace_s=24), dict(pledge_s=60),
                                    dict(unfence_s=5, ask_repeat_s=5, pause_s=5, tie_clear_s=5)])
def test_boundaries_that_still_hold(change):
    assert dataclasses.replace(qm.Timing(), **change).fault() is None, change


def test_fault_names_the_setting_key_and_the_need():
    """`key` — имя цифры формы провода (`TimingDigits`), оно же последняя часть ключа настройки."""
    f = dataclasses.replace(qm.Timing(), up_s=50).fault()
    assert f is not None and f.rule == "up" and f.have == 50 and f.need == 80
    assert f.key == "up_seconds"
    assert any(s.key.endswith("." + f.key) for s in qm.SETTINGS)


@pytest.mark.parametrize("change", [dict(up_s=79), dict(yes_window_s=35), dict(rf_block_s=100), dict(no_s=29),
                                    dict(tie_s=100), dict(probe_s=4), dict(grace_s=23), dict(pledge_s=59),
                                    dict(unfence_s=4), dict(ask_repeat_s=4), dict(pause_s=4), dict(tie_clear_s=4)])
def test_every_fault_key_is_a_digit_name(change):
    f = dataclasses.replace(qm.Timing(), **change).fault()
    digits = {fl.name for fl in dataclasses.fields(TimingDigits)}
    assert f is not None and f.key in digits, f
    assert dataclasses.replace(qm.Timing(), port=0).fault().key == "port"


TD = TimingDigits(probe_seconds=20, no_seconds=50, yes_window_seconds=50, down_seconds=25, up_seconds=120,
                  unfence_seconds=35, ask_repeat_seconds=40, grace_seconds=130, pause_seconds=200,
                  tie_clear_seconds=70, pledge_minutes=5, tie_minutes=4, rf_block_minutes=20)


def test_timing_of_digits_and_back():
    t = qm.Timing.of(TD, port=9000)
    assert (t.probe_s, t.no_s, t.yes_window_s, t.down_s, t.up_s, t.unfence_s, t.ask_repeat_s, t.grace_s,
            t.pause_s, t.tie_clear_s) == (20, 50, 50, 25, 120, 35, 40, 130, 200, 70)
    assert (t.pledge_s, t.tie_s, t.rf_block_s) == (300, 240, 1200), "минуты цифр — секунды машин"
    assert t.port == 9000
    assert t.digits() == TD


def test_timing_of_none_is_defaults():
    assert qm.Timing.of(None) == qm.Timing()


def test_defaults_digits_are_the_settings_defaults():
    d = qm.Timing().digits()
    by_key = {s.key: s.default for s in qm.SETTINGS}
    assert by_key["reserve.quorum.probe_seconds"] == d.probe_seconds
    assert by_key["reserve.quorum.pledge_minutes"] == d.pledge_minutes
    assert by_key["reserve.rf_block_minutes"] == d.rf_block_minutes
    assert by_key["reserve.quorum.port"] == DEFAULT_PORT


def test_settings_are_declared_with_limits_in_the_reserve_file():
    keys = [s.key for s in qm.SETTINGS]
    assert len(keys) == len(set(keys)) == 14
    assert all(s.file == "agent/reserve.yaml" for s in qm.SETTINGS)
    assert all(s.key.startswith("reserve.") for s in qm.SETTINGS)


# ── правило зондов ───────────────────────────────────────────────────────────

IF = ("10.8.0.1/24", "169.254.88.1/26")


def test_user_subnet_is_the_first_address_outside_the_block():
    assert qm.user_subnet(IF) == "10.8.0.0/24"
    assert qm.user_subnet(("169.254.88.1/26", "10.8.0.1/24")) == "10.8.0.0/24"
    assert qm.user_subnet(("169.254.88.1/26",)) is None
    assert qm.user_subnet(()) is None


def test_probe_rule_on_unless_the_user_subnet_overlaps_the_block():
    assert qm.probe_rule_on(IF)
    assert not qm.probe_rule_on(("169.254.0.1/16", "169.254.88.1/26")), "подсеть пользователей пересекает блок"


@pytest.mark.parametrize("allowed,want", [(["169.254.88.5/32"], True), (["169.254.88.5/32", "169.254.88.6/32"], True),
                                          (["169.254.88.5/32", "10.8.0.5/32"], False), (["10.8.0.5/32"], False),
                                          (["0.0.0.0/0"], False), ([], False)])
def test_is_probe_peer(allowed, want):
    assert qm.is_probe_peer(IF, allowed) is want


def test_is_probe_peer_is_off_when_the_rule_is_off():
    """Подсеть пользователей пересекает блок — устройства там настоящие: зондов нет."""
    assert not qm.is_probe_peer(("169.254.0.1/16", "169.254.88.1/26"), ["169.254.88.5/32"])


# ── решения машин — типы ─────────────────────────────────────────────────────

def test_steps_are_types_not_strings():
    assert set(typing.get_args(qm.LeaderStep)) == {"hold", "fence", "unfence"}
    assert set(typing.get_args(qm.ProbeVerdict)) == {"count", "adopt", "ignore"}
    assert qm.Tie() == qm.Tie(over=False) and qm.Tie(over=True) != qm.Tie()
    assert qm.Ask(nodes=("a2",)) == qm.Ask(("a2",))
