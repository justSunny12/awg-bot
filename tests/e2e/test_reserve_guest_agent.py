"""Гостевой экземпляр в боте — по возможности `guest` в привете агента, а не по окружению процесса.

- главная гостя в событии — над агентом: первая строка о том, где он работает и почему, — чтение
  `reserve.guest_state`, строка резерва — `reserve.main_status`, одной пачкой; прежние сборщики строк
  резерва и снимок главной прежнего слоя не зовутся (шпион); байты — те же, что у прежней сборки;
- вне события (обработчик позван напрямую, восстановление после перезапуска) гостевой экземпляр
  узнаётся по прежнему слою, в событии — только по привету: диспетчер с приветом основы при признаке
  гостя у прежнего слоя рисует основу, и наоборот;
- раздел «🛟 Резерв» и разделы загородки — по словарю роли гостя;
- операция, закрытая гостевому экземпляру, в любом обработчике говорит словами загородки, без
  перечня в боте: «🔁 Повторить» догона шлюза, позванное мимо загородки, отвечает её всплывашкой.

Цена ошибки: главная гостя, собранная по окружению, а не по привету, на резерве показывает строку
основы (её сервер, её резерв) — администратор не видит, что пользователи на резерве; признак гостя,
забытый в одном месте, — раздел хоста основы открывается на хосте второго сервера; отказ закрытой
операции «внутренней ошибкой» — администратор не понимает, что действие вернётся с пользователями.
"""
from __future__ import annotations

import datetime
from types import SimpleNamespace

import pytest
from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from awgbot.agent.reserve import ops as reserve_ops
from awgbot.agent.reserve.guest.model import GuestState
from awgbot.bot import roles
from awgbot.bot.callbacks import Menu, SetCB
from awgbot.bot.handlers import guest as fence
from awgbot.bot.screens.bridge import Bridge
from awgbot.bot.texts.reserve import guest as gt
from awgbot.common import config
from tests.botagent import Thin, dispatcher_of
from tests.e2e.test_client_entry_points import _Session

pytestmark = pytest.mark.e2e

STATE = {"name": "Бета", "since": "2026-10-21T03:12:00+05:00", "reason": "dead",
         "primary": {"status": "dead", "since": "2026-10-21T03:10:00+05:00"}, "own_name": "Альфа"}


class _Run:
    def __init__(self, services, role: str):
        self.dp = dispatcher_of(role, services)
        self.session = _Session()
        self.bot = Bot("42:DUMMY", session=self.session)
        self.n = 0

    async def press(self, cbdata) -> list:
        self.session.calls.clear()
        self.n += 1
        msg = Message(message_id=100 + self.n, date=datetime.datetime.now(),
                      chat=Chat(id=config.ADMIN_ID, type="private"), text="меню")
        upd = Update(update_id=self.n, callback_query=CallbackQuery(
            id=f"q{self.n}", chat_instance="ci", **{"from": User(id=config.ADMIN_ID, is_bot=False, first_name="A")},
            message=msg, data=cbdata.pack()))
        await self.dp.feed_update(self.bot, upd)
        return list(self.session.calls)


def _edited(calls) -> str:
    texts = [c.text for c in calls if type(c).__name__ == "EditMessageText"]
    assert texts, [type(c).__name__ for c in calls]
    return texts[0]


@pytest.fixture()
def guest(services, monkeypatch):
    """Гостевой экземпляр: признак у прежнего слоя (агент закрывает хостовые операции по нему), состояние
    от бота резерва, администратор, которого знает агент."""
    monkeypatch.setattr(config, "GUEST", True)
    services.ensure_admin_client()
    services.guest_state_in(dict(STATE))
    return services


@pytest.fixture()
def spy(monkeypatch):
    """Чтения, которыми прошла главная: состояние гостя у агента; прежние сборщики строк резерва и
    снимок главной прежнего слоя — падают, если их позвать."""
    seen: list[str] = []
    real = reserve_ops.Reserve.guest_state

    def guest_state(self) -> GuestState:          # подпись — по договору: диспетчер агента её сверяет
        seen.append("reserve.guest_state")
        return real(self)
    monkeypatch.setattr(reserve_ops.Reserve, "guest_state", guest_state)
    return seen


