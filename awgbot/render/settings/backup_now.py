"""backup_now.py — слова «💾 Сделать сейчас»: ход копии и её итог сообщением под меню.

Подпись самого файла — та же, что у копии по расписанию (`render/backup.py`). Файл ушёл в чат — итога словами нет:
всё сказал файл. Причина неудачи почты — словами по коду (`remarks.mail_failed`), путь файла хоста не называется."""
from __future__ import annotations

from typing import Final

from awgbot.render.settings import terms
from awgbot.render.textfmt.base import _e
from awgbot.render.words import HOST_REFUSED

GOING: Final = "💾 Снимаю резервную копию…"
NO_KEY: Final = "⚠️ Резервная копия не сделана: ключевая фраза не задана"
HOST: Final = HOST_REFUSED
# почему файл не ушёл в чат: отказ Telegram насовсем, Telegram недоступен, файла уже нет в каталоге копий
REFUSED: Final = "Telegram не принял файл"
UNREACHED: Final = "Telegram недоступен — попробуй позже"
FILE_GONE: Final = "файла копии уже нет на сервере"
# сама копия после этого не снимется: зовём нажать ещё раз
_HELD: Final = {"rekey": "идёт смена ключей линка {name} — нажми ещё раз, когда она закончится",
                "join": "идёт подключение шлюза {name} — нажми ещё раз, когда оно закончится"}


def mailed(login: str) -> str:
    return f"📨 Резервная копия отправлена на {terms.code(login)}"


def not_sent(why: str) -> str:
    return f"⚠️ Резервная копия не отправлена в чат: {why}"


def not_made(err: str) -> str:
    return f"⚠️ Резервная копия не сделана: {err}"


def mail_failed(reason: str, chat: str | None) -> str:
    """Письмо не ушло — копия отправлена в чат; `chat` — почему не ушла и туда (`None` — уже в чате)."""
    line = f"⚠️ Письмо с копией не ушло: {_e(reason)}"
    return f"{line}. Копия — файлом в этом чате" if chat is None else f"{line}\n{not_sent(chat)}"


def held(kind: str, name: str, slot: int) -> str:
    """Копию не снять до конца подключения шлюза или смены ключей его линка; имени не узнать — номер слота."""
    return not_made(_HELD[kind].format(name=f"«{_e(name)}»" if name else f"«шлюз {int(slot)}»"))


__all__ = ["FILE_GONE", "GOING", "HOST", "NO_KEY", "REFUSED", "UNREACHED", "held", "mail_failed", "mailed", "not_made",
           "not_sent"]
