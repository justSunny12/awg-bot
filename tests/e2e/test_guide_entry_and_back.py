"""Гайды подключения: «⬅️ Назад» с первого шага, устройства шага 0 (свои и
полученные от друга), вариант для iPhone в кнопке устройства; кнопка
«❓ Как подключить» после создания устройства у администратора.

Хендлеры зовутся напрямую (FakeCallback/FakeMessage), клавиатуры — сборщиками
`awgbot.bot.keyboards`.

Цена ошибки:
- с первого шага гайда некуда вернуться, кроме меню: человек, выбравший не
  ту платформу, начинает всё с главной;
- устройство, полученное от друга, не видно на шаге 0 — пользователь не
  может подключить его по гайду, хотя на главной оно есть;
- выбор устройства с iPhone ведёт обычным гайдом — в конце нет «🎛 VPN в
  шторку», ради которого вариант и заведён;
- у администратора «❓ Как подключить» отвечает «Кнопка устарела» (гайды
  разбирают только роутеры пользователя и гостя).
"""
from __future__ import annotations

import pytest

from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import DeviceCB, FriendCB, GuideCB, HelpCB
from awgbot.bot.handlers import guide as guide_h
from awgbot.common import config
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e


def _rows(markup):
    return [[(b.text, b.callback_data) for b in row] for row in markup.inline_keyboard]


def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


def _lend(services, owner, tg, name):
    """Устройство владельца — другу с `tg` (как в test_client_entry_points)."""
    dc = services.add_device(owner.id, name)
    res = services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=tg, tg_name="Артём")
    assert res.ok, res.reason
    return dc, res.holder


# ── «⬅️ Назад» с первого шага ───────────────────────────────────────────────

@pytest.mark.parametrize("guest, back", [(False, HelpCB(platform="root")), (True, FriendCB(action="help"))],
                         ids=["client", "guest"])
def test_the_first_step_of_a_guide_goes_back_to_the_platform_choice(guest, back):
    """Шаг 0 — «⬅️ Назад» к выбору платформы (у гостя — его меню помощи), рядом
    «Далее ➡️»; следующие шаги — назад на шаг."""
    first = _rows(kb.guide_nav("apple", 0, 3, guest=guest))
    assert first[0] == [("⬅️ Назад", back.pack()), ("Далее ➡️", GuideCB(guide="apple", step=1).pack())], first
    later = _rows(kb.guide_nav("apple", 2, 3, guest=guest))
    assert later[0][0] == ("⬅️ Назад", GuideCB(guide="apple", step=1).pack()), later


def test_the_toggle_guide_has_no_back_on_its_first_step():
    """Гайд «VPN в шторку» открывается с последнего шага подключения: «Назад» к
    выбору платформы там увёл бы не туда — его нет."""
    first = _rows(kb.guide_nav("toggle", 0, 2))
    assert first[0] == [("Далее ➡️", GuideCB(guide="toggle", step=1).pack())], first
    assert not [t for row in first for t, _ in row if t == "⬅️ Назад"], first


def test_two_forward_buttons_keep_their_row_and_back_goes_below():
    """«✅ Установил» и «Нет Google Play ➡️» — ряд целиком; «⬅️ Назад» третьей в
    ряд не влезает и стоит отдельным рядом под ними."""
    rows = _rows(kb.guide_nav("android", 0, 3, installed_next="connect"))
    assert [t for t, _ in rows[0]] == ["✅ Установил", "Нет Google Play ➡️"], rows
    assert rows[1] == [("⬅️ Назад", HelpCB(platform="root").pack())], rows


# ── «❓ Как подключить» после создания устройства ───────────────────────────

def test_the_created_device_keyboard_offers_help_only_where_guides_exist():
    with_help = [b.text for b in _buttons(kb.device_created_kb(5))]
    without = [b.text for b in _buttons(kb.device_created_kb(5, help=False))]
    assert "❓ Как подключить" in with_help
    assert "❓ Как подключить" not in without, without
    assert [t for t in with_help if t != "❓ Как подключить"] == without, "без помощи пропало что-то ещё"


