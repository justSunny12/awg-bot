"""«👥 Кому доступен РФ-доступ» над подставным агентом: профили владельцев в порядке списка, без администратора; касание —
одна запись одного профиля значением из кнопки, второе касание пишет то же; «менять нечего» и «профиля нет» различаются
по прочитанному до записи; «всем» — одной записью по профилям списка, запрет всем — после вопроса, сверх набора договора — пачками, и отказ следующей
сказан; выключенный доступ — одна строка; пустой список — «➕ Профиль»; страница списка остаётся; кнопки 4.2.0 с
отметками — устаревшие; отказы записи и неизвестный исход говорит вход; имя от человека экранировано.

Цена ошибки: второе касание отзывает только что выданный доступ; профиль удалили, а всплывашка говорит «разрешён»;
«всем» пишет держателей переданных устройств или администратора; половина профилей не записалась, а сказано «всем»;
кнопка «✅ Применить» прежнего сообщения меняет разрешения без отметок; имя с разметкой ломает экран.
"""
from __future__ import annotations

import asyncio
import html
import threading

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import ENABLED, Changed, Grant
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors
from awgbot.bot.callbacks import CancelCB, Menu, PageCB, SetCB
from awgbot.bot.handlers.admin.gateways import users as handler
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import users as keys
from awgbot.bot.keyboards.profiles.roster import NEW
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from awgbot.render import chat
from awgbot.render.gateways import users as words
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import until
from tests5.bot.gateways._stand import AT, stand
from tests5.bot.profiles import _card

OPEN = SetCB(sec=kb.USERS)
ON = {ENABLED.key: "true"}
SERVED = {"routing": (routing_api.Api, ("grants", "grant", "grants_put")), "users": (users_api.Api, ("get",))}
SILENT = {"via": "core", "op": "route.sets_put", "code": "failed", "why": "", "detail": ""}
ADMIN, KS, BR, PT, GUEST = 1, 3, 4, 5, 6


def _profile(n: int, name: str, *, admin: bool = False, kind: str = "owner") -> Profile:
    return Profile(id=n, name=name, kind=kind, service=False, admin=admin, state="active", participant=n, device_limit=3,
                   created_at=AT)


def touch(n: int | str, on: bool) -> str:
    return kb.do(kb.USERS, str(n), kb.ON if on else kb.OFF).pack()


DENY_YES = kb.do(kb.USERS, keys.DENY_ALL, kb.OFF).pack()


class People:
    """Профили и разрешения агента: список по порядку, запись меняет разрешение и называет сменившиеся."""

    def __init__(self, *people: Profile, allowed: tuple[int, ...] = ()) -> None:
        self.people = [_profile(ADMIN, "", admin=True), *people]
        self.allowed = set(allowed)

    def page(self, order: str, after: int, limit: int) -> Page[Profile]:
        items = self.people[after:after + limit]
        return Page(items=tuple(items), next=after + limit if after + limit < len(self.people) else None)

    def get(self, profile: int) -> Profile:
        got = next((p for p in self.people if int(p.id) == profile), None)
        if got is None:
            raise ApiError("failed", {"why": NO_PROFILE})
        return got

    def grant(self, profile: int) -> Grant:
        p = self.get(profile)
        return Grant(profile=profile, allowed=profile in self.allowed, implied=bool(p.admin))

    def grants(self) -> list[Grant]:
        return [self.grant(int(p.id)) for p in self.people]

    def put(self, profiles: list[int], allowed: bool) -> Changed:
        known = {int(p.id) for p in self.people}
        changed = [n for n in profiles if n in known and (n in self.allowed) != allowed]
        (self.allowed.update if allowed else self.allowed.difference_update)(changed)
        return Changed(profiles=changed)


def _usual() -> People:
    return People(_profile(KS, "Ксюша"), _profile(BR, "Боря"), _profile(PT, "Петя"),
                  _profile(GUEST, "Гость", kind="guest"), allowed=(KS,))


def _served(h, people: People) -> None:
    rt, users = h.modules["routing"], h.modules["users"]
    users.reset("list").answer_with("list", people.page).answer_with("get", people.get)
    rt.reset("grants").answer_with("grants", people.grants).answer_with("grant", people.grant)
    rt.answer_with("grants_put", people.put)


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _puts(h) -> list[dict]:
    return [dict(c) for c in h.modules["routing"].calls_of("grants_put")]


