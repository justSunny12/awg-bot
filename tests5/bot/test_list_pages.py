"""Страницы экрана «весь список» (`bot/lists/page.py`): бюджет 3500 единиц UTF-16 видимого
текста, не больше 30 строк и 90 сущностей разметки на страницу, метка «стр. k из m»;
упаковка колбэков экрана «весь список» и его листания в 64 байта.

Слова (подписи листания, метка страницы) сверяются с исходником тега `v4.2.0` — читаются из тега.

Цена ошибки: страница, переросшая 4096 знаков, — отказ Bot API «message is too long», и список не открывается
вовсе; строка, потерянная или повторённая на стыке страниц, — подсеть или имя, которых человек не увидит;
«стр. 1 из 1» на коротком списке — шум; номер страницы за концом — пустой экран вместо последней страницы;
упаковка длиннее 64 байт — aiogram роняет построение всей клавиатуры.
"""
from __future__ import annotations

import ast
import html
import random
import re
import subprocess
from functools import cache

import pytest

from awgbot.bot.callbacks import ListCB, PageCB
from awgbot.bot.keyboards import common as kbm
from awgbot.bot.lists import page as pages
from awgbot.render import chat
from awgbot.render.lists import page_label
from tests5.kit.arch import ROOT

TAG = "v4.2.0"
_TAGS = re.compile(r"<[^>]+>")


@cache
def _tag_tree(path: str) -> ast.Module:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip(f"нет исходника тега {TAG}: {path}")
    return ast.parse(done.stdout)


def _units(text: str) -> int:
    """Видимый текст в единицах UTF-16 — независимо от разбивателя."""
    return len(html.unescape(_TAGS.sub("", text)).encode("utf-16-le")) // 2


# ── слова — те же, что у выпущенного бота ───────────────────────────────────

@pytest.mark.parametrize("ours, name", [("PREV_PAGE", "PREV_LABEL"), ("NEXT_PAGE", "NEXT_LABEL")])
def test_paging_words_are_the_release_words(ours, name):
    for node in _tag_tree("awgbot/bot/keyboards/common.py").body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            assert isinstance(node.value, ast.Constant)
            assert getattr(chat, ours) == node.value.value
            return
    raise AssertionError(f"в теге нет {name}")


def test_the_page_label_is_the_release_label():
    """Метка страницы считается функцией тега на тех же числах — слово и форма те же."""
    fn = next(n for n in _tag_tree("awgbot/bot/lists/page.py").body
              if isinstance(n, ast.FunctionDef) and n.name == "label")
    space: dict[str, object] = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "tag", "exec"), space)   # noqa: S102 — исходник тега
    label = space["label"]
    for cur, total in [(0, 1), (0, 2), (1, 3), (9, 12), (0, 0)]:
        assert page_label(cur, total) == label(cur, total), (cur, total)       # type: ignore[operator]


# ── split ───────────────────────────────────────────────────────────────────

_PIECES = ["🛰", "🔗", "😀", "👨‍👩‍👧", "&amp;", "&lt;", "&gt;", "a", "Я", "10.240.1.0/24", " · ", "ё"]


def _row(rng: random.Random, i: int) -> str:
    """Строка с эмодзи вне BMP, сущностями и разметкой; номер — чтобы склейка различала строки."""
    body = "".join(rng.choice(_PIECES) for _ in range(rng.randint(1, rng.choice([5, 40, 200]))))
    return f"<code>{i}</code> {body} <a href=\"https://t.me/x?start=gw-{i}\">x</a>"


@pytest.mark.parametrize("seed", range(25))
def test_every_page_fits_the_budget_and_pages_glue_back_into_the_list(seed):
    rng = random.Random(seed)
    rows = [_row(rng, i) for i in range(rng.randint(1, 260))]
    head_len = rng.choice([0, 40, 200])
    sep = rng.choice(["\n", "\n\n"])
    got = pages.split(rows, head_len, sep)
    assert sum(got, []) == rows, "страницы подряд — не исходный список"
    for n, chunk in enumerate(got):
        assert chunk, f"пустая страница {n}"
        assert len(chunk) <= pages.MAX_ROWS
        used = head_len + sum(_units(r) for r in chunk) + _units(sep) * (len(chunk) - 1)
        assert used <= pages.BUDGET, f"страница {n}: {used}"
        assert sum(pages.entities(r) for r in chunk) <= pages.MAX_ENTITIES


def test_the_limits_are_the_release_limits():
    assert (pages.BUDGET, pages.MAX_ROWS, pages.MAX_ENTITIES) == (3500, 30, 90)


def test_visible_counts_utf16_units_without_tags_and_with_entities_expanded():
    """Эмодзи вне BMP — две единицы (так считает Telegram), тег — ноль, «&amp;» — одна."""
    assert pages.visible("😀") == 2
    assert pages.visible("<b>ab</b>") == 2
    assert pages.visible("&amp;&lt;") == 2
    assert pages.visible('<a href="https://t.me/x?start=y">я</a>') == 1


