"""Проверки записи снимка: пределы Telegram, разметка HTML, правила раскладки, метки пояса и метки «-n».

Цена ошибки: предел Telegram (4096 знаков, 64 байта колбэка, 200 знаков всплывашки) или битый HTML — отказ
Bot API на живом экране, и человек остаётся без ответа; проверка, которая молчит, ставит печать «проверено» на
экран, который Telegram отвергнет. Исключения — точечные, по id снимка; исключение, которое больше не нужно, —
провал стенда (`long_labels`, сработавшие исключения меток пояса).
"""
from __future__ import annotations

import html as _html
import re
from collections.abc import Callable, Iterable, Mapping

from aiogram.types import InlineKeyboardMarkup

from tests5.bot.screens.kit.tape import Record

BOT_USERNAME = "test_bot"     # имя бота стенда: ссылки /start на него проверяются по грамматике payload
TEXT_MAX, CAPTION_MAX, TOAST_MAX, CB_MAX, ROWS_MAX, LABEL_MAX = 4096, 1024, 200, 64, 10, 18
CANCELS = ("⬅️ Отмена", "✖️ Отмена")       # под подтверждением и под приглашением
# кружок 🟢/🔴 на кнопке — состояние объекта (устройство или профиль на связи), тумблеры — ✅/☑️
CIRCLE_OK_PREFIXES = ("d:open:", "d:gen_", "fr:open:", "fr:gen_", "c:open:")
CIRCLE_ACTIONS: tuple[str, ...] = ()

# Длинная подпись в ряду из 2+ разрешена макетом экрана — {id снимка: подписи}; длина — без селектора варианта.
# «✅/☑️ Простой со звуком» — 19 знаков в ряду из двух, подпись тумблера принята такой.
_LOUD_ON, _LOUD_OFF = frozenset({"✅ Простой со звуком"}), frozenset({"☑️ Простой со звуком"})
LABEL_EXCEPTIONS: dict[str, frozenset[str]] = {
    "adm.set.mon": _LOUD_ON, "adm.set.mon.edit.done": _LOUD_ON, "adm.set.mon.quiet": _LOUD_OFF,
    "gw.set.mon": _LOUD_ON, "gw.set.mon.quiet": _LOUD_OFF, "gw.set.mon.toggle": _LOUD_OFF,
    "gw.set.mon.edit.done": _LOUD_ON, "gw.set.mon.minutes.done": _LOUD_ON, "gw.set.mon.streak_one": _LOUD_ON,
}

# Строки, где время без метки пояса законно, — {id снимка: подстроки}: текст объявления пишет сам администратор;
# на главной пользователя причина стоит под строкой подписки с меткой, на экране подписки статус и пауза — рядом с
# концом срока с меткой: второй раз макет экрана её не ставит.
_BC_TEXT = "В субботу с 02:00 до 03:00"
TIME_LABEL_EXCEPTIONS: dict[str, frozenset[str]] = {
    sid: frozenset({_BC_TEXT}) for sid in ("adm.bc.preview", "adm.bc.preview.one", "adm.bc.send",
                                           "adm.bc.send.holders", "adm.bc.send.one", "adm.bc.send.undelivered")
} | {
    "cl.main.traffic_blocked": frozenset({"Обновится 01.10 в 00:00"}),
    "cl.main.paused": frozenset({"На паузе до 25.09 12:00"}),
    "cl.main.warned_paused": frozenset({"На паузе до 25.09 12:00"}),
    "cl.sub.expired": frozenset({"истекла 10.09 12:00"}),
} | {
    sid: frozenset({f"на паузе до {until}", f"с 15.09 по {until}"}) for sid, until in (
        ("cl.sub.paused", "25.09 12:00"), ("cl.pause.other.done", "25.09 12:00"),
        ("cl.pause.pick", "22.09 12:00"), ("cl.pause.pick.mail", "22.09 12:00"))
}

ALLOWED = {"b": set(), "i": set(), "u": set(), "s": set(), "code": {"class"}, "pre": set(),
           "a": {"href"}, "blockquote": {"expandable"}, "tg-spoiler": set()}
_TAG = re.compile(r'<(/?)([a-z][a-z-]*)((?:\s+[a-z-]+(?:="[^"<>]*")?)*)\s*>')
_ATTR = re.compile(r'([a-z-]+)(?:="[^"<>]*")?')
_ENTITY = re.compile(r'&(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);')
_START = re.compile(rf'href="https://t\.me/{BOT_USERNAME}\?start=([^"]*)"')
# меню чата снимка погашено целиком (номер — по ленте); у строк чужого чата хвост « → чат …» — их номера из
# другой нумерации и с итогами чата снимка не сверяются
_MARKUP_OFF = re.compile(r"^- markup off #(\d+)$")
_PAYLOAD = re.compile(r'[A-Za-z0-9_-]{1,64}')


def label_len(text: str) -> int:
    """Длина подписи, как она видна: селектор варианта U+FE0F («☑️») ширины не добавляет, иначе «☑️ Х»
    и «✅ Х» считались бы по-разному."""
    return len(text.replace("️", ""))


