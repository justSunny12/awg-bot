"""Раздел «РФ-доступ» над подставным агентом: чей профиль на экране у каждой роли, закрытый раздел без причины у
пользователя и гостя, отметки до «✅ Применить», переданное устройство у администратора, удаление по метке адреса,
очистка только из вопроса, ввод адресов — одно добавление и потерянный ответ без второго.

Цена ошибки: пользователь включает доступ на чужом профиле по пересланной кнопке; узнаёт, почему доступ отозван;
тумблер включает сразу, не дожидаясь «Применить»; кнопка удаления сносит соседний адрес после сдвига списка; старое
«🗑 Удалить все» очищает список без вопроса; повтор ввода после «нет ответа» добавляет адреса второй раз.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.keyboards.common import entry_tag
from awgbot.render.rfaccess import add as add_words
from awgbot.render.rfaccess import clear as clear_words
from awgbot.render.rfaccess import panel as panel_words
from awgbot.render.rfaccess import sites as sites_words
from awgbot.render.rfaccess.terms import NOT_ALLOWED_ADMIN, UNAVAILABLE
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.rfaccess._stand import (A, ADMIN, DOMAINS, GUEST, H, ME, OFF, P, USER, answers, dispatcher, edits,
                                        press, say, section)


def _subjects(fakes) -> list[int]:
    return [c["profile"] for c in fakes.rt.calls_of("subject")]


@pytest.mark.parametrize("who, ref, profile", [(USER, 99, P), (GUEST, 99, H), (ADMIN, 0, A), (ADMIN, P, P)],
                         ids=["user-own", "guest-holder", "admin-own", "admin-foreign"])
async def test_the_panel_is_of_the_profile_the_role_may_see(sockdir, who, ref, profile):
    async with entry(sockdir, who) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="panel", ref=ref))
        assert set(_subjects(fakes)) == {profile}, "номер в кнопке у пользователя и гостя не в счёт"
        assert len(edits(s)) == 1 and answers(s) == [(None, None)]


@pytest.mark.parametrize("who, said", [(USER, UNAVAILABLE), (GUEST, UNAVAILABLE), (ADMIN, NOT_ALLOWED_ADMIN)],
                         ids=["user", "guest", "admin"])
async def test_a_closed_section_says_no_reason_but_to_the_admin(sockdir, who, said):
    async with entry(sockdir, who) as s:
        await section(s, subject=OFF)
        dp = dispatcher(s)
        for action in ("panel", "sites", "all", "apply", "add", "clear"):
            await press(s, dp, RoutingCB(action=action, ref=P))
        assert edits(s) == []
        assert answers(s) == [(toast_cap(said), True)] * 6


async def test_a_mark_changes_nothing_until_apply_and_apply_writes_only_the_difference(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="panel", ref=P))
        await press(s, dp, RoutingCB(action="dev", ref=21))
        await press(s, dp, RoutingCB(action="dev", ref=22))
        await press(s, dp, RoutingCB(action="dev", ref=22))
        assert fakes.rt.calls_of("subject_put") == []
        await press(s, dp, RoutingCB(action="apply", ref=P))
        put = fakes.rt.calls_of("subject_put")
        assert [(c["profile"], [(d.device, d.on) for d in c["changes"]]) for c in put] == [(P, [(21, False)])]
        assert [a for op, a in s.agent.actors if op == "routing.subject_put"] == [ME]
        assert answers(s)[-1] == (toast_cap(panel_words.applied([("iPhone", False)])), False)


async def test_apply_from_an_old_message_without_marks_is_stale(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="apply", ref=P))
        assert fakes.rt.calls_of("subject_put") == []
        assert answers(s) == [(toast_cap(Toast.stale), True)]


async def test_the_admin_does_not_mark_a_device_its_holder_manages(sockdir):
    async with entry(sockdir, ADMIN) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="dev", ref=31))
        assert answers(s) == [(toast_cap(Toast.held_by_other), True)] and fakes.rt.calls_of("subject") == []


async def test_a_foreign_device_in_the_users_button_is_refused_without_reason(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        await press(s, dispatcher(s), RoutingCB(action="dev", ref=31))
        assert answers(s) == [(toast_cap(UNAVAILABLE), True)] and edits(s) == []


async def test_all_devices_on_an_empty_subject_says_there_are_none(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s, subject=OFF.__class__(profile=P, state="up", devices=[], lent=[], on=0, total=0))
        await press(s, dispatcher(s), RoutingCB(action="all", ref=P))
        assert answers(s) == [(toast_cap(Toast.no_devices_yet), True)]


@pytest.mark.parametrize("idx, tag", [(5, entry_tag("sber.ru")), (0, entry_tag("ozon.ru"))], ids=["past-end", "tag"])
async def test_a_removal_from_a_shifted_list_removes_nothing(sockdir, idx, tag):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="del", ref=P, idx=idx, tag=tag))
        assert fakes.rt.calls_of("domain_remove") == []
        assert answers(s) == [(toast_cap(Toast.list_changed), True)] and len(edits(s)) == 1


async def test_a_removal_takes_the_address_the_button_names(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="del", ref=P, idx=1, tag=entry_tag(DOMAINS[1])))
        assert [(c["profile"], c["domain"]) for c in fakes.rt.calls_of("domain_remove")] == [(P, "ozon.ru")]
        assert answers(s) == [(toast_cap(sites_words.removed("ozon.ru")), False)]


async def test_clearing_happens_only_from_the_open_question_and_once(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        assert fakes.rt.calls_of("domains_clear") == [], "старое «Удалить все» без вопроса не очищает"
        await press(s, dp, RoutingCB(action="clear", ref=P))
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        assert [c["profile"] for c in fakes.rt.calls_of("domains_clear")] == [P]
        assert (toast_cap(clear_words.cleared(3)), False) in answers(s)


async def test_two_inputs_add_once_and_long_entries_stay_with_the_bot(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        await say(s, dp, "sber.ru\nozon.ru " + "a" * 300)
        await say(s, dp, "sber.ru")
        assert [c["entries"] for c in fakes.rt.calls_of("domains_add")] == [["sber.ru", "ozon.ru"]]


async def test_a_lost_answer_of_the_addition_closes_the_input(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.rt.reset("domains_add").refuse("domains_add", "timeout", {})
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        await say(s, dp, "sber.ru")
        await say(s, dp, "sber.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1, "после «нет ответа» ввод не открывается заново"


async def test_an_input_after_revocation_adds_nothing(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        fakes.rt.reset("subject").answer("subject", OFF)
        await say(s, dp, "sber.ru")
        assert fakes.rt.calls_of("domains_add") == []


def test_the_report_names_every_refusal_code():
    from typing import get_args

    from awgbot.agent.routing.model import DomainWhy
    assert set(add_words.WHY) == set(get_args(DomainWhy))
    o = add_words.Outcome(added=[], refused=[(f"10.0.0.{i}", "ip") for i in range(7)])
    assert o.needs_snap and " и ещё 2" in add_words.report(o)
