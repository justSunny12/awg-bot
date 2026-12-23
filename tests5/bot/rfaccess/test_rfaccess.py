"""Раздел «РФ-доступ» над подставным агентом: чей профиль на экране у каждой роли, закрытый раздел без причины у
пользователя и гостя, отметки до «✅ Применить», переданное устройство у администратора, удаление по метке адреса,
очистка только из вопроса, ввод адресов — одно добавление и потерянный ответ без второго.

Цена ошибки: пользователь включает доступ на чужом профиле по пересланной кнопке; узнаёт, почему доступ отозван;
тумблер включает сразу, не дожидаясь «Применить»; кнопка удаления сносит соседний адрес после сдвига списка; старое
«🗑 Удалить все» очищает список без вопроса; повтор ввода после «нет ответа» добавляет адреса второй раз.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from awgbot.bot import errors
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.handlers.rfaccess import add
from awgbot.bot.keyboards.common import entry_tag
from awgbot.proto.frame import MAX_BATCH
from awgbot.render.events import plain
from awgbot.render.rfaccess import add as add_words
from awgbot.render.rfaccess import clear as clear_words
from awgbot.render.rfaccess import panel as panel_words
from awgbot.render.rfaccess import sites as sites_words
from awgbot.render.rfaccess.terms import NOT_ALLOWED_ADMIN, UNAVAILABLE
from awgbot.render.textfmt.atoms import TEXT_MAX, Toast, _u16, toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.rfaccess._stand import (A, ADMIN, DOMAINS, GUEST, H, ME, OFF, P, SUBJECT, USER, answers, calls, dispatcher,
                                        edits, press, say, section, switch)
from tests5.bot.rfaccess._stand import device as device_of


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
        assert answers(s) == [(toast(sites_words.removed("ozon.ru")), False)], "адрес — без заглавной"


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


async def test_two_inputs_add_once_and_every_entry_goes_to_the_agent(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        long = "https://ozon.ru/" + "a" * 300
        await say(s, dp, f"sber.ru\nozon.ru,ya.ru; {long}")
        await say(s, dp, "sber.ru")
        assert [c["entries"] for c in fakes.rt.calls_of("domains_add")] == [["sber.ru", "ozon.ru", "ya.ru", long]]


def test_the_batch_over_the_limit_is_counted():
    took, over = add.entries(",".join(f"s{i}.ru" for i in range(add.ENTRIES_MAX + 7)))
    assert (len(took), over) == (add.ENTRIES_MAX, 7)


async def test_a_failed_read_before_the_addition_keeps_the_input(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        fakes.rt.reset("domains").refuse("domains", "timeout", {}).answer("domains", [])
        await say(s, dp, "sber.ru")
        assert fakes.rt.calls_of("domains_add") == []
        await say(s, dp, "sber.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1, "ничего не исполнено — ввод жив"


@pytest.mark.parametrize("gone", [True, False], ids=["deleted", "in_a_slot"])
async def test_a_device_no_longer_on_the_panel_is_a_changed_list_to_the_admin(sockdir, gone):
    async with entry(sockdir, ADMIN) as s:
        fakes = await section(s, subject=replace(SUBJECT, devices=[switch(21, True)], on=1, total=1))
        if gone:
            fakes.dev.reset("get").refuse("get", "failed", {"why": "no_device"})
        await press(s, dispatcher(s), RoutingCB(action="dev", ref=22))
        assert answers(s) == [(toast_cap(Toast.list_changed), True)] and len(edits(s)) == (0 if gone else 1)


async def test_all_the_devices_of_the_admin_leave_the_lent_as_it_is(sockdir):
    mixed = replace(SUBJECT, devices=[switch(21, False), switch(22, False), switch(31, False, held=True)], on=0, total=3)
    for who, want in ((ADMIN, {21, 22}), (USER, {21, 22, 31})):
        async with entry(sockdir, who) as s:
            fakes = await section(s, subject=mixed)
            dp = dispatcher(s)
            await press(s, dp, RoutingCB(action="panel", ref=P))
            await press(s, dp, RoutingCB(action="all", ref=P))
            every = next(b.text for row in calls(s, "editMessageText")[-1].reply_markup.inline_keyboard for b in row
                         if b.callback_data == RoutingCB(action="all", ref=P).pack())
            assert every.startswith("✅"), "галочка — по тем, кого нажатие изменит"
            await press(s, dp, RoutingCB(action="apply", ref=P))
            (put,) = fakes.rt.calls_of("subject_put")
            assert {c.device for c in put["changes"]} == want and all(c.on for c in put["changes"])


async def test_a_device_that_was_not_read_is_not_silently_dropped(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.dev.reset("get").refuse("get", "timeout", {})
        await press(s, dispatcher(s), RoutingCB(action="panel", ref=P))
        assert edits(s) == [] and answers(s) == [(errors.toast("timeout"), True)]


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


async def test_a_second_apply_writes_nothing_more(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        for action, ref in (("panel", P), ("dev", 21), ("apply", P), ("apply", P)):
            await press(s, dp, RoutingCB(action=action, ref=ref))
        assert len(fakes.rt.calls_of("subject_put")) == 1
        assert answers(s)[-1] == (toast_cap(Toast.stale), True)


async def test_a_lost_answer_of_apply_keeps_the_marks_and_the_screen(sockdir):
    """Перезапись: ответ потерян — отметки и экран те же, повтор «Применить» пишет те же отличия."""
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.rt.reset("subject_put").refuse("subject_put", "timeout", {})
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="panel", ref=P))
        await press(s, dp, RoutingCB(action="dev", ref=21))
        shown = len(edits(s))
        await press(s, dp, RoutingCB(action="apply", ref=P))
        assert answers(s)[-1] == (errors.toast("timeout"), True) and len(edits(s)) == shown
        await press(s, dp, RoutingCB(action="apply", ref=P))
        put = [[(d.device, d.on) for d in c["changes"]] for c in fakes.rt.calls_of("subject_put")]
        assert put == [[(21, False)], [(21, False)]]


async def test_a_lost_answer_of_a_removal_leaves_the_list_on_screen(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.rt.reset("domain_remove").refuse("domain_remove", "timeout", {})
        await press(s, dispatcher(s), RoutingCB(action="del", ref=P, idx=1, tag=entry_tag(DOMAINS[1])))
        assert len(fakes.rt.calls_of("domain_remove")) == 1
        assert answers(s) == [(errors.toast("timeout"), True)] and edits(s) == []


async def test_a_lost_answer_of_clearing_keeps_the_question_open(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.rt.reset("domains_clear").refuse("domains_clear", "timeout", {})
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="clear", ref=P))
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        assert answers(s)[-1] == (errors.toast("timeout"), True) and len(edits(s)) == 1
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        assert len(fakes.rt.calls_of("domains_clear")) == 2, "вопрос жив — повтор спрашивает агента снова"


async def test_two_inputs_at_once_add_once(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        await asyncio.gather(say(s, dp, "sber.ru"), say(s, dp, "ozon.ru"))
        assert len(fakes.rt.calls_of("domains_add")) == 1


async def test_two_apply_presses_at_once_write_the_same_difference(sockdir):
    """Двойное нажатие разбирается параллельно: перезапись повторяет те же отличия, лишнего не пишет."""
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="panel", ref=P))
        await press(s, dp, RoutingCB(action="dev", ref=21))
        await asyncio.gather(*(press(s, dp, RoutingCB(action="apply", ref=P)) for _ in range(2)))
        put = {tuple((d.device, d.on) for d in c["changes"]) for c in fakes.rt.calls_of("subject_put")}
        assert put == {((21, False),)}


async def test_more_devices_than_the_wire_takes_at_once_are_all_on_the_panel(sockdir, monkeypatch):
    many = range(1000, 1000 + MAX_BATCH + 5)
    async with entry(sockdir, USER) as s:
        fakes = await section(s, subject=replace(SUBJECT, devices=[switch(n, True) for n in many], on=len(many),
                                                 total=len(many)))
        fakes.dev.reset("get").answer_with("get", lambda device: device_of(device, P, f"D{device}"))
        await press(s, dispatcher(s), RoutingCB(action="panel", ref=P))
        assert len(fakes.dev.calls_of("get")) == len(many) and len(edits(s)) == 1


@pytest.mark.parametrize("n", [1, 60])
def test_the_lent_lines_are_cut_by_the_place_and_the_rest_is_counted(n):
    name = "🙂" * 32
    said = panel_words.text(panel_words.Head(), panel_words.Facts(on=1, total=2, up=True, lent=[(name, "<b>x</b>")] * n))
    lines = said.split("\n")
    shown = [x for x in lines if name in x]
    assert _u16(plain(said)) <= TEXT_MAX
    if n == 1:
        assert len(shown) == 1 and lines[-1] == shown[0]
    else:
        assert 10 < len(shown) < n and lines[-1].endswith(f" {n - len(shown)}")
        assert _u16(plain(said)) + _u16(plain(shown[0])) + 1 > TEXT_MAX, "влезала ещё строка"


def test_the_count_of_the_rest_never_pushes_the_text_over_the_limit():
    """Длины имён — подряд: на какой-то последняя влезающая строка оставляет меньше места, чем нужно хвосту."""
    for size in range(1, 65):
        said = panel_words.text(panel_words.Head(), panel_words.Facts(on=1, total=2, up=True, lent=[("x" * size, "x")] * 90))
        assert _u16(plain(said)) <= TEXT_MAX, size


@pytest.mark.parametrize("why", ["closed", None])
async def test_an_unknown_outcome_of_the_input_closes_it(sockdir, monkeypatch, why):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P))
        fakes.rt.reset("domains_add").refuse("domains_add", *(("unavailable", {"why": why}) if why else
                                                              ("failed", {"why": "interrupted"})))
        if why:
            monkeypatch.setattr(errors, "kind_of", lambda e: "agent")   # своё закрытое соединение, а не отказ агента
        await say(s, dp, "ya.ru")
        await say(s, dp, "ya.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1


def test_the_panel_text_and_the_report_stay_within_the_message():
    long = "д" * 64
    head = panel_words.Head(profile=f'<a href="https://t.me/x?start=cl-1">{long}</a>')
    facts = panel_words.Facts(on=1, total=2, up=False, domains=["a" * 253] * 1000,
                              lent=[(long, f"<a href=\"tg://user?id=1\">{long}</a>")] * 10)
    assert len(panel_words.text(head, facts)) <= TEXT_MAX
    whys = list(add_words.WHY)
    o = add_words.Outcome(added=["b" * 253] * 1000, refused=[("c" * 253, w) for w in whys for _ in range(200)],
                          over_limit=999, limit=1000, routed_now=3)
    assert len(add_words.report(o, bot_username="test_bot", snap="list-snap-k")) <= TEXT_MAX
