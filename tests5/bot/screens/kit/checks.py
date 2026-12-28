"""Проверки записи снимка: пределы Telegram, разметка HTML, правила раскладки, метки пояса и метки «-n».

Цена ошибки: предел Telegram (4096 знаков, 64 байта колбэка, 200 знаков всплывашки) или битый HTML — отказ
Bot API на живом экране, и человек остаётся без ответа; проверка, которая молчит, ставит печать «проверено» на
экран, который Telegram отвергнет. Исключения — точечные, по id снимка; исключение, которое больше не нужно, —
провал стенда. Исключение объявляет сам снимок (`Shot.labels`, `Shot.times`), общего перечня нет.
Богатое сообщение судит `view.py`: у него свои теги, пределы и правила вида; здесь — общее (данные клавиатуры, баланс
тегов) и обычное сообщение.
"""
from __future__ import annotations

import html as _html
import re
from collections.abc import Callable, Collection, Mapping

from aiogram.types import InlineKeyboardMarkup

from awgbot.render import bar
from awgbot.render.textfmt import rich
from tests5.bot.screens.kit import view
from tests5.bot.screens.kit.tape import Record

BOT_USERNAME = "test_bot"     # имя бота стенда: ссылки /start на него проверяются по грамматике payload
TEXT_MAX, CAPTION_MAX, TOAST_MAX, CB_MAX, ROWS_MAX, LABEL_MAX = 4096, 1024, 200, 64, 10, 18
CANCELS = ("⬅️ Отмена", "✖️ Отмена")       # под подтверждением и под приглашением
# кружок 🟢/🔴 на кнопке — состояние объекта (устройство или профиль на связи), тумблеры — ✅/☑️
CIRCLE_OK_PREFIXES = ("d:open:", "d:gen_", "fr:open:", "fr:gen_", "c:open:")
CIRCLE_ACTIONS: tuple[str, ...] = ()

ALLOWED = {"b": set(), "i": set(), "u": set(), "s": set(), "code": {"class"}, "pre": set(),
           "a": {"href"}, "blockquote": {"expandable"}, "tg-spoiler": set()}
_TAG = re.compile(r'<(/?)([a-z][a-z0-9-]*)((?:\s+[a-z-]+(?:="[^"<>]*")?)*)\s*>')
_ATTR = re.compile(r'([a-z-]+)(?:="[^"<>]*")?')
_ENTITY = re.compile(r'&(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);')
_START = re.compile(rf'href="https://t\.me/{BOT_USERNAME}\?start=([^"]*)"')
# меню чата снимка погашено целиком (номер — по ленте); у строк чужого чата хвост « → чат …» — их номера из
# другой нумерации и с итогами чата снимка не сверяются
_PAYLOAD = re.compile(r'[A-Za-z0-9_-]{1,64}')


def label_len(text: str) -> int:
    """Длина подписи, как она видна: селектор варианта U+FE0F («☑️») ширины не добавляет, иначе «☑️ Х»
    и «✅ Х» считались бы по-разному."""
    return len(text.replace("️", ""))


def html_problems(text: str, allowed: Mapping[str, Collection[str]] = ALLOWED,
                  void: Collection[str] = ()) -> list[str]:
    """Разметка, которую Telegram не примет: тег вне списка, атрибут вне списка, «<» или «&» не тегом и не
    сущностью, несбалансированные теги (`void` — теги без пары)."""
    out: list[str] = []
    stack: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if text.startswith(rich.BARE, i):                 # метка слоя: комментарий Telegram выбрасывает (Bot API 10.5)
            i += len(rich.BARE)
            continue
        if ch == "<":
            m = _TAG.match(text, i)
            if m is None:
                out.append(f"неэкранированный «<» на позиции {i}: {text[i:i + 20]!r}")
                i += 1
                continue
            closing, name, attrs = m.group(1), m.group(2), m.group(3)
            if name not in allowed:
                out.append(f"тег <{name}> вне разрешённых")
            elif closing:
                if attrs.strip():
                    out.append(f"атрибуты у закрывающего </{name}>")
                if not stack or stack[-1] != name:
                    out.append(f"</{name}> без пары (открыты: {stack})")
                else:
                    stack.pop()
            else:
                for a in _ATTR.findall(attrs):
                    if a not in allowed[name]:
                        out.append(f"атрибут {a} у <{name}>")
                if name not in void:
                    stack.append(name)
            i = m.end()
            continue
        if ch == "&":
            m = _ENTITY.match(text, i)
            if m is None:
                out.append(f"неэкранированный «&» на позиции {i}: {text[i:i + 20]!r}")
                i += 1
                continue
            i = m.end()
            continue
        i += 1
    if stack:
        out.append(f"незакрытые теги: {stack}")
    return out


