"""Новая форма канала ВПС ↔ шлюз (`id1`) и описатель идентичности на проводе.

Цена ошибки: описатель с лишним полем или чужим поставщиком, принятый как есть, —
взломанная сторона прописывает администратору то, чего договор не знает; отпечаток,
зависящий от имени или порядка, — вопрос человеку на шлюзе при каждой смене имени в
Telegram; сервер, объявивший `id1` шлюзу прежнего выпуска, — первое сообщение, которое
тот не разберёт; раздел бота с мусором, принятый за «без бота», — шлюз молча
остаётся без панели.
"""
from __future__ import annotations

import pytest

from awgbot.common import idwire
from awgbot.common.gwchan import id1
from awgbot.common.gwchan.gwcfg import check as cfg_check
from awgbot.common.gwchan.gwcfg.doc import SECTIONS, CfgError

pytestmark = pytest.mark.unit

TOKEN = "123456:DUMMY_DUMMY_DUMMY_DUMMY"
TOKEN2 = "654321:DUMMY_OTHER_DUMMY_OTHER"


def tg(subject: str, handle: str | None = None) -> dict:
    return {"p": "telegram", "s": subject} if handle is None else {"p": "telegram", "s": subject, "h": handle}


# ── описатель ────────────────────────────────────────────────────────────────

def test_a_descriptor_keeps_its_entries_and_their_order():
    raw = [tg("500", "anna"), tg("42")]
    assert idwire.check_descriptor(raw) == raw
    assert idwire.subjects(idwire.check_descriptor(raw)) == ["500", "42"]
    assert idwire.check_descriptor([]) == []


@pytest.mark.parametrize("raw, why", [
    ({"p": "telegram", "s": "1"}, "not_list"),
    ([tg(str(n)) for n in range(1, idwire.MAX + 2)], "too_many"),
    (["500"], "not_dict"),
    ([{"p": "telegram", "s": "500", "role": "admin"}], "extra_key"),
    ([{"p": "cli", "s": "root"}], "provider"),
    ([{"p": "apikey", "s": "500"}], "provider"),
    ([{"s": "500"}], "provider"),
    ([{"p": "telegram", "s": 500}], "subject"),
    ([{"p": "telegram", "s": "0500"}], "subject"),
    ([{"p": "telegram", "s": "-5"}], "subject"),
    ([{"p": "telegram", "s": "5 "}], "subject"),
    ([{"p": "telegram", "s": "5\n"}], "subject"),
    ([{"p": "telegram"}], "subject"),
    ([tg("500", "an na")], "handle"),
    ([tg("500", "")], "handle"),
    ([tg("500", "a" * 33)], "handle"),
    ([{"p": "telegram", "s": "500", "h": 7}], "handle"),
    ([tg("500"), tg("500", "anna")], "duplicate"),
])
def test_a_descriptor_out_of_form_is_refused_whole(raw, why):
    with pytest.raises(idwire.IdWireError) as e:
        idwire.check_descriptor(raw)
    assert str(e.value) == why


def test_the_print_is_over_the_numbers_only():
    base = idwire.descriptor_print(idwire.check_descriptor([tg("500", "anna"), tg("42")]))
    assert len(base) == idwire.PRINT_LEN and base == base.lower()
    assert idwire.descriptor_print(idwire.check_descriptor([tg("42"), tg("500", "renamed")])) == base
    assert idwire.descriptor_print(idwire.check_descriptor([tg("500")])) != base
    assert idwire.descriptor_print([]) != base
    assert idwire.descriptor_print(idwire.check_descriptor([tg("5"), tg("0042"[2:])])) \
        != idwire.descriptor_print(idwire.check_descriptor([tg("54"), tg("2")])), "номера не склеиваются"


# ── возможность ──────────────────────────────────────────────────────────────

