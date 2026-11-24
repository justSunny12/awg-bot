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

DIGITS = {fl.name for fl in dataclasses.fields(TimingDigits)}


def test_default_timing_holds_and_derived_values():
    t = qm.Timing()
    assert t.fault() is None, t.fault()
    assert (t.fresh_s, t.detect_s, t.no_s, t.hold_s, t.start_quiet_s) == (21, 11, 32, 65, 300)
    assert t.port == DEFAULT_PORT and t.tick_s == 5


def test_the_defaults_meet_the_rules_with_the_stated_margins():
    """Умолчания сходятся впритык: окно «да», годность голоса и обязательство — ровно, окно «нет» — с запасом 1 с."""
    t = qm.Timing()
    assert t.yes_window_s == t.fresh_s + t.reply_s + 3 == 27
    assert t.up_s - (t.yes_window_s + t.down_s + t.tick_s + 7) == 1
    assert t.vote_s == 2 * 6 + t.reply_s == 15
    assert t.pledge_s == t.vote_s + t.confirm_s + 5 == 30
    assert t.tie_s > t.up_s


# поле, наименьшее годное значение при прочих умолчаниях, правило, ключ
BOUNDS = [("up_s", 54, "up", "up_seconds"), ("yes_window_s", 27, "yes_window", "yes_window_seconds"),
          ("vote_s", 15, "vote", "vote_seconds"), ("pledge_s", 30, "pledge", "pledge_seconds"),
          ("tie_s", 56, "tie", "tie_seconds"), ("probe_s", 5, "probe_port", "probe_seconds"),
          ("port", 1, "probe_port", "port"), ("down_s", 5, "below_tick", "down_seconds"),
          ("unfence_s", 5, "below_tick", "unfence_seconds"), ("pause_s", 5, "below_tick", "pause_seconds"),
          ("tie_clear_s", 5, "below_tick", "tie_clear_seconds")]


@pytest.mark.parametrize("field,least,rule,key", BOUNDS, ids=[b[0] for b in BOUNDS])
def test_each_rule_at_its_boundary(field, least, rule, key):
    """Ровно — сходится; на единицу меньше — это правило, его ключ и наименьшее годное значение."""
    assert dataclasses.replace(qm.Timing(), **{field: least}).fault() is None, (field, least)
    f = dataclasses.replace(qm.Timing(), **{field: least - 1}).fault()
    assert f == qm.TimingFault(rule=rule, key=key, have=least - 1, need=least), f
    assert key in DIGITS or key == "port"
    assert any(s.key == "reserve.quorum." + key for s in qm.SETTINGS), "ключ отказа — не имя настройки"


def test_the_port_has_an_upper_bound_too():
    assert dataclasses.replace(qm.Timing(), port=65535).fault() is None
    assert dataclasses.replace(qm.Timing(), port=65536).fault() == qm.TimingFault("probe_port", "port", 65536, 65535)


def test_the_rules_follow_the_digits_they_are_built_from():
    """Окно «да» — от интервала пробы, окно «нет» — от окна «да» и срока лишения, годность голоса — от круга опроса,
    обязательство — от годности голоса."""
    wide = dataclasses.replace(qm.Timing(), probe_s=20, yes_window_s=34, up_s=61)
    assert wide.fault() is None, wide.fault()
    assert dataclasses.replace(wide, yes_window_s=33, up_s=60).fault() == \
        qm.TimingFault("yes_window", "yes_window_seconds", 33, 34)
    assert dataclasses.replace(wide, down_s=16).fault() == qm.TimingFault("up", "up_seconds", 61, 62)
    slow = dataclasses.replace(qm.Timing(), ask_repeat_s=5, vote_s=17, pledge_s=32)
    assert slow.fault() is None, slow.fault()
    assert dataclasses.replace(slow, vote_s=16).fault() == qm.TimingFault("vote", "vote_seconds", 16, 17)
    assert dataclasses.replace(slow, pledge_s=31).fault() == qm.TimingFault("pledge", "pledge_seconds", 31, 32)


