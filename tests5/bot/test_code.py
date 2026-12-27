"""Код знакомого человека (`bot/handlers/code.py`) над подставным агентом: `/start КОД` и `/code КОД` пользователя и
гостя уходят агенту, ссылки на экраны — нет; исход судит агент — каждый отказ `identity.claim` из договора и его
достройщиков имеет слова у каждой роли, кому он возможен, неизвестный исход — слова «исход неизвестен» и главная
по новому ответу агента, а не «такого кода нет»; принятый код без нового ответа агента — всё равно слова удачи; после
принятого кода и «уже есть доступ» — главная по новому ответу агента, после прочих отказов — ничего; гость,
ставший пользователем, получает главную пользователя и слова о перенесённом; `/code` посреди ввода раздела
закрывает ввод; два сообщения с кодом разом — один вызов агента; администратор кодов не предъявляет.

Цена ошибки: пользователь с приглашением от друга попадает на главную без устройства; гость после кода профиля
видит главную гостя без своих устройств; код уходит текстом в открытый ввод «РФ-доступа»; живой код закрытого
устройства назван «такого кода нет».
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading
from typing import Any, get_args

import pytest

from awgbot.agent.access.model import HeldRef, Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices import model as devices_model
from awgbot.agent.devices.model import Device, Held, Parties, Party, Seat
from awgbot.agent.identity import model as identity_model
from awgbot.agent.identity.model import Claimed
from awgbot.agent.users import model as users_model
from awgbot.bot import errors, routers
from awgbot.bot.handlers import code, home
from awgbot.proto.errors import ApiError
from awgbot.render.panel import holder as holder_words
from awgbot.render.panel import start as words
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry, stranger, who

UID = 7
OWNER = Party(profile=2, name="Петя", bindings=[])
OTHER = Party(profile=9, name="Оля", bindings=[])


def _device(n: int, name: str, profile: int = 2) -> Device:
    return Device(id=n, profile=profile, holder=3, name=name, address=f"192.0.2.{n}", iface="awg0", keyed=True,
                  gateway=False, foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                  created_at="2026-09-15T12:00:00+05:00")


def user(*, held: int = 0) -> Who:
    return dataclasses.replace(who(UID, "user"), profile=4, holder=4 if held else None,
                               held=[HeldRef(device=10 + i, owner=2) for i in range(held)])


def guest(*, held: int = 1) -> Who:
    return dataclasses.replace(who(UID, "holder", state="invited"), holder=3,
                               held=[HeldRef(device=10 + i, owner=2) for i in range(held)])


HELD = [Held(device=_device(10, "Телефон"), owner=OWNER), Held(device=_device(11, "Ноутбук"), owner=OWNER)]
ROLES = {"user": lambda: user(held=1), "guest": guest}
# отказы предъявления: свои у `identity` и у достройщиков назначений (приглашение — `people`, передача — `devices`)
FAILED = sorted(set(get_args(identity_model.Failed)) | {users_model.HAS_ACCESS, users_model.TARGET_GONE}
                | {devices_model.TARGET_GONE, devices_model.ADMIN, devices_model.OWN_DEVICE, devices_model.OTHER_DONOR,
                   devices_model.BLOCKED, devices_model.WITHHELD})


@pytest.fixture
def mains(monkeypatch) -> list[str]:
    seen: list[str] = []
    table = {}
    for word in ("admin", "client", "invited"):
        async def main(_word: str = word, **ctx: Any) -> tuple[str, Any]:
            from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
            seen.append(_word)
            return f"main {_word}", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text=_word, callback_data=f"x:{_word}")]])
        table[word] = main
    monkeypatch.setattr(home, "MAINS", table)
    return seen


@pytest.fixture
def devices(monkeypatch) -> list[Any]:
    """Подставной `devices` — до подъёма агента, как модули стенда."""
    got: list[Any] = []
    started = Agent.start

    async def start(self: Agent) -> None:
        got.append(self.module("devices", devices_api.Api).answer("get", _device(5, "Планшет"))
                   .answer("parties", Parties(device=5, owner=OWNER, holder=None)).answer("held", HELD[:1])
                   .answer("seats", Seat(profile=4, used=1, limit=3, free=True)))
        await started(self)

    monkeypatch.setattr(Agent, "start", start)
    return got


def _dp(s):
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)


def _texts(s) -> list[str]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "sendMessage"]


def _now(s, before: Who, then: Who) -> None:
    """Первый ответ — входу (прежние права), следующие — чтениям после кода (новые)."""
    seen = iter([before])
    s.access.reset("whoami").answer_with("whoami", lambda *_, **__: next(seen, then))


async def test_a_code_of_a_device_adds_it_to_the_user_and_his_main_follows(sockdir, mains, devices):
    async with entry(sockdir, user()) as s:
        s.identity.answer("claim", Claimed(purpose="holder", participant=UID, fresh=False, target=5, change=None,
                                           dropped=[]))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start FGOODCODE01"))
        assert _texts(s) == [words.added("Планшет", "Петя"), "main client"]
        assert [c["code"] for c in s.identity.calls_of("claim")] == ["FGOODCODE01"]


async def test_a_guest_with_several_devices_is_told_how_many_he_holds_now(sockdir, mains, devices):
    async with entry(sockdir, guest()) as s:
        s.identity.answer("claim", Claimed(purpose="holder", participant=UID, fresh=False, target=5, change=None,
                                           dropped=[]))
        _now(s, guest(), guest(held=2))
        await _dp(s).feed_update(s.bot, s.says(UID, "/code FGOODCODE01"))
        assert _texts(s) == [words.added("Планшет", "Петя", 2), "main invited"]


async def test_a_guest_who_became_a_user_hears_what_moved_and_gets_the_main_of_a_user(sockdir, mains, devices):
    devices_ = devices
    async with entry(sockdir, guest(held=2)) as s:
        devices_[0].reset("held").answer("held", HELD)
        devices_[0].reset("seats").answer("seats", Seat(profile=4, used=2, limit=1, free=False))
        s.identity.answer("claim", Claimed(purpose="profile", participant=UID, fresh=False, target=4, change=None,
                                           dropped=[]))
        _now(s, guest(held=2), user())
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CGOODCODE01"))
        assert _texts(s) == [words.moved("Петя", ["Телефон", "Ноутбук"], 1), "main client"]
        assert [c["holder"] for c in devices_[0].calls_of("held")] == [3], "переданное читается до кода"
        assert [c["profile"] for c in devices_[0].calls_of("seats")] == [4]


async def test_a_guest_without_devices_who_became_a_user_hears_only_that_access_is_open(sockdir, mains, devices):
    async with entry(sockdir, guest(held=0)) as s:
        devices[0].reset("held").answer("held", [])
        s.identity.answer("claim", Claimed(purpose="profile", participant=UID, fresh=False, target=4, change=None,
                                           dropped=[]))
        _now(s, guest(held=0), user())
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CGOODCODE01"))
        assert _texts(s) == [words.OPENED, "main client"]


@pytest.mark.parametrize("role", ["user", "guest"])
@pytest.mark.parametrize("why", FAILED)
async def test_every_refusal_of_the_contract_has_words_for_each_role(sockdir, mains, devices, role, why):
    async with entry(sockdir, ROLES[role]()) as s:
        s.identity.refuse("claim", "failed", {"why": why})
        await _dp(s).feed_update(s.bot, s.says(UID, "/code CGOODCODE01"))
        said = _texts(s)
    assert said and said[0] and said[0] != errors.line("internal")
    if why in (identity_model.HAS_ACCESS, identity_model.BOUND_ELSEWHERE):
        assert said == [words.ALREADY, f"main {'client' if role == 'user' else 'invited'}"]
    else:
        assert len(said) == 1 and not mains, "после отказа по коду главной нет"
    closed = {devices_model.BLOCKED: words.TAKE_BLOCKED, devices_model.WITHHELD: words.TAKE_WITHHELD,
              devices_model.OWN_DEVICE: words.OWN_DEVICE, devices_model.ADMIN: words.ADMIN}
    if why in closed:
        assert said == [closed[why]], "живой код не называется «такого кода нет»"
    if why == devices_model.OTHER_DONOR:
        assert said == [words.other_donor(["Телефон"], "Петя")]


@pytest.mark.parametrize("why", FAILED)
async def test_every_refusal_of_the_contract_has_words_for_a_stranger(sockdir, mains, why):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.refuse("claim", "failed", {"why": why})
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CGOODCODE01"))
        want = {devices_model.BLOCKED: words.TAKE_BLOCKED, devices_model.WITHHELD: words.TAKE_WITHHELD}
        assert _texts(s) == [want.get(why, words.CODE_INVALID)] and not mains


@pytest.mark.parametrize("role", ["user", "guest", "stranger"])
async def test_too_many_wrong_codes_is_said_with_the_time_to_wait(sockdir, mains, devices, role):
    """Верный код после пяти неверных тоже не принят: без слова «подожди» человек перевыпускает его впустую."""
    async with entry(sockdir, stranger(UID) if role == "stranger" else ROLES[role]()) as s:
        s.identity.refuse("claim", "denied", {"why": identity_model.TOO_MANY})
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AGOODCODE01"))
        assert _texts(s) == [words.CODE_TOO_MANY] and not mains


# неизвестные исходы предъявления: (отказ, вид слов) — запрос мог исполниться, ответ потерян
UNSURE = {"timeout": ("timeout", {}, "timeout"), "closed": ("unavailable", {"why": "closed"}, "timeout"),
          "interrupted": ("failed", {"why": "interrupted"}, "interrupted")}


@pytest.mark.parametrize("case", UNSURE)
async def test_an_unknown_outcome_of_the_claim_is_said_so_and_the_main_follows_by_the_new_answer(sockdir, mains, devices,
                                                                                                case):
    """Слова «исход неизвестен», а не «такого кода нет» и не призыв повторить; главная — по новому ответу агента:
    гость, чей код профиля всё же принят, видит главную пользователя."""
    name, data, kind = UNSURE[case]
    async with entry(sockdir, guest()) as s:
        s.identity.refuse("claim", name, data)
        _now(s, guest(), user())
        await _dp(s).feed_update(s.bot, s.says(UID, "/code CGOODCODE01"))
        assert _texts(s) == [errors.line(kind), "main client"]


@pytest.mark.parametrize("became", [False, True], ids=["still-stranger", "became-user"])
@pytest.mark.parametrize("case", UNSURE)
async def test_an_unknown_outcome_of_the_claim_of_a_stranger_is_said_so(sockdir, mains, case, became):
    name, data, kind = UNSURE[case]
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.refuse("claim", name, data)
        _now(s, stranger(UID), user() if became else stranger(UID))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CGOODCODE01"))
        assert _texts(s) == [errors.line(kind)] + (["main client"] if became else [])


async def test_a_stranger_whose_code_is_taken_is_greeted_when_the_device_is_not_read(sockdir, mains, devices):
    """Код принят: отказ чтения имени не выдаётся за отказ кода."""
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", Claimed(purpose="holder", participant=UID, fresh=True, target=5, change=None, dropped=[]))
        devices[0].reset("get").refuse("get", "timeout", {})
        await _dp(s).feed_update(s.bot, s.says(UID, "/start FGOODCODE01"))
        assert _texts(s) == [holder_words.greeting("")] and "«" not in holder_words.greeting("")


async def test_a_stranger_who_became_the_admin_is_told_so_when_his_rights_are_not_read(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", Claimed(purpose="admin", participant=UID, fresh=True, target=None, change=None, dropped=[]))
        seen = iter([stranger(UID)])

        def whoami(*_: Any, **__: Any) -> Who:
            got = next(seen, None)
            if got is None:
                raise ApiError("timeout", {})
            return got
        s.access.reset("whoami").answer_with("whoami", whoami)
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AGOODCODE01"))
        assert _texts(s) == [words.TAKEN] and not mains


async def test_an_accepted_code_without_a_new_answer_still_says_it_was_accepted(sockdir, mains, devices):
    async with entry(sockdir, user()) as s:
        s.identity.answer("claim", Claimed(purpose="holder", participant=UID, fresh=False, target=5, change=None,
                                           dropped=[]))
        seen = iter([user()])

        def whoami(*_: Any, **__: Any) -> Who:
            got = next(seen, None)
            if got is None:
                raise ApiError("timeout", {})
            return got
        s.access.reset("whoami").answer_with("whoami", whoami)
        await _dp(s).feed_update(s.bot, s.says(UID, "/code FGOODCODE01"))
        assert _texts(s) == [words.added("Планшет", "Петя")] and not mains


@pytest.mark.parametrize("role", ["user", "guest"])
@pytest.mark.parametrize("param", ["sub", "rf", "dev-5", "dev-5-n", "list-gwnets-2", "refresh", "cl-3", "online"])
async def test_a_link_to_a_screen_is_never_a_code(sockdir, mains, devices, role, param):
    async with entry(sockdir, ROLES[role]()) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, f"/start {param}"))
        assert s.identity.calls_of("claim") == []
        assert words.CODE_INVALID not in _texts(s)


@pytest.mark.parametrize("role", ["user", "guest"])
async def test_a_code_out_of_form_and_no_code_are_answered_without_the_agent(sockdir, mains, devices, role):
    async with entry(sockdir, ROLES[role]()) as s:
        for said in ("/code", "/code SHORT"):
            await _dp(s).feed_update(s.bot, s.says(UID, said))
        assert _texts(s) == [words.CODE_NO_ARG, words.CODE_INVALID] and not mains
        assert s.identity.calls_of("claim") == []


async def test_a_code_ending_like_a_mark_of_a_link_goes_to_the_agent_whole(sockdir, mains, devices):
    async with entry(sockdir, user()) as s:
        s.identity.refuse("claim", "failed", {"why": "code_unknown"})
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CTEST0000099-n"))
        assert [c["code"] for c in s.identity.calls_of("claim")] == ["CTEST0000099-n"]
        assert _texts(s) == [words.CODE_INVALID] and not mains


async def test_code_in_the_middle_of_an_input_closes_it_and_the_code_goes_to_the_agent(sockdir, mains, devices):
    async with entry(sockdir, user()) as s:
        dp = _dp(s)
        s.identity.refuse("claim", "failed", {"why": "code_unknown"})
        state = dp.fsm.get_context(s.bot, UID, UID)
        await state.set_state("RoutingDomains:value")
        await dp.feed_update(s.bot, s.says(UID, "/code CGOODCODE01"))
        assert await state.get_state() is None
        assert [c["code"] for c in s.identity.calls_of("claim")] == ["CGOODCODE01"]
        assert _texts(s) == [words.CODE_INVALID]


async def test_two_messages_with_a_code_at_once_make_one_claim(sockdir, mains, devices):
    let_go = threading.Event()

    def slow(*_: Any, **__: Any) -> Claimed:
        let_go.wait(5)
        return Claimed(purpose="holder", participant=UID, fresh=False, target=5, change=None, dropped=[])

    async with entry(sockdir, user()) as s:
        s.identity.answer_with("claim", slow)
        dp = _dp(s)

        async def say() -> None:
            await dp.feed_update(s.bot, s.says(UID, "/code FGOODCODE01"))

        first = asyncio.ensure_future(say())
        second = asyncio.ensure_future(say())
        # одно у агента, другое уже пропущено — только тогда отпустить первое
        await until(lambda: len(s.identity.calls_of("claim")) == 1 and (first.done() or second.done()))
        let_go.set()
        await asyncio.gather(first, second)
        assert len(s.identity.calls_of("claim")) == 1
        assert _texts(s) == [words.added("Планшет", "Петя"), "main client"]
        await dp.feed_update(s.bot, s.says(UID, "/code FGOODCODE01"))
        assert len(s.identity.calls_of("claim")) == 2, "после ответа чат свободен: код можно прислать снова"


async def test_the_admin_presents_no_codes(sockdir, mains):
    async with entry(sockdir, who(UID, "admin")) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, "/start CGOODCODE01"))
        await _dp(s).feed_update(s.bot, s.says(UID, "/code CGOODCODE01"))
        assert s.identity.calls_of("claim") == [] and _texts(s) == ["main admin"]


def test_takers_are_the_user_and_the_guest():
    assert code.takes({"role": "client"}) and code.takes({"role": "invited"})
    assert not code.takes({"role": "admin"}) and not code.takes({"role": "activation"})
