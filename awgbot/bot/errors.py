"""errors.py — отказ словами человеку: один способ на весь бот.

Отказ агента — код провода, а не фраза: слова рисует бот, и называют они то, что человек может сделать с
исходом. Вид отказа (`kind_of`):
- `denied` — права сменились: «нельзя»; вход сбрасывает кэш `whoami` актора, а у нажатия ведёт себя как у
  устаревшей кнопки — главная роли новым сообщением по новому ответу агента;
- `agent` — агент не ответил (соединения нет, закрывается, версия разошлась): бот жив, агент — нет;
- `host` — агент не достучался до службы хоста (`unavailable{via: core}`): текст системы (`detail`) идёт
  только в журнал — экраны разделов, где он нужен человеку, показывают его сами; служба хоста занята
  (`code: busy`) — `host_busy`: повторить позже;
- `gateway` — нажатие исполняет агент шлюза, а сервер до него не достучался (`unavailable{via: gateway}`): связи нет,
  ничего не исполнено; шлюз на другой линии выпусков — `gateway_line`: связи не будет, пока его не обновят; шлюз не
  признал нажавшего администратором — `gateway_denied`: перечень на нём прежний, права на сервере ни при чём. Связь
  оборвалась или ответа нет, когда запрос уже ушёл, — `timeout`: исход неизвестен;
- `stale` — состояние ушло вперёд: кнопка устарела, раздел открыть заново;
- `timeout`, `interrupted` — исход неизвестен: проверить результат, прежде чем повторять;
- `shown` — повтор доставки нажатия, по которому код уже выпущен (`failed{shown_once}`): второй раз код не
  показывается. Бот сам не перевыпускает: чаще всего сообщение с кодом уже в чате, а новый выпуск молча погасил
  бы показанный код; новый код — новым нажатием;
- `repeat` — повтор доставки того же обновления, пока его ключ ещё исполняется: `busy{retry}` различается
  по `why` — `running` (ключ занят своим исполнением) — повтор доставки, молча, нажатию — пустой ответ, иначе
  спиннер. Ключ нажатия — его уникальный id: два касания одной кнопки — два нажатия, и от второго касания этот
  вид не защищает. Прочий `busy{retry}` (исполнитель агента занят, таблица ключей полна, читающая транзакция
  пачки не открылась, `why` нет вовсе) — как `agent`: агент сейчас не принимает, и молчать об этом нельзя;
- `internal` — прочее (сбой исполнителя, аргумент не по форме, предметный отказ без своих слов, исключение
  бота): «внутренняя ошибка», трасса — в журнал.
Путь файла хоста (`path`) и сырой текст исключения человеку не показываются никогда.

Предметный отказ операции (`failed{why}`) раздел переводит сам по своей таблице «код → слова» (`refused`): нажатию —
всплывашкой, вводу — строкой «⚠️ …», которую вызывающий ставит итогом первой строкой экрана-контекста. Код, которого
в таблице нет, и прочие отказы (`denied`, `unavailable`, `timeout`, `busy`) уходят входу как есть — его слова общие
для всех разделов.

Нажатие — всплывашка, сообщение — строка «⚠️ …». Отказы обработчиков разбирает вход (`middleware.py`): он
знает актора и держит кэш; `on_error` — страховка диспетчера на то, что упало мимо входа, и агента не зовёт.
"""
from __future__ import annotations

import logging
from typing import Final, Literal, Mapping

from aiogram.types import CallbackQuery, ErrorEvent, Message

from awgbot.agent.settings.model import UNWRITABLE
from awgbot.bot.agent import VIA
from awgbot.proto.errors import RemoteError
from awgbot.render import chat
from awgbot.render.textfmt.atoms import fail, toast_cap

log = logging.getLogger("awgbot.bot.errors")

Kind = Literal["denied", "agent", "host", "host_busy", "stale", "timeout", "interrupted", "shown", "repeat",
               "gateway", "gateway_line", "gateway_denied", "unwritable", "internal"]

HOST: Final = "core"                     # имя службы хоста в пометке звена отказа агента
GATEWAY: Final = "gateway"               # агент шлюза в той же пометке: запрос с адресатом
# запрос шлюзу ушёл, а ответа не дождались: у действия исход неизвестен
_LOST: Final = frozenset({"closed", "timeout"})
_GATEWAY: Final[dict[object, Kind]] = {"line": "gateway_line", "denied": "gateway_denied"}

_WORDS: Final[dict[str, str]] = {
    "denied": chat.DENIED,
    "agent": chat.AGENT_SILENT,
    "host": chat.HOST_SILENT,
    "host_busy": chat.HOST_BUSY,
    "stale": chat.STALE,
    "timeout": chat.TIMED_OUT,
    "interrupted": chat.INTERRUPTED,
    "shown": chat.SHOWN_ONCE,
    "repeat": chat.TIMED_OUT,             # то же действие ещё идёт: чем кончится, скажет его первый ответ
    "gateway": chat.GATEWAY_SILENT,
    "gateway_line": chat.GATEWAY_LINE,
    "gateway_denied": chat.GATEWAY_DENIED,
    "unwritable": chat.UNWRITABLE,         # какой файл, говорят разделы настроек и событие о нём
    "internal": chat.INTERNAL,
}


