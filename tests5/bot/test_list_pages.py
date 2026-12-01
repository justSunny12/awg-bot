"""Страницы экрана «весь список» и экранов-списков (`bot/lists/page.py`): бюджет 3500 единиц UTF-16 видимого
текста, не больше 30 строк и 90 сущностей разметки на страницу, метка «стр. k из m», зажим номера страницы;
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
from awgbot.render.screen import head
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


# ── paged: экран, который сам список, — страницей на месте ──────────────────

def _head(lbl: str) -> str:
    return head("📶 Онлайн", value="61", meta=[lbl] if lbl else [])


def test_paged_single_page_has_no_label_and_keeps_the_tail():
    pg = pages.paged(["a", "b"], 0, header=_head, sep="\n\n", gap="\n\n", tail="\n\nend")
    assert pg.text == _head("") + "\n\na\n\nb\n\nend", repr(pg.text)
    assert (pg.cur, pg.total, pg.start, pg.stop, pg.has_prev, pg.has_next) == (0, 1, 0, 2, False, False)


def test_paged_label_slice_and_tail_on_every_page():
    """Три страницы: метка страницы в шапке, срез [start, stop) — ровно строки этой страницы, хвост экрана — на
    каждой; страницы подряд — весь список."""
    rows = [f"<code>r{i:02d}</code>" for i in range(61)]
    seen: list[str] = []
    for k in range(3):
        pg = pages.paged(rows, k, header=_head, sep="\n", gap="\n\n", tail="\n\nend")
        assert pg.text.splitlines()[0] == _head(page_label(k, 3)), pg.text.splitlines()[0]
        assert pg.text.endswith("\n\nend")
        body = pg.text.split("\n\n")[1].split("\n")
        assert body == rows[pg.start:pg.stop]
        assert (pg.has_prev, pg.has_next) == (k > 0, k < 2)
        seen += body
    assert seen == rows


@pytest.mark.parametrize("asked, cur", [(99, 2), (3, 2), (-1, 0), (None, 0)])
def test_paged_clamps_the_page_number(asked, cur):
    """Список сократился между нажатиями — последняя страница; мусор — первая."""
    pg = pages.paged([f"r{i}" for i in range(61)], asked, header=_head)
    assert pg.cur == cur and pg.total == 3 and _head(page_label(cur, 3)) in pg.text


def test_paged_counts_the_header_and_the_tail_into_the_budget():
    rows = ["я" * 300 for _ in range(30)]
    tail = "\n\n" + "х" * 600
    for k in range(pages.paged(rows, 0, header=_head, tail=tail).total):
        pg = pages.paged(rows, k, header=_head, tail=tail)
        assert pages.visible(pg.text) <= pages.BUDGET, f"стр. {k + 1}: {pages.visible(pg.text)}"


def test_paged_label_room_is_reserved_before_the_split():
    """Метка «стр. 10 из 12» длиннее «стр. 1 из 2»: место под неё — заранее."""
    rows = ["ж" * 119] * 400
    first = pages.paged(rows, 0, header=_head, sep="\n")
    assert first.total >= 10
    for k in range(first.total):
        pg = pages.paged(rows, k, header=_head, sep="\n")
        assert pages.visible(pg.text) <= pages.BUDGET, f"стр. {k + 1}: {pages.visible(pg.text)}"


# ── ряд листания страницы текста ────────────────────────────────────────────

def test_page_row_points_to_the_neighbour_pages_with_the_screen_callback():
    rows = [f"r{i}" for i in range(61)]
    back = ListCB(kind="gwnets", ref=2)
    pg = pages.paged(rows, 1, header=_head)
    buttons = kbm.page_row("ls_gwnets", 2, pg, back)
    assert [b.text for b in buttons] == [chat.PREV_PAGE, chat.NEXT_PAGE]
    prev, nxt = (PageCB.unpack(b.callback_data or "") for b in buttons)
    assert (prev.screen, prev.ref, prev.page, prev.back) == ("ls_gwnets", 2, 0, back.pack())
    assert (nxt.page, nxt.back) == (2, back.pack())
    assert kbm.page_row("ls_gwnets", 2, pages.paged(rows[:3], 0, header=_head), back.pack()) == []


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
    pg = pages.paged([f"r{i}" for i in range(30 * 150)], 120, header=_head)
    assert pg.has_prev and pg.has_next
    for b in kbm.page_row(f"ls_{_LONGEST_KIND}", 10 ** 6, pg, back):
        data = b.callback_data or ""
        assert len(data.encode()) <= 64, data
        assert ListCB.unpack(PageCB.unpack(data).back) == back


def test_the_documented_widest_snapshot_page_fits():
    back = ListCB(kind="snap", ref=0, key=_KEY, new=1).pack()
    assert back == "ls:snap:0:k3x9a2bq7d:1", back
    page = PageCB(screen="ls_snap", ref=0, page=1, back=back).pack()
    assert page == "pg|ls_snap|0|1|ls:snap:0:k3x9a2bq7d:1" and len(page.encode()) <= 64, page