async def test_the_admin_own_new_device_has_no_help_button(services, fake_bot, make_active_client):
    """Своё устройство администратора («📱 Мои устройства» → «➕») — без «❓ Как
    подключить»: у администратора гайдов нет."""
    from awgbot.bot.handlers import admin as ah
    from tests.botagent import Thin
    make_active_client(name="Админ", tg_id=config.ADMIN_ID, device_limit=0)
    services.ensure_admin_client()
    thin = Thin(services, config.ADMIN_ID, role="admin")
    nav = FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    st = FakeState()
    await thin(ah.self_add_start, FakeCallback(message=nav, user_id=config.ADMIN_ID, bot=fake_bot), state=st)
    msg = FakeMessage(text="Ноутбук", chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    await thin(ah.self_add_name, msg, state=st)
    markup = [s for s in msg.sent if s[2] is not None][-1][2]
    labels = [b.text for b in _buttons(markup)]
    assert "❓ Как подключить" not in labels and labels, labels


# ── шаг 0 подключения: свои и полученные устройства ─────────────────────────

async def test_step_zero_lists_own_and_received_devices(services, make_active_client):
    """Пользователь с устройством, полученным от друга: оно на шаге 0 рядом со
    своими, как на главной."""
    friend = make_active_client(tg_id=9301, name="Петя", device_limit=3)
    me = make_active_client(tg_id=9302, name="Вася", device_limit=3)
    services.add_device(me.id, "Ноутбук")
    _dc, holder = _lend(services, friend, me.tg_id, "Планшет")
    assert holder.id == me.id, "сценарий не тот: получатель — не этот пользователь"
    _text, markup = await guide_h.connect_step0_payload(services, me)
    names = [b.text for b in _buttons(markup)]
    assert any("Ноутбук" in n for n in names) and any("Планшет" in n for n in names), names


@pytest.mark.parametrize("guide, action", [("connect", "gen_guide"), ("connect_apple", "gen_guide_a")])
def test_device_buttons_carry_the_guide_variant(services, make_active_client, guide, action):
    me = make_active_client(tg_id=9303, name="Вася", device_limit=3)
    dc = services.add_device(me.id, "Телефон")
    dev = services.db.get_device(dc.device_id)
    markup = kb.guide_connect_devices([dev], (1, 3), guide=guide)
    picks = [DeviceCB.unpack(b.callback_data) for b in _buttons(markup) if b.callback_data.startswith("d:")]
    assert [(p.action, p.device_id) for p in picks] == [(action, dc.device_id)], picks


@pytest.mark.parametrize("action, variant", [("gen_guide", "connect"), ("gen_guide_a", "connect_apple")])
async def test_picking_a_received_device_goes_on_with_the_right_variant(services, fake_bot, make_active_client,
                                                                       action, variant):
    """Выбор устройства, полученного от друга, — не «нет такого устройства»;
    с iPhone (`gen_guide_a`) следующий шаг — вариант `connect_apple`: в его конце
    будет «🎛 VPN в шторку»."""
    friend = make_active_client(tg_id=9311, name="Петя", device_limit=3)
    me = make_active_client(tg_id=9312, name="Вася", device_limit=3)
    dc, _ = _lend(services, friend, me.tg_id, "Планшет")
    nav = FakeMessage(chat_id=me.tg_id, user_id=me.tg_id, bot=fake_bot)
    cb = FakeCallback(message=nav, user_id=me.tg_id, bot=fake_bot)
    await guide_h.guide_pick_device(cb, DeviceCB(action=action, device_id=dc.device_id), services, me)
    assert not [a for a in cb.answers if a[1]], f"всплывашка вместо шага: {cb.answers}"
    sent = [s for s in nav.sent if s[0] == "answer"]
    assert sent, "шаг настройки не показан"
    kinds = [GuideCB.unpack(b.callback_data) for b in _buttons(sent[-1][2]) if b.callback_data.startswith("g:")]
    assert {k.guide for k in kinds if k.kind} == {variant}, kinds
    done = _rows(kb.guide_connect_done(variant, dc.device_id, apple_end=variant == "connect_apple"))
    assert any(t == "🎛 VPN в шторку" for row in done for t, _ in row) is (variant == "connect_apple")


async def test_picking_a_foreign_device_is_still_refused(services, fake_bot, make_active_client):
    """Чужое устройство (ни своё, ни полученное) — по-прежнему «нет устройства»."""
    other = make_active_client(tg_id=9321, name="Петя", device_limit=3)
    me = make_active_client(tg_id=9322, name="Вася", device_limit=3)
    dc = services.add_device(other.id, "Чужой")
    nav = FakeMessage(chat_id=me.tg_id, user_id=me.tg_id, bot=fake_bot)
    cb = FakeCallback(message=nav, user_id=me.tg_id, bot=fake_bot)
    await guide_h.guide_pick_device(cb, DeviceCB(action="gen_guide_a", device_id=dc.device_id), services, me)
    assert cb.answers and cb.answers[-1][1] is True, cb.answers
    assert not [s for s in nav.sent if s[0] == "answer"]
