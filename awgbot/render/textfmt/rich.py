"""rich.py — часть пакета textfmt (см. __init__): блоки богатого сообщения Telegram строкой HTML.

Экран — блоки подряд: путь или заголовок, абзацы, таблица фактов, раскрываемые блоки, ряды кнопок, подвал. Блоки и
куски строк принимают готовый HTML (имена экранирует вызывающий, `_e`); подпись кнопки — простой текст, её
экранирует атом.

Как Telegram разбирает такой HTML (проверено отправкой):
- перевод строки внутри абзаца — только `<br>`: голый «\\n» становится пробелом, поэтому строки абзаца — отдельными
  аргументами, а «\\n» внутри строки (имя, набранное в две строки) атом сводит к пробелу сам;
- данные кнопки берутся из атрибута как есть, `&amp;` в них не раскрывается: знаков разметки в данных быть не может;
- кнопка в заголовке раскрываемого блока на телефоне — простой текст: заголовок без кнопок;
- момент `<tg-time>` клиент рисует ссылкой с меню (копировать, календарь), по языку и поясу смотрящего; внутри
  тега — текст для клиентов, которые тег не знают;
- блок (`<blockquote>`, `<pre>`) внутри жирного Telegram выносит за него, и порядок слов рушится; в `<pre>` перевод
  строки — как есть, а `<br>` там пропадает: чужой текст с разметкой — только через `letter`;
- нажатие на `<code>` в богатом сообщении на телефоне текст не копирует, в отличие от обычного: то, что копируют, —
  кнопкой `copy`, а длиннее её предела — обычным сообщением.
"""
from __future__ import annotations

import html as _html
import re
from collections.abc import Iterable, Sequence
from typing import Final, Literal

from . import fit
from .base import _e

Style = Literal["", "primary", "danger"]

GO: Final = "go:"                               # данные перехода: тот же параметр, что у `/start <параметр>`
DATA_MAX: Final = 64                            # предел данных кнопки у Telegram, байт
NEST: Final = "\u2800\u2800"                    # отступ вложенной строки: обычные пробелы в начале ячейки телефон срезает
HR: Final = "<hr>"
BARE: Final = "<!--layer-->"                    # черта слоя, над которым в блоке ничего нет: Telegram её выбрасывает
STEP: Final = " › "                             # между шагами пути
MORE: Final = "…"                               # шаги, не вставшие в строку
TIME_FORMATS: Final = frozenset({"dt", "d", "r"})   # дата со временем, дата, живое «N назад» / «через N»
_MARKUP: Final = re.compile(r"[&<>\"\s]")
_PAGE: Final = re.compile(r"<(?:p|h3|table|details|footer|hr|tg-button-row|tg-button)\b")   # обычное сообщение таких тегов не знает
_ROW_TAGS: Final = ("<tg-button-row>", "</tg-button-row>")
_ROW: Final = re.compile(".*?".join(_ROW_TAGS), re.S)
_FOLD: Final = re.compile(r"<details(?P<open> open)?><summary>(?P<name>.*?)(?P<tail> · .*?)?</summary>(?P<body>.*?)</details>",
                          re.S)
_BOX: Final = re.compile(r"<details(?: open)?><summary>(?P<title>.*?)</summary>(?P<body>.*?)</details>", re.S)
_TAG: Final = re.compile(r"<[^>]*>")
_PIECE: Final = re.compile(r"<(?P<end>/?)(?P<tag>[a-z][a-z0-9-]*)[^>]*>|[^<]+")
_OWN: Final = frozenset({"blockquote", "pre"})  # блоки обычного сообщения: в абзаце им не место
_WORD: Final = re.compile(r"<tg-button\b[^>]*>(.*?)</tg-button>", re.S)


def _line(text: str) -> str:
    """Строка блока — одна: перевод строки внутри (имя, набранное в две строки) — пробел, а не сбой всего экрана."""
    return " ".join(text.split("\n")) if "\n" in text else text


