"""Разборы отправленного HTML и клавиатуры (`lists/msgs/scan`): ключи ссылок на снимки, снятие мёртвой ссылки
подписью, клавиатура записи и ряд «Скрыть».

Цена ошибки: ссылка на экран профиля или шлюза, принятая за снимок, — запись держит чужой «ключ»; снятая живая
ссылка — список больше не открыть; снятая вместе со «Скрыть» соседняя кнопка — уведомление теряет «⏱ Продлить».
"""
from __future__ import annotations

import json

import pytest

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton

from awgbot.bot.lists.msgs import scan
from awgbot.bot.store.msgs import HIDE_CB, KEEP_CB, kb_keeps
from awgbot.render import links
from awgbot.render.textfmt import rich as blocks
from awgbot.render.textfmt.base import deep_link
from tests5.bot._msgs import EXTEND, HIDE, MENU, Rig, kb_json

K1, K2 = "abcdefghij", "0123456789"


def _kb(*rows: list[tuple[str, str]]) -> str:
    return json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in r] for r in rows]})


def test_keys_finds_both_snapshot_links_with_the_new_mark_in_order():
    html = f"Итог {Rig.link(K2, new=True)} и {Rig.link(K1)}"
    assert scan.keys(html) == [K2, K1]


def test_profile_and_gateway_list_links_are_not_snapshot_keys():
    html = deep_link("awgtest_bot", links.build("gwnets", ref=3), "и ещё 4") + \
        deep_link("awgtest_bot", links.param(links.CL, 7), "Боря")
    assert scan.keys(html) == []


def test_keys_of_empty_text_and_repeated_link():
    assert scan.keys("") == [] and scan.keys(None) == []
    assert scan.keys(Rig.link(K1) + Rig.link(K1, new=True)) == [K1]


def test_strip_of_one_of_two_links_keeps_the_other_alive_and_the_visible_text_the_same():
    html = f"Итог {Rig.link(K1, 'и ещё 20')} и {Rig.link(K2, 'и ещё 27', new=True)}"
    out = scan.strip(html, [K1])
    assert scan.keys(out) == [K2] and out.startswith("Итог и ещё 20 и ")


def test_strip_keeps_an_escaped_label_escaped():
    out = scan.strip(Rig.link(K1, "a <b> & c"), [K1])
    assert out == "a &lt;b&gt; &amp; c"


def test_strip_twice_changes_nothing_more_and_nothing_dead_changes_nothing():
    html = f"x {Rig.link(K1)} y"
    once = scan.strip(html, [K1])
    assert scan.strip(once, [K1]) == once
    assert scan.strip(html, []) == html and scan.strip(html, None) == html and scan.strip(None, [K1]) == ""


def test_without_hide_of_a_lone_hide_is_no_keyboard_at_all():
    assert scan.without_hide(kb_json(HIDE)) == ""


def test_without_hide_keeps_the_action_row_above():
    got = json.loads(scan.without_hide(kb_json(EXTEND)))["inline_keyboard"]
    assert [[b["callback_data"] for b in r] for r in got] == [["ext:take:5"]]


def test_without_hide_keeps_the_menu_row_and_a_neighbour_in_the_same_row():
    kb = _kb([("👥", "m:users")], [("⬅️", "m:main"), ("Скрыть", HIDE_CB)])
    got = json.loads(scan.without_hide(kb))["inline_keyboard"]
    assert [[b["callback_data"] for b in r] for r in got] == [["m:users"], ["m:main"]]


def test_without_hide_of_empty_or_garbage_is_empty():
    assert scan.without_hide("") == "" and scan.without_hide(None) == "" and scan.without_hide("{") == ""


def test_kb_json_round_trips_and_ignores_non_inline_keyboards():
    assert scan.markup_from(scan.kb_json(MENU)) == MENU
    reply = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="a")]])
    assert scan.kb_json(reply) == "" and scan.kb_json(None) == ""
    assert scan.kb_json(InlineKeyboardMarkup(inline_keyboard=[])) == ""
    assert scan.markup_from("") is None and scan.markup_from("[") is None and scan.markup_from("{}") is None


def test_has_hide_and_has_action():
    assert scan.has_hide(kb_json(HIDE)) and not scan.has_action(kb_json(HIDE))
    assert scan.has_hide(kb_json(EXTEND)) and scan.has_action(kb_json(EXTEND))
    assert not scan.has_hide(kb_json(MENU)) and scan.has_action(kb_json(MENU))
    one = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="x", callback_data=HIDE_CB)]])
    assert scan.has_hide(kb_json(one))


@pytest.mark.parametrize("data", [HIDE_CB, KEEP_CB])
def test_both_hides_are_hides_and_only_one_keeps_the_message(data):
    kb = _kb([("👥", "m:users")], [("Скрыть", data)])
    assert scan.has_hide(kb) and scan.has_action(kb) and not scan.has_action(_kb([("Скрыть", data)]))
    assert scan.without_hide(kb) == scan.without_hide(_kb([("👥", "m:users")]))
    assert kb_keeps(kb) is (data == KEEP_CB)


# ── богатое сообщение ──

def test_a_door_to_a_snapshot_is_a_key_and_other_doors_are_not():
    html = blocks.para(Rig.door(K2, new=True), Rig.door(K1), blocks.go(links.build("gwnets", ref=3), "a"),
                       blocks.go(links.param(links.CL, 7), "b"), blocks.word("c", links.build(scan.SNAP, key="k" * 10)))
    assert scan.keys(html) == [K2, K1]


def test_strip_leaves_the_label_of_the_dead_door_and_the_other_buttons():
    html = blocks.para(Rig.door(K1, "a <b> & c"), Rig.door(K2)) + blocks.row(blocks.button("d", "x"))
    left = blocks.para("a &lt;b&gt; &amp; c", Rig.door(K2)) + blocks.row(blocks.button("d", "x"))
    assert scan.strip(html, [K1]) == left and scan.strip(left, [K1]) == left


def test_a_rich_body_is_told_from_a_plain_text_by_its_door():
    assert scan.is_rich(blocks.para(Rig.door(K1)))
    assert not scan.is_rich(Rig.link(K1, "<tg-button >")) and not scan.is_rich("") and not scan.is_rich(None)
