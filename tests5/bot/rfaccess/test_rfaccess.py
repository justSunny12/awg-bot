"""Раздел «РФ-доступ» над подставным агентом: чей профиль на экране у каждой роли, закрытый раздел без причины у
пользователя и гостя, одно касание — одна запись того, что названо на кнопке, переданное устройство у администратора,
удаление по метке адреса, очистка только из вопроса, ввод адресов — одно добавление, потерянный ответ без второго, не
принятое — в слое ввода.

Цена ошибки: пользователь включает доступ на чужом профиле по пересланной кнопке; узнаёт, почему доступ отозван;
второе касание возвращает доступ обратно; кнопка удаления сносит соседний адрес после сдвига списка; старое
«🗑 Удалить все» очищает список без вопроса; повтор ввода после «нет ответа» добавляет адреса второй раз.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from awgbot.agent.routing.model import DomainRefused
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors
from awgbot.bot.callbacks import CancelCB, PageCB, RoutingCB
from awgbot.bot.handlers.rfaccess import add, common
from awgbot.bot.keyboards.common import entry_tag
from awgbot.bot.keyboards.rfaccess import panel as kb
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.render import chat
from awgbot.render.rfaccess import add as add_words
from awgbot.render.rfaccess import clear as clear_words
from awgbot.render.rfaccess import panel as panel_words
from awgbot.render.rfaccess import sites as sites_words
from awgbot.render.rfaccess.terms import ADD_SITE, NOT_ALLOWED_ADMIN, SITES, UNAVAILABLE, site
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, fail, toast, toast_cap
from awgbot.render.textfmt.fit import Step
from tests5.bot._entry import entry
from tests5.bot.rfaccess._stand import (A, ADDED, ADMIN, DEVICES, DOMAINS, GUEST, H, ME, OFF, P, SUBJECT, USER, answers, dispatcher,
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
        for action in ("panel", "sites", "all_on", "all_off", "add", "clear"):
            await press(s, dp, RoutingCB(action=action, ref=P))
        assert edits(s) == []
        assert answers(s) == [(toast_cap(said), True)] * 6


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


@pytest.mark.parametrize("action", ["panel", "sites"])
async def test_opening_a_screen_closes_the_input(sockdir, action):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        await press(s, dp, RoutingCB(action=action, ref=P))
        await say(s, dp, "sber.ru")
        assert fakes.rt.calls_of("domains_add") == [], "набранное после ухода с ввода — не адрес"


@pytest.mark.parametrize("why, raised", [(NO_PROFILE, False), ("DUMMY", True)])
async def test_only_a_missing_profile_is_a_screen_that_is_not_there(why, raised):
    """Прочий отказ чтения — отказ, а не «экрана нет»: его строка нужна журналу реестра."""
    async def parts(*_):
        raise RemoteError("failed", {"why": why})
    build = common.screen_of(parts)
    if raised:
        with pytest.raises(RemoteError):
            await build(P, who=USER, link=None, role="client")
    else:
        assert await build(P, who=USER, link=None, role="client") is None


def test_the_batch_over_the_limit_is_counted():
    took, over = add.entries(",".join(f"s{i}.ru" for i in range(add.ENTRIES_MAX + 7)))
    assert (len(took), over) == (add.ENTRIES_MAX, 7)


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
        assert answers(s)[-1] == (errors.toast("timeout"), True) and len(edits(s)) == 1 and rich.HR in edits(s)[0]
        await press(s, dp, RoutingCB(action="clear_yes", ref=P))
        assert len(fakes.rt.calls_of("domains_clear")) == 2, "вопрос жив — повтор спрашивает агента снова"


async def test_two_inputs_at_once_add_once(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        await asyncio.gather(say(s, dp, "sber.ru"), say(s, dp, "ozon.ru"))
        assert len(fakes.rt.calls_of("domains_add")) == 1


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


def _puts(fakes) -> list[tuple[int, list[tuple[int, bool]]]]:
    return [(c["profile"], [(d.device, d.on) for d in c["changes"]]) for c in fakes.rt.calls_of("subject_put")]


def _marked(html: str, label: str) -> bool:
    return f'<tr><td>{label}</td><td align="right"><mark>' in html


@pytest.mark.parametrize("action, n, on", [("off", 21, False), ("on", 22, True)])
async def test_one_touch_writes_what_the_word_says_and_the_repeat_is_harmless(sockdir, action, n, on):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="panel", ref=P))
        assert RoutingCB(action=action, ref=n).pack() in edits(s)[-1], "в кнопке — чего хотят"
        for _ in range(2):
            await press(s, dp, RoutingCB(action=action, ref=n))
        assert _puts(fakes) == [(P, [(n, on)])] * 2, "второе касание не возвращает назад"
        assert {a for op, a in s.agent.actors if op == "routing.subject_put"} == {ME}
        assert answers(s)[-1] == (panel_words.said(DEVICES[n].name, on), False) and len(edits(s)) == 3


@pytest.mark.parametrize("action", ["dev", "all", "apply", "page", "lent"])
async def test_a_button_of_the_screen_with_marks_is_stale_and_changes_nothing(sockdir, action):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action=action, ref=21))
        assert _puts(fakes) == [] and edits(s) == [] and answers(s) == [(toast_cap(Toast.stale), True)]


@pytest.mark.parametrize("who", [ADMIN, USER], ids=["admin", "owner"])
async def test_a_device_its_holder_manages_is_not_switched_by_another(sockdir, who):
    async with entry(sockdir, who) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="on", ref=31))
        assert answers(s) == [(toast_cap(Toast.held_by_other), True)] and _puts(fakes) == []


async def test_the_holder_switches_what_he_holds(sockdir):
    async with entry(sockdir, GUEST) as s:
        fakes = await section(s)
        await press(s, dispatcher(s), RoutingCB(action="on", ref=31))
        assert _puts(fakes) == [(H, [(31, True)])]


async def test_a_foreign_device_in_the_users_button_is_refused_without_reason(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.dev.reset("get").refuse("get", "denied", {"why": "owner"})
        await press(s, dispatcher(s), RoutingCB(action="on", ref=77))
        assert answers(s) == [(toast_cap(UNAVAILABLE), True)] and edits(s) == [] and _puts(fakes) == []


@pytest.mark.parametrize("gone", [True, False], ids=["deleted", "in_a_slot"])
async def test_a_device_no_longer_on_the_panel_is_a_changed_list_to_the_admin(sockdir, gone):
    async with entry(sockdir, ADMIN) as s:
        fakes = await section(s, subject=replace(SUBJECT, devices=[switch(21, True)], on=1, total=1))
        if gone:
            fakes.dev.reset("get").refuse("get", "failed", {"why": "no_device"})
        await press(s, dispatcher(s), RoutingCB(action="on", ref=22))
        assert answers(s) == [(toast_cap(Toast.list_changed), True)] and _puts(fakes) == []


async def test_all_devices_on_an_empty_subject_says_there_are_none(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s, subject=replace(OFF, state="up"))
        await press(s, dispatcher(s), RoutingCB(action="all_on", ref=P))
        assert answers(s) == [(toast_cap(Toast.no_devices_yet), True)] and _puts(fakes) == []


async def test_all_writes_the_difference_and_the_admin_leaves_the_lent_as_it_is(sockdir):
    mixed = replace(SUBJECT, devices=[switch(21, False), switch(22, True), switch(31, False, held=True)], on=1, total=3)
    for who, want in ((ADMIN, [21]), (USER, [21, 31])):
        async with entry(sockdir, who) as s:
            fakes = await section(s, subject=mixed)
            await press(s, dispatcher(s), RoutingCB(action="all_on", ref=P))
            assert _puts(fakes) == [(P, [(n, True) for n in want])]
            verb = RoutingCB(action="on", ref=31).pack()
            assert (verb in edits(s)[-1]) is (who is USER), "у переданного администратору глагола нет"


async def test_all_that_is_already_so_writes_nothing_and_says_so(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s, subject=replace(SUBJECT, devices=[switch(21, True)], on=1, total=1))
        await press(s, dispatcher(s), RoutingCB(action="all_on", ref=P))
        assert _puts(fakes) == [] and answers(s) == [(toast_cap(panel_words.said_all(True)), False)]


async def test_a_lost_answer_of_the_switch_keeps_the_screen(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        fakes.rt.reset("subject_put").refuse("subject_put", "timeout", {})
        await press(s, dispatcher(s), RoutingCB(action="on", ref=22))
        assert answers(s) == [(errors.toast("timeout"), True)] and edits(s) == []


SEEN = ("devices.get", "routing.subject")
AFTER = ("devices.get", "devices.get")


@pytest.mark.parametrize("who, n, lines", [
    (USER, 21, [SEEN, ("routing.subject", "routing.domains", "devices.lent"), AFTER]),
    (ADMIN, 41, [SEEN, ("routing.subject", "routing.domains", "devices.lent"), AFTER]),
    (ADMIN, 21, [SEEN, ("routing.subject",), ("routing.subject", "routing.domains", "devices.lent", "users.get"), AFTER]),
], ids=["user", "admin-own", "admin-foreign"])
async def test_a_switch_reads_the_device_with_the_access_in_one_line(sockdir, who, n, lines):
    """Отдельно доступ читается, только когда устройство администратору не своё: чьё оно, скажет само устройство."""
    mine = {41: device_of(41, A, "Mac"), 42: device_of(42, A, "TV")}
    async with entry(sockdir, who) as s:
        fakes = await section(s)
        fakes.dev.reset("get").answer_with("get", lambda device: {**DEVICES, **mine}[device])
        fakes.rt.reset("subject").answer_with("subject", lambda profile: SUBJECT if profile == P else replace(
            SUBJECT, profile=A, devices=[switch(41, True, A), switch(42, False, A)]))
        dp = dispatcher(s)
        got = await s.agent.lines_of(lambda: press(s, dp, RoutingCB(action="off", ref=n)))
        assert got == sorted([*lines, ("routing.subject_put",)])
        assert _puts(fakes) == [(A if n in mine else P, [(n, False)])] * 2


@pytest.mark.parametrize("who, n, want", [
    (USER, 21, None), (USER, 77, UNAVAILABLE), (USER, 31, Toast.held_by_other), (ADMIN, 77, Toast.list_changed), (ADMIN, 21, ""),
], ids=["own", "gone", "held", "admin-gone", "admin-foreign"])
async def test_an_unread_access_matters_only_where_it_is_needed(sockdir, who, n, want):
    """Доступ своего профиля не прочитан: что решает само устройство — сказано им; где доступ нужен — отказ чтения, а не
    «нет»; чужому администратору профилю он не нужен вовсе."""
    async with entry(sockdir, who) as s:
        fakes = await section(s)

        def get(device):
            if device not in DEVICES:
                raise ApiError("failed", {"why": "no_device"})
            return DEVICES[device]

        def subject(profile):
            if profile == (A if who is ADMIN else P):
                raise ApiError("timeout", {})
            return SUBJECT
        fakes.dev.reset("get").answer_with("get", get)
        fakes.rt.reset("subject").answer_with("subject", subject)
        await press(s, dispatcher(s), RoutingCB(action="off", ref=n))
        if want == "":
            assert _puts(fakes) == [(P, [(n, False)])] and len(edits(s)) == 1
        else:
            said = errors.toast("timeout") if want is None else toast_cap(want)
            assert answers(s) == [(said, True)] and _puts(fakes) == [] and edits(s) == []


async def test_the_devices_are_read_by_the_page(sockdir):
    many = range(1000, 1035)
    async with entry(sockdir, USER) as s:
        fakes = await section(s, subject=replace(SUBJECT, devices=[switch(n, True) for n in many], on=len(many),
                                                 total=len(many)))
        fakes.dev.reset("get").answer_with("get", lambda device: device_of(device, P, f"D{device}"))
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="panel", ref=P))
        assert [c["device"] for c in fakes.dev.calls_of("get")] == list(many[:10]), "имена — только показанным"
        back = RoutingCB(action="panel", ref=P).pack()
        await press(s, dp, PageCB(screen=kb.SCREEN, ref=P, page=3, back=back))
        assert "D1034" in edits(s)[-1] and "D1000" not in edits(s)[-1]


# ── ввод сайтов ──────────────────────────────────────────────────────────────

async def _typed(s, fakes, done, *, tag: str = "", text: str = "sber.ru") -> None:
    """Ввод с экрана `tag`; после добавления агент отдаёт список вместе с принятым."""
    dp = dispatcher(s)
    await press(s, dp, RoutingCB(action="add", ref=P, tag=tag))
    assert rich.HR in edits(s)[-1] and add_words.PROMPT[0] in edits(s)[-1]
    fakes.rt.reset("domains_add").answer("domains_add", done)
    fakes.rt.reset("domains").answer("domains", [*DOMAINS[1:], *done.added])
    await say(s, dp, text)


@pytest.mark.parametrize("tag, label", [("panel", SITES), ("", site("sber.ru"))], ids=["panel", "list"])
async def test_what_was_added_is_marked_on_the_screen_the_input_was_started_from(sockdir, tag, label):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        await _typed(s, fakes, ADDED, tag=tag)
        assert rich.HR not in edits(s)[-1] and _marked(edits(s)[-1], label)
        await say(s, dispatcher(s), "ya.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1, "ввод закрыт"


async def test_what_was_not_added_stays_in_the_input_and_the_input_lives(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        refused = [DomainRefused(entry=f"10.0.0.{i}", why="ip") for i in range(7)]
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P))
        assert ADD_SITE not in edits(s)[-1], "над открытым вводом — вторая такая же кнопка"
        fakes.rt.reset("domains_add").answer("domains_add", replace(ADDED, refused=refused, over_limit=3)).answer("domains_add", ADDED)
        await say(s, dp, "sber.ru 10.0.0.1")
        host, _, layer = edits(s)[-1].partition(rich.HR)
        assert _marked(host, site("sber.ru")), "принятое видно под слоем"
        assert ADD_SITE not in host
        assert fail(add_words.REFUSED) in layer and add_words.PROMPT[1] in layer
        assert layer.count(add_words.WHY["ip"]) == add_words.SHOWN and add_words.rest(7) in layer
        await say(s, dp, "sber.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 2 and rich.HR not in edits(s)[-1], "исправленное дослано"
        assert ADD_SITE in edits(s)[-1], "ввод кончился, а добавить ещё нечем"


async def test_a_message_without_an_address_asks_again_and_asks_nobody(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P))
        await say(s, dp, " , ;")
        assert fail(add_words.NOTHING) in edits(s)[-1] and fakes.rt.calls_of("domains_add") == []
        await say(s, dp, "sber.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1


async def test_a_failed_read_before_the_addition_keeps_the_input(sockdir):
    async with entry(sockdir, USER) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="add", ref=P, tag="panel"))
        fakes.rt.reset("subject").refuse("subject", "busy", {"why": "restart"}).answer("subject", SUBJECT)
        await say(s, dp, "sber.ru")
        assert fakes.rt.calls_of("domains_add") == []
        await say(s, dp, "sber.ru")
        assert len(fakes.rt.calls_of("domains_add")) == 1, "ничего не исполнено — ввод жив"


def test_every_refusal_code_has_its_words_and_the_crowd_is_said_alone_too():
    from typing import get_args

    from awgbot.agent.routing.model import DomainWhy
    assert set(add_words.WHY) == set(get_args(DomainWhy))
    assert add_words.refused([], 0, 100, "") == ("", ()), "принято всё — слоя нет"
    why, blocks = add_words.refused([], 3, 100, "")
    assert "3" in why and "100" in why and blocks == ()


@pytest.mark.parametrize("n, lines", [(panel_words.LENT_MAX, panel_words.LENT_MAX), (60, panel_words.LENT_MAX)])
def test_the_lent_lines_are_few_and_the_rest_is_counted(n, lines):
    facts = panel_words.Facts(on=1, total=2, up=True, lent=[("Tab", "<b>x</b>")] * n)
    said = panel_words.page([Step("a", "x"), Step("b", "x")], facts, [], "", "", "", (0, 1))
    assert said.count("<br>") == lines - 1 and (f"… и ещё {n - lines + 1}<" in said) is (n > lines)


async def test_the_question_of_clearing_is_a_layer_with_a_way_back(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        await press(s, dispatcher(s), RoutingCB(action="clear", ref=P))
        host, _, layer = edits(s)[-1].partition(rich.HR)
        assert site(DOMAINS[0]) in host and clear_words.ask(len(DOMAINS)) in layer
        assert CancelCB(kind="sites", ref=P).pack() in layer and chat.NO in layer


async def test_a_long_list_opens_on_what_was_just_added(sockdir):
    async with entry(sockdir, USER) as s:
        long = [f"s{i:02d}.ru" for i in range(25)]
        fakes = await section(s, domains=long)
        dp = dispatcher(s)
        await press(s, dp, RoutingCB(action="sites", ref=P))
        await press(s, dp, RoutingCB(action="add", ref=P))
        fakes.rt.reset("domains").answer("domains", [*long, "sber.ru"])
        await say(s, dp, "sber.ru")
        assert _marked(edits(s)[-1], site("sber.ru")) and site(long[0]) not in edits(s)[-1]