def test_the_prior_lists_are_the_lists_of_the_code_without_the_new_capability():
    """Прежняя форма заморожена: пока код объявляет прежние перечни, они равны ей;
    когда начнёт объявлять `id1` — равны ей без `id1` и в том же порядке."""
    from awgbot.domain.gateway.cfg import decide
    from awgbot.runtime.linkclient import common as client
    from awgbot.runtime.linkserver import common as server
    assert tuple(c for c in client.CAPS if c != id1.CAP) == id1.CAPS_PRIOR
    assert tuple(c for c in server.SERVER_CAPS if c != id1.CAP) == id1.SERVER_CAPS_PRIOR
    assert SECTIONS == id1.SECTIONS_PRIOR
    assert tuple(decide.QUESTION_SECTIONS) == id1.QUESTION_SECTIONS_PRIOR


def test_the_gateway_always_names_the_capability_and_the_server_only_in_answer():
    assert id1.gateway_caps() == id1.CAPS_PRIOR + ("id1",)
    assert id1.server_caps(id1.gateway_caps()) == id1.SERVER_CAPS_PRIOR + ("id1",)
    assert id1.server_caps(id1.CAPS_PRIOR) == id1.SERVER_CAPS_PRIOR, "шлюзу прежнего выпуска — прежний перечень"
    assert id1.server_caps(()) == id1.SERVER_CAPS_PRIOR
    assert id1.spoken(id1.gateway_caps(), id1.server_caps(id1.gateway_caps()))
    assert not id1.spoken(id1.gateway_caps(), id1.SERVER_CAPS_PRIOR)
    assert not id1.spoken(id1.CAPS_PRIOR, id1.server_caps(id1.CAPS_PRIOR))


def test_the_new_sections_swap_the_token_for_the_bot_and_add_the_administrator():
    assert set(id1.SECTIONS) - set(id1.SECTIONS_PRIOR) == {"admin", "bot"}
    assert set(id1.SECTIONS_PRIOR) - set(id1.SECTIONS) == {"token"}
    assert id1.SECTIONS.index("admin") < id1.SECTIONS.index("bot"), "бот поднимается при уже принятых привязках"
    assert id1.QUESTION_SECTIONS[:2] == ("uplink", "admin")
    assert set(id1.QUESTION_SECTIONS) - set(id1.QUESTION_SECTIONS_PRIOR) == {"admin"}


# ── раздел bot ───────────────────────────────────────────────────────────────

def test_the_bot_section_is_a_token_or_no_bot():
    assert id1.check_bot({"p": "telegram", "token": TOKEN}) == {"p": "telegram", "token": TOKEN}
    assert id1.check_bot({"p": ""}) == {"p": ""}


@pytest.mark.parametrize("raw", [
    None, "telegram", [], {}, {"p": "telegram"}, {"p": "telegram", "token": "мусор"}, {"p": "telegram", "token": 5},
    {"p": "", "token": TOKEN}, {"p": "telegram", "token": TOKEN, "handle": "x"}, {"p": "cli", "token": TOKEN},
    {"p": None}, {"token": TOKEN}, {"p": "telegram", "token": TOKEN + "\n"},
])
def test_a_bot_section_out_of_form_is_refused(raw):
    with pytest.raises(CfgError):
        id1.check_bot(raw)


def test_the_token_of_the_prior_form_is_taken_as_the_bot_section():
    prior = cfg_check.check_token({"value": TOKEN})
    assert id1.bot_from_token(prior) == {"p": "telegram", "token": TOKEN}
    with pytest.raises(CfgError):
        id1.bot_from_token({"value": "мусор"})
    with pytest.raises(CfgError):
        id1.bot_from_token(TOKEN)


def test_the_bot_print_tells_tokens_apart_and_no_bot_from_any_token():
    a, b, off = (id1.bot_print(id1.check_bot(x)) for x in ({"p": "telegram", "token": TOKEN},
                                                         {"p": "telegram", "token": TOKEN2}, {"p": ""}))
    assert len({a, b, off}) == 3
    assert id1.bot_print(id1.check_bot({"p": "telegram", "token": TOKEN})) == a


# ── раздел admin ─────────────────────────────────────────────────────────────

def test_the_admin_section_is_a_descriptor_and_its_print_ignores_names():
    one = id1.check_admin([tg("500", "anna")])
    assert one == [tg("500", "anna")]
    assert id1.admin_print(one) == id1.admin_print(id1.check_admin([tg("500", "other")]))
    assert id1.admin_print(one) != id1.admin_print(id1.check_admin([tg("500"), tg("42")]))
    assert id1.admin_print(one) != id1.admin_print(id1.check_admin([]))
    with pytest.raises(CfgError):
        id1.check_admin([{"p": "cli", "s": "root"}])


