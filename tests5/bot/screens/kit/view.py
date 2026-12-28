"""Проверки богатого сообщения: пределы и разметка Telegram, правила вида экранов.

Цена ошибки: сообщение, которое Telegram отвергнет целиком, — человек нажал и не получил ничего; нарушенное правило
вида — срезанная подпись, путь в две строки, красная кнопка под пальцем, второе нажимаемое в ячейке, из-за которого
попадают не туда.

Вид сообщения узнаётся по нему самому: слой — черта в теле (хозяин над ней судится как место), место — панель под
сообщением; прочее (уведомление, выдача, шаг гайда) отвечает только за пределы, разметку и ряды.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import links
from awgbot.render import bar
from awgbot.render import chat as chat_words
from awgbot.render.gateways import router
from awgbot.render.guide import pick
from awgbot.render.settings import updates
from awgbot.render.textfmt import fit, rich

from .tape import Call

HTML_MAX, BLOCKS_MAX, COLS_MAX, DEPTH_MAX = 32768, 500, 20, 16      # пределы Telegram
FOLDS_MAX, ROW_MAX, LAYER_MAX = 3, 8, 8
CLOSED_MAX, OPEN_MAX = 16, 24                   # строк экрана: закрытым и с самым высоким раскрытым блоком
SAID_MAX = 64                                   # всплывашка без окна: две строки
WIDE, CELLS, TITLE = 38, 34, 28                 # знаков в строке: абзац, строка таблицы, заголовок
CANCELS = (chat_words.CANCEL, chat_words.NO, chat_words.CLOSE)
# приглашение кода стоит на сообщении подключения само, без нажатия: закрывать его нечем и незачем, выход — отменить подключение
STANDING = "gwj:cancel:"
ISSUE = ("d:gen_", "fr:gen_", "m:gen_")         # «ссылка · QR · файл» — единственный случай двух нажимаемых в ячейке

INLINE = {"b", "i", "u", "s", "code", "pre", "a", "mark", "br", "tg-button", "tg-time", "tg-spoiler"}
BLOCKS = {"p", "h3", "table", "details", "footer", "hr", "tg-button-row", "blockquote", "pre"}
ALLOWED: dict[str, set[str]] = {
    **{t: set() for t in INLINE | BLOCKS | {"tr", "summary"}},
    "table": {"compact", "striped"}, "td": {"align"}, "details": {"open"}, "blockquote": {"expandable"}, "a": {"href"},
    "code": {"class"}, "tg-button": {"type", "style", "data", "text"}, "tg-time": {"unix", "format"}}
VOID = frozenset({"br", "hr"})
# что где лежит; строчное внутри строчного — свободно, кроме кнопки: в ней только текст
INSIDE = {"": BLOCKS, "details": BLOCKS - {"details", "h3", "footer"} | {"summary"}, "table": {"tr"}, "tr": {"td"},
          "tg-button-row": {"tg-button"}, "summary": INLINE - {"tg-button"}, "tg-button": set(), "tg-time": set(), "pre": set()}
_COUNTED = BLOCKS | {"tr"}
_LINES = ("p", "h3", "tr", "summary", "footer", "blockquote", "pre")        # где стоят слова

_PRE = re.compile(r"<pre>.*?</pre>", re.S)
_ZONE = re.compile(r"\(UTC[^)]*\)")
_DATE = re.compile(r"(?<![\d.:])(?:\d{1,2}:\d{2}|\d{2}\.\d{2}(?:\.\d{2})?)(?![\d.:])")


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    kids: list[Node | str] = field(default_factory=list)

    @property
    def nodes(self) -> list[Node]:
        return [k for k in self.kids if isinstance(k, Node)]

    @property
    def text(self) -> str:
        return "".join(k if isinstance(k, str) else k.text for k in self.kids)

    def all(self, tag: str) -> Iterator[Node]:
        for k in self.nodes:
            if k.tag == tag:
                yield k
            yield from k.all(tag)


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.root = Node("")
        self._at = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v or "" for k, v in attrs})
        self._at[-1].kids.append(node)
        if tag not in VOID:
            self._at.append(node)

    def handle_endtag(self, tag: str) -> None:
        if len(self._at) > 1:                    # непарное скажет разбор разметки
            self._at.pop()

    def handle_data(self, data: str) -> None:
        self._at[-1].kids.append(data)


def tree(html: str) -> Node:
    p = _Parser()
    p.feed(html)
    p.close()
    return p.root


def buttons(node: Node) -> list[Node]:
    return list(node.all("tg-button"))


# ── Telegram ─────────────────────────────────────────────────────────────────

def _nested(node: Node, depth: int = 0) -> Iterator[str]:
    if depth > DEPTH_MAX:
        yield f"вложенность больше {DEPTH_MAX}"
        return
    may = INSIDE.get(node.tag, INLINE)
    for k in node.kids:
        if isinstance(k, str):
            if node.tag in ("", "details", "table", "tr", "tg-button-row") and k:
                yield f"текст вне блока: {k[:30]!r}"
            continue
        if k.tag not in may:
            yield f"<{k.tag}> внутри {f'<{node.tag}>' if node.tag else 'сообщения'}"
        yield from _nested(k, depth + 1)


def telegram_problems(root: Node, html: str) -> list[str]:
    """Пределы и вложенность: за любое из них Telegram отвергает всё сообщение."""
    out = list(_nested(root))
    if not html or len(html) > HTML_MAX:
        out.append(f"длина {len(html)} вне 1…{HTML_MAX}")
    if "\n" in _PRE.sub("", html):
        out.append("перевод строки вне блока кода: Telegram читает его пробелом")
    blocks = sum(1 for tag in _COUNTED for _ in root.all(tag))
    if blocks > BLOCKS_MAX:
        out.append(f"блоков {blocks} > {BLOCKS_MAX}")
    wide = max((len(r.nodes) for r in root.all("tr")), default=0)
    if wide > COLS_MAX:
        out.append(f"столбцов {wide} > {COLS_MAX}")
    for d in root.all("details"):
        if not d.nodes or d.nodes[0].tag != "summary" or len(list(d.all("summary"))) != 1:
            out.append("раскрываемый блок без заголовка первым")
        elif not "".join(k if isinstance(k, str) else k.text for k in d.kids[1:]).strip():
            out.append("раскрываемый блок пуст — Telegram отвергнет сообщение")
    for b in buttons(root):
        kind = b.attrs.get("type")
        if kind == "callback_data" and not 1 <= len(b.attrs.get("data", "").encode()) <= rich.DATA_MAX:
            out.append(f"данные кнопки «{b.text}» — вне 1…{rich.DATA_MAX} байт")
        elif kind != "callback_data":
            out.append(f"вид кнопки «{b.text}»: {kind}")
        if b.attrs.get("style", "") not in ("", "link", "primary", "danger"):
            out.append(f"стиль кнопки «{b.text}»: {b.attrs['style']}")
        if not b.text.strip():
            out.append(f"кнопка без подписи: {b.attrs.get('data')}")
    return out


# ── высота ───────────────────────────────────────────────────────────────────

def _lines(text: str, wide: int) -> int:
    return max(1, -(-len(text) // wide))


def _tall(b: Node) -> tuple[int, int]:
    """(строк блока, сколько прибавит раскрытие) — оценка по длине текста."""
    if b.tag in ("p", "footer", "blockquote"):
        parts = [""]
        for k in b.kids:
            if isinstance(k, Node) and k.tag == "br":
                parts.append("")
            else:
                parts[-1] += k if isinstance(k, str) else k.text
        line = sum(_lines(p, WIDE) for p in parts)
        return (1, line - 1) if "expandable" in b.attrs else (line, 0)
    if b.tag == "h3":
        return _lines(b.text, TITLE), 0
    if b.tag == "table":
        return sum(_lines("  ".join(c.text for c in r.nodes), CELLS) for r in b.nodes), 0
    if b.tag == "details":
        inner = sum(_tall(k)[0] for k in b.nodes if k.tag != "summary")
        head = _lines(next(b.all("summary")).text, CELLS) if b.nodes else 0
        return head, inner                       # раскрытый считается так же: предел у экрана с одним раскрытым — свой
    return (0, 0) if b.tag == "hr" else (1, 0)


def height(blocks: Collection[Node]) -> tuple[int, int]:
    """(строк закрытым, строк с самым высоким раскрытым блоком)."""
    parts = [_tall(b) for b in blocks]
    closed = sum(p[0] for p in parts)
    return closed, closed + max((p[1] for p in parts), default=0)


# ── правила вида ─────────────────────────────────────────────────────────────

def _rows(blocks: Collection[Node]) -> Iterator[Node]:
    for b in blocks:
        if b.tag == "tg-button-row":
            yield b
        else:
            yield from b.all("tg-button-row")


def row_problems(blocks: Collection[Node]) -> list[str]:
    out = []
    for r in _rows(blocks):
        said = [b.text for b in r.nodes]
        if len(said) > ROW_MAX:
            out.append(f"в ряду {len(said)} кнопок > {ROW_MAX}")
        if not fit.fits(said):
            out.append(f"телефон срежет подпись в ряду {said}")
    return out


def cell_problems(blocks: Collection[Node]) -> list[str]:
    out = []
    for t in (t for b in blocks for t in ([b] if b.tag == "table" else b.all("table"))):
        for cell in t.all("td"):
            datas = [b.attrs.get("data", "") for b in buttons(cell)]
            if len(datas) > 1 and not all(d.startswith(ISSUE) for d in datas):
                out.append(f"нажимаемых в ячейке {len(datas)}: «{cell.text}»")
    return out


# единственный хозяин слоя, который не место: шаг гайда с вводом имени — путь ему не положен
GUIDE_STEP: Final = re.sub(r"<[^>]+>", "", pick.HEAD)


# единственный экран с кнопкой «⬅️ Назад»: на нём только список изменений и что с ним делать
# команды роутеру: пути нет, выходы свои — «Готово» и «Отмена», которая выключает режим
ROUTER: Final = (router.TITLE, router.TITLE_ON)
RELEASE: Final = f"{bar.MAIN}{rich.STEP}{updates.RELEASE}"


def host_problems(blocks: list[Node]) -> list[str]:
    """Место или хозяин под слоем."""
    out = []
    first = blocks[0] if blocks else Node("")
    # корень раздела панели — путь из одного шага: он жирный и стоит первым
    root = next((b.text for b in first.all("b")), "")
    path = rich.STEP in first.text or bool(root) and first.text.startswith(root) or first.text == GUIDE_STEP
    if first.tag != "h3" and not (first.tag == "p" and path):
        out.append(f"экран начинается не с пути и не с заголовка: «{first.text[:40]}»")
    elif first.tag == "p" and len(first.text) > fit.PATH_MAX:
        out.append(f"путь {len(first.text)} знаков > {fit.PATH_MAX}: «{first.text}»")
    folds = [b for b in blocks if b.tag == "details"]
    if len(folds) > FOLDS_MAX:
        out.append(f"раскрываемых блоков {len(folds)} > {FOLDS_MAX}")
    if any(b.attrs.get("style") == "danger" for f in folds for b in buttons(f)):
        out.append("красная кнопка в раскрываемом блоке")
    closed, opened = height(blocks)
    if closed > CLOSED_MAX or opened > OPEN_MAX:
        out.append(f"высота {closed} / {opened} строк, предел {CLOSED_MAX} / {OPEN_MAX}")
    rows = [r.nodes for r in blocks if r.tag == "tg-button-row"]
    for i, r in enumerate(rows):
        for k, b in enumerate(r):
            if b.attrs.get("style") == "danger" and (i, k) != (len(rows) - 1, len(r) - 1):
                out.append(f"красная «{b.text}» — не последняя в последнем ряду")
            if (b.text.startswith(("⬅️", "◀️")) and not first.text.startswith(RELEASE)) or (b.text in CANCELS and first.text not in ROUTER):
                out.append(f"«{b.text}» на экране: выше ведёт путь")
    return out


def layer_problems(blocks: list[Node], markup: object) -> list[str]:
    out = []
    if markup is not None:
        out.append("панель под слоем")
    if len(blocks) > LAYER_MAX:
        out.append(f"слой из {len(blocks)} блоков > {LAYER_MAX}")
    rows = [r.nodes for r in blocks if r.tag == "tg-button-row"]
    if not rows or blocks[-1].tag != "tg-button-row" or not (
            rows[-1][-1].text in CANCELS or rows[-1][-1].attrs.get("data", "").startswith(STANDING)):
        out.append("слой не кончается кнопкой «Отмена» или «Закрыть»")
    flat = [b for r in rows for b in r]
    if any(b.attrs.get("style") == "danger" for b in flat[:-2] + flat[-1:]):
        out.append("красная в вопросе — не прямо перед «Отмена»")
    return out


def word_problems(root: Node, html: str, *, viewer: bool, times: Collection[str], used: set[str]) -> list[str]:
    """Пояса в текстах нет; тому, чьего пояса бот не знает (`viewer`), дату рисует сам Telegram. `times` — строки,
    которым это разрешено макетом; сработавшие — в `used`."""
    out = []
    for block in (b for tag in _LINES for b in root.all(tag)):
        bare = tree_without_times(block)
        found = [f"метка пояса {m[0]}" for m in _ZONE.finditer(bare)]
        if viewer:
            found += [f"дата текстом {m[0]}" for m in _DATE.finditer(bare)]
        for p in found:
            hit = {t for t in times if t in bare}
            used |= hit
            if not hit:
                out.append(f"{p}: «{bare[:60]}»")
    out += [f"ссылка на свой экран: {p}" for p in re.findall(r'href="https://t\.me/\w+\?start=([^"]*)"', html)
            if links.is_screen(links.strip_new(p)[0])]
    return out


def tree_without_times(node: Node) -> str:
    """Видимый текст узла без дат, которые рисует Telegram, и без `<code>` (адреса, примеры ввода)."""
    return "".join(k if isinstance(k, str) else "" if k.tag in ("tg-time", "code", "pre") else tree_without_times(k)
                   for k in node.kids)


def is_place(markup: object) -> bool:
    """Под сообщением — панель разделов."""
    if not isinstance(markup, InlineKeyboardMarkup) or len(markup.inline_keyboard) != 1:
        return False
    return markup.inline_keyboard[0][0].text in (bar.HOME, bar.HERE + bar.HOME)


def page_problems(c: Call, *, viewer: bool = False, times: Collection[str] = (), used: set[str] | None = None) -> list[str]:
    """Нарушения богатого сообщения вызова `c`; `viewer` — чат роли, чей пояс боту не известен."""
    assert c.body is not None
    root = tree(c.body)
    out = telegram_problems(root, c.body)
    out += row_problems(root.nodes) + cell_problems(root.nodes)
    out += word_problems(root, c.body, viewer=viewer, times=times, used=set() if used is None else used)
    if len(list(root.all("hr"))) > 1:
        out.append("черт в сообщении больше одной")
    if rich.HR in c.body or rich.BARE in c.body:
        host, layer, inside = rich.split(c.body)          # слой — под экраном или последним в блоке, где нажали
        if inside and f"<details open><summary>{inside}" not in host:
            out.append(f"слой в закрытом блоке «{inside}»: человек его не увидит")
        out += host_problems(tree(host).nodes) + layer_problems(tree(layer).nodes, c.markup)
    elif is_place(c.markup):
        out += host_problems(root.nodes)
    return out


def said_problems(calls: Collection[Call]) -> list[str]:
    """Всплывашка над богатым экраном без окна — до двух строк: дольше она не висит, перечитать её негде."""
    if not any(c.page for c in calls):
        return []
    return [f"всплывашка без окна длиннее {SAID_MAX}: «{c.toast}»" for c in calls
            if c.toast and c.head.startswith("~ ") and len(c.toast.encode("utf-16-le")) // 2 > SAID_MAX]


__all__ = ["ALLOWED", "Node", "VOID", "buttons", "height", "is_place", "page_problems", "said_problems", "tree"]
