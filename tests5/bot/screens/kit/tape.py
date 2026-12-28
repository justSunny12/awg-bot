"""Лента снимка экрана: что бот сказал Telegram за последний шаг — строками формата эталона.

Источник — журнал подставного чата `tests5.bot._chat.Tg.calls` (имя метода и объект метода aiogram со всеми
полями). Ответов чата журнал не хранит, поэтому лента восстанавливает их сама и детерминированно:
- номер нового сообщения: чат раздаёт номера одним счётчиком на все чаты и только при успешной отправке, —
  значит новые номера шага, взятые по возрастанию, ложатся на успешные отправки шага (текст и файлы — анимация,
  документ, фото — один счётчик) по порядку журнала;
  сообщения человека и нажатое меню стенд называет сам (`step(person=…, pressed=…)`), их отправкой не считают;
- провал по заказу: очередь `Tg.fail` снимается в начале шага и расходуется по журналу тем же порядком, что
  в чате (очередь, поставленная внутри шага, — ошибка стенда, а не тихая путаница номеров);
- правка удалённого: удаления помнятся с начала ленты, правка удалённого — отказ, как у чата;
- повторный ответ на колбэк — по `callback_query_id` с начала ленты.
- что стояло в сообщении до правки: тело слоя сверяется с прежним телом того же сообщения.
Нумерация — своя в каждом чате: в чате снимка #1 — живое меню, открытое подготовкой (`menu`: человек пишет под
приглашением, которое прислал бот до ленты), иначе нажатое меню или первое сообщение человека, новые — с #2;
в чужих — с #1, адресат подписью из таблицы стенда (` → чат <подпись>`).

Богатое сообщение печатается блоками, по строке на блок и на строку таблицы: переводов строк в его HTML нет, и
склеенные строки — ровно то, что ушло. Слой — строкой `══ над слоем: …` и блоками слоя: хозяин под слоем уже снят
своим эталоном. Но только когда тело над чертой — то самое, что стояло в сообщении (раскрытие блоков не в счёт, оно
названо в строке); иначе хозяин печатается весь — изменившийся под слоем экран эталон покажет.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove

from awgbot.bot.store.msgs import HIDES
from awgbot.render.textfmt import rich
from tests5.bot._chat import NOT_FOUND_EDIT, Tg

# методы, которые бот зовёт без следа для человека (имя бота на старте, меню команд, адрес присланного файла перед
# скачиванием): в ленту не пишутся
SILENT = frozenset({"getMe", "setMyCommands", "deleteMyCommands", "setChatMenuButton", "getFile",
                    "sendChatAction"})
_EDITS = frozenset({"editMessageText", "editMessageCaption", "editMessageMedia", "editMessageReplyMarkup"})
# отправки файлов: строка `+ <вид> #N` с подписью и кнопками, как у текста (QR, файл конфигурации, резервная копия)
_FILES = {"sendAnimation": "animation", "sendDocument": "document", "sendPhoto": "photo"}
_ALBUM = "sendMediaGroup"            # одна отправка — несколько сообщений: строка `+ album #N…#M` с подписью первого
_TEXTS = frozenset({"sendMessage", "sendRichMessage"})
_SENDS = frozenset({*_TEXTS, _ALBUM, *_FILES})
_KNOWN = _EDITS | _SENDS | {"deleteMessage", "deleteMessages"}


@dataclass
class Call:
    """Один исходящий вызов: head — строка вида (`= edit #1`, `~ …`), body — текст HTML как ушёл,
    toast — текст всплывашки (предел 200, без разметки), markup — клавиатура."""
    head: str
    body: str | None = None
    caption: bool = False          # body — подпись файла (предел 1024), а не текст (4096)
    toast: str | None = None
    markup: object | None = None
    before: str | None = None      # у правки — HTML, который стоял в сообщении; не богатый или неизвестен — нет

    @property
    def page(self) -> bool:
        """Тело — богатое сообщение."""
        return self.body is not None and not self.caption and rich.is_page(self.body)


@dataclass
class Record:
    """Запись снимка: последнее действие, вызовы последнего шага и все вызовы ленты с подготовкой —
    по всем судят, что ни одно нажатие не ушло в обработчик устаревшей кнопки."""
    action: str
    calls: list[Call] = field(default_factory=list)
    everything: list[Call] = field(default_factory=list)


class UnknownMethod(AssertionError):
    """Метод, которого лента не знает: новый вызов в коде должен попасть в ленту осознанно,
    а не молча выпасть из эталона."""


def is_menu(markup: object, html: str = "") -> bool:
    """Живое меню: инлайн-кнопки кроме «Скрыть» (hd, hdk) или слой в тексте `html` (панели под ним нет). Уведомление
    или след с одной «Скрыть» меню не становится — нажатия идут в прежнее меню."""
    if rich.split(html)[1]:
        return True
    if not isinstance(markup, InlineKeyboardMarkup):
        return False
    return any(b.callback_data not in HIDES for row in markup.inline_keyboard for b in row)


def _why(err: str | Exception) -> str:
    return err if isinstance(err, str) else f"{type(err).__name__}: {err}"


class Tape:
    """Лента над подставным чатом. Стенд зовёт `step` в начале каждого шага (после сообщения человека,
    но до подачи обновления), `record` — после последнего."""

    def __init__(self, tg: Tg, chat: int, peers: Mapping[int, str] | None = None, *, menu: int | None = None,
                 known: Sequence[int] = ()) -> None:
        """`menu` — живое меню, под которым нажали в конце подготовки: оно #1. `known` — подготовка кончилась вводом
        под открытым диалогом: служебные сообщения диалога, первым — живое меню, нумеруются с #1 по порядку, ввод
        шага — следующий; иначе ввод шага занял бы #1, и из эталона не понять, что живое меню ушло последним."""
        self.tg = tg
        self.chat = int(chat)
        self.peers = dict(peers or {})
        self.nav: int | None = None if menu is None else int(menu)   # живое меню чата снимка — номер в чате Tg
        self._num: dict[tuple[int, int], int] = {} if menu is None else {(self.chat, int(menu)): 1}
        self._next: dict[int, int] = {self.chat: 2}
        if known:
            self.nav = int(known[0])
            self._num = {(self.chat, int(mid)): i for i, mid in enumerate(known, 1)}
            self._next = {self.chat: len(known) + 1}
        self._mine: set[int] = set()                  # номера Tg, взятые не отправкой бота
        self._deleted: set[tuple[int, int]] = set()
        self._stood = {(c, mid): v["text"] for c, held in tg.chats.items() for mid, v in held.items() if v.get("rich")}
        self._answered: set[str] = set()
        self._top = max((m for c in tg.chats.values() for m in c), default=0)
        self._seen = len(tg.calls)
        self._fails = self._fail_snapshot()
        self._steps = 0
        self._action = ""
        self._last: list[Call] = []
        self._all: list[Call] = []

    # ── шаги ────────────────────────────────────────────────────────────
    def step(self, action: str, *, person: int | None = None, pressed: int | None = None) -> None:
        """Начало шага: прежний шаг уходит в ленту. person — номер Tg сообщения человека этого шага,
        pressed — номер Tg меню, под которым нажали; в первом шаге любое из них — #1 чата снимка."""
        named = [int(mid) for mid in (pressed, person) if mid is not None]
        # до разбора прежнего шага: сообщение человека уже в чате. Меню под нажатием не от отправки бота только
        # в первом шаге (его ставит стенд); позже нажимают то, что бот отправил прежним шагом, — его номер
        # выдаёт разбор отправки
        self._mine.update(int(mid) for mid in (person, pressed if self._steps == 0 else None) if mid is not None)
        self._absorb()
        self._last = []
        self._fails = self._fail_snapshot()
        self._steps += 1
        self._action = action
        for mid in named:
            key = (self.chat, mid)
            if key not in self._num:
                self._num[key] = 1 if self._steps == 1 and 1 not in self._numbers(self.chat) \
                    else self._take(self.chat)
            self._top = max(self._top, mid)

    def record(self) -> Record:
        """Запись: вызовы с начала последнего шага (или всей ленты, если шагов не было)."""
        self._absorb()
        return Record(action=self._action, calls=list(self._last), everything=list(self._all))

    def number(self, chat: int, mid: int) -> int:
        """Номер сообщения Tg в нумерации ленты (для сообщений на шагах стенда)."""
        return self._numbered(int(chat), int(mid))

    # ── разбор журнала ──────────────────────────────────────────────────
    def _fail_snapshot(self) -> dict[str, list[str | Exception]]:
        self._queues = dict(self.tg.fail)          # те же списки: новая очередь внутри шага видна по личности
        return {name: list(q) for name, q in self.tg.fail.items()}

    def _absorb(self) -> None:
        batch = self.tg.calls[self._seen:]
        if not batch:
            return
        self._seen = len(self.tg.calls)
        outcomes = [self._outcome(name) for name, _ in batch]
        for name in set(self._fails) | set(self.tg.fail):
            same = self.tg.fail.get(name) is self._queues.get(name)
            assert same and len(self.tg.fail.get(name, [])) == len(self._fails.get(name, [])), \
                f"очередь отказов {name} менялась внутри шага — ставь её до начала шага"
        sends = [i for i, (name, _) in enumerate(batch) if name in _SENDS and outcomes[i] is None]
        takes = {i: len(batch[i][1].media) if batch[i][0] == _ALBUM else 1 for i in sends}
        fresh = self._fresh(batch)
        unknown = [name for name, _ in batch if name not in _KNOWN and name not in SILENT
                   and name != "answerCallbackQuery"]
        if unknown and len(fresh) != sum(takes.values()):
            # незнакомый ленте метод отправки (`sendVideo`) берёт номера, которых лента не
            # считает: номера не сводятся из-за него, и диагноз — он, а не стенд, не назвавший сообщение
            self._fails = self._fail_snapshot()
            self._last = [Call(f"? {name}") for name in unknown]
            self._all += self._last
            raise UnknownMethod(f"лента не знает метод {', '.join(unknown)} — добавь его в ленту")
        assert len(fresh) == sum(takes.values()), (
            f"лента не сводит номера: отправлено {sum(takes.values())}, новых сообщений {len(fresh)} — сообщение "
            "человека или меню, поставленное стендом, не названо в step()")
        numbers = iter(fresh)
        given = {i: [next(numbers) for _ in range(n)] for i, n in takes.items()}
        lines: list[Call] = []
        shown: dict[tuple[int, int], tuple[str, Any]] = {}
        for i, (name, method) in enumerate(batch):
            if name == "editMessageText" and outcomes[i] is None:
                # второй раз тот же вид тому же сообщению в одном шаге: Telegram отвечает «не изменено», человек не видит
                # ничего, а сколько таких правок пришло, решает не экран, а число строк хода
                key, view = (int(method.chat_id), int(method.message_id)), (_html_of(method), method.reply_markup)
                if shown.get(key) == view:
                    continue
                shown[key] = view
            lines += self._lines(name, method, outcomes[i], given.get(i, []))
        self._fails = self._fail_snapshot()
        self._last = lines
        self._all += lines
        unknown = [c.head[2:] for c in lines if c.head.startswith("? ")]
        if unknown:
            raise UnknownMethod(f"лента не знает метод {', '.join(unknown)} — добавь его в ленту")

    def _outcome(self, name: str) -> str | None:
        queue = self._fails.get(name)
        return _why(queue.pop(0)) if queue else None

    def _fresh(self, batch: list[tuple[str, Any]]) -> list[int]:
        """Номера Tg, выданные отправкам шага: живые и упомянутые выше прежней вершины, кроме названных стендом."""
        seen = {m for c in self.tg.chats.values() for m in c}
        for name, method in batch:
            if name == "deleteMessages":
                seen |= {int(m) for m in method.message_ids}
            elif name == "deleteMessage" or name in _EDITS:
                seen.add(int(method.message_id))
        fresh = sorted(m for m in seen if m > self._top and m not in self._mine)
        self._top = max([self._top, *seen])
        return fresh

    def _numbers(self, chat: int) -> set[int]:
        return {n for (c, _), n in self._num.items() if c == chat}

    def _take(self, chat: int) -> int:
        n = self._next.get(chat, 1)
        self._next[chat] = n + 1
        return n

    def _numbered(self, chat: int, mid: int) -> int:
        key = (chat, mid)
        if key not in self._num:
            self._num[key] = self._take(chat)
        return self._num[key]

    def _to(self, chat: int) -> str:
        if chat == self.chat:
            return ""
        return f" → чат {self.peers.get(chat, f'tg {chat}')}"

    def _lines(self, name: str, m: Any, failed: str | None, mids: list[int]) -> list[Call]:
        if name in SILENT:
            return []
        if name == "answerCallbackQuery":
            return [self._answer(m)]
        if name not in _KNOWN:
            return [Call(f"? {name}")]
        chat = int(m.chat_id)
        to = self._to(chat)
        if name in _SENDS:
            if failed is not None:
                return [Call(f"! {name}{to} — отказ: {failed}")]
            assert mids
            if name == _ALBUM:
                first, *_, last = [self._numbered(chat, x) for x in mids]
                return [Call(f"+ album #{first}…#{last}{to}", m.media[0].caption or "", caption=True)]
            mid = mids[0]
            # файл с кнопками меню — тоже живое меню: под ним нажимают дальше
            html = _html_of(m)
            if chat == self.chat and is_menu(m.reply_markup, html):
                self.nav = mid
            n = self._numbered(chat, mid)
            if name in _TEXTS:
                self._stood[(chat, mid)] = html
                return [Call(f"+ send #{n}{to}", html, markup=m.reply_markup)]
            return [Call(f"+ {_FILES[name]} #{n}{to}", m.caption, caption=True, markup=m.reply_markup)]
        if name in ("deleteMessage", "deleteMessages"):
            gone = [int(x) for x in m.message_ids] if name == "deleteMessages" else [int(m.message_id)]
            out = []
            for x in gone:
                self._deleted.add((chat, x))
                out.append(Call(f"- delete #{self._numbered(chat, x)}{to}"))
            return out
        return [self._edit(name, m, chat, failed)]

    def _edit(self, name: str, m: Any, chat: int, failed: str | None) -> Call:
        mid = int(m.message_id)
        n, to = self._numbered(chat, mid), self._to(chat)
        if (chat, mid) in self._deleted or failed == NOT_FOUND_EDIT:
            return Call(f"! правка удалённого #{n}{to} — отказ")
        if failed is not None:
            return Call(f"! {name} #{n}{to} — отказ: {failed}")
        html = _html_of(m)
        if chat == self.chat and is_menu(m.reply_markup, html):
            self.nav = mid
        if name == "editMessageText":
            before, self._stood[(chat, mid)] = self._stood.get((chat, mid)), html
            return Call(f"= edit #{n}{to}", html, markup=m.reply_markup, before=before)
        if name == "editMessageCaption":
            # подпись правится вместе с кнопками: без кнопок это след из итога, а не погашенное меню
            return Call(f"= caption #{n}{to}", m.caption or "", caption=True, markup=m.reply_markup)
        if name == "editMessageMedia":
            return Call(f"= media #{n}{to}", m.media.caption or "", caption=True, markup=m.reply_markup)
        if m.reply_markup is None or not getattr(m.reply_markup, "inline_keyboard", None):
            return Call(f"- markup off #{n}{to}")
        return Call(f"= markup #{n}{to}", markup=m.reply_markup)

    def _answer(self, m: Any) -> Call:
        text = m.text or ""
        if m.callback_query_id in self._answered:
            return Call("~ (повторный ответ)" + (f" {text}" if text else ""))
        self._answered.add(m.callback_query_id)
        mark = "~!" if m.show_alert else "~"
        return Call(f"{mark} {text}" if text else f"{mark} (пустой ответ)", toast=text)


