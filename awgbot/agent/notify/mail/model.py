"""model.py — типы договора модуля notify.mail.

Ящик установки — один: с него уходят письма (резервные копии, аварийные
коды, критичные сообщения, когда Telegram недоступен), в него приходят
письма с кодом выхода из приостановки. Пароль ящика в ответах не идёт никогда.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.proto.types import Max, Min, Moment, Port

Address = Annotated[str, Min(3), Max(254)]
Host = Annotated[str, Min(1), Max(253)]
Password = Annotated[str, Min(1), Max(256)]
Subject = Annotated[str, Min(1), Max(200)]
Body = Annotated[str, Max(100_000)]
FilePath = Annotated[str, Min(1), Max(4096)]
Detail = Annotated[str, Max(300)]


@dataclass(frozen=True)
class Box:
    """Ящик без пароля."""
    login: Address
    imap_host: Host
    imap_port: Port
    smtp_host: Host
    smtp_port: Port


@dataclass(frozen=True)
class Draft:
    """Ящик с паролем — только на вход: записать или проверить до записи."""
    login: Address
    password: Password
    imap_host: Host
    imap_port: Port
    smtp_host: Host
    smtp_port: Port


CheckState = Literal["ok", "fail", "none"]


@dataclass(frozen=True)
class Checked:
    """Итог входа по IMAP и SMTP. `why` — кодовое слово причины (пусто — вход
    удался), `detail` — что ответил сервер, без пароля."""
    ok: bool
    why: Annotated[str, Max(32)]
    detail: Detail


@dataclass(frozen=True)
class CheckMark:
    """Последняя проверка ящика: кнопкой, автопроверкой или удачной отправкой."""
    state: CheckState
    at: Moment | None
    detail: Detail


@dataclass(frozen=True)
class ResumeWhere:
    """Куда владельцу слать код выхода из приостановки: `enabled` — ящик
    настроен и выход письмом включён; `address` — адрес для писем (свой адрес из
    настроек, иначе сам ящик)."""
    enabled: bool
    address: Annotated[str, Max(254)]


@dataclass(frozen=True)
class ResumeReport:
    """Такт писем с кодом: сколько писем прочитано и чьи приостановки сняты
    (ответы модуля подписок — что о них сказать)."""
    read: Annotated[int, Min(0)]
    resumed: Annotated[int, Min(0)]


# известные провайдеры: домен адреса → (imap, порт, smtp, порт); остальным серверы вводятся руками
PROVIDERS: Final[Mapping[str, tuple[str, int, str, int]]] = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "yandex.ru": ("imap.yandex.ru", 993, "smtp.yandex.ru", 587),
}

# причины отказов `failed{why}`
NO_BOX: Final = "no_box"                                 # ящик не настроен
LOGIN: Final = "login"                                   # сервер не принял имя или пароль
UNREACHABLE: Final = "unreachable"                       # до сервера не дойти
SEND: Final = "send"                                     # письмо не ушло (`data.detail` — ответ сервера)
