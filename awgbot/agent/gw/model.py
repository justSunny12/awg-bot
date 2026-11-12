"""model.py — типы договора модуля gw (роль шлюза).

Шлюз ведётся с сервера документом конфигурации. То, что на шлюзе стоит своё и
отличается от присланного, сервер молча не меняет: это вопрос человеку на
шлюзе — защита шлюза от ошибки на сервере и от взломанного сервера. Отвечают
только привязки администратора шлюза: он сам в чате бота шлюза или root в
терминале шлюза. Сервер на свои вопросы не отвечает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Min, Moment

# раздел вопроса: ключи линка, аплинк, администратор, почта, копия настроек шлюза (три её вида)
Section = Literal["link", "uplink", "admin", "mail", "keep", "keep_dev", "keep_same"]
Print = Annotated[str, Max(64)]                          # отпечаток серверного значения; у вопроса без него — пусто
KeyPrint = Annotated[str, Max(16)]                       # отпечаток ключей для человека: «ab12 cd34»
Subject = Annotated[str, Min(1), Max(20)]                # номер аккаунта Telegram
Handle = Annotated[str, Max(32)]
MailPart = Literal["box", "servers"]                     # что отличается в почте: ящик / серверы
Detail = Annotated[str, Max(500)]


@dataclass(frozen=True)
class Binding:
    """Привязка администратора в вопросе: номер — то, что будет сверяться; имя —
    как его прислал сервер (не доверенное, может быть пустым)."""
    subject: Subject
    handle: Handle


@dataclass(frozen=True)
class Question:
    """Висящий вопрос. Что именно отличается — по разделу: `link` — отпечаток
    новых ключей и несёт ли линк трафик; `uplink` — отпечаток и начало ключа
    устройства; `admin` — какие привязки добавятся и уберутся; `mail` — что
    отличается, без значений; копия настроек — причина, чья копия, группы
    отличий. Значений секретов в вопросе нет."""
    section: Section
    server_print: Print
    key_print: KeyPrint = ""
    carries: bool = False
    device: Annotated[str, Max(8)] = ""
    adds: tuple[Binding, ...] = ()
    drops: tuple[Binding, ...] = ()
    mail: tuple[MailPart, ...] = ()
    keep_why: Annotated[str, Max(32)] = ""
    keep_other: bool = False
    keep_from: Annotated[str, Max(64)] = ""
    keep_at: Moment | None = None
    keep_groups: tuple[Annotated[str, Max(32)], ...] = ()


AnswerState = Literal["ok", "stale", "busy", "failed"]


@dataclass(frozen=True)
class Answer:
    """Исход ответа: `ok` — решено; `stale` — вопроса уже нет или он о другом
    значении (уже решено другим клиентом, сервер прислал новое); `busy` —
    обвязка занята, ничего не тронуто, вопрос остаётся; `failed` — принять не
    удалось (`why`), вопрос остаётся либо снят с прежним значением на месте.
    `ok` с непустым `why` — принято и записано, но проверка после применения не
    прошла (почта сохранена, вход в ящик не вышел)."""
    state: AnswerState
    section: Section
    accepted: bool
    why: Detail = ""


@dataclass(frozen=True)
class Repaired:
    ok: bool
    why: Detail = ""


@dataclass(frozen=True)
class Check:
    """Проверка здоровья: `ok` — `None`, когда проверить нечем: это не успех."""
    name: Annotated[str, Max(64)]
    ok: bool | None
    detail: Detail
    group: Annotated[str, Max(16)]


@dataclass(frozen=True)
class Health:
    """Здоровье шлюза по живому снимку: линк до сервера, выход наружу, проверки
    обвязки. `handshake_age_s` — `None`, если рукопожатия нет; `egress_ok` —
    `None`, если проверить нечем."""
    link_up: bool
    handshake_age_s: Annotated[int, Min(0)] | None
    egress_ok: bool | None
    checks: list[Check]
    at: Moment


# причины отказов `failed{why}`
NO_QUESTION: Final = "no_question"                       # такого раздела среди вопросов нет