def _button(label: str, data: str, style: str) -> str:
    if not 0 < len(data.encode()) <= DATA_MAX or _MARKUP.search(data):
        raise ValueError(f"rich: button data {data!r}")
    kind = f' style="{style}"' if style else ""
    return f'<tg-button type="callback_data"{kind} data="{data}">{_e(_line(label))}</tg-button>'


# ── куски строки ─────────────────────────────────────────────────────────────
def word(label: str, data: str) -> str:
    """Слово-ссылка в тексте: нажатие с данными `data`."""
    return _button(label, data, "link")


def go(payload: str, label: str) -> str:
    """Дверь: слово-ссылка на экран по параметру (`render/links`)."""
    return word(label, GO + payload)


def mark(text: str) -> str:
    """Подсвеченное новое значение — итог без всплывашки."""
    return f"<mark>{_line(text)}</mark>"


def when(unix: int, fmt: str, text: str) -> str:
    """Момент, который рисует сам Telegram (`TIME_FORMATS`); `text` — простой текст для клиентов без тега, его
    экранирует атом. Негодный момент или формат Telegram отвергает вместе со всем сообщением."""
    if isinstance(unix, bool) or not isinstance(unix, int) or unix <= 0 or fmt not in TIME_FORMATS or not text:
        raise ValueError(f"rich: time {unix!r} {fmt!r} {text!r}")
    return f'<tg-time unix="{unix}" format="{fmt}">{_e(_line(text))}</tg-time>'


# ── кнопки ряда ──────────────────────────────────────────────────────────────
def button(label: str, data: str, style: Style = "") -> str:
    return _button(label, data, style)


# ── блоки ────────────────────────────────────────────────────────────────────
def head(text: str) -> str:
    return f"<h3>{_line(text)}</h3>"


def para(*lines: str) -> str:
    """Абзац; каждая строка — своим аргументом."""
    return f"<p>{'<br>'.join(map(_line, lines))}</p>"


def table(rows: Iterable[Sequence[str]]) -> str:
    """Таблица: первая ячейка строки — слева, прочие — справа. Строк нет — таблицы нет."""
    body = "".join(f"<tr><td>{_line(first)}</td>{''.join(f'<td align="right">{_line(c)}</td>' for c in rest)}</tr>"
                   for first, *rest in rows)
    return f"<table compact striped>{body}</table>" if body else ""


def facts(rows: Iterable[tuple[str, str]]) -> str:
    """Таблица «факт | значение»; вложенная строка — с `NEST` в начале факта."""
    return table(rows)


def row(*buttons: str) -> str:
    """Ряд кнопок внутри сообщения — то, что стоит рядом по смыслу; подпись, которую телефон срезал бы, уводит
    лишние кнопки в следующий ряд (`fit.split_row`). Кнопок нет — ряда нет."""
    rest, out = list(buttons), []
    for n in fit.split_row([_html.unescape(_WORD.sub(r"\1", b)) for b in buttons]):
        out.append(f"<tg-button-row>{''.join(rest[:n])}</tg-button-row>")
        del rest[:n]
    return "".join(out)


def path(*steps: fit.Step, tail: str = "", page: str = "") -> str:
    """Путь экрана первой строкой: шаги — ссылки, последний — жирный, за ним через « · » `tail` (счётчик) и `page`
    (страница). Что не встаёт в строку, свёрнуто в «…» (`fit.fold_path`), а счётчик уступает странице."""
    tail = fit.fold_tail(steps, tail, page)
    *above, here = fit.fold_path(steps, tail)
    assert here is not None                               # последний шаг не сворачивается
    links = [MORE if s is None else word(s.label, s.data) for s in above]
    return para(STEP.join([*links, f"<b>{_e(_line(here.label))}</b>"]) + (f" · {_e(_line(tail))}" if tail else ""))