def _no_prior(services, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("главная в событии позвала прежний слой")
    for name in ("reserve_main_line", "admin_panel_snapshot"):
        monkeypatch.setattr(services, name, boom)


async def test_the_guest_main_in_an_event_reads_the_agent_and_says_the_former_bytes(guest, spy, monkeypatch):
    from awgbot.bot.handlers.admin import panel
    prior = await panel._panel_parts(guest)                     # вне события — прежняя сборка
    _no_prior(guest, monkeypatch)
    calls = await _Run(guest, "guest").press(Menu(action="main"))
    text = _edited(calls)
    assert spy == ["reserve.guest_state"], "первая строка гостя не из чтения агента"
    assert text.split("\n\n", 1)[0] == prior[0].split("\n\n", 1)[0], "первая строка разошлась с прежней сборкой"
    assert text.startswith("🛟 Работаю на резерве") and "сервер AWG не отвечает" in text


async def test_the_return_lever_hint_of_the_guest_main_comes_from_the_agent_read(guest, spy, monkeypatch):
    guest.guest_state_in({**STATE, "primary": {"status": "alive"}, "return": "button"})
    _no_prior(guest, monkeypatch)
    text = _edited(await _Run(guest, "guest").press(Menu(action="main")))
    assert text.split("\n\n", 1)[0] == gt.main_line(guest.guest_state())
    assert "«↩️ Вернуть пользователей»" in text.split("\n\n", 1)[0] and spy == ["reserve.guest_state"]


async def test_in_an_event_the_guest_is_told_by_the_hello_not_by_the_former_layer(guest, spy):
    """Признак гостя у прежнего слоя, а привет агента — основы: главная основы, без первой строки гостя и
    без чтения его состояния."""
    text = _edited(await _Run(guest, "client").press(Menu(action="main")))
    assert not text.startswith("🛟 Работаю на резерве") and spy == []


async def test_the_reserve_card_follows_the_hello(guest, monkeypatch):
    """«🛟 Резерв»: у гостя по привету — карточка гостевого экземпляра; с приветом основы — раздел основы."""
    as_guest = _edited(await _Run(guest, "guest").press(SetCB(sec="rsv")))
    as_main = _edited(await _Run(guest, "client").press(SetCB(sec="rsv")))
    assert "несёт нагрузку" in as_guest and "несёт нагрузку" not in as_main


async def _in_event(caps, fn):
    async def run(_event, _data):
        return fn()
    return await Bridge()(run, None, {"agent": SimpleNamespace(caps=frozenset(caps))})


async def test_is_guest_in_an_event_is_the_hello_and_outside_the_former_layer():
    assert await _in_event({"reserve", "guest"}, lambda: roles.is_guest(SimpleNamespace(guest=False))) is True
    assert await _in_event({"reserve"}, lambda: roles.is_guest(SimpleNamespace(guest=True))) is False
    assert roles.is_guest(SimpleNamespace(guest=True)) is True
    assert roles.is_guest(SimpleNamespace(guest=False)) is False and roles.is_guest(None) is False


def test_outside_an_event_the_role_dictionary_does_not_read_the_guest_flag_of_the_environment(monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    assert roles.current() is roles.MAIN
    monkeypatch.setattr(config, "ROLE", "gateway")
    assert roles.current() is roles.GATEWAY


def test_the_fence_sections_are_the_sections_of_the_guest_role():
    assert fence.GUEST_SECTIONS == {"root", *roles.GUEST.settings_root} == {"root", "rsv"}


class _Cb:
    def __init__(self) -> None:
        self.answers: list[tuple[str, bool]] = []

    async def answer(self, text: str = "", show_alert: bool = False, **_: object) -> None:
        self.answers.append((text, show_alert))


async def test_an_operation_closed_to_the_guest_speaks_the_fence_words_in_any_handler(guest):
    """«🔁 Повторить» догона шлюза мимо загородки (обработчик позван напрямую, как его позвал бы диспетчер
    гостя): набор гостевому экземпляру закрыт агентом — всплывашка загородки, команды нет."""
    from awgbot.bot.handlers import fleetacts
    cb = _Cb()
    await Thin(guest, config.ADMIN_ID, role="guest")(fleetacts.gw_retry, cb, 1)
    assert cb.answers == [(gt.UNAVAILABLE, True)]