def test_thirty_short_rows_fill_one_page_and_the_31st_opens_the_next():
    rows = [f"<code>r{i}</code>" for i in range(31)]
    assert [len(c) for c in pages.split(rows, 10)] == [30, 1]


def test_entities_close_a_page_before_the_rows_do():
    """Три сущности на строку: 90 — предел, тридцать первая сущность-строка уходит на следующую страницу."""
    rows = [f"<code>a{i}</code> <b>b</b> <i>c</i>" for i in range(31)]
    got = pages.split(rows, 0, max_rows=100)
    assert [len(c) for c in got] == [30, 1]
    assert [len(c) for c in pages.split(rows, 0, max_rows=100, head_ents=3)] == [29, 2], "шапка — в пределе страницы"


def test_a_row_longer_than_the_page_is_clipped_not_dropped():
    """Защитно: строка длиннее бюджета обрезается «…» без тегов, а не роняет экран и не теряется."""
    rows = ["до", "<b>" + "x" * 5000 + "</b>", "после"]
    flat = sum(pages.split(rows, 20), [])
    assert flat[0] == "до" and flat[-1] == "после", flat
    assert flat[1].endswith("…") and "<" not in flat[1] and _units(flat[1]) <= pages.BUDGET - 20


def test_a_clipped_row_does_not_split_an_emoji_outside_the_bmp():
    flat = sum(pages.split(["😀" * 3000], 0), [])
    assert flat[0].endswith("…") and _units(flat[0]) <= pages.BUDGET and "\ud83d" not in flat[0]


def test_a_short_row_with_too_many_entities_loses_its_tags_without_a_false_ellipsis():
    row = " ".join(f"<code>a{i}</code>" for i in range(pages.MAX_ENTITIES + 1))
    got = sum(pages.split([row], 10), [])
    assert got == [html.escape(html.unescape(_TAGS.sub("", row)), quote=False)], got[0][-40:]
    assert not got[0].endswith("…")


def test_an_empty_list_is_one_empty_page():
    assert pages.split([], 10) == [[]]


# ── колбэки экрана «весь список» — в 64 байтах ──────────────────────────────

_LONGEST_KIND = "abcdefghij"          # вид — до 10 букв (грамматика ссылок)
_KEY = "k3x9a2bq7d"                    # ключ снимка — 10 знаков


@pytest.mark.parametrize("kind", [_LONGEST_KIND, "snap", "gwnets", "sshunres"])
def test_the_longest_list_callback_fits_64_bytes_and_unpacks_back(kind):
    cb = ListCB(kind=kind, ref=10 ** 6, key=_KEY, new=1)
    assert len(cb.pack().encode()) <= 64, cb.pack()
    assert ListCB.unpack(cb.pack()) == cb


def test_every_page_button_of_the_longest_list_fits_64_bytes_and_carries_its_list_back():
    """Самый длинный back (вид в 10 букв, слот 10⁶, ключ, метка) и трёхзначная страница: каждая кнопка листания
    ряда — в 64 байтах и несёт колбэк экрана целиком."""
    back = ListCB(kind=_LONGEST_KIND, ref=10 ** 6, key=_KEY, new=1)
    buttons = kbm.page_nav(f"ls_{_LONGEST_KIND}", 10 ** 6, 120, True, True, back.pack())
    assert len(buttons) == 2
    for b in buttons:
        data = b.callback_data or ""
        assert len(data.encode()) <= 64, data
        assert ListCB.unpack(PageCB.unpack(data).back) == back


def test_the_documented_widest_snapshot_page_fits():
    back = ListCB(kind="snap", ref=0, key=_KEY, new=1).pack()
    assert back == "ls:snap:0:k3x9a2bq7d:1", back
    page = PageCB(screen="ls_snap", ref=0, page=1, back=back).pack()
    assert page == "pg|ls_snap|0|1|ls:snap:0:k3x9a2bq7d:1" and len(page.encode()) <= 64, page


# ── высота страницы богатого экрана ─────────────────────────────────────────

def test_a_page_closes_when_its_rows_would_be_taller_than_the_lines_left():
    rows = ["x" * 76] * 5                                   # две строки телефона на строку абзаца
    assert [len(c) for c in pages.split(rows, 0, lines=5)] == [2, 2, 1]


def test_a_row_taller_than_the_lines_left_stands_alone_on_its_page():
    tall = "y" * 1000
    assert pages.split(["a", tall, "b"], 0, lines=4) == [["a"], [tall], ["b"]]


def test_without_lines_the_height_does_not_count():
    assert pages.split(["x" * 76] * 5, 0) == [["x" * 76] * 5]