def filled(html: str) -> str:
    """Блоки, в которых раскрывать нечего, — своим заголовком, абзацем: блок без текста и кнопок (пустые абзац и таблица
    не в счёт) Telegram отвергает вместе со всем сообщением."""
    return _BOX.sub(lambda m: m[0] if _TAG.sub("", m["body"]).strip() else f"<p>{m['title']}</p>", html)


def fold(summary: str, *blocks: str, opened: bool = False) -> str:
    """Раскрываемый блок; внутри ничего — один заголовок (`filled`). О раскрытии бот не узнаёт, а любая правка сообщения
    шлёт блок заново: `opened` — у того, в котором нажали, прочие закроются."""
    if "<tg-button" in summary:
        raise ValueError("rich: button in a fold summary")
    return filled(f"<details{' open' if opened else ''}><summary>{_line(summary)}</summary>{''.join(blocks)}</details>")


def quote(*lines: str, more: bool = False) -> str:
    """Цитата; `more` — раскрываемая, для пояснений словами."""
    return f"<blockquote{' expandable' if more else ''}>{'<br>'.join(map(_line, lines))}</blockquote>"


def letter(html: str, *, inner: bool = False) -> str:
    """Текст обычного сообщения (HTML Telegram, перевод строки — «\\n») блоками богатого — тем же видом: абзацы, цитаты и
    код — своими блоками, строчная разметка вокруг блока закрыта перед ним и открыта заново. `inner` — внутрь цитаты:
    строки без `<p>`."""
    out: list[str] = []
    inline: list[tuple[str, str]] = []                    # открытая строчная разметка: (тег, как открыт)
    line, own = "", ""                                    # набранное и блок, внутри которого стоим
    after = False                                         # блок только что кончился: перевод строки после него — его

    def shut() -> str:
        """Набранное с закрытой разметкой; одни переводы строк и пробелы — пусто."""
        body = line.removesuffix("<br>")
        if not re.sub(r"<(?!tg-emoji)[^>]*>", "", body).strip():
            return ""
        return body + "".join(f"</{tag}>" for tag, _ in reversed(inline))

    def put() -> None:
        if body := shut():
            out.append(body if inner or own else f"<p>{body}</p>")

    def again() -> str:
        return "" if own == "pre" else "".join(opened for _, opened in inline)
    for m in _PIECE.finditer(html):
        tag = m["tag"] or ""
        if tag in _OWN:
            if own == "pre":
                out.append(line)
            else:
                put()
            out.append(m[0])
            own = "" if m["end"] else tag
            line, after = again(), bool(m["end"])
        elif tag:
            if own == "pre":
                line += m[0]
                continue
            line += m[0]
            if m["end"]:
                inline.pop()
            else:
                inline.append((tag, m[0]))
        elif own == "pre":
            line += m[0]
        else:
            text = m[0].removeprefix("\n") if after else m[0]
            line, after = line + re.sub(r"(?<=\s) ", "\u00a0", text).replace("\n", "<br>"), False
    put()
    return "".join(out)


def letter_quote(html: str) -> str:
    """Текст обычного сообщения раскрываемой цитатой."""
    return f"<blockquote expandable>{letter(html, inner=True)}</blockquote>"


def foot(text: str) -> str:
    return f"<footer>{_line(text)}</footer>"


# ── готовое тело ─────────────────────────────────────────────────────────────
def is_page(html: str) -> bool:
    """Тело — богатое: в нём есть блоки или кнопки, которых обычное сообщение не знает."""
    return _PAGE.search(html) is not None


def pressable(html: str) -> bool:
    """В самом тексте есть кнопки."""
    return "<tg-button " in html


def layered(host: str, *layer: str) -> str:
    """Экран-хозяин со слоем: черта и блоки слоя последними. Черта в сообщении одна — по ней слой и узнаётся."""
    if HR in host:
        raise ValueError("rich: the host already has a layer")
    return host + HR + "".join(layer)