def test_the_first_broken_rule_in_the_order_of_the_list_is_named():
    """Нарушено несколько правил — названо первое по порядку перечня (окно «нет» взято с запасом: его правило
    считается от окна «да», которое здесь тоже нарушено)."""
    breaks = [("up", dict(up_s=50)), ("yes_window", dict(yes_window_s=26)), ("vote", dict(vote_s=14)),
              ("pledge", dict(pledge_s=28)), ("tie", dict(tie_s=50)), ("probe_port", dict(port=0)),
              ("below_tick", dict(unfence_s=4))]
    for i, (rule, _) in enumerate(breaks):
        change = {k: v for _, c in breaks[i:] for k, v in c.items()}
        f = dataclasses.replace(qm.Timing(), **change).fault()
        assert f is not None and f.rule == rule, (rule, f)
    assert [r for r, _ in breaks] == list(typing.get_args(qm.TimingRule))


def test_the_fast_round_is_not_tied_to_the_tick():
    assert dataclasses.replace(qm.Timing(), ask_repeat_s=2).fault() is None


TD = TimingDigits(probe_seconds=20, yes_window_seconds=50, down_seconds=25, up_seconds=120, unfence_seconds=35,
                  ask_repeat_seconds=6, vote_seconds=21, pledge_seconds=40, pause_seconds=200, tie_seconds=240,
                  tie_clear_seconds=70)


def test_timing_of_digits_and_back():
    t = qm.Timing.of(TD, port=9000)
    assert (t.probe_s, t.yes_window_s, t.down_s, t.up_s, t.unfence_s, t.ask_repeat_s, t.vote_s, t.pledge_s,
            t.pause_s, t.tie_s, t.tie_clear_s) == (20, 50, 25, 120, 35, 6, 21, 40, 200, 240, 70)
    assert t.port == 9000 and t.fault() is None
    assert t.digits() == TD
    assert qm.Timing.of(qm.Timing().digits()) == qm.Timing()
    assert TimingDigits.from_dict(t.digits().to_dict()) == TD


def test_timing_of_none_is_defaults_and_a_digit_that_is_not_an_integer_is_its_default():
    assert qm.Timing.of(None) == qm.Timing()
    t = qm.Timing.of(dataclasses.replace(TD, vote_seconds=True, up_seconds="120"), port="x")  # type: ignore[arg-type]
    assert (t.vote_s, t.up_s, t.port, t.probe_s) == (15, 55, DEFAULT_PORT, 20)


@pytest.mark.parametrize("change", [dict(drop="vote_seconds"), dict(add=("no_seconds", 45)),
                                    dict(add=("pledge_minutes", 10)), dict(set=("tie_seconds", "90")),
                                    dict(set=("probe_seconds", True)), dict(empty=True)],
                         ids=["нет ключа", "лишний ключ", "прежний ключ", "строка", "булево", "пусто"])
def test_a_section_without_the_digits_is_not_a_timing(change):
    """Раздел без цифр или с чужим набором ключей — не цифры вовсе: умолчаний вместо цифр лидера нет."""
    d: dict[str, object] = dict(TD.to_dict())
    if "drop" in change:
        del d[change["drop"]]
    for pair in (change.get("add"), change.get("set")):
        if pair is not None:
            d[pair[0]] = pair[1]
    if change.get("empty"):
        d = {}
    assert TimingDigits.from_dict(d) is None


def test_defaults_digits_are_the_settings_defaults():
    d = qm.Timing().digits().to_dict()
    by_key = {s.key: s.default for s in qm.SETTINGS}
    assert {k: by_key["reserve.quorum." + k] for k in d} == d
    assert by_key["reserve.quorum.port"] == DEFAULT_PORT
    assert set(by_key) == {"reserve.quorum." + k for k in d} | {"reserve.quorum.port"}


def test_settings_are_declared_with_limits_in_the_reserve_file():
    keys = [s.key for s in qm.SETTINGS]
    assert len(keys) == len(set(keys)) == 12
    assert all(s.file == "agent/reserve.yaml" for s in qm.SETTINGS)
    assert all(s.limits.lo <= s.default <= s.limits.hi for s in qm.SETTINGS)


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
    assert qm.Ask(nodes=("a2",), n=7) == qm.Ask(("a2",), 7)
