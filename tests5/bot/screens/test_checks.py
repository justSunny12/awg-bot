"""Проверки записи снимка: каждое правило ловит нарушение и пропускает границу.

Цена ошибки: проверка, которая молчит на битой разметке или на пределе Telegram, ставит печать «проверено» на
экран, который Bot API отвергнет, — человек нажал кнопку и не получил ничего; проверка, которая ругается на
законный экран, будет отключена.
"""
from __future__ import annotations

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import show
from awgbot.bot.store import msgs, open_store
from tests5.bot._chat import WHEN, telegram
from tests5.bot.screens.kit import checks, shots
from tests5.bot.screens.kit.tape import Call, Record, Tape

ZONE = {"UTC+5"}


def kb(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def rec(*calls: Call) -> Record:
    return Record(action="> press x", calls=list(calls))


def found(*calls: Call, exc: set[str] | None = None) -> str:
    return "\n".join(checks.problems("adm.x", rec(*calls), exc or ()))


# ── HTML ─────────────────────────────────────────────────────────────────────

def test_project_markup_is_accepted():
    text = ("⚙️ <b>Настройки</b> · v1.2.3\n<i>курсив</i> <code>192.0.2.2</code> &lt;5 мин &amp; ещё\n"
            '<a href="https://t.me/test_bot?start=sub">💳 Подписка</a>\n'
            "<blockquote expandable>Подробнее <b>жирно</b></blockquote>\n<tg-spoiler>DUMMY</tg-spoiler> <s>x</s>"
            ' <u>y</u>\n<pre>a</pre> <code class="language-sh">ls</code> &#8212; &#x2014; &quot;')
    assert checks.html_problems(text) == []


@pytest.mark.parametrize("text, what", [
    ("Порог <5 мин", "неэкранированный «<»"),
    ("RAM <b>80%</b> & диск", "неэкранированный «&»"),
    ("<div>x</div>", "тег <div>"),
    ("<b>жирно", "незакрытые"),
    ("<b><i>x</b></i>", "без пары"),
    ("x</b>", "без пары"),
    ('<a href="https://example.org" onclick="y">x</a>', "атрибут onclick"),
    ("<blockquote expandable>x</blockquote foo>", "атрибуты у закрывающего"),
])
def test_broken_markup_is_caught(text, what):
    assert any(what in p for p in checks.html_problems(text)), checks.html_problems(text)


def test_unescaped_text_on_a_screen_fails_the_record():
    out = checks.problems("adm.x", rec(Call("= edit #1", "👤 <b>Профиль</b> Вася <3")))
    assert out and "неэкранированный «<»" in out[0], out


# ── пределы Telegram ─────────────────────────────────────────────────────────

def test_text_length_is_one_to_4096_after_markup_is_parsed():
    assert found(Call("= edit #1", "<b>" + "x" * 4090 + "</b>&amp;&lt;" + "y" * 4)) == ""
    assert "длина 4097 вне 1…4096" in found(Call("+ send #2", "x" * 4097))
    assert "длина 0 вне 1…4096" in found(Call("+ send #2", "<b></b>"))


def test_a_caption_is_up_to_1024_and_may_be_empty():
    assert found(Call("+ document #2", "y" * 1024, caption=True), Call("+ document #3", "", caption=True)) == ""
    assert "длина 1025 вне 1…1024" in found(Call("+ document #2", "y" * 1025, caption=True))


def test_toast_is_counted_in_utf16_units_and_carries_no_markup():
    assert found(Call("~ x", toast="🔁" * 100)) == ""
    assert "всплывашка 202 > 200" in found(Call("~ x", toast="🔁" * 101))
    assert "разметка во всплывашке" in found(Call("~ <b>ok</b>", toast="<b>ok</b>"))
    assert "разметка во всплывашке" in found(Call("~ a &amp; b", toast="a &amp; b"))


def test_callback_data_is_one_to_64_bytes():
    assert found(Call("= edit #1", "ok", markup=kb([("a", "s:" + "я" * 31)]))) == ""          # 64 байта
    assert "65 байт вне 1…64" in found(Call("= edit #1", "ok", markup=kb([("a", "s:" + "я" * 31 + "z")])))


def test_rows_are_up_to_ten():
    assert found(Call("= edit #1", "ok", markup=kb(*[[(str(i), f"m:{i}")] for i in range(10)]))) == ""
    assert "рядов 11 > 10" in found(Call("= edit #1", "ok", markup=kb(*[[(str(i), f"m:{i}")] for i in range(11)])))


def test_start_payload_to_the_bot_follows_the_grammar():
    ok = '<a href="https://t.me/test_bot?start=' + "a" * 64 + '">x</a>'
    assert found(Call("= edit #1", ok)) == ""
    assert "payload /start 'dev.7'" in found(Call("= edit #1", '<a href="https://t.me/test_bot?start=dev.7">x</a>'))
    assert "payload /start" in found(Call("= edit #1", '<a href="https://t.me/test_bot?start=' + "a" * 65 + '">x</a>'))
    assert found(Call("= edit #1", '<a href="https://t.me/other_bot?start=dev.7">x</a>')) == "", "чужой бот — не наш payload"


# ── раскладка ────────────────────────────────────────────────────────────────

def test_a_label_in_a_row_of_two_is_up_to_18_visible_characters():
    ok = Call("= edit #1", "ok", markup=kb([("☑️ Аварии на e-mail", "m:a"), ("⬅️ Назад", "m:b")]))
    assert found(ok) == "" and checks.label_len("☑️ Аварии на e-mail") == 18
    long = Call("= edit #1", "ok", markup=kb([("🔔 Уведомления по событиям", "m:a"), ("⬅️ Назад", "m:b")]))
    assert "подпись «🔔 Уведомления по событиям»" in found(long)
    alone = Call("= edit #1", "ok", markup=kb([("🔔 Уведомления по событиям", "m:a")]))
    assert found(alone) == "", "в ряду из одной кнопки предела нет"


def test_a_label_exception_allows_only_the_named_label():
    r = rec(Call("= edit #1", "ok", markup=kb([("☑️ Длинная подпись кнопки", "m:a"), ("⬅️ Назад", "m:b")])),
            Call("= edit #1", "ok", markup=kb([("☑️ Другая длинная кнопка", "m:a"), ("⬅️ Назад", "m:b")])))
    out = checks.problems("adm.x", r, {"☑️ Длинная подпись кнопки"})
    assert len(out) == 1 and "Другая длинная" in out[0], out
    assert len(checks.problems("adm.x", r)) == 2
    assert checks.long_labels(r) == {"☑️ Длинная подпись кнопки", "☑️ Другая длинная кнопка"}


def test_an_exception_of_a_shot_that_nothing_needs_fails_the_shot():
    long, plain = "☑️ Длинная подпись кнопки", "В субботу с 02:00 до 03:00"
    r = rec(Call("= edit #1", plain, markup=kb([(long, "m:a"), ("⬅️ Назад", "m:b")])))
    assert shots.problems(shots.Shot("adm.x", "admin", (), labels=frozenset({long}), times=frozenset({plain})), r) == []
    idle = shots.problems(shots.Shot("adm.x", "admin", (), labels=frozenset({long, "нет такой"}),
                               times=frozenset({plain, "в 05:00"})), r)
    assert idle == ["adm.x: исключение больше не нужно — ['в 05:00', 'нет такой']"]


def test_confirmation_is_cancel_first_and_cancel_is_never_red():
    red = InlineKeyboardButton(text="⬅️ Отмена", callback_data="m:b", style="danger")
    red_x = InlineKeyboardButton(text="✖️ Отмена", callback_data="m:b", style="danger")
    out = checks.problems("adm.x", rec(
        Call("= edit #1", "ok", markup=kb([("🗑 Удалить", "m:a"), ("⬅️ Отмена", "m:b")])),
        Call("= edit #1", "ok", markup=InlineKeyboardMarkup(inline_keyboard=[
            [red, InlineKeyboardButton(text="🗑 Удалить", callback_data="m:a")]])),
        Call("= edit #1", "ok", markup=InlineKeyboardMarkup(inline_keyboard=[[red_x]])),
        Call("= edit #1", "ok", markup=kb([("5", "m:5"), ("10", "m:10")], [("✏️ Другое", "m:o"), ("⬅️ Отмена", "m:b")])),
        Call("= edit #1", "ok", markup=kb([("✏️ Другое", "m:o"), ("⬅️ Отмена", "m:b")])),
        Call("= edit #1", "ok", markup=kb([("⬅️ Отмена", "m:b"), ("🗑 Удалить", "m:a")])),
    ), {})
    assert len(out) == 3, out
    assert "подтверждение не вида [⬅️ Отмена][действие]: ['🗑 Удалить', '⬅️ Отмена']" in out[0]
    assert "«⬅️ Отмена» красная" in out[1] and "«✖️ Отмена» красная" in out[2]


def test_house_icon_is_refused_and_circles_belong_only_to_object_state():
    out = checks.problems("adm.x", rec(
        Call("= edit #1", "ok", markup=kb([("🏠 В меню", "m:main")])),
        Call("= edit #1", "ok", markup=kb([("🟢 Уведомления", "set:notify")])),
        Call("= edit #1", "ok", markup=kb([("🟢 iPhone", "d:open:1")], [("🔴 Выключить", "set:rt:toggle")])),
    ), {})
    assert len(out) == 3, out
    assert "«🏠»" in out[0] and "кружок вместо ✅/☑️ на кнопке «🟢 Уведомления»" in out[1]
    assert "«🔴 Выключить»" in out[2]
    assert checks.circle_actions_seen(rec(Call("= edit #1", "ok", markup=kb([("🟢 iPhone", "d:open:1")])))) == set()


def test_a_list_snapshot_link_needs_hide_or_a_live_menu():
    link = '<a href="https://t.me/test_bot?start=list-snap-k1">и ещё 4</a>'
    bare = Call("+ send #1 → чат пользователь", link)
    hide = Call("+ send #2", link, markup=kb([("Скрыть", "hd")]))
    toast = Call("~ " + link, link, toast=link)
    out = checks.listmsg_problems("adm.x", rec(bare, hide, toast))
    assert out == ["adm.x + send #1 → чат пользователь: ссылка на снимок без «Скрыть» и не на живом меню"]


def test_a_menu_with_a_note_is_not_dimmed_whole():
    off = [Call("- markup off #2"), Call("- markup off #3")]
    noted = Record(action="> press x", calls=[], everything=off, notes={2: "✅ ok"})
    out = checks.listmsg_problems("adm.x", noted)
    assert len(out) == 1 and out[0].startswith("adm.x - markup off #2:")
    assert checks.listmsg_problems("adm.x", Record(action="> press x", everything=off)) == []


def test_a_foreign_chat_line_is_not_taken_for_a_noted_menu_of_the_shot_chat():
    foreign = Record(action="> press x", everything=[Call("- markup off #2 → чат админ")], notes={2: "✅ ok"})
    assert checks.listmsg_problems("adm.x", foreign) == []


@pytest.mark.parametrize("how", ["dim", "retire"])
async def test_a_noted_menu_dimmed_instead_of_retired_is_caught_on_the_tape(tmp_path, how):
    ch = 1000
    db = open_store(tmp_path / "ui")
    try:
        bot, tg = telegram()
        menu = tg.post(ch, "✅ ok\n\nm", kb([("a", "m:a")]))
        msgs.put(db, ch, menu, "2026-11-01T00:00:00+00:00", "✅ ok\n\nm", None, [], "✅ ok", now=WHEN)
        tape = Tape(tg, ch)
        tape.step("> press m:a", pressed=menu)
        if how == "dim":
            await show.dim(bot, ch, menu)
        else:
            await show.retire(bot, db, ch, menu)
        r = tape.record()
        r.notes = shots.notes_of(tape, db, ch)
        out = checks.listmsg_problems("adm.x", r)
    finally:
        db.close()
    if how == "dim":
        assert r.notes == {1: "✅ ok"} and len(out) == 1 and out[0].startswith("adm.x - markup off #1:")
    else:
        assert out == [] and [c.head for c in r.calls] == ["= edit #1"]


# ── метки пояса ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "обновлено в 12:00 (UTC+5)", "тихие часы 20:00–07:00 (UTC+5)", "1-е, 12:00 → 5-е, 03:00 (UTC+5)",
    '<a href="x">12:00:15 (UTC+5)</a>', "Asia/Yekaterinburg (UTC+5)", "<code>12:00</code>",
    "<blockquote>в 12:00</blockquote>",
])
def test_time_with_its_zone_label_passes(text):
    assert checks.time_problems_in(text, ZONE) == []