async def test_the_list_is_the_owners_in_list_order_without_the_admin(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(OPEN)
        cells = [h.shown.index(words.cell(name)) for name in ("Ксюша", "Боря", "Петя")]
        assert cells == sorted(cells) and words.cell("Гость") not in h.shown and words.YOU in h.shown
        every = f"set:rt_users:do:{keys.EVERY}:"
        rows = [d for d in _datas(h) if d.startswith("set:rt_users:do:") and not d.startswith(every)]
        assert rows == [touch(KS, False), touch(BR, True), touch(PT, True)]
        assert touch(keys.EVERY, True) in _datas(h) and touch(keys.EVERY, False) in _datas(h)
        assert h.modules["routing"].calls_of("engine") == [] and len(h.modules["routing"].calls_of("grants")) == 1


@pytest.mark.parametrize("allowed,offered,absent", [((), True, False), ((KS, BR, PT), False, True)],
                         ids=["nobody", "everyone"])
async def test_the_every_row_offers_only_what_changes_something(sockdir, allowed, offered, absent):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        people.allowed = set(allowed)
        _served(h, people)
        await h.press(OPEN)
        assert (touch(keys.EVERY, True) in _datas(h)) is offered and (touch(keys.EVERY, False) in _datas(h)) is absent


async def test_a_touch_writes_the_wanted_value_and_a_second_touch_writes_it_again(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(OPEN)
        await h.press(touch(BR, True))
        await h.press(touch(BR, True))                 # то же слово прежнего показа: не «переключить»
        assert _puts(h) == [{"profiles": [BR], "allowed": True}] * 2
        assert h.answers == [("", False), (words.said("Боря", True), False), (words.said("Боря", True), False)]
        assert touch(BR, False) in _datas(h) and touch(BR, True) not in _datas(h)
        await h.press(touch(BR, False))
        assert _puts(h)[-1] == {"profiles": [BR], "allowed": False} and h.answers[-1] == (words.said("Боря", False), False)


async def test_a_profile_removed_before_the_touch_is_not_found_and_the_list_is_read_again(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)
        await h.press(OPEN)
        people.people = [p for p in people.people if int(p.id) != BR]
        await h.press(touch(BR, True))
        assert _puts(h) == [] and h.answers[-1] == (Toast.no_profile, True)
        assert words.cell("Боря") not in h.shown and words.cell("Петя") in h.shown


async def test_a_profile_removed_between_the_read_and_the_write_is_not_found(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)

        def gone(profiles, allowed):
            people.people = [p for p in people.people if int(p.id) not in profiles]
            return Changed(profiles=[])                   # агент пропускает пропавший молча
        h.modules["routing"].reset("grants_put").answer_with("grants_put", gone)
        await h.press(OPEN)
        await h.press(touch(BR, True))
        assert h.answers[-1] == (Toast.no_profile, True) and words.cell("Боря") not in h.shown


async def test_nothing_to_change_says_the_same_as_a_change(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(OPEN)
        await h.press(touch(KS, True))                 # уже разрешён: кнопка прежнего показа
        assert _puts(h) == [{"profiles": [KS], "allowed": True}] and h.answers[-1] == (words.said("Ксюша", True), False)


@pytest.mark.parametrize("on", [True, False], ids=["allow", "deny"])
async def test_every_is_one_write_over_the_owners_of_the_list(sockdir, on):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(OPEN)
        await h.press(touch(keys.EVERY, on))
        if not on:
            assert _puts(h) == [], "запрет всем записан без вопроса"
            await h.press(DENY_YES)
        assert _puts(h) == [{"profiles": [KS, BR, PT], "allowed": on}], "ни администратора, ни держателя"
        assert h.answers[-1] == (words.said_all(on), False)
        assert all(touch(n, not on) in _datas(h) for n in (KS, BR, PT))


async def test_deny_all_asks_how_many_lose_the_access_and_its_yes_works_once(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        people.allowed = {KS, BR}
        _served(h, people)
        await h.press(OPEN)
        await h.press(touch(keys.EVERY, False))
        assert all(one in h.shown for one in words.ask_deny(2)) and DENY_YES in _datas(h)
        assert CancelCB(kind=keys.KIND).pack() in _datas(h) and people.allowed == {KS, BR}
        await h.press(DENY_YES)
        await h.press(DENY_YES)
        assert len(_puts(h)) == 1 and h.answers[-1] == (chat.STALE_MENU, False) and not people.allowed


async def test_deny_all_cancelled_changes_nothing_and_its_yes_is_stale(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(OPEN)
        await h.press(touch(keys.EVERY, False))
        await h.press(CancelCB(kind=keys.KIND))
        assert DENY_YES not in _datas(h) and touch(keys.EVERY, False) in _datas(h)
        await h.press(DENY_YES)
        assert _puts(h) == [] and h.answers[-1] == (chat.STALE_MENU, False)


async def test_a_refused_deny_all_keeps_the_question_alive(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)
        h.modules["routing"].reset("grants_put").refuse("grants_put", "unavailable", SILENT).answer_with("grants_put", people.put)
        await h.press(OPEN)
        await h.press(touch(keys.EVERY, False))
        await h.press(DENY_YES)
        assert h.answers[-1] == (errors.toast("host"), True) and DENY_YES in _datas(h)
        await h.press(DENY_YES)
        assert not people.allowed and h.answers[-1] == (words.said_all(False), False)


async def test_nobody_left_to_deny_is_not_asked_about(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)
        await h.press(OPEN)
        people.allowed = set()
        await h.press(touch(keys.EVERY, False))
        assert DENY_YES not in _datas(h) and h.answers[-1] == (words.said_all(False), False)


async def test_every_beyond_the_set_goes_in_parts_and_a_refused_later_part_is_told(sockdir, monkeypatch):
    monkeypatch.setattr(handler, "MOST", 2)
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)
        h.modules["routing"].reset("grants_put").answer_with("grants_put", people.put).refuse("grants_put", "unavailable",
                                                                                              SILENT)
        await h.press(OPEN)
        await h.press(touch(keys.EVERY, True))
        assert [c["profiles"] for c in _puts(h)] == [[KS, BR], [PT]]
        assert h.answers[-1] == (words.partly(True, 2, 3), True)
        assert touch(BR, False) in _datas(h) and touch(PT, True) in _datas(h), "список — как записано"


@pytest.mark.parametrize("name,data,kind", [("unavailable", SILENT, "host"), ("timeout", {}, "timeout")])
@pytest.mark.parametrize("key", [BR, keys.EVERY], ids=["one", "every"])
async def test_a_refused_write_is_said_by_the_entry_and_the_screen_stays(sockdir, name, data, kind, key):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        h.modules["routing"].reset("grants_put").refuse("grants_put", name, data)
        await h.press(OPEN)
        before = h.shown
        await h.press(touch(key, True))
        assert h.answers[-1] == (errors.toast(kind), True) and h.shown == before


@pytest.mark.parametrize("data", ["set:rt:do:allow:4", "set:rt:do:allow_all:", "set:rt:do:allow_apply:",
                                  "set:rt_users:do:4:", "set:rt_users:do:all:", "set:rt_users:do:allow_apply:on",
                                  "set:rt_users:do:0:on"])
async def test_a_button_with_marks_of_an_older_message_is_stale(sockdir, data):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, _usual())
        await h.press(data)
        assert h.answers == [(Toast.stale, True)] and _puts(h) == [] and _card.bodies(h.s) == []


async def test_access_switched_off_is_one_line_without_actions(sockdir):
    async with stand(sockdir, served=SERVED) as h:
        _served(h, _usual())
        await h.press(OPEN)
        assert words.OFF_LINE in h.shown and not [d for d in _datas(h) if d.startswith(f"set:{kb.USERS}:")]


async def test_without_owners_the_only_action_is_a_new_profile(sockdir):
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, People(_profile(GUEST, "Гость", kind="guest")))
        await h.press(OPEN)
        assert words.NOBODY in h.shown and words.YOU not in h.shown and Menu(action=NEW).pack() in _datas(h)
        assert not [d for d in _datas(h) if d.startswith(f"set:{kb.USERS}:do:")]


async def test_a_name_from_a_person_is_escaped_on_the_screen_and_plain_in_the_toast(sockdir):
    name = "<b>Ксю</b> & Co"
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, People(_profile(KS, name)))
        await h.press(OPEN)
        assert html.escape(name, quote=False) in h.shown and name not in h.shown
        await h.press(touch(KS, True))
        assert h.answers[-1] == (words.said(name, True), False) and name not in h.shown


async def test_a_touch_on_a_later_page_keeps_the_page(sockdir):
    many = [_profile(10 + n, f"Профиль {n:02}") for n in range(12)]
    async with stand(sockdir, served=SERVED, **ON) as h:
        _served(h, People(*many))
        await h.press(OPEN)
        assert words.cell("Профиль 10") not in h.shown and words.cell("Профиль 09") in h.shown
        await h.press(PageCB(screen=kb.USERS, ref=0, page=1, back=OPEN.pack()))
        assert words.cell("Профиль 10") in h.shown and words.cell("Профиль 00") not in h.shown
        await h.press(touch(21, True))
        assert touch(21, False) in _datas(h) and words.cell("Профиль 00") not in h.shown


async def test_a_write_that_outlives_the_answer_marks_the_row(sockdir, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    async with stand(sockdir, served=SERVED, **ON) as h:
        people = _usual()
        _served(h, people)

        def slow(profiles, allowed):
            entered.set()
            assert release.wait(10)
            return people.put(profiles, allowed)
        h.modules["routing"].reset("grants_put").answer_with("grants_put", slow)
        await h.press(OPEN)

        async def ring(_seconds):
            await until(entered.is_set)
        monkeypatch.setattr(h.s.gate, "_wait", ring)
        pressed = asyncio.create_task(h.press(touch(BR, True)))
        await until(lambda: (chat.WORKING, False) in h.answers)
        release.set()
        await pressed
        assert h.shown.partition(words.cell("Боря"))[2].startswith('</td><td align="right"><mark>')
