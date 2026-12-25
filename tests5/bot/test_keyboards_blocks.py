"""Ряды слоёв ручной блокировки (`keyboards/blocks.py`) у обеих целей: тумблер приостановки (только когда он есть),
тумблер «уведомить» (только когда есть кого), «заблокировать» и отмена рядом; каждый тумблер несёт состояние другого;
выбор причины — стоящие причины по порядку, «снять все» и отмена. Данные кнопок — в пределе Telegram.

Цена ошибки: тумблер уведомления сбрасывает приостановку (или наоборот), «заблокировать» уходит не с тем видом, без
тумблера блокировка уходит тихой, кнопка не проходит в Telegram.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import BlockCB, CancelCB
from awgbot.bot.keyboards.blocks import block_rows, unblock_rows
from awgbot.render import chat
from tests5.bot.profiles._card import datas, labels

MAX = 2 ** 31 - 1          # номер цели на кнопке — наибольший, какой даст база


CANCEL = CancelCB(kind="cl", ref=3).pack()


def _rows(html: str) -> list[list[str]]:
    """Данные кнопок по рядам."""
    return [datas(row) for row in html.split("</tg-button-row>") if row]


def _bl(target: str, action: str, kind: str = "", days: int = -1, ref: int = 3) -> str:
    return BlockCB(target=target, action=action, ref=ref, kind=kind, days=days).pack()


def _ask(target: str, *, pause: bool | None, notify: bool | None, ref: int = 3) -> str:
    return block_rows(target, ref, (chat.NO, CANCEL), pause=pause, notify=notify)


def _pick(target: str, *reasons: str, ref: int = 3) -> str:
    return unblock_rows(target, ref, reasons, (chat.NO, CANCEL))


@pytest.mark.parametrize("pause,notify", [(True, True), (True, False), (False, True), (False, False)])
def test_each_toggle_of_the_profile_carries_the_state_of_the_other(pause, notify):
    kind, days = ("notified" if notify else "silent"), (0 if pause else -1)
    assert datas(_ask("cli", pause=pause, notify=notify)) == [
        _bl("cli", "menu_block", kind, -1 if pause else 0), _bl("cli", "menu_block", "silent" if notify else "notified", days),
        _bl("cli", "block", kind, days), CANCEL]


@pytest.mark.parametrize("target", ["cli", "dev"])
def test_without_the_pause_there_is_no_pause_toggle(target):
    assert _rows(_ask(target, pause=None, notify=False)) == [[_bl(target, "menu_block", "notified")],
                                                             [_bl(target, "block", "silent"), CANCEL]]


def test_with_nobody_to_tell_there_is_no_toggle_and_the_block_is_not_silent():
    assert _rows(_ask("dev", pause=None, notify=None)) == [[_bl("dev", "block", "notified"), CANCEL]]


def test_the_two_toggles_of_the_profile_have_two_labels_each():
    on, off = (labels(_ask("cli", pause=x, notify=x)) for x in (True, False))
    assert on[0][1] != off[0][1] and on[1][1] != off[1][1]


def test_the_reasons_go_in_table_order_with_remove_all():
    assert datas(_pick("cli", "admin_notified", "admin_silent", "expiry")) == [
        _bl("cli", "unblock", "silent"), _bl("cli", "unblock", "notified"), _bl("cli", "unblock", "all"), CANCEL]
    assert datas(_pick("dev", "user", "admin_silent", "admin_notified", ref=9)) == [
        *(_bl("dev", "unblock", k, ref=9) for k in ("silent", "notified", "user", "all")), CANCEL]


@pytest.mark.parametrize("target", ["cli", "dev"])
def test_every_button_fits_telegram(target):
    asks = [_ask(target, pause=p, notify=n, ref=MAX) for p in (True, False, None) for n in (True, False, None)]
    for html in (*asks, _pick(target, "admin_silent", "admin_notified", "user", ref=MAX)):
        assert all(len(d.encode()) <= 64 for d in datas(html))
