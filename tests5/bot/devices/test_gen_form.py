"""Форма выдачи администратора над подставным агентом: каждое чтение — от `telegram:<администратор>`, действий нет;
одно устройство под выдачу — сразу выдача без чтения подписей, несколько — подписи одной пачкой (без держателей) и
выбор без шлюзов, значок — по причинам, видимым владельцу; выдавать нечего — всплывашка; кнопка старого образца —
выбор всегда, с «⬅️ Назад» в свои устройства; пропавшее устройство — одна всплывашка; старая «Выдать конфиг»
профиля — карточка профиля на месте, у профиля администратора и служебного — главная, профиля нет (и пропал между
чтениями) — всплывашка, сообщение на месте.

Цена ошибки: раздел ходит к агенту лишними запросами или от чужого имени, предлагает выдать шлюзу, выдаёт тихую
блокировку значком, молчит, когда выдавать нечего, роняет нажатие на пропавшем устройстве или уводит с экрана
пропавшего профиля на главную вместо всплывашки.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.users import api as users_api
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.handlers import home
from awgbot.bot.profiles import card as profile_card
from awgbot.render import device_label
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.bot.devices._gen import ADM, UID, device, me, press, profile, section, sent

LABELS = {"traffic.of_devices", "blocks.devices"}


def _pressed(s: Any) -> list[str]:
    markup = sent(s, "editMessageText")[-1].reply_markup
    assert isinstance(markup, InlineKeyboardMarkup)
    return [str(b.callback_data) for row in markup.inline_keyboard for b in row]


async def test_one_device_is_issued_at_once_without_reading_its_labels(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(1, "NAS", gateway=True), device(3)])
        await press(s, dp, "m:gen_qr")
        ops = [op for op, _ in s.agent.actors if op.split(".")[0] not in ("access", "identity")]
        assert set(ops) == {"devices.list", "configs.of_device"} and not set(ops) & LABELS
        assert {a for op, a in s.agent.actors if op in ops} == {f"telegram:{UID}"}
        assert s.agent.keys == []
        assert "deleteMessage" in s.tg.names()


async def test_several_devices_read_their_labels_in_one_batch_and_the_gateway_is_not_offered(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(1, "NAS", gateway=True), device(3), device(4, "Laptop")])
        await press(s, dp, "m:gen_link")
        assert {op for op, _ in s.agent.actors} >= LABELS and 2 in s.agent.batches
        assert "devices.lent" not in {op for op, _ in s.agent.actors}
        assert {a for op, a in s.agent.actors if op in LABELS} == {f"telegram:{UID}"}
        assert s.agent.keys == [] and "configs.of_device" not in {op for op, _ in s.agent.actors}
        assert _pressed(s) == [DeviceCB(action="gen_link", device_id=n).pack() for n in (3, 4)] + ["m:main"]


async def test_the_old_button_of_my_devices_always_picks_and_leads_back_to_them(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(3)])
        await press(s, dp, "as:gen_file")
        assert _pressed(s) == [DeviceCB(action="gen_file", device_id=3).pack(), "m:devices"]


async def test_nothing_to_issue_is_a_toast_from_the_main_and_from_the_old_button(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(1, "NAS", gateway=True)])
        for data in ("m:gen_link", "as:gen_link"):
            await press(s, dp, data)
        answers = sent(s, "answerCallbackQuery")
        assert [(a.text, a.show_alert) for a in answers] == [(Toast.add_device_first, True)] * 2
        assert s.tg.names() == ["answerCallbackQuery"] * 2


async def test_a_gone_device_is_one_toast(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [])
        await press(s, dp, "d:gen_link:9")
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(Toast.no_device, True)]
        assert s.tg.names() == ["answerCallbackQuery"] and fakes.configs.calls_of("of_device") == []


def _labels(s: Any) -> list[str]:
    markup = sent(s, "editMessageText")[-1].reply_markup
    return [b.text for row in markup.inline_keyboard[:-1] for b in row]


async def test_the_pick_shows_the_reasons_the_owner_sees_and_no_holder(sockdir):
    closures = [DeviceClosure(device=3, reasons=["admin_silent"], shown=[]),
                DeviceClosure(device=4, reasons=["admin_notified"], shown=["admin_notified"])]
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(3), device(4, "Laptop"), device(5, "Old", keyed=False)], closures=closures)
        await press(s, dp, "m:gen_link")
        quiet = device_label.icon(gateway=False, reasons=frozenset(), handover=False, online=False)
        shut = device_label.icon(gateway=False, reasons=frozenset({"admin_notified"}), handover=False, online=False)
        assert quiet != shut
        assert _labels(s) == [device_label.label("Phone", quiet, gateway=False, keyless=False),
                              device_label.label("Laptop", shut, gateway=False, keyless=False),
                              device_label.label("Old", quiet, gateway=False, keyless=True)]
        assert "devices.lent" not in {op for op, _ in s.agent.actors}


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

    def parts(clock: Any, got: Any) -> Any:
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