def _html_of(m: Any) -> str:
    """Тело отправки или правки: обычное или богатое; у файла — пусто."""
    page = getattr(m, "rich_message", None)
    return (page.html if page is not None else getattr(m, "text", None)) or ""


# ── сериализация ─────────────────────────────────────────────────────────────
# конец блока (и начало содержимого раскрываемого) — конец строки эталона
_BREAK = re.compile(r"(</p>|</h3>|</tr>|</table>|</summary>|</details>|</tg-button-row>|</blockquote>|</footer>|</pre>|<hr>"
                    r"|<table compact striped>|<!--layer-->)(?=.)")
_CODE = re.compile(r"<pre>.*?</pre>", re.S)        # в блоке кода перевод строки — как есть
OVER = "══ над слоем: "
_FOLD_OPEN = re.compile(r"<details open><summary>(.*?)</summary>")


def page_lines(html: str) -> list[str]:
    """Богатое тело строками эталона: блок или строка таблицы — своей строкой; склеенные — исходный HTML."""
    assert "\n" not in _CODE.sub("", html), f"перевод строки в богатом сообщении Telegram читает пробелом: {html[:80]!r}"
    return _BREAK.sub(r"\1\n", html).split("\n")


def host_name(host: str) -> str:
    """Имя экрана словами: первая строка (путь или заголовок) без разметки."""
    return re.sub(r"<[^>]+>", "", re.split(r"</p>|</h3>|<br>", host, maxsplit=1)[0])


