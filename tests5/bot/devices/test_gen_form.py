"""Форма выдачи администратора над подставным агентом: каждое чтение — от `telegram:<администратор>`, действий нет;
одно устройство под выдачу — сразу выдача без чтения подписей, несколько — подписи одной пачкой и выбор без шлюзов;
выдавать нечего — всплывашка; кнопка старого образца — выбор всегда, с «⬅️ Назад» в свои устройства; пропавшее
устройство — одна всплывашка; старая «Выдать конфиг» профиля — экран вида `cl` реестра на месте, профиль пропал
между чтениями — главная.

Цена ошибки: раздел ходит к агенту лишними запросами или от чужого имени, предлагает выдать шлюзу, молчит, когда
выдавать нечего, или роняет нажатие на пропавшем устройстве.
"""
from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import screens
from awgbot.bot.callbacks import DeviceCB
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.devices._gen import UID, device, me, press, section, sent

LABELS = {"traffic.of_devices", "blocks.devices", "devices.lent"}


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
        assert {op for op, _ in s.agent.actors} >= LABELS and 3 in s.agent.batches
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


async def test_the_old_issue_button_of_a_profile_is_its_screen_in_place_or_the_main_when_it_is_gone(sockdir, monkeypatch):
    asked: list[tuple[str, int]] = []
    shown: dict[tuple[str, int], Any] = {("cl", 3): ("card", InlineKeyboardMarkup(inline_keyboard=[])),
                                         ("cl", 4): None, ("main", 0): ("main", InlineKeyboardMarkup(inline_keyboard=[]))}

    async def render(kind: str, ref: int = 0, data: Any = None, /, **extra: Any) -> Any:
        asked.append((kind, ref))
        return shown[(kind, ref)]
    monkeypatch.setattr(screens, "render", render)
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [])
        await press(s, dp, "c:gen_for:3")
        await press(s, dp, "c:gen_for:4")
        assert asked == [("cl", 3), ("cl", 4), ("main", 0)]
        assert [m.text for m in sent(s, "editMessageText")] == ["card", "main"]
        assert [a.text for a in sent(s, "answerCallbackQuery")] == [None, None]
        assert s.agent.keys == []
