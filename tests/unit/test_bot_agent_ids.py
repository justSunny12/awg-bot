"""Актор и ключ действия из события чата (awgbot/bot/agent/ids.py).

- актор — `telegram:<номер аккаунта>` отправителя; нет отправителя или номер не годится — актора нет;
- ключ нажатия — «<чат>:<сообщение>:<данные кнопки>»: тот же у второго нажатия той же кнопки того же
  сообщения, другой — у другой кнопки или другого сообщения; данные с пробелом или не ASCII —
  отпечатком; ключ сообщения — «u<номер обновления>»; ничего из этого — ключа нет;
- ключ годится кадру провода (печатное ASCII без пробела, не длиннее 128 знаков вместе с номером);
- область: действиям — «<ключ>.<n>» по порядку, вне области — ни актора, ни ключа; промежуточный слой
  открывает область по событию и номеру обновления из данных диспетчера и закрывает после обработки.

Цена ошибки: ключ, разный у двух нажатий одной кнопки, — двойное касание заводит два устройства; один
ключ на два действия одной обработки — второе агент отвергает как чужой запрос под тем же ключом;
ключ, который не проходит кадр, — действие из чата не уходит вовсе.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from awgbot.bot.agent import ids
from awgbot.proto.frame import Meta

pytestmark = pytest.mark.unit

UID = 777
AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _msg(mid: int = 41, chat: int = UID, text: str = "x") -> Message:
    return Message(message_id=mid, date=AT, chat=Chat(id=chat, type="private"), text=text,
                   from_user=User(id=UID, is_bot=False, first_name="U"))


def _press(data: str = "set:gw:open::", mid: int = 41, chat: int = UID, uid: int = UID) -> CallbackQuery:
    return CallbackQuery(id="1", from_user=User(id=uid, is_bot=False, first_name="U"), chat_instance="c",
                         data=data, message=_msg(mid, chat))


# ── актор ───────────────────────────────────────────────────────────────────

def test_the_actor_is_the_telegram_account_of_the_sender():
    assert ids.actor_of(_press()) == f"telegram:{UID}"
    assert ids.actor_of(_msg()) == f"telegram:{UID}"


def test_no_sender_no_actor():
    assert ids.actor_of(Message(message_id=1, date=AT, chat=Chat(id=-5, type="channel"), text="x")) is None
    assert ids.actor_of(object()) is None


# ── ключ ────────────────────────────────────────────────────────────────────

def test_the_same_button_of_the_same_message_gives_the_same_key():
    key = ids.idem_of(_press(), 10)
    assert key == ids.idem_of(_press(), 11) and key.startswith(f"{UID}:41:set:gw:open:::")
    assert len(key.rsplit(":", 1)[1]) == 12, "нет отпечатка показанного сообщения"


def test_the_same_button_after_the_message_was_redrawn_is_another_action():
    """Тумблер: нажали — экран перерисован — нажали снова. Данные кнопки те же, сообщение то же,
    а действие другое: ключ обязан смениться, иначе агент отдал бы прежний исход (или отказ)."""
    def press(text: str, label: str, edited: int | None = None) -> CallbackQuery:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data="set:x")]])
        msg = Message(message_id=41, date=AT, chat=Chat(id=UID, type="private"), text=text, reply_markup=kb,
                      edit_date=edited, from_user=User(id=UID, is_bot=False, first_name="U"))
        return CallbackQuery(id="1", from_user=User(id=UID, is_bot=False, first_name="U"), chat_instance="c",
                             data="set:x", message=msg)
    off, on = ids.idem_of(press("Экран", "☑️ Звук")), ids.idem_of(press("Экран", "✅ Звук", 1767225700))
    assert off != on, "нажатие после перерисовки получило прежний ключ"
    assert off == ids.idem_of(press("Экран", "☑️ Звук")), "двойное касание — тот же ключ"
    # клавиатура та же, сменился только текст сообщения — тоже другое действие
    assert ids.idem_of(press("Экран 2", "☑️ Звук")) != off


def test_a_press_on_a_message_telegram_no_longer_gives_falls_back_to_the_bare_key():
    from aiogram.types import InaccessibleMessage
    gone = CallbackQuery(id="1", from_user=User(id=UID, is_bot=False, first_name="U"), chat_instance="c",
                         data="set:x", message=InaccessibleMessage(chat=Chat(id=UID, type="private"), message_id=41))
    assert ids.idem_of(gone, 7) == f"{UID}:41:set:x:"


@pytest.mark.parametrize("other", [_press(data="set:gw:close::"), _press(mid=42), _press(chat=UID + 1)])
def test_another_button_or_message_gives_another_key(other):
    assert ids.idem_of(other, 10) != ids.idem_of(_press(), 10)


def test_button_data_beyond_plain_ascii_goes_by_fingerprint():
    spaced, wide = ids.idem_of(_press(data="a b")), ids.idem_of(_press(data="ключ"))
    assert spaced.startswith(f"{UID}:41:#") and wide.startswith(f"{UID}:41:#") and spaced != wide
    assert ids.idem_of(_press(data="ключ")) == wide


def test_a_message_goes_by_the_update_number():
    assert ids.idem_of(_msg(), 5000) == "u5000"
    assert ids.idem_of(_msg()) is None


def test_a_press_without_its_message_goes_by_the_update_number():
    cb = CallbackQuery(id="1", from_user=User(id=UID, is_bot=False, first_name="U"), chat_instance="c", data="x")
    assert ids.idem_of(cb, 7) == "u7" and ids.idem_of(cb) is None


@pytest.mark.parametrize("data", ["set:gw:open::", "a b", "x" * 64, "ключ" * 16, "\x7f"])
def test_every_key_passes_the_frame_with_its_number(data):
    key = ids.idem_of(_press(data=data, chat=-1001234567890, mid=2_147_483_647))
    numbered = f"{key}.99"
    assert len(numbered) <= ids.IDEM_MAX and re.fullmatch(r"[\x21-\x7e]+", numbered)
    assert Meta(idem=numbered).checked().idem == numbered


# ── область ─────────────────────────────────────────────────────────────────

def test_actions_of_one_handling_are_numbered_in_order():
    with ids.scope("telegram:1", "k"):
        assert ids.actor() == "telegram:1"
        assert [ids.next_key(), ids.next_key()] == ["k.1", "k.2"]
    assert ids.actor() is None and ids.next_key() is None


def test_a_scope_without_a_key_gives_no_key():
    with ids.scope("telegram:1", None):
        assert ids.next_key() is None


def test_nested_scopes_restore_the_outer_one():
    with ids.scope("telegram:1", "a"):
        assert ids.next_key() == "a.1"
        with ids.scope("telegram:2", "b"):
            assert (ids.actor(), ids.next_key()) == ("telegram:2", "b.1")
        assert (ids.actor(), ids.next_key()) == ("telegram:1", "a.2")


async def test_the_middleware_opens_the_scope_of_the_event_for_the_handler():
    seen = []

    async def handler(event, data):
        seen.append((ids.actor(), ids.next_key(), ids.next_key()))
        return "done"

    press = _press()
    got = await ids.Scope()(handler, press, {"event_update": Update(update_id=5000, callback_query=press)})
    assert got == "done"
    key = ids.idem_of(_press())
    assert seen == [(f"telegram:{UID}", f"{key}.1", f"{key}.2")]
    assert ids.actor() is None, "область пережила обработку"
    message = _msg()
    await ids.Scope()(handler, message, {"event_update": Update(update_id=5001, message=message)})
    assert seen[-1] == (f"telegram:{UID}", "u5001.1", "u5001.2")


async def test_a_second_press_numbers_its_actions_the_same_way():
    keys = []

    async def handler(event, data):
        keys.append(ids.next_key())

    for update_id in (1, 2):
        press = _press()
        await ids.Scope()(handler, press, {"event_update": Update(update_id=update_id, callback_query=press)})
    assert keys[0] == keys[1] == f"{ids.idem_of(_press())}.1"
