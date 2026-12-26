"""Что помещается в строку на телефоне: ряд кнопок и путь экрана.

Цена ошибки: подпись, срезанная телефоном, — кнопка, по которой не понять, что она делает; путь в две строки или без
имени предмета — не видно, чей это экран.
"""
from __future__ import annotations

import pytest

from awgbot.render.textfmt import fit, rich
from awgbot.render.textfmt.fit import Step



@pytest.mark.parametrize("n, chars", [(2, 16), (3, 9), (4, 6)])
def test_the_limits_are_those_of_the_phone_ruler(n, chars):
    ruler = [f"🟡 {k} Истекают профили друзей"[:k] for k in (chars, chars + 1)]     # ею и снимали: в начале — её длина
    assert fit.fits([ruler[0]] * n) and not fit.fits([ruler[1]] * n)


def test_a_single_button_takes_any_label():
    assert fit.fits(["Ш" * 60]) and fit.fits([])


@pytest.mark.parametrize("labels, want", [
    ([], []), (["🔗 Ссылка", "🔳 QR", "📄 Файл"], [3]), (["1", "2", "3", "5", "10", "∞"], [6]),
    (["✅ Уведомить", "✏️ Другое", "Отмена"], [2, 1]), (["🔁 Новое приглашение", "✏️ Имя"], [1, 1]),
    (["✅ Остаток: сохранить", "✅ Уведомить", "Отмена"], [1, 2]), (["Неделями"] * 4, [2, 2])])
def test_a_row_breaks_where_a_label_would_be_cut(labels, want):
    assert fit.split_row(labels) == want


def test_a_flag_is_one_icon_and_the_variant_mark_is_nothing():
    assert fit.label_width("🇷🇺") < 1.3 and fit.label_width("✏️") == fit.label_width("✏")


def test_the_row_block_breaks_itself_and_keeps_the_order():
    buttons = [rich.button(t, f"x:{i}") for i, t in enumerate(["✅ Увед & <B>", "✏️ Другое", "Отмена"])]
    assert rich.row(*buttons) == rich.row(*buttons[:2]) + rich.row(buttons[2])
    assert rich.row(*buttons[:2]).count("<tg-button-row>") == 1, "мерится подпись, а не её разметка"


# ── путь ─────────────────────────────────────────────────────────────────────
HOME, ROOT, MENU = Step("Главная", "m:main"), Step("Профили", "m:p"), Step("Настройки шлюза", "g:s")
SUBJ, LAST = Step("Ксюша", "c:1", subject=True), Step("Устройства")


def names(*steps: Step, tail: str = "") -> list[str | None]:
    return [None if s is None else s.label for s in fit.fold_path(steps, tail)]


def width(line: list[str | None], tail: str = "") -> int:
    return sum(3 + len(x or "…") for x in line) - 3 + (3 + len(tail) if tail else 0)


def test_a_path_that_fits_is_whole():
    assert names(HOME, ROOT, SUBJ) == ["Главная", "Профили", "Ксюша"]


def test_the_beginning_is_cut_and_never_the_middle():
    assert names(HOME, ROOT, SUBJ, tail="12 из 15, стр. 3") == [None, "Профили", "Ксюша"]
    assert names(HOME, ROOT, SUBJ, MENU) == [None, "Профили", "Ксюша", "Настройки шлюза"]
    assert names(HOME, ROOT, SUBJ, MENU, tail="12") == [None, "Ксюша", "Настройки шлюза"]
    assert names(ROOT, Step("Уведомления", "s:n"), Step("События профилей")) == [None, "Уведомления", "События профилей"]


@pytest.mark.parametrize("tail", ["", "12 из 15", "x" * 40])
@pytest.mark.parametrize("above", [(HOME,), (HOME, ROOT), (HOME, ROOT, SUBJ), (ROOT, MENU, MENU, MENU), (ROOT, SUBJ, MENU, MENU)])
def test_the_previous_screen_is_always_there(above, tail):
    """Без него вернуться на шаг назад можно только по всему пути заново."""
    got = fit.fold_path((*above, LAST), tail)
    assert got[-1] == LAST and got[-2] is not None and got[-2].data == above[-1].data
    assert None not in got[1:], "срезана середина, а не начало"