def split(html: str) -> tuple[str, str, str]:
    """(хозяин, слой, имя раскрываемого блока хозяина, в котором слой стоит): слоя нет — он пуст, слой под всем экраном —
    имени нет."""
    for m in _FOLD.finditer(html):
        line = next((one for one in (BARE, HR) if one in m["body"]), "")
        if line:
            at, end = m.start("body") + m["body"].index(line), m.end("body")
            return html[:at] + html[end:], html[at + len(line):end], m["name"]
    host, _, layer = html.partition(HR)
    return host, layer, ""


def _laid(html: str, name: str) -> str:
    """Слой тела — последним в раскрываемом блоке `name`, под чертой (в пустом она не нужна — `BARE`); слоя, имени или
    такого блока нет — тело как есть."""
    host, layer, at = split(html)
    if not layer or not name or at:
        return html
    for m in _FOLD.finditer(host):
        if m["name"] == name:
            end = m.end("body")
            return host[:end] + (HR if _TAG.sub("", m["body"]).strip() else BARE) + layer + host[end:]
    return html


def without(html: str, label: str) -> str:
    """Тело без кнопки ряда с подписью `label`; ряд опустел — и без него. Опустеть может и раскрываемый блок: в него
    встанет слой, а не встал — перед отправкой останется заголовок (`filled`). Слова-кнопки в строках не трогаются."""
    if not label:
        return html
    said = f">{_e(_line(label))}</tg-button>"

    def cut(row: re.Match[str]) -> str:
        inside = row[0][len(_ROW_TAGS[0]):-len(_ROW_TAGS[1])]
        rest = "".join(b[0] for b in _WORD.finditer(inside) if not b[0].endswith(said))
        return rest.join(_ROW_TAGS) if rest else ""
    return _ROW.sub(cut, html)


def reopened(html: str, was: str, data: str = "") -> str:
    """Тело `html` на месте `was` после нажатия `data` (пусто — ввод текстом): раскрытым приходит блок, в котором
    нажали; нажатое в слое и ввод оставляют раскрытым то, что было раскрыто под слоем. Слой `html` встаёт в тот блок, где
    нажали (следующий шаг слоя — где слой стоял), нажали вне блоков — под весь экран. Блок узнаётся по
    постоянной части заголовка — до « · »."""
    host, layer, inside = split(was)
    of_layer = bool(layer) and (not data or f'data="{data}"' in layer)
    names = {m["name"] for m in _FOLD.finditer(host)
             if (m["open"] if of_layer else data and f'data="{data}"' in m["body"])}
    if not names:
        return html
    page = _FOLD.sub(lambda m: m[0] if m["open"] or m["name"] not in names else "<details open" + m[0][len("<details"):],
                     html)
    return _laid(page, inside if of_layer else next(iter(names)))


def marked(html: str, label: str) -> str:
    """Тело с подсвеченным значением строки таблицы с подписью `label` (HTML подписи, как у `facts`) — итог без
    всплывашки. Такой строки нет — тело как есть: подсветить нечего."""
    if not label:
        return html
    cell = re.compile(rf'(<tr><td>{re.escape(label)}</td><td align="right">)(.*?)(</td></tr>)', re.S)
    return cell.sub(lambda m: m[0] if m[2].startswith("<mark>") else m[1] + mark(m[2]) + m[3], html, count=1)


def has_fold(html: str) -> bool:
    return "<details" in html


def mute(html: str) -> str:
    """Тот же экран без кнопок: слой и ряды — прочь, слова-кнопки — своей подписью."""
    return _WORD.sub(r"\1", filled(_ROW.sub("", split(html)[0])))


__all__ = ["DATA_MAX", "GO", "HR", "MORE", "NEST", "STEP", "Style", "TIME_FORMATS", "button", "facts", "filled",
           "fold", "foot", "go", "has_fold", "head", "is_page", "layered", "letter", "letter_quote", "mark", "marked", "mute", "para",
           "path", "pressable", "quote", "reopened", "row", "table", "when", "without", "word"]
