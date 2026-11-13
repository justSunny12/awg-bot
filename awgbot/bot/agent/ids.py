"""ids.py — кто действует и под каким ключом: из события чата.

Актор вызова агента — аккаунт Telegram, от которого пришло событие:
`telegram:<номер>`. Ключ идемпотентности действия — от самого события:
нажатие кнопки — «<чат>:<сообщение>:<данные кнопки>:<отпечаток показанного>»,
сообщение — «u<номер обновления>». Второе нажатие той же кнопки того же
сообщения, пока оно показывает то же самое (двойное касание, повтор доставки),
даёт тот же ключ, и агент второй раз действие не исполняет — отдаёт прежний
исход. Сообщение перерисовано (тумблер переключился, кнопка-цикл сменила
значение) — отпечаток другой, и то же нажатие — уже новое действие: иначе
выключить только что включённый тумблер было бы нельзя, пока агент помнит ключ.

Действий в одной обработке бывает несколько, а ключ у разных действий должен
быть разным (тот же ключ у другого запроса агент отвергает): к ключу события
добавляется номер действия в этой обработке — «<ключ>.<n>», как у команд
терминала. Номер считают только действия, чтения ключа не несут: чтение,
которое при повторе пошло иначе, не сдвигает номер действия за ним.

Область — на время обработки события (`scope`): её открывает промежуточный
слой диспетчера бота (`Scope`), вызовы клиента агента внутри берут актора и
ключ из неё. Вызов вне области — без актора: агент такой вызов отвергает.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import itertools
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Final, Iterator

from aiogram.types import CallbackQuery

IDEM_MAX: Final = 128                     # ключ ляжет в базу и журнал агента: печатное ASCII, не длиннее
_PLAIN: Final = re.compile(r"[\x21-\x7e]{1,64}")      # данные кнопки как есть: печатное ASCII без пробела
_HASHED: Final = 24                       # знаков отпечатка вместо данных кнопки с иными знаками
_SHOWN: Final = 12                        # знаков отпечатка показанного сообщения


@dataclass
class _Scope:
    actor: str | None
    key: str | None
    numbers: Iterator[int] = field(default_factory=lambda: itertools.count(1))


_scope: contextvars.ContextVar[_Scope | None] = contextvars.ContextVar("awgbot_bot_scope", default=None)


def actor_of(event: Any) -> str | None:
    """`telegram:<номер аккаунта>` отправителя события; нет отправителя — `None`."""
    user = getattr(event, "from_user", None)
    uid = getattr(user, "id", None)
    if not isinstance(uid, int) or isinstance(uid, bool) or uid < 1:
        return None
    return f"telegram:{uid}"


def _button(data: str) -> str:
    if _PLAIN.fullmatch(data):
        return data
    return "#" + hashlib.sha256(data.encode("utf-8", "surrogatepass")).hexdigest()[:_HASHED]


def _shown(msg: Any) -> str:
    """Отпечаток того, что сообщение показывает сейчас: текст (или подпись), клавиатура и момент
    правки. Недоступное сообщение (слишком старое — Telegram отдаёт только номер) — пусто."""
    text = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    markup = getattr(msg, "reply_markup", None)
    rows = getattr(markup, "inline_keyboard", None) or []
    keys = [[(getattr(b, "text", ""), getattr(b, "callback_data", None) or getattr(b, "url", None) or "")
             for b in row] for row in rows]
    edited = getattr(msg, "edit_date", None)
    if not text and not keys and edited is None:
        return ""
    raw = repr((text, keys, str(edited) if edited is not None else ""))
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:_SHOWN]


def idem_of(event: Any, update_id: int | None = None) -> str | None:
    """Ключ действия по событию. Нажатие кнопки сообщения — «<чат>:<сообщение>:<данные>:<показанное>»
    (данные с пробелом или не ASCII — отпечатком; показанное — отпечаток текста, клавиатуры и
    момента правки сообщения); иное событие — «u<номер обновления>». Ни того ни другого — `None`:
    действие пойдёт без ключа."""
    if isinstance(event, CallbackQuery):
        msg = event.message
        chat = getattr(getattr(msg, "chat", None), "id", None)
        mid = getattr(msg, "message_id", None)
        if isinstance(chat, int) and isinstance(mid, int):
            key = f"{chat}:{mid}:{_button(event.data or '')}:{_shown(msg)}"
            if len(key) <= IDEM_MAX - 8:                         # место под «.<номер действия>»
                return key
    if isinstance(update_id, int) and not isinstance(update_id, bool) and update_id >= 0:
        return f"u{update_id}"
    return None


@contextlib.contextmanager
def scope(actor: str | None, key: str | None) -> Iterator[None]:
    """Вызовы агента внутри — от имени `actor`, действия — под ключами от `key`."""
    token = _scope.set(_Scope(actor, key))
    try:
        yield
    finally:
        _scope.reset(token)


def actor() -> str | None:
    """Актор текущей области; вне области — `None`."""
    found = _scope.get()
    return found.actor if found is not None else None


def next_key() -> str | None:
    """Ключ очередного действия текущей области: «<ключ события>.<n>»; без ключа — `None`."""
    found = _scope.get()
    if found is None or found.key is None:
        return None
    return f"{found.key}.{next(found.numbers)}"


Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class Scope:
    """Промежуточный слой диспетчера бота (снаружи, до фильтров): область актора и
    ключа на время обработки события. Номер обновления — из данных диспетчера."""

    async def __call__(self, handler: Handler, event: Any, data: dict[str, Any]) -> Any:
        number = getattr(data.get("event_update"), "update_id", None)
        with scope(actor_of(event), idem_of(event, number)):
            return await handler(event, data)