def test_the_nearest_subject_stays_while_its_name_can_give_way():
    """Чьи это настройки, видно, пока имя можно укоротить; предмет дальше от экрана уходит первым."""
    phone = Step("Телефон Марины", "d:1", subject=True)
    assert names(HOME, SUBJ, ROOT, phone, LAST) == [None, "Телефон Марины", "Устройства"]
    site, menu = Step("ЕК-22П10-склад", "g:1", subject=True), Step("Настройки", "g:s")
    got = names(ROOT, site, menu, Step("SSH-доступ"))
    assert got == [None, "ЕК-22П1…", "Настройки", "SSH-доступ"] and width(got) <= fit.PATH_MAX
    assert names(ROOT, site, MENU, Step("SSH-доступ")) == [None, "Настройки шлюза", "SSH-доступ"], "имя короче предела"


def test_the_border_of_the_line_is_counted_with_the_separators_and_the_tail():
    label = "x" * (fit.PATH_MAX - len("Главная › Профили › "))
    assert names(HOME, ROOT, Step(label)) == ["Главная", "Профили", label]
    assert names(HOME, ROOT, Step(label + "x")) == [None, "Профили", label + "x"]
    assert names(HOME, ROOT, Step(label[4:]), tail="1") == ["Главная", "Профили", label[4:]]
    assert names(HOME, ROOT, Step(label[3:]), tail="1") == [None, "Профили", label[3:]]


def test_a_long_name_is_cut_only_in_a_subject():
    name = "и" * (fit.NAME_MAX + 1)
    assert names(HOME, Step(name, "c:1", subject=True), LAST)[-2] == "и" * (fit.NAME_MAX - 1) + "…"
    assert names(HOME, Step(name[1:], "c:1", subject=True))[-1] == name[1:]
    assert names(HOME, Step(name))[1] == name


def test_the_path_block_links_all_but_the_last():
    want = rich.para(rich.word("Главная", "m:main") + rich.STEP + rich.word("A & <B>", "c:1") + rich.STEP + "<b>Устройства</b> · &lt; 5")
    assert rich.path(HOME, Step("A & <B>", "c:1", subject=True), LAST, tail="< 5") == want


@pytest.mark.parametrize("count, page, tail", [("25", "стр. 3 из 3", "25 · стр. 3 из 3"), ("13 из 15", "стр. 1 из 2", "стр. 1 из 2"),
                                               ("13 из 15", "", "13 из 15"), ("", "стр. 1 из 2", "стр. 1 из 2")])
def test_the_count_gives_way_to_the_page_that_does_not_fit_beside_it(count, page, tail):
    here = Step("Профили") if count == "25" else LAST
    assert fit.fold_tail((HOME, here), count, page) == tail
    assert rich.path(HOME, here, tail=count, page=page) == rich.path(HOME, here, tail=tail)


def test_a_page_too_long_for_its_words_is_told_by_numbers():
    here = Step("Ещё не переехали")
    assert fit.fold_tail((HOME, ROOT, here), "61", "стр. 2 из 7") == "2/7"
    assert fit.fold_tail((HOME, ROOT, here), "61", "") == "61"


def test_the_last_name_gives_way_when_nothing_else_is_left_to_fold():
    who = Step("Администратор", subject=True)
    got = names(HOME, ROOT, who, tail="сентябрь")
    assert got == [None, "Профили", "Администрат…"] and width(got, "сентябрь") <= fit.PATH_MAX
    # не имя не режется, а имя — не короче предела
    assert names(HOME, ROOT, Step("Администратор"), tail="сентябрь" * 2)[-1] == "Администратор"
    assert len(names(HOME, ROOT, who, tail="сентябрь" * 4)[-1]) == fit.NAME_MIN


def test_a_name_is_not_cut_for_the_count_or_for_the_words_of_the_page():
    who = Step("и" * fit.NAME_MAX, subject=True)
    tail = fit.fold_tail((HOME, ROOT, who), "61", "стр. 2 из 7")
    assert tail == "2/7" and names(HOME, ROOT, who, tail=tail)[-1] == who.label


def test_the_fold_mark_is_not_a_link():
    got = rich.path(HOME, ROOT, SUBJ, Step("Сервис", "s:v"), LAST)
    assert got.count("<tg-button ") == 2 and got.count(rich.MORE) == 1