def plain(text: str) -> str:
    """Текст после разбора разметки — по нему Telegram считает длину."""
    return _html.unescape(_TAG.sub("", text))


def problems(shot_id: str, rec: Record, labels: Collection[str] = ()) -> list[str]:
    """Нарушения пределов Telegram и правил раскладки в записи снимка; labels — подписи,
    которым длинная подпись в ряду разрешена макетом."""
    out: list[str] = []
    allowed_long = set(labels)
    for c in rec.calls:
        where = f"{shot_id} {c.head}"
        if c.toast is not None:
            n = len(c.toast.encode("utf-16-le")) // 2           # Telegram считает в UTF-16
            if n > TOAST_MAX:
                out.append(f"{where}: всплывашка {n} > {TOAST_MAX}")
            if _TAG.search(c.toast) or _ENTITY.search(c.toast):
                out.append(f"{where}: разметка во всплывашке (Telegram покажет её буквально)")
        if c.body is not None and c.page:
            out += [f"{where}: {p}" for p in html_problems(c.body, view.ALLOWED, view.VOID)]
            if isinstance(c.markup, InlineKeyboardMarkup):
                out += _limits(where, c.markup)
            continue
        if c.body is not None:
            limit = CAPTION_MAX if c.caption else TEXT_MAX
            n = len(plain(c.body))
            if n > limit or (not c.caption and n == 0):
                out.append(f"{where}: длина {n} вне 1…{limit}")
            out += [f"{where}: {p}" for p in html_problems(c.body)]
            for payload in _START.findall(c.body):
                if not _PAYLOAD.fullmatch(payload):
                    out.append(f"{where}: payload /start {payload!r} вне [A-Za-z0-9_-]{{1,64}}")
        if isinstance(c.markup, InlineKeyboardMarkup):
            out += _layout(where, c.markup, allowed_long)
    return out


def _limits(where: str, markup: InlineKeyboardMarkup) -> list[str]:
    """Клавиатура любого сообщения: число рядов и длина данных кнопки."""
    rows = markup.inline_keyboard
    out = [f"{where}: рядов {len(rows)} > {ROWS_MAX}"] if len(rows) > ROWS_MAX else []
    return out + [f"{where}: callback_data {b.callback_data!r} — {len(b.callback_data.encode())} байт вне 1…{CB_MAX}"
                  for row in rows for b in row
                  if b.callback_data is not None and not 1 <= len(b.callback_data.encode()) <= CB_MAX]


