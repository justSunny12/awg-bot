"""Шаги платформ: картинка шага — номером файла Telegram со второго показа, подписи в пределах, картинки — в пакете
(едут в поставке), шаг вне гайда — устаревшая кнопка, «✅ Настрою сам» — главная.

Цена ошибки: картинка грузится заново на каждое нажатие; подпись длиннее 1024 — Telegram отвергает шаг и человек
застревает; скриншот не доехал до хоста; старая кнопка шага рисует пустой экран.
"""
from __future__ import annotations

from awgbot.bot.callbacks import GuideCB, HelpCB
from awgbot.bot.handlers.guide import steps
from awgbot.bot.states import AddDeviceGuide
from awgbot.render.guide import connected, help, pick, setup
from awgbot.render.guide import steps as words
from tests5.bot._entry import entry
from tests5.bot.devices._gen import message, person
from tests5.bot.guide._stand import MAIN, calls, fsm, press, section, stale_said
from tests5.kit.tg import ok

PACKAGE = steps.ASSETS.parents[1]


def utf16_len(said: str) -> int:
    """Длина в единицах Telegram — UTF-16."""
    return len(said.encode("utf-16-le")) // 2


def test_the_pictures_of_the_steps_are_in_the_package():
    """Поставка — пакет `awgbot` целиком: картинка вне его или без файла до хоста не доедет."""
    assert PACKAGE.name == "awgbot"
    for (guide, step), name in steps.IMAGES.items():
        assert (steps.ASSETS / name).is_file(), name
        assert words.text(guide, step) is not None, (guide, step)


def test_the_texts_fit_telegram():
    for guide, texts in words.STEPS.items():
        for step, said in enumerate(texts):
            cap = 1024 if (guide, step) in steps.IMAGES else 4096
            assert utf16_len(said) <= cap, (guide, step)
    for said in (help.ASK, connected.TEXT, setup.text("x" * 64),
                 pick.text(guest=False, has_devices=True, can_add=True)):
        assert utf16_len(said) <= 4096


def _photo(file_id: str) -> dict:
    return {**message(600), "text": None, "caption": "c",
            "photo": [{"file_id": file_id, "file_unique_id": "u", "width": 1, "height": 1}]}


async def test_a_picture_goes_by_its_telegram_number_from_the_second_show(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        s.tg.on("editMessageMedia", ok(_photo("DUMMYFILE")))
        await press(s, dp, GuideCB(guide="apple", step=1), mid=501)
        await press(s, dp, GuideCB(guide="apple", step=1), mid=502)
        media = [m.media.media for m in calls(s, "editMessageMedia")]
        assert len(media) == 2 and not isinstance(media[0], str) and media[1] == "DUMMYFILE"


async def test_a_step_out_of_the_guide_is_a_stale_button(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        await fsm(s, dp).update_data(kept=1)
        await press(s, dp, GuideCB(guide="android", step=7))
        assert stale_said(s) and await fsm(s, dp).get_data() == {}, "меню сменила главная, а ввод в него ещё открыт"


async def test_a_step_closes_the_dialog_it_leaves(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        await fsm(s, dp).set_state(AddDeviceGuide.name)
        await press(s, dp, GuideCB(guide="android", step=0))
        assert await fsm(s, dp).get_state() is None, "текст, набранный под шагом, ушёл бы именем устройства"


async def test_settle_myself_after_the_activation_is_the_main_in_place(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        await press(s, dp, HelpCB(platform="skip"))
        assert [m.text for m in calls(s, "editMessageText")] == [MAIN]