def kind_of(e: BaseException) -> Kind:
    """Вид отказа для слов. Отказ не от агента (свой `ApiError`, исключение) — `internal`."""
    if not isinstance(e, RemoteError) or e.via != VIA:
        return "internal"
    d = e.data
    if e.name == "denied":
        return "denied"
    if e.name == "unavailable":
        hop = d.get("via")
        if hop is None:                  # своё соединение: агента нет на сокете, закрытие, запись не ушла
            return "agent"
        if hop == GATEWAY:
            reason = d.get("why")
            return "timeout" if reason in _LOST else _GATEWAY.get(reason, "gateway")
        if hop != HOST:                  # сосед агента, кроме службы хоста, человеку ничего не говорит — как прочее
            return "internal"
        return "host_busy" if d.get("code") == "busy" else "host"
    if e.name == "version":
        return "agent"
    if e.name == "timeout":
        return "timeout"
    if e.name == "failed" and d.get("why") == "interrupted":
        return "interrupted"
    if e.name == "failed" and d.get("why") == "shown_once":
        return "shown"
    if e.name == "failed" and d.get("why") == UNWRITABLE:
        return "unwritable"
    if e.name == "stale":
        return "stale"
    if e.name == "busy" and d.get("retry"):
        return "repeat" if d.get("why") == "running" else "agent"
    return "internal"


def toast(kind: Kind) -> str:
    """Всплывашка отказа: с заглавной, не длиннее предела Telegram."""
    return toast_cap(_WORDS[kind])


def said(kind: Kind) -> str:
    """Слова отказа без знака: вид им даёт показ (`show.tell`) — окном или слоем."""
    return _WORDS[kind]


def line(kind: Kind) -> str:
    """Строка отказа в сообщении: «⚠️ …» — действие не выполнено."""
    return fail(_WORDS[kind])


def note(e: BaseException, kind: Kind) -> None:
    """Строка журнала об отказе: здесь — код и данные отказа целиком (вместе с текстом системы), трасса — у
    исключения бота. Повтор доставки (`repeat`, `shown`) — не сбой: строка уровня INFO."""
    if isinstance(e, RemoteError):
        level = logging.INFO if kind in ("repeat", "shown") else logging.WARNING
        log.log(level, "обработчик: отказ агента %s %s", e.name, dict(e.data))
    else:
        log.error("обработчик упал: %s", type(e).__name__, exc_info=e)


async def say(event: Message | CallbackQuery, kind: Kind) -> None:
    """Ответ человеку об отказе. Колбэк уже отвечен или протух, чат недоступен — строка журнала."""
    try:
        if isinstance(event, CallbackQuery):
            if kind == "repeat":
                await event.answer()
            else:
                await event.answer(toast(kind), show_alert=True)
        elif kind != "repeat":
            await event.answer(line(kind))
    except Exception as e:                                       # noqa: BLE001 — ответ об отказе не важнее отказа
        log.info("ответ об отказе не ушёл: %s", type(e).__name__)


def why(e: BaseException) -> str | None:
    """Код предметного отказа операции (`failed{why}`); иной отказ — `None`."""
    if isinstance(e, RemoteError) and e.name == "failed":
        code = e.data.get("why")
        return str(code) if code else None
    return None


def unsure(e: BaseException) -> Kind | None:
    """Вид отказа, после которого неизвестно, исполнено ли действие; известно — `None`. Закрытое соединение — тоже:
    запрос мог уйти и исполниться, ответ — нет (неотправленное соединение бота повторяет само). Говорится теми же
    словами, что «ответа нет в срок»."""
    kind = kind_of(e)
    if kind == "agent" and isinstance(e, RemoteError) and e.name == "unavailable" and e.data.get("why") == "closed":
        return "timeout"
    return kind if kind in ("timeout", "interrupted") else None


async def refused(event: CallbackQuery | Message, e: BaseException, words: Mapping[str, str]) -> str:
    """Слова отказа `e` по таблице кода `words`. Нажатию — всплывашка (ответ на нажатие дан); вводу — ответ —
    строка «⚠️ …» для итога первой строкой. Кода в таблице нет — отказ поднимается дальше, ко входу."""
    code = why(e)
    said = words.get(code) if code is not None else None
    if said is None:
        raise e
    return await tell(event, said)


async def tell(event: CallbackQuery | Message, said: str) -> str:
    """Сказать отказ словами раздела: нажатию — всплывашка, вводу — ответ строкой «⚠️ …» (её покажет вызывающий)."""
    if isinstance(event, CallbackQuery):
        await event.answer(toast_cap(said), show_alert=True)
        return said
    return fail(said)


async def on_error(event: ErrorEvent) -> bool:
    """Обработчик ошибок диспетчера: то, что упало мимо входа, не оставляет человека без ответа."""
    e = event.exception
    kind = kind_of(e)
    note(e, kind)
    target: Message | CallbackQuery | None = event.update.callback_query or event.update.message
    if target is not None:
        await say(target, kind)
    return True


__all__ = ["GATEWAY", "HOST", "Kind", "kind_of", "line", "note", "on_error", "refused", "said", "say", "tell", "toast", "unsure", "why"]