def _layout(where: str, markup: InlineKeyboardMarkup, allowed_long: set[str]) -> list[str]:
    rows = markup.inline_keyboard
    out = _limits(where, markup)
    texts_ = [b.text for b in rows[0]] if len(rows) == 1 else []
    if len(texts_) == 2 and "⬅️ Отмена" in texts_ and "✏️ Другое" not in texts_:
        # подтверждение: один ряд, «Отмена» первой, действие второй; пресеты с «✏️ Другое» — выбор, не оно
        if texts_[0] != "⬅️ Отмена":
            out.append(f"{where}: подтверждение не вида [⬅️ Отмена][действие]: {texts_}")
    for row in rows:
        for b in row:
            if b.text in CANCELS and getattr(b, "style", None) is not None:
                out.append(f"{where}: «{b.text}» красная")
            if "🏠" in b.text and b.text != bar.EXIT:
                out.append(f"{where}: «🏠» на кнопке «{b.text}» — выход зовётся «{bar.EXIT}»")
            if (b.text.startswith(("🟢", "🔴")) and b.text not in CIRCLE_ACTIONS
                    and not (b.callback_data or "").startswith(CIRCLE_OK_PREFIXES)):
                out.append(f"{where}: кружок вместо ✅/☑️ на кнопке «{b.text}»")
            if len(row) >= 2 and label_len(b.text) > LABEL_MAX and b.text not in allowed_long:
                out.append(f"{where}: подпись «{b.text}» ({label_len(b.text)}) длиннее "
                           f"{LABEL_MAX} в ряду из {len(row)}")
    return out


def page_problems(shot_id: str, rec: Record, *, viewer: bool, times: Collection[str]) -> tuple[list[str], set[str]]:
    """(нарушения богатых сообщений записи, сработавшие исключения `times`); `viewer` — чат снимка не знает пояса
    смотрящего. В чужом чате пояс не судится: чей он, запись не говорит."""
    used: set[str] = set()
    out = [f"{shot_id} {c.head}: {p}" for c in rec.calls if c.page
           for p in view.page_problems(c, viewer=viewer and " → чат " not in c.head, times=times, used=used)]
    return out + [f"{shot_id}: {p}" for p in view.said_problems(rec.calls)], used


def listmsg_problems(shot_id: str, rec: Record) -> list[str]:
    """Сообщение со ссылкой на снимок списка (`list-snap-`) несёт «Скрыть» или оно — живое меню: ссылка без
    способа убрать сообщение висит до смерти снимка."""
    out = []
    for c in rec.calls:
        if c.body and "list-snap-" in c.body and not c.head.startswith("~"):
            buttons = ([b for row in c.markup.inline_keyboard for b in row]
                       if isinstance(c.markup, InlineKeyboardMarkup) else [])
            if not buttons and not (c.page and rich.split(c.body)[1]):
                out.append(f"{shot_id} {c.head}: ссылка на снимок без «Скрыть» и не на живом меню")
    return out


def long_labels(rec: Record) -> set[str]:
    """Длинные подписи в рядах из 2+ — для сторожа отживших исключений."""
    return {b.text for c in rec.calls if isinstance(c.markup, InlineKeyboardMarkup)
            for row in c.markup.inline_keyboard if len(row) >= 2
            for b in row if label_len(b.text) > LABEL_MAX}


def circle_actions_seen(rec: Record) -> set[str]:
    """Подписи из CIRCLE_ACTIONS, встреченные в записи, — для сторожа отживших исключений."""
    return {b.text for c in rec.calls if isinstance(c.markup, InlineKeyboardMarkup)
            for row in c.markup.inline_keyboard for b in row if b.text in CIRCLE_ACTIONS}


# ── метки пояса: у каждого времени, которое видит человек, — «(UTC+5)» ──────
# Сразу за временем — метка « (UTC…)» (без тега между ними: метка внутри той же ссылки, что и время), либо
# связка «–» / «→» к следующему времени той же группы («20:00–07:00 (UTC+5)»). Метка не у времени и не у имени
# пояса — ошибка. Не проверяются <code>, <pre> (адреса, команды, примеры ввода), <blockquote> без expandable
# (текст выпуска) и кнопки (метку несёт текст того же сообщения).
_TIME = re.compile(r"(?<![\d:.])\d{1,2}:\d{2}(?::\d{2})?(?![\d:])")
_LABEL = re.compile(r" \((UTC(?:[+-]\d{1,2}(?::\d{2})?)?)\)")
_SKIP = re.compile(r"<code>.*?</code>|<pre>.*?</pre>|<blockquote>.*?</blockquote>", re.S)
_ANY_TAG = re.compile(r"<[^>]+>")
_LINK = re.compile(r"^\s*(?:–|-|→)\s*(?:\d{1,2}-е,\s*)?$")
_ZONE_NAME = re.compile(r"(?:[A-Za-z_]+/[A-Za-z_+-]+|UTC[+-]?[\d:]*)$")
_TAG_MARK = "\x01"