@pytest.mark.parametrize("text, what", [
    ("обновлено в 12:00", "время без метки пояса"),
    ("обновлено в 12:00 (UTC+3)", "метка UTC+3 вместо UTC+5"),
    ("до 12.10 (UTC+5)", "метка не у времени"),
    ("<blockquote expandable>в 12:00</blockquote>", "время без метки пояса"),
])
def test_time_without_its_label_is_caught(text, what):
    assert any(what in p for p in checks.time_problems_in(text, ZONE)), checks.time_problems_in(text, ZONE)


def test_a_time_label_exception_is_counted_as_used():
    r = rec(Call("+ send #1", "В субботу с 02:00 до 03:00 работы"), Call("~ в 09:00", toast="в 09:00"))
    out, used = checks.time_problems("adm.bc.send", r, {"В субботу с 02:00 до 03:00"}, ZONE)
    assert used == {"В субботу с 02:00 до 03:00"}
    assert out == ["adm.bc.send ~ в 09:00 (всплывашка): время без метки пояса: в 09:00"]


# ── метка «-n» ───────────────────────────────────────────────────────────────

def _link(p: str) -> str:
    return f'<a href="https://t.me/test_bot?start={p}">x</a>'


def test_new_mark_belongs_to_notifications_only():
    def screen(p: str) -> bool:
        return p in ("online", "cl-3")
    note_ok, note_bare, note_odd = _link("cl-3-n"), _link("cl-3"), _link("zzz")
    on_screen_marked, on_screen = _link("online-n"), _link("online")
    r = rec(*(Call(f"+ send #{i}", b) for i, b in enumerate(
        (note_ok, note_bare, note_odd, on_screen_marked, on_screen), start=1)))
    out = checks.mark_problems("adm.x", r, {note_ok, note_bare, note_odd}, screen)
    assert out == ["adm.x + send #2: ссылка уведомления без метки «-n»: cl-3",
                   "adm.x + send #3: ссылка уведомления вне грамматики экранов: zzz",
                   "adm.x + send #4: метка «-n» вне уведомления: online-n"]
