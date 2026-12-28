"""Ключ, выданный без выхода (внутри гайда), уходит вместе с меню под ним — каким бы путём меню ни сменилось
(`bot/show.sweep_keys`): новое меню сообщением, экран по ссылке на месте живого, экран на сообщении уведомления,
картинка. Присланный после прежнего меню ключ остаётся: шаг, который приходит под ним, его не убирает.

Цена ошибки: ссылка или QR с закрытым ключом остаётся в истории чата, и через 48 часов Telegram его уже не удалит; ключ
исчезает раньше, чем человек его скопировал.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.configs.model import Config
from awgbot.bot import issue, media, show, tidy
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav, open_store
from tests5.bot._chat import finish, telegram
from tests5.bot.devices._gen import VPN

CH = 7
HERE = Place(CH)
AT = 1_790_000_000
KB = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="a", callback_data="b")]])


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


async def _given(bot: Any, tg: Any, db: Any) -> tuple[int, int, int]:
    """(ключ, прочее служебное, живой шаг под ними)."""
    key = tg.post(CH, "vpn://DUMMY")
    content.add(db, HERE, key, issued=AT)
    other = tg.post(CH, "создано")
    content.add(db, HERE, other)
    return key, other, await show.send_menu_to(bot, db, HERE, "step", KB)


async def _anew(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.send_menu_to(bot, db, HERE, "main", KB)


async def _by_link(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.show_parts(tg.says(CH), db, "screen", KB)


async def _on_a_notice(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.edit_nav(tg.press(CH, tg.post(CH, "notice", KB)), db, "screen", KB)


async def _picture_on_a_notice(bot: Any, tg: Any, db: Any, step: int) -> None:
    await media.screen(tg.press(CH, tg.post(CH, "notice", KB)), db, "screen", KB, "f")


@pytest.mark.parametrize("leave", [_anew, _by_link, _on_a_notice, _picture_on_a_notice])
async def test_the_key_leaves_with_the_menu_that_stood_under_it(db, leave):
    bot, tg = telegram()
    key, other, step = await _given(bot, tg, db)
    assert tg.has(CH, key), "шаг под ключом сам его не убирает"
    await leave(bot, tg, db, step)
    assert not tg.has(CH, key) and tg.has(CH, other), "прочее служебное ждёт выхода в меню"
    assert content.pop(db, HERE) == [other]


@pytest.mark.parametrize("finisher", [KB, None], ids=["exit", "bare"])
@pytest.mark.parametrize("kind", issue.KINDS)
async def test_every_way_of_issuing_a_device_puts_the_key_on_the_books(db, kind, finisher):
    """Ссылка, QR и файл — на учёте выданного с моментом отправки (по нему убирает ночь). С выходом это само меню и
    уходит со следующим; без выхода меню приходит под ним, и уходит оно с меню после него."""
    bot, tg = telegram()
    cfg = Config(device=3, conf="[Interface]\nPrivateKey = DUMMY\n", vpn=VPN)  # type: ignore[arg-type]
    sent = await issue.send(tg.says(CH), db, cfg, "Phone", kind, finisher=finisher)
    moment = int(sent.date.timestamp())
    assert content.issued(db, moment) == [(CH, sent.message_id)] and content.issued(db, moment - 1) == []
    if finisher is None:
        await show.send_menu_to(bot, db, HERE, "step", KB)
        assert tg.has(CH, sent.message_id), "шаг под ключом сам его убрал"
    await show.send_menu_to(bot, db, HERE, "main", KB)
    assert not tg.has(CH, sent.message_id) and content.pop(db, HERE) == []


async def _edited(tg: Any, db: Any, step: int, same: bool) -> None:
    await show.edit_nav(tg.press(CH, step), db, "back", KB, same=same)


async def _pictured(tg: Any, db: Any, step: int, same: bool) -> None:
    await media.screen(tg.press(CH, step), db, "back", KB, "f", same=same)


async def _worded(tg: Any, db: Any, step: int, same: bool) -> None:
    """С картинки на текст: правка не меняет, шаг приходит новым сообщением."""
    tg.chats[CH][step].update(photo="f", caption=True)
    await media.screen(tg.press(CH, step), db, "back", KB, same=same)


@pytest.mark.parametrize("turn", [_edited, _pictured, _worded])
@pytest.mark.parametrize("same", [False, True])
async def test_the_next_screen_in_place_takes_the_key_unless_it_is_a_step_of_the_same_one(db, turn, same):
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    await turn(tg, db, step, same)
    assert tg.has(CH, key) is same


@pytest.mark.parametrize("kept", [False, True], ids=["gone", "kept"])
async def test_a_step_sent_below_keeps_the_key_and_takes_the_previous_menu_off_the_books(db, kept):
    """Шаг того же экрана новым сообщением: ключ живёт; прежнее меню уходит и из учёта, а оставленное вызывающим (`keep`:
    из-под самого ключа) — на учёте, иначе убрать его было бы некому."""
    bot, tg = telegram()
    key, other, step = await _given(bot, tg, db)
    content.add(db, HERE, step)
    await show.send_menu_to(bot, db, HERE, "next", KB, keep=step if kept else None, same=True)
    assert tg.has(CH, key) and tg.has(CH, step) is kept
    assert content.pop(db, HERE) == [key, other, *([step] if kept else [])]


async def test_a_screen_drawn_over_the_issued_message_is_no_longer_issued(db):
    bot, tg = telegram()
    mid = await finish(tg, db, CH, "code DUMMY", KB, issued=True)
    assert content.issued(db, 1 << 40) == [(CH, mid)] and nav.live(db, HERE) == mid
    await show.edit_nav(tg.press(CH, mid), db, "card", KB)
    assert tg.has(CH, mid) and content.issued(db, 1 << 40) == [] and content.pop(db, HERE) == []


async def test_a_notice_that_came_takes_nothing_and_a_press_on_another_message_does(db):
    bot, tg = telegram()
    mid = await finish(tg, db, CH, "code DUMMY", KB, issued=True)
    note = tg.post(CH, "notice", KB)
    assert tg.has(CH, mid)
    await show.edit(tg.press(CH, note), db, "taken", None)
    assert tg.has(CH, mid), "уведомление правится само: экран не сменился"
    await show.send_menu_to(bot, db, HERE, "screen", KB)
    assert not tg.has(CH, mid)


async def test_a_key_that_came_after_the_previous_menu_stays(db):
    bot, tg = telegram()
    old, _, step = await _given(bot, tg, db)
    fresh = tg.post(CH, "vpn://DUMMY2")
    content.add(db, HERE, fresh, issued=AT)
    await show.send_menu_to(bot, db, HERE, "step 2", KB)
    assert not tg.has(CH, old) and tg.has(CH, fresh)
    assert nav.live(db, HERE) not in (step, None)


async def test_a_menu_the_caller_removes_itself_takes_the_keys_too(db):
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    await show.send_menu_to(bot, db, HERE, "next", KB, keep=step)
    assert not tg.has(CH, key) and tg.chats[CH][step]["kb"] is not None, "нажатое не тронуто: его убирает вызывающий"


async def _to_menu(bot: Any, tg: Any, db: Any, step: int) -> None:
    await tidy.cleanup_content(bot, db, HERE)


async def _start(bot: Any, tg: Any, db: Any, step: int) -> None:
    await tidy.start_over(bot, db, HERE)


@pytest.mark.parametrize("leave", [_anew, _by_link, _on_a_notice, _to_menu, _start])
async def test_a_key_the_network_did_not_let_delete_is_taken_later(db, leave):
    """Снятый с учёта и не удалённый ключ остался бы в чате навсегда: ни экран, ни ночь о нём не помнили бы."""
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    lost = {"deleteMessages": [RuntimeError("DUMMY")] * 4, "deleteMessage": [RuntimeError("DUMMY")] * 8}
    tg.fail.update(lost)
    await leave(bot, tg, db, step)
    assert tg.has(CH, key), "сеть здесь не должна была пустить"
    assert (CH, key) in content.issued(db, AT), "ночь ключа не найдёт"
    for method in lost:
        tg.fail.pop(method, None)
    for screen in ("next", "after"):                      # после /start живого меню нет: первое лишь встаёт на его место
        await show.send_menu_to(bot, db, HERE, screen, KB)
    assert not tg.has(CH, key) and content.issued(db, AT) == []


async def test_a_key_telegram_will_never_delete_is_not_kept_on_the_books(db):
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    tg.stuck.add((CH, key))
    tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await _anew(bot, tg, db, step)
    assert content.issued(db, AT) == [], "каждый экран удалял бы его снова"