def time_problems_in(text: str, expected: set[str]) -> list[str]:
    """Нарушения меток пояса в тексте: строка и что с ней не так."""
    out = []
    for raw in _SKIP.sub(" ", text or "").splitlines():
        line = _ANY_TAG.sub(_TAG_MARK, raw)               # тег между временем и меткой — метка снаружи ссылки
        shown = line.replace(_TAG_MARK, "").strip()
        labels = list(_LABEL.finditer(line))
        spans = [m.span() for m in labels]
        times = [m for m in _TIME.finditer(line) if not any(a <= m.start() < b for a, b in spans)]
        for k, t in enumerate(times):
            lab = _LABEL.match(line, t.end())
            if lab:
                if lab.group(1) not in expected:
                    out.append(f"метка {lab.group(1)} вместо {'/'.join(sorted(expected))}: {shown}")
                continue
            nxt = times[k + 1] if k + 1 < len(times) else None
            if nxt is None or not _LINK.match(line[t.end():nxt.start()]):
                out.append(f"время без метки пояса: {shown}")
        time_ends = {t.end() for t in times}
        for lab in labels:
            before = line[:lab.start()].replace(_TAG_MARK, "")
            if lab.start() not in time_ends and not _ZONE_NAME.search(before):
                out.append(f"метка не у времени: {shown}")
    return out


def time_problems(shot_id: str, rec: Record, times: Collection[str],
                  expected: set[str]) -> tuple[list[str], set[str]]:
    """(нарушения, сработавшие исключения): строка с подстрокой из `times` не считается."""
    allowed = set(times)
    out: list[str] = []
    used: set[str] = set()
    for c in rec.calls:
        # богатое тело — `page_problems`: пояса в нём нет вовсе
        for what, text in (("текст", None if c.page else c.body), ("всплывашка", c.toast)):
            for p in time_problems_in(text or "", expected):
                hit = {a for a in allowed if a in p}
                if hit:
                    used |= hit
                    continue
                out.append(f"{shot_id} {c.head} ({what}): {p}")
    return out, used


# ── метка «-n»: ссылки на экраны в уведомлениях — с ней, на экранах и в итогах — без неё ──
# Ссылка уведомления без метки перерисовывает живое меню где-то выше в чате (нажал — «ничего не произошло»);
# метка на экране открывает экран с экрана новым сообщением, и меню в чате множатся.
NEW = "-n"
_ANY_START = re.compile(r'href="https://t\.me/[A-Za-z0-9_]+\?start=([A-Za-z0-9_-]+)"')


def mark_problems(shot_id: str, rec: Record, notified: set[str], is_screen: Callable[[str], bool]) -> list[str]:
    """notified — тексты уведомлений, отправленных за снимок; is_screen — грамматика ссылок на экраны."""
    out: list[str] = []
    for c in rec.calls:
        if not c.body:
            continue
        for p in _ANY_START.findall(c.body):
            if c.body in notified:
                if not p.endswith(NEW) and is_screen(p):
                    out.append(f"{shot_id} {c.head}: ссылка уведомления без метки «-n»: {p}")
                elif not p.endswith(NEW):
                    # параметр, которого грамматика экранов не знает: из уведомления он не откроется внизу чата
                    out.append(f"{shot_id} {c.head}: ссылка уведомления вне грамматики экранов: {p}")
            elif p.endswith(NEW) and is_screen(p[:-len(NEW)]):
                out.append(f"{shot_id} {c.head}: метка «-n» вне уведомления: {p}")
    return out
