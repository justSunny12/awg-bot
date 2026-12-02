"""Клавиатуры ручной блокировки (`keyboards/blocks.py`) у обеих целей: раскладка 4.2.0 — тумблер приостановки
(только когда он есть), тумблер «уведомить», «отмена» и «заблокировать» рядом; каждый тумблер несёт состояние
другого; выбор причины — стоящие причины по порядку, «снять все» только при нескольких, отмена последней. Данные
кнопок — в пределе Telegram.

Цена ошибки: тумблер уведомления сбрасывает приостановку (или наоборот), «заблокировать» уходит не с тем видом,
«снять все» появляется при одной причине, кнопка не проходит в Telegram.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import BlockCB
from awgbot.bot.keyboards.blocks import block_kb, block_unblock_reasons

MAX = 2 ** 31 - 1          # номер цели на кнопке — наибольший, какой даст база


def _data(markup) -> list[list[str]]:
    return [[b.callback_data for b in row] for row in markup.inline_keyboard]


def _bl(target: str, action: str, kind: str = "", days: int = -1, ref: int = 3) -> str:
    return BlockCB(target=target, action=action, ref=ref, kind=kind, days=days).pack()


@pytest.mark.parametrize("pause,notify", [(True, True), (True, False), (False, True), (False, False)])
def test_each_toggle_of_the_profile_carries_the_state_of_the_other(pause, notify):
    kind, days = ("notified" if notify else "silent"), (0 if pause else -1)
    assert _data(block_kb("cli", 3, pause=pause, notify=notify)) == [
        [_bl("cli", "menu_block", kind, -1 if pause else 0)],
        [_bl("cli", "menu_block", "silent" if notify else "notified", days)],
        [_bl("cli", "cancel"), _bl("cli", "block", kind, days)]]


@pytest.mark.parametrize("target", ["cli", "dev"])
def test_without_the_pause_there_is_no_pause_row(target):
    assert _data(block_kb(target, 3, pause=None, notify=False)) == [
        [_bl(target, "menu_block", "notified", -1)],
        [_bl(target, "cancel"), _bl(target, "block", "silent", -1)]]


def test_the_two_toggles_of_the_profile_have_two_labels_each():
    on = block_kb("cli", 3, pause=True, notify=True).inline_keyboard
    off = block_kb("cli", 3, pause=False, notify=False).inline_keyboard
    assert on[0][0].text != off[0][0].text and on[1][0].text != off[1][0].text


def test_the_reasons_of_a_profile_in_table_order_with_remove_all():
    kb = block_unblock_reasons("cli", 3, ["admin_notified", "admin_silent", "expiry"])
    assert _data(kb) == [[_bl("cli", "unblock", "silent")], [_bl("cli", "unblock", "notified")],
                         [_bl("cli", "unblock", "all")], [_bl("cli", "cancel")]]


def test_the_reasons_of_a_device_include_the_owner_and_one_reason_has_no_remove_all():
    kb = block_unblock_reasons("dev", 9, ["user", "admin_silent", "admin_notified"])
    assert _data(kb) == [[_bl("dev", "unblock", k, ref=9)] for k in ("silent", "notified", "user")] + [
        [_bl("dev", "unblock", "all", ref=9)], [_bl("dev", "cancel", ref=9)]]
    assert _data(block_unblock_reasons("dev", 9, ["user"])) == [[_bl("dev", "unblock", "user", ref=9)],
                                                                [_bl("dev", "cancel", ref=9)]]


@pytest.mark.parametrize("target", ["cli", "dev"])
def test_every_button_fits_telegram(target):
    marks = [block_kb(target, MAX, pause=p, notify=n) for p in (True, False, None) for n in (True, False)]
    marks.append(block_unblock_reasons(target, MAX, ["admin_silent", "admin_notified", "user"]))
    for markup in marks:
        for row in markup.inline_keyboard:
            for b in row:
                assert len(b.callback_data.encode()) <= 64