def html_problems(text: str) -> list[str]:
    """Разметка, которую Telegram не примет: тег вне списка, атрибут вне списка, «<» или «&» не тегом и не
    сущностью, несбалансированные теги."""
    out: list[str] = []
    stack: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "<":
            m = _TAG.match(text, i)
            if m is None:
                out.append(f"неэкранированный «<» на позиции {i}: {text[i:i + 20]!r}")
                i += 1
                continue
            closing, name, attrs = m.group(1), m.group(2), m.group(3)
            if name not in ALLOWED:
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
                    if a not in ALLOWED[name]:
                        out.append(f"атрибут {a} у <{name}>")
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


def problems(shot_id: str, rec: Record, label_exceptions: Mapping[str, Iterable[str]]) -> list[str]:
    """Нарушения пределов Telegram и правил раскладки в записи снимка; label_exceptions — {id снимка:
    подписи}, которым длинная подпись в ряду разрешена макетом."""
    out: list[str] = []
    allowed_long = set(label_exceptions.get(shot_id, ()))
    for c in rec.calls:
        where = f"{shot_id} {c.head}"
        if c.toast is not None:
            n = len(c.toast.encode("utf-16-le")) // 2           # Telegram считает в UTF-16
            if n > TOAST_MAX:
                out.append(f"{where}: всплывашка {n} > {TOAST_MAX}")
            if _TAG.search(c.toast) or _ENTITY.search(c.toast):
                out.append(f"{where}: разметка во всплывашке (Telegram покажет её буквально)")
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


def _layout(where: str, markup: InlineKeyboardMarkup, allowed_long: set[str]) -> list[str]:
    out: list[str] = []
    rows = markup.inline_keyboard
    if len(rows) > ROWS_MAX:
        out.append(f"{where}: рядов {len(rows)} > {ROWS_MAX}")
    texts_ = [b.text for b in rows[0]] if len(rows) == 1 else []
    if len(texts_) == 2 and "⬅️ Отмена" in texts_ and "✏️ Другое" not in texts_:
        # подтверждение: один ряд, «Отмена» первой, действие второй; пресеты с «✏️ Другое» — выбор, не оно
        if texts_[0] != "⬅️ Отмена":
            out.append(f"{where}: подтверждение не вида [⬅️ Отмена][действие]: {texts_}")
    for row in rows:
        for b in row:
            if b.text in CANCELS and getattr(b, "style", None) is not None:
                out.append(f"{where}: «{b.text}» красная")
            if "🏠" in b.text:
                out.append(f"{where}: «🏠» на кнопке «{b.text}» — для возврата «⬅️ В меню»")
            if (b.text.startswith(("🟢", "🔴")) and b.text not in CIRCLE_ACTIONS
                    and not (b.callback_data or "").startswith(CIRCLE_OK_PREFIXES)):
                out.append(f"{where}: кружок вместо ✅/☑️ на кнопке «{b.text}»")
            if b.callback_data is not None and not 1 <= len(b.callback_data.encode()) <= CB_MAX:
                out.append(f"{where}: callback_data {b.callback_data!r} — "
                           f"{len(b.callback_data.encode())} байт вне 1…{CB_MAX}")
            if len(row) >= 2 and label_len(b.text) > LABEL_MAX and b.text not in allowed_long:
                out.append(f"{where}: подпись «{b.text}» ({label_len(b.text)}) длиннее "
                           f"{LABEL_MAX} в ряду из {len(row)}")
    return out


def listmsg_problems(shot_id: str, rec: Record) -> list[str]:
    """Сообщение со ссылкой на снимок списка (`list-snap-`) несёт «Скрыть» или оно — живое меню: ссылка без
    способа убрать сообщение висит до смерти снимка. Меню с итогом (у записи есть итог) не гаснет в
    «- markup off» — оно становится следом из одного итога."""
    out = []
    for c in rec.calls:
        if c.body and "list-snap-" in c.body and not c.head.startswith("~"):
            buttons = ([b for row in c.markup.inline_keyboard for b in row]
                       if isinstance(c.markup, InlineKeyboardMarkup) else [])
            if not buttons:
                out.append(f"{shot_id} {c.head}: ссылка на снимок без «Скрыть» и не на живом меню")
    for c in rec.everything:
        m = _MARKUP_OFF.match(c.head)
        if m and int(m.group(1)) in rec.notes:
            out.append(f"{shot_id} {c.head}: меню с итогом погашено целиком, а не следом из итога")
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


def time_problems(shot_id: str, rec: Record, exceptions: Mapping[str, Iterable[str]],
                  expected: set[str]) -> tuple[list[str], set[str]]:
    """(нарушения, сработавшие исключения): строка с подстрокой из exceptions[shot_id] не считается."""
    allowed = set(exceptions.get(shot_id, ()))
    out: list[str] = []
    used: set[str] = set()
    for c in rec.calls:
        for what, text in (("текст", c.body), ("всплывашка", c.toast)):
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