def _closed(html: str) -> str:
    return html.replace("<details open>", "<details>")


def layer_lines(html: str, before: str | None) -> list[str]:
    """Слой строками эталона: хозяин — именем, если над чертой то же, что стояло (`before`), иначе — весь."""
    host, layer, inside = rich.split(html)
    if before is None or _closed(rich.split(before)[0]) != _closed(host):
        return page_lines(html)
    opened = [re.sub(r"<[^>]+>", "", name) for name in _FOLD_OPEN.findall(host)]
    return [OVER + host_name(host) + (f" · раскрыто: {'; '.join(opened)}" if opened else "")
            + (f" · слой в блоке «{inside}»" if inside else ""), *page_lines(layer)]


def body_lines(c: Call) -> list[str]:
    assert c.body is not None
    if not c.page:
        return c.body.split("\n")
    return layer_lines(c.body, c.before) if rich.split(c.body)[1] else page_lines(c.body)


def _button(b: InlineKeyboardButton) -> str:
    target: str
    if b.callback_data is not None:
        target = b.callback_data
    elif b.url is not None:
        target = b.url
    elif b.copy_text is not None:
        # многострочный текст копирования — одной строкой: формат эталона построчный
        target = "copy:" + b.copy_text.text.replace("\n", "\\n")
    else:
        target = "?"
    red = " | красная" if getattr(b, "style", None) == "danger" else ""
    return f"[{b.text} | {target}{red}]"


def markup_lines(markup: object) -> list[str]:
    if markup is None:
        return []
    if isinstance(markup, InlineKeyboardMarkup):
        return ["  " + " ".join(_button(b) for b in row) for row in markup.inline_keyboard]
    if isinstance(markup, ReplyKeyboardMarkup):
        return ["  reply: " + " ".join(f"[{b.text}]" for b in row) for row in markup.keyboard]
    if isinstance(markup, ReplyKeyboardRemove):
        return ["  reply: (снята)"]
    return [f"  ? {type(markup).__name__}"]


def serialize(shot_id: str, title: str, rec: Record) -> str:
    out = [f"### {shot_id}" + (f" — {title}" if title else ""), rec.action]
    for c in rec.calls:
        out.append(c.head)
        if c.body is not None and not c.head.startswith("~"):
            out.extend(body_lines(c))
        out.extend(markup_lines(c.markup))
    return "\n".join(out) + "\n"
