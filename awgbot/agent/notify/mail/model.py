"""model.py — типы договора модуля notify.mail.

Ящик установки — один: с него уходят письма (резервные копии, аварийные коды, события, которым
положено письмо), в него приходят письма с кодом выхода из приостановки. Пароль ящика идёт
наружу одной операцией — `secret`, и только модулям своего процесса; на входе он помечен
секретом (`Hidden`): в журнал действий, данные отказа и хранилище идемпотентности не идёт.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Hidden, Max, Min, Moment, Port, SysText

Address = Annotated[str, Min(3), Max(254)]
Host = Annotated[str, Min(1), Max(253)]
Password = Annotated[str, Min(1), Max(256), Hidden()]
Subject = Annotated[str, Min(1), Max(200)]
Body = Annotated[str, Max(100_000)]
FilePath = Annotated[str, Min(1), Max(4096)]
# `said` в типах ниже — ответ почтового сервера как есть (`SysText`), пароль вымаран (не короче 4 знаков);
# режет место записи функцией `proto.types.sys_text`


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
    """Ящик с паролем — на вход (записать, проверить до записи) и для внутренней работы с почтовой сетью."""
    login: Address
    password: Password
    imap_host: Host
    imap_port: Port
    smtp_host: Host
    smtp_port: Port


CheckState = Literal["ok", "fail", "none"]
# почему вход не удался: login — сервер не принял имя или пароль; unreachable — до сервера не дойти;
# tls — защищённое соединение не установилось; refused — сервер отказал иначе (см. `said`)
CheckWhy = Literal["", "login", "unreachable", "tls", "refused"]


@dataclass(frozen=True)
class Checked:
    """Итог входа по IMAP и SMTP: `why` — код причины (пусто — вход удался), `said` — что
    ответил сервер."""
    ok: bool
    why: CheckWhy
    said: SysText


@dataclass(frozen=True)
class CheckMark:
    """Последняя проверка ящика: кнопкой, автопроверкой на старте или удачной отправкой. Ключ
    `email_check` хранит состояние, момент и ответ сервера — кода причины в нём нет (`store.py:63-70`)."""
    state: CheckState
    at: Moment | None
    said: SysText


@dataclass(frozen=True)
class ResumeWhere:
    """Выход из приостановки письмом: `enabled` — ящик настроен и выход включён; `address` —
    куда слать код (свой адрес из настроек, иначе сам ящик; пусто — ящика нет)."""
    enabled: bool
    address: Annotated[str, Max(254)]


@dataclass(frozen=True)
class Letter:
    """Непрочитанное письмо ящика: номер в этой выдаче, тема (раскодированная, обрезанная) и
    отправитель."""
    n: Annotated[int, Min(1)]
    subject: Annotated[str, Max(200)]
    sender: Annotated[str, Max(254)]


LetterKind = Literal["probe", "alert", "copy", "code", "resumed"]     # какое письмо — для отметок и журнала


ProviderCode = Literal["gmail", "icloud", "yandex"]      # известный почтовый провайдер; слова подсказки — у бота


@dataclass(frozen=True)
class Provider:
    """Известный провайдер по домену адреса: код и его серверы."""
    code: ProviderCode
    imap_host: Host
    imap_port: Port
    smtp_host: Host
    smtp_port: Port


# известные провайдеры: домен адреса (строчными) → провайдер; остальным серверы вводятся руками
PROVIDERS: Final[Mapping[str, Provider]] = {
    "gmail.com": Provider("gmail", "imap.gmail.com", Port(993), "smtp.gmail.com", Port(587)),
    "icloud.com": Provider("icloud", "imap.mail.me.com", Port(993), "smtp.mail.me.com", Port(587)),
    "yandex.ru": Provider("yandex", "imap.yandex.ru", Port(993), "smtp.yandex.ru", Port(587)),
}

# причины отказа `failed{why}`
NO_BOX: Final = "no_box"                       # ящик не настроен
SEND: Final = "send"                           # письмо не ушло (`check` — `CheckWhy`, `detail` — ответ сервера)
READ: Final = "read"                           # ящик не прочитан (`check`, `detail`)
NO_MAILBOX: Final = "no_mailbox"               # аварии на e-mail включают без подключённого ящика (проверка ключа)
NO_FILE: Final = "no_file"                     # вложения нет или оно не в каталоге резервных копий

# ── настройки ────────────────────────────────────────────────────────────────
# серверы ящика — ключи файла почты; умолчания портов — как у `PROVIDERS`; период опроса
# ящика ради кодов выхода из приостановки (`email.poll_interval_sec`) объявляет `subscription` — такт его
_MAIL: Final = "agent/mail.yaml"
IMAP_HOST: Final = Setting("email.imap_host", "", Limits("str", max=253), _MAIL)
IMAP_PORT: Final = Setting("email.imap_port", 993, Limits("int", 1, 65535), _MAIL)
SMTP_HOST: Final = Setting("email.smtp_host", "", Limits("str", max=253), _MAIL)
SMTP_PORT: Final = Setting("email.smtp_port", 587, Limits("int", 1, 65535), _MAIL)
RESUME_ON: Final = Setting("email.resume_enabled", True, Limits("bool"), _MAIL, settable=True)
RESUME_ADDRESS: Final = Setting("email.resume_address", "", Limits("str", form="mail_or_empty", max=254), _MAIL,
                                settable=True)
# ключ читает агент (решение «письмом ли»): файл — каталога агента, строка исключения раскладки
# `common/conflayout`; своя проверка владельца — без ящика не включается
FALLBACK: Final = Setting("notifications.email_fallback", False, Limits("bool"), "agent/notifications.yaml",
                          settable=True)
SETTINGS: Final = (IMAP_HOST, IMAP_PORT, SMTP_HOST, SMTP_PORT, RESUME_ON, RESUME_ADDRESS, FALLBACK)
