"""api.py — договор модуля notify.mail: ящик установки.

Темы и тела писем даёт вызывающий (слова — `render/mail.py`); коды выхода из приостановки
разбирает `subscription` (такт `subscription.mail_codes` над `resume_where`, `unread_take`,
`reply`); «уйдёт ли событие письмом» решает очередь по каталогу. Сеть — своя закрытая часть
`_net.py` (IMAP/SMTP, только IPv4, соединение 5 с, запрос 10 с); службы хоста модуль не зовёт.
Письмо по событию (исполнение порта `notify.eventq.Mailer`) пробуется, только когда порт `Egress`
говорит «есть смысл слать»: у шлюза — прямой выход наружу (иначе письмо не пробуется, строка
журнала), у сервера — всегда.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, USERS, internal, rule
from awgbot.agent.notify.mail.model import (Body, Box, CheckMark, Checked, Draft, FilePath, Letter, LetterKind,
                                            ResumeWhere, Subject)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min


class Egress(Protocol):
    """Порт: есть ли смысл слать письмо сейчас. Исполнение на шлюзе — `gw/mon/serves.py::Egress`
    (живая проба к целям `app.gateway.egress_targets`, ≤ 3 с), на сервере —
    `mail/serves.py::Always`. Почему порт, а не чтение: `notify.mail` ниже всех модулей шлюза, а
    ответ нужен в момент письма."""

    def ready(self) -> bool:
        """`True` — слать; `False` — выхода наружу нет, письмо не пробуется."""


class Api(Protocol):
    # ── ящик ─────────────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def box(self) -> Box | None:
        """Настроенный ящик; `None` — не настроен или настроен не до конца. Мгновенная."""

    @act
    @rule(ADMINS, via=CHAT)
    def put(self, draft: Draft) -> Box:
        """Записать ящик: учётная запись, серверы; адрес для писем с кодом, если не задан, —
        сам ящик; отметка проверки сброшена. Мгновенная."""

    @act
    @rule(ADMINS, via=CHAT)
    def forget(self) -> bool:
        """Убрать ящик вместе с отметкой проверки; `False` — его и не было. Мгновенная."""

    @act(time="apply")
    @rule(ADMINS, via=CHAT)
    def check(self, draft: Draft | None = None) -> Checked:
        """Войти по IMAP и SMTP: `draft` — проверить ящик до записи, `None` — записанный (его
        нет — `failed{why: no_box}`). Итог проверки записанного запоминается; неудача — не
        отказ, а ответ. Ходит в сеть."""

    @read
    @rule(ADMINS)
    def last_check(self) -> CheckMark:
        """Чем кончилась последняя проверка. Мгновенная."""

    @act(time="apply")
    @rule(ADMINS, via=CHAT)
    def send_test(self) -> bool:
        """Тестовое письмо на сам ящик. Ящика нет — `failed{why: no_box}`; не ушло —
        `failed{why: send, check, detail}`, и это тоже итог проверки. Ходит в сеть."""

    @read
    @rule(USERS)
    def resume_where(self) -> ResumeWhere:
        """Куда слать код выхода из приостановки и включён ли выход письмом. Мгновенная."""

    # ── модулям своего процесса ──────────────────────────────────────────────
    @read(secret=True)
    @internal
    def secret(self) -> Draft | None:
        """Ящик с паролем — тем, кто везёт его другому хосту: раздел почты документа шлюзу
        (`slots`), блок настроек шлюза серверу (`gw.keep`, `gw.cfg`). `None` — не настроен. На
        провод не идёт никогда. Мгновенная."""

    @read
    @internal
    def fallback_on(self) -> bool:
        """Слать ли событиям письмо, когда интерфейс недоступен: включено в настройках и ящик
        настроен. Мгновенная."""

    @act(time="apply")
    @internal
    def send(self, kind: LetterKind, subject: Subject, body: Body, files: Annotated[list[FilePath], Max(8)],
             to: Annotated[str, Max(254)] = "") -> bool:
        """Письмо с ящика: `to` пусто — на сам ящик. Вложения — файлы каталога резервных копий
        по полному пути (иное — `failed{why: no_file}`). Ушло — ящик отмечен рабочим. Ящика нет
        — `failed{why: no_box}`; не ушло — `failed{why: send, check, detail}`. Ходит в сеть."""

    @act(time="apply")
    @internal
    def unread_take(self, limit: Annotated[int, Min(1), Max(50)] = 50) -> list[Letter]:
        """Непрочитанные письма ящика: каждое помечается прочитанным этим вызовом. Ящика нет —
        пусто; ящик не прочитан — `failed{why: read, check, detail}`. Ходит в сеть."""

    @act(time="apply")
    @internal
    def reply(self, letter: Letter, kind: LetterKind, subject: Subject, body: Body) -> bool:
        """Ответ отправителю письма из последней выдачи `unread_take`. Не ушло —
        `failed{why: send, check, detail}`. Ходит в сеть."""


_ALL: Final = frozenset({"box", "last_check", "resume_where", "put", "forget", "check", "send_test",
                         "secret", "fallback_on", "send", "unread_take", "reply"})
SERVED: Final = {"server": _ALL, "gateway": _ALL, "guest": _ALL}
