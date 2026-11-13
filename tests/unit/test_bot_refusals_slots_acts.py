"""Слова отказов действий слотов, открытых экранам (bot/texts/refusals/slots.py), — те же, что говорил
прежний слой.

- причина каждой не взятой подсети по коду и полям — те же слова, что строит тело агента для
  прежнего слоя (все коды договора; пересечение адресов в туннеле — во всех трёх видах);
- отказ «ни одной годной» — «не принято: …» из первых отказов, как прежде (запись длиннее 40 знаков
  обрезается так же);
- VPN-транзит и «убрать все при транзите» — прежние слова тела;
- смена ключей: «нужен шлюз новее» — свои слова, равные прежнему отказу стадии; прочие отказы
  стадии, перекладка трафика при снятии и отказ токена — слова из `data.detail` как есть;
- слота нет у новых действий — прежнее «такого шлюза нет».

Цена ошибки: администратор видит другую причину на том же отказе и не находит, что чинить.
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.acts import model as acts
from awgbot.agent.slots.mark import _lan
from awgbot.agent.slots.peers import ops as peers_ops
from awgbot.bot import texts
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import slots as words
from tests.slotslinkstand import Stand

pytestmark = pytest.mark.unit

_CASES = [
    _lan.Refusal("192.168.0.0/24", "many"),
    _lan.Refusal("foo", "format"),
    _lan.Refusal("fd00::/64", "ipv6"),
    _lan.Refusal("8.8.8.0/24", "public"),
    _lan.Refusal("10.0.0.0/8", "wide"),
    _lan.Refusal("192.168.1.7/32", "host"),
    _lan.Refusal("10.240.1.0/24", "reserved", other="10.240.0.0/12"),
    _lan.Refusal("192.168.1.128/25", "overlap"),
    _lan.Refusal("172.16.4.0/24", "twin", other="192.168.4.0/24", twin="10.241.4.0/24", other_twin="10.241.4.0/24"),
    _lan.Refusal("172.16.4.0/25", "twin", other="192.168.4.0/24", twin="10.241.4.0/25", other_twin="10.241.4.0/24"),
    _lan.Refusal("172.16.0.0/16", "twin", other="192.168.4.0/24", twin="10.241.0.0/16", other_twin="10.241.4.0/24"),
    _lan.Refusal("10.8.0.0/25", "users"),
    _lan.Refusal("10.99.99.0/30", "link"),
]


def _view(r: _lan.Refusal) -> acts.LanRefused:
    return acts.LanRefused(entry=r.raw, why=r.why, other=r.other, twin=r.twin,  # type: ignore[arg-type]
                           other_twin=r.other_twin)


@pytest.mark.parametrize("r", _CASES, ids=lambda r: f"{r.why}:{r.raw}")
def test_a_refused_subnet_is_said_as_the_body_says_it(r):
    assert words.lan_why(_view(r)) == _lan.reason(r)
    assert words.lan_why(dataclasses.asdict(_view(r))) == _lan.reason(r), "из данных отказа — те же слова"


def test_every_reason_code_of_the_contract_is_covered():
    assert {r.why for r in _CASES} == set(typing.get_args(acts.LanWhy))


def test_nothing_good_is_the_former_sentence():
    rejected = [_lan.Refusal("8.8.8.0/24" + "x" * 50, "public"), _CASES[1], _CASES[8]]
    data = {"why": "lan_refused", "refused": [{"entry": r.raw[:64], "why": r.why, "other": r.other, "twin": r.twin,
                                                "other_twin": r.other_twin} for r in rejected]}
    got = refusals.said("failed", data, "slots.lan_nets")
    assert got is not None and got.text == _lan.none_kept(rejected)


def test_transit_and_clearing_under_transit_are_the_former_words(tmp_path):
    for why, said in peers_ops._MODE_REFUSED.items():
        got = refusals.said("failed", {"why": why}, "slots.lan_mode")
        assert got is not None and got.text == said
    st = Stand(tmp_path / "w.db")
    try:
        st.slot(1, lan_subnets=["192.168.1.0/24"], lan_mode=1)
        with pytest.raises(ServiceError) as e:
            _lan.set_lan_subnets(st.mark, 1, "—")
        got = refusals.said("failed", {"why": "lan_needed"}, "slots.lan_nets")
        assert got is not None and got.text == str(e.value)
    finally:
        st.close()


def test_a_gateway_below_the_channel_version_is_the_former_stage_refusal(tmp_path):
    st = Stand(tmp_path / "r.db")
    try:
        st.slot(1)
        st.w.outdated.add(1)
        with pytest.raises(ServiceError) as e:
            st.rekey.stage(1)
        got = refusals.said("failed", {"why": "old_agent"}, "slots.rekey")
        assert got is not None and got.text == str(e.value) == words.OLD_AGENT
    finally:
        st.close()


@pytest.mark.parametrize("op, why", [("slots.rekey", "rekey_active"), ("slots.rekey", "fleet"),
                                     ("slots.rekey", "joining"), ("slots.rekey", "link"),
                                     ("slots.remove", "switch"), ("slots.bot_put", "bot")])
def test_script_and_token_refusals_say_the_detail_as_it_is(op, why):
    detail = "DUMMY: «причина» <как есть>"
    got = refusals.said("failed", {"why": why, "detail": detail}, op)
    assert got is not None and got.text == detail and not got.markup


@pytest.mark.parametrize("op", ["slots.lan_nets", "slots.lan_mode", "slots.ping", "slots.rekey", "slots.bot_put",
                                "slots.bot_off"])
def test_a_missing_slot_is_the_former_words_for_the_new_acts(op):
    got = refusals.said("failed", {"why": "no_slot"}, op)
    assert got is not None and got.text == texts.GATEWAY_GONE
