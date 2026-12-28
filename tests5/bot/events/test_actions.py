"""Кнопки уведомления по действиям строки: раскладка и данные кнопок — как у выпущенного бота."""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from awgbot.agent.kernel.events.adopt import ROUTED
from awgbot.bot.callbacks import DeviceCB, GraceCB, GuideCB, HideCB, NoteCB, RemarksCB, SetCB, UpdateCB
from awgbot.bot.events import actions, compose
from awgbot.proto import events_load as el
from awgbot.render import chat, notice
from tests5.bot.events._kit import event, sample_fields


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


@pytest.mark.parametrize("slot", [None, 3], ids=["server", "gateway"])
def test_the_startup_remarks_button_names_who_said_them_and_which(slot):
    row = replace(event("evt_health_startup_remarks"), slot=slot)
    m = compose.keyboard(row, {"remarks": [], "mark": "0123456789ab"})
    assert _layout(m) == [[notice.REMARKS_MUTE], [chat.HIDE]]
    assert RemarksCB.unpack(_data(m)[0][0]) == RemarksCB(slot=slot or 0, mark="0123456789ab")


def test_a_button_kept_under_a_gateway_event_carries_its_slot():
    """Сервер оставляет событию шлюза только эти кнопки: без номера шлюза нажатие исполнилось бы на сервере."""
    for action in ROUTED:
        own, far = (_data(actions.markup((action,), {actions.BY: slot, "mark": "a1"}))[0][0] for slot in (0, 3))
        assert own != far, action


def test_grace_shows_the_days_of_the_event():
    m = actions.markup(("do:grace",), {"profile": {"id": 5, "name": "P"}, "grace_days": 3})
    assert _layout(m) == [[notice.grace(3)], [chat.HIDE]]
    assert GraceCB.unpack(_data(m)[0][0]) == GraceCB(action="take", ref=5)


def test_private_dns_keeps_three_decisions():
    m = actions.markup(("do:private_dns",), {"address": "192.0.2.1"})
    assert _data(m) == [[SetCB(sec="dns", act="do", key="now").pack()],
                        [SetCB(sec="dns", act="do", key="later").pack(),
                         SetCB(sec="dns", act="do", key="never").pack()]]




def test_device_added_gives_the_issue_row_and_help():
    m = actions.markup(("open:device",), {"device": {"id": 9, "name": "D"}})
    assert [DeviceCB.unpack(x) for x in _data(m)[0]] == [DeviceCB(action=a, device_id=9)
                                                         for a in ("gen_link", "gen_qr", "gen_file")]
    assert _data(m)[1] == [GuideCB(guide="root", dev=9).pack()] and _layout(m)[2] == [chat.HIDE]


def test_the_restore_report_gets_no_list_button():
    # весь список не вставших — ссылкой «и ещё N» в тексте отчёта (`snaps.lost_rows`), не кнопкой: кнопка правила бы
    # сам отчёт экраном снимка
    acts = el.catalog()["evt_backup_restore_done"].resolved("").actions
    assert acts == () and _layout(actions.markup(acts, {})) == [[chat.HIDE]]


def test_an_action_outside_the_table_is_logged_and_gets_no_button(caplog):
    with caplog.at_level(logging.WARNING, logger="awgbot.bot.events"):
        m = actions.markup(("do:nothing",), {})
    assert _layout(m) == [[chat.HIDE]] and "do:nothing" in caplog.text


def test_the_two_new_actions_have_the_old_labels():
    assert _layout(actions.markup(("do:update_mute",), {}))[0] == [notice.MUTE]
    assert _layout(actions.markup(("do:fleet_retry",), {}))[0] == [notice.RETRY]


@pytest.mark.parametrize("acts", [("do:private_dns",),
                                  ("open:menu",)])
def test_decisions_and_the_menu_result_have_no_hide(acts):
    assert [HideCB().pack()] not in _data(actions.markup(acts, {"fp": "0123456789ab"}))


def test_the_buttons_keep_the_data_of_the_released_notices():
    retry = actions.markup(("do:gateway_retry",), {"slot": {"id": 4, "name": "G"}})
    assert NoteCB.unpack(_data(retry)[0][0]) == NoteCB(kind="gw_retry", ref=4) and _layout(retry)[0] == [notice.RETRY]
    assert _data(actions.markup(("open:unassigned",), {}))[0] == [NoteCB(kind="unassigned", ref=0).pack()]
    assert _data(actions.markup(("do:migration_prepare",), {}))[0] == \
        [SetCB(sec="mig_prep", act="do", key="go").pack()]
    assert _data(actions.markup(("do:migration_start",), {}))[0] == [SetCB(sec="mig", act="do", key="start").pack()]


def test_there_is_no_answer_button_for_gateway_questions():
    """Вопросов на шлюзе нет: ни действия каталога, ни кнопки «Ответить» под уведомлением."""
    assert "do:answer" not in actions.TABLE
    assert not any("do:answer" in rec.resolved(v).actions for rec in el.catalog().values() for v in ("", *rec.variants))


def test_the_grace_offer_keeps_grace_subscription_hide_like_the_released_bot():
    row = event("evt_subscription_expires_soon", "grace_offer", "user")
    fields = sample_fields("evt_subscription_expires_soon", "grace_offer") | {"grace_days": 3}
    m = actions.markup(row.actions, fields)
    assert _layout(m) == [[notice.grace(3)], [notice.SUBSCRIPTION], [chat.HIDE]]


@pytest.mark.parametrize("variant,label", [("interface_pending", notice.MIGRATION_PREPARE),
                                           ("ready", notice.MIGRATION_START)])
def test_each_migration_variant_carries_only_its_own_button(variant, label):
    row = event("evt_migration_needed", variant)
    assert _layout(actions.markup(row.actions, {})) == [[label], [chat.HIDE]]


def test_the_gateway_not_back_word_has_the_retry_of_the_fleet_above_hide():
    """Кнопка начинает ход к выпуску, названному в сообщении, — не «последний ход, каким бы он ни был»."""
    row = event("evt_gateway_revert_failed", "run")
    m = actions.markup(row.actions, {"slot": {"id": 4, "name": "G"}, "version": "5.0.2"})
    assert _layout(m) == [[notice.UPDATE_ALL], [chat.HIDE]]
    assert UpdateCB.unpack(_data(m)[0][0]) == UpdateCB(action="go", tag="5.0.2")


def test_the_gateway_not_back_after_the_server_retries_the_gateway_first_then_the_fleet():
    """Возврат вслед за сервером мог не пройти по временной причине — повтор этого шлюза идёт первым, парк вперёд —
    вторым путём; у слова после хода повтора шлюза нет (его запись ведёт ход)."""
    row = event("evt_gateway_revert_failed", "back")
    m = actions.markup(row.actions, {"slot": {"id": 4, "name": "G"}, "version": "5.0.2"})
    assert _layout(m) == [[notice.RETRY], [notice.UPDATE_ALL], [chat.HIDE]]
    assert NoteCB.unpack(_data(m)[0][0]) == NoteCB(kind="gw_retry", ref=4)
    assert UpdateCB.unpack(_data(m)[1][0]) == UpdateCB(action="go", tag="5.0.2")
    assert "do:gateway_retry" not in event("evt_gateway_revert_failed", "run").actions