# ── адаптеры и ответ сопряжения ──────────────────────────────────────────────

def test_adapters_are_a_short_list_of_named_bots():
    one = {"p": "telegram", "handle": "gw1_bot", "name": "Шлюз 1"}
    assert id1.check_adapters([one]) == [one]
    assert id1.check_adapters([]) == []
    assert id1.check_adapters([{"p": "telegram", "handle": "", "name": ""}]) == [{"p": "telegram", "handle": "",
                                                                             "name": ""}]


@pytest.mark.parametrize("raw", [
    None, {"p": "telegram"}, ["gw1_bot"], [{"p": "telegram", "handle": "gw1_bot"}],
    [{"p": "telegram", "handle": "gw 1", "name": "x"}], [{"p": "telegram", "handle": "gw1_bot", "name": "я" * 65}],
    [{"p": "mail", "handle": "gw1_bot", "name": "x"}], [{"p": "telegram", "handle": "gw1_bot", "name": "x", "id": 1}],
    [{"p": "telegram", "handle": "b", "name": "x"}] * (id1.ADAPTERS_MAX + 1),
])
def test_adapters_out_of_form_are_refused(raw):
    with pytest.raises(CfgError):
        id1.check_adapters(raw)


def _box(**over) -> dict:
    box = {"admin": [tg("500", "anna")], "server_adapters": [{"p": "telegram", "handle": "srv_bot", "name": "Сервер"}],
           "slot": 1, "name": "alpha"}
    box.update(over)
    return box


def test_the_join_answer_carries_the_administrator_the_adapters_the_slot_and_the_name():
    assert id1.check_join_box(_box()) == _box()
    assert id1.check_join_box(_box(admin=[], server_adapters=[]))["admin"] == []
    for name in ("", "Шлюз 1 (дача)", "a" * 64):
        assert id1.check_join_box(_box(name=name))["name"] == name, "имя слота — как его назвал администратор"


@pytest.mark.parametrize("box", [
    None, {}, {k: v for k, v in _box().items() if k != "admin"}, {**_box(), "admin_id": 500},
    _box(slot=0), _box(slot=True), _box(slot="1"), _box(name=None), _box(name="a\nb"), _box(name="a" * 65),
    _box(admin=[{"p": "cli", "s": "root"}]), _box(admin=None), _box(server_adapters=None),
    _box(server_adapters=[{"p": "telegram", "handle": "x"}]),
])
def test_a_join_answer_out_of_form_is_refused(box):
    with pytest.raises(CfgError):
        id1.check_join_box(box)


# ── договор модуля шлюза ─────────────────────────────────────────────────────

def test_the_gateway_operations_go_over_the_wire_and_are_answered_on_the_gateway_only():
    """Вопросы и ответы — чату бота шлюза и терминалу шлюза; ключом API ответа нет."""
    import importlib

    from awgbot.agent.access.policy import POLICY
    from awgbot.proto.codec import MethodCodec
    from awgbot.proto.ops import ops_of
    ops = ops_of(importlib.import_module("awgbot.agent.gw.api").Api, "gw")
    assert sorted(ops) == ["admin_mark", "answer", "channel", "health", "lan", "lan_domains", "link", "own",
                           "own_sync", "question_drop_stale", "questions", "repair",
                           "restart_awg", "router", "ssh_allow", "ssh_allow_add",
                           "ssh_allow_remove", "ssh_filter_put", "ssh_port_busy", "ssh_port_change", "ssh_screen",
                           "status", "upd_panel"]
    for name, fn in ops.items():
        MethodCodec(fn, owner="gw")
        rule = POLICY[f"gw.{name}"]
        assert rule.roles == frozenset({"admin"}) and rule.via == frozenset({"telegram", "cli"}), name


def test_the_answer_names_the_server_value_it_answers():
    import inspect

    from awgbot.agent.gw.api import Api
    assert list(inspect.signature(Api.answer).parameters)[1:] == ["section", "server_print", "accept"]
