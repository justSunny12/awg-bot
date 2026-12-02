"""Кнопки уведомления по действиям строки: раскладка и данные кнопок — как у выпущенного бота."""
from __future__ import annotations

import logging

from awgbot.bot.callbacks import DeviceCB, GraceCB, HelpCB, HideCB, ListCB, NoteCB, SetCB, UpdateCB
from awgbot.bot.events import actions
from awgbot.render import chat, links, notice


def _layout(markup):
    return [[b.text for b in row] for row in markup.inline_keyboard]


def _data(markup):
    return [[b.callback_data for b in row] for row in markup.inline_keyboard]


def test_without_actions_only_hide():
    assert _layout(actions.markup((), {})) == [[chat.HIDE]]
    assert _data(actions.markup((), {})) == [[HideCB().pack()]]


def test_the_action_button_stands_above_hide_and_carries_the_number_from_the_fields():
    m = actions.markup(("do:extend",), {"profile": {"id": 12, "name": "P"}})
    assert _layout(m) == [[notice.EXTEND], [chat.HIDE]]
    assert NoteCB.unpack(_data(m)[0][0]) == NoteCB(kind="extend", ref=12)


def test_the_subscription_button_keeps_the_old_data():
    m = actions.markup(("open:subscription", "do:extend"), {"profile": {"id": 3, "name": "P"}})
    assert _data(m)[0] == [NoteCB(kind="sub", ref=0).pack()] and _layout(m)[-1] == [chat.HIDE]


def test_the_menu_result_has_no_hide():
    m = actions.markup(("open:menu",), {})
    assert _layout(m) == [[chat.TO_MENU]] and _data(m) == [[UpdateCB(action="menu").pack()]]


def test_retry_and_menu_stand_in_one_row_like_the_fleet_result():
    m = actions.markup(("do:fleet_retry", "open:menu"), {"run": 4})
    assert _layout(m) == [[notice.RETRY, chat.TO_MENU]]
    assert _data(m) == [[UpdateCB(action="retry").pack(), UpdateCB(action="menu").pack()]]


def test_update_and_mute_stand_in_one_row_and_the_update_carries_the_announced_tag():
    m = actions.markup(("do:update", "do:update_mute"), {"version": "v5.0.1"})
    assert _layout(m) == [[notice.UPDATE, notice.MUTE], [chat.HIDE]]
    assert UpdateCB.unpack(_data(m)[0][0]) == UpdateCB(action="install", tag="v5.0.1")
    assert _data(m)[0][1] == "upd:mute"


def test_grace_shows_the_days_of_the_event():
    m = actions.markup(("do:grace",), {"profile": {"id": 5, "name": "P"}, "grace_days": 3})
    assert _layout(m) == [[notice.grace(3)], [chat.HIDE]]
    assert GraceCB.unpack(_data(m)[0][0]) == GraceCB(action="take", ref=5)


def test_private_dns_keeps_three_decisions():
    m = actions.markup(("do:private_dns",), {"address": "192.0.2.1"})
    assert _data(m) == [[SetCB(sec="dns", act="do", key="now").pack()],
                        [SetCB(sec="dns", act="do", key="later").pack(),
                         SetCB(sec="dns", act="do", key="never").pack()],
                        [HideCB().pack()]]


def test_restore_puts_cancel_first_and_both_carry_the_print():
    m = actions.markup(("do:restore", "do:restore_drop"), {"fp": "0123456789ab"})
    assert _layout(m) == [[chat.CONFIRM_CANCEL, notice.RESTORE], [chat.HIDE]]
    drop, go = (SetCB.unpack(x) for x in _data(m)[0])
    assert (drop.key, drop.val, go.key, go.val) == ("restore_drop", "0123456789ab", "restore!", "0123456789ab")
    assert m.inline_keyboard[0][1].style == "danger"


def test_device_added_gives_the_issue_row_and_help():
    m = actions.markup(("open:device",), {"device": {"id": 9, "name": "D"}})
    assert [DeviceCB.unpack(x) for x in _data(m)[0]] == [DeviceCB(action=a, device_id=9)
                                                         for a in ("gen_link", "gen_qr", "gen_file")]
    assert _data(m)[1] == [HelpCB(platform="root").pack()] and _layout(m)[2] == [chat.HIDE]


def test_lost_rows_opens_the_snapshot_only_when_there_is_one():
    param = links.build("snap", key="abcde12345")
    m = actions.markup(("open:lost_rows",), {}, param)
    assert ListCB.unpack(_data(m)[0][0]) == ListCB(kind="snap", key="abcde12345", new=1)
    assert _layout(actions.markup(("open:lost_rows",), {})) == [[chat.HIDE]]


def test_an_action_outside_the_table_is_logged_and_gets_no_button(caplog):
    with caplog.at_level(logging.WARNING, logger="awgbot.bot.events"):
        m = actions.markup(("do:nothing",), {})
    assert _layout(m) == [[chat.HIDE]] and "do:nothing" in caplog.text


def test_the_two_new_actions_have_the_old_labels():
    assert _layout(actions.markup(("do:update_mute",), {}))[0] == [notice.MUTE]
    assert _layout(actions.markup(("do:fleet_retry",), {}))[0] == [notice.RETRY]
