"""mail.py — слова отказов модуля почты: ящик установки из «✉️ E-mail».

Те же, что говорил прежний слой (`MailError`), когда отказ модуля проходил через его обёртку:
ящика нет — «ящик не настроен», письмо не ушло — ответ почтового сервера как есть. Раздел
вставляет их в свою строку итога («Тест-письмо не ушло: …»), как прежде.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

# как `refusals.Entry`: строка или слова от данных отказа (реестр импортирует этот файл сам)
Entry = Union[str, Callable[[Mapping[str, object]], str]]

NO_BOX: Final = "ящик не настроен"


def _answer(data: Mapping[str, object]) -> str:
    """Что ответил почтовый сервер (пароль модуль вымарал сам)."""
    return str(data.get("detail") or "")


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("notify.mail.check", "no_box"): NO_BOX,
    ("notify.mail.send_test", "no_box"): NO_BOX,
    ("notify.mail.send_test", "send"): _answer,
}

__all__ = ["NO_BOX", "WORDS"]
