"""Выдача администратора над подставным агентом: пропавшее устройство — одна всплывашка; старая «Выдать конфиг» профиля —
карточка профиля на месте, у профиля администратора и служебного — главная, профиля нет (и пропал между чтениями) —
всплывашка, сообщение на месте. Кнопки прежнего выбора — «📱 Мои устройства»: эталоны экранов.

Цена ошибки: нажатие на пропавшем устройстве роняет обработку или уводит с экрана пропавшего профиля на главную вместо
всплывашки.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.users import api as users_api
from awgbot.bot.handlers import home
from awgbot.bot.profiles import card as profile_card
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.bot.devices._gen import ADM, me, press, profile, section, sent

async def test_a_gone_device_is_one_toast(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [])
        await press(s, dp, "d:gen_link:9")
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(Toast.no_device, True)]
        assert s.tg.names() == ["answerCallbackQuery"] and fakes.configs.calls_of("of_device") == []


def _cards(monkeypatch: Any) -> list[str]:
    """Чтения карточки и главная — подставные: здесь проверяется развилка, не их экраны. Профиль читается у агента
    (нет его — «профиля нет»); профиль 6 пропал между профилем и прочими чтениями пачки — тот же отказ."""
    seen: list[str] = []

    async def read(link: Any, n: int, *extra: Any) -> Any:
        p = await link.of(users_api.Api, "users").get(n)
        if p.admin or p.service:
            return None
        seen.append(f"cl{n}")
        if n == 6:
            raise _card.gone()
        return replace(_card.SEEN, p=p)

    def parts(clock: Any, got: Any, *, arrows: bool, gateways: bool) -> Any:
        return "card", InlineKeyboardMarkup(inline_keyboard=[])

    async def render_main(**ctx: Any) -> Any:
        seen.append("main")
        return "main", InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setattr(profile_card, "seen", read)
    monkeypatch.setattr(profile_card, "parts", parts)
    monkeypatch.setattr(home, "render_main", render_main)
    monkeypatch.setitem(home.MAINS, "admin", render_main)
    return seen


async def test_the_old_issue_button_of_a_profile_is_its_card_or_the_main_for_the_admin_and_the_service(sockdir,
                                                                                                      monkeypatch):
    seen = _cards(monkeypatch)
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [], profiles=[profile(3), profile(ADM, admin=True), profile(1, service=True)])
        for n in (3, ADM, 1):
            await press(s, dp, f"c:gen_for:{n}")
        assert seen == ["cl3", "main", "main"]
        assert [m.text for m in sent(s, "editMessageText")] == ["card", "main", "main"]
        assert [a.text for a in sent(s, "answerCallbackQuery")] == [None] * 3
        assert s.agent.keys == []


async def test_the_old_issue_button_of_a_gone_profile_is_a_toast_and_the_message_stays(sockdir, monkeypatch):
    seen = _cards(monkeypatch)
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [], profiles=[profile(6)])
        await press(s, dp, "c:gen_for:4")
        await press(s, dp, "c:gen_for:6")
        assert seen == ["cl6"]
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(Toast.no_profile, True)] * 2
        assert s.tg.names() == ["answerCallbackQuery"] * 2
