"""api.py — договор модуля notify.mail: ящик установки.

Текстов писем у модуля нет: тему и тело даёт вызывающий. Удачная отправка
отмечает ящик рабочим — как и проверка кнопкой.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.notify.mail.model import Body, Box, Checked, CheckMark, Draft, FilePath, ResumeReport, ResumeWhere, Subject
from awgbot.agent.subscription.model import Resumed
from awgbot.proto.ops import act, read


class Resumer(Protocol):
    """Модуль подписок глазами почты — порт от сборки."""

    def code_live(self) -> bool:
        """Есть ли приостановка с кодом выхода."""

    def resume_by_code(self, code: str) -> Resumed | None:
        """Снять приостановку кодом из письма; `None` — код ничей."""


class Api(Protocol):
    # ── ящик ─────────────────────────────────────────────────────────────────
    @read
    def box(self) -> Box | None:
        """Настроенный ящик; `None` — не настроен или настроен не до конца."""

    @act
    def put(self, draft: Draft) -> Box:
        """Записать ящик. Адрес для писем с кодом выхода, если не задан, — сам ящик."""

    @act
    def forget(self) -> bool:
        """Убрать ящик вместе с отметкой проверки; `False` — его и не было."""

    @act
    def check(self, draft: Draft | None = None) -> Checked:
        """Войти по IMAP и SMTP: `draft` — проверить ящик до записи, `None` —
        записанный (его нет — `failed{why: no_box}`). Итог проверки записанного
        запоминается (`last_check`); неудача — не отказ, а ответ."""

    @read
    def last_check(self) -> CheckMark:
        """Чем кончилась последняя проверка."""

    @act
    def send_test(self) -> bool:
        """Тестовое письмо на сам ящик (тему и тело даёт сборка). Ящика нет —
        `failed{why: no_box}`; не ушло — `failed{why: send}`."""

    @read
    def resume_where(self) -> ResumeWhere:
        """Куда слать код выхода из приостановки и включён ли выход письмом."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @read
    def fallback_on(self) -> bool:
        """Слать ли критичные сообщения письмом, когда Telegram недоступен:
        включено в настройках и ящик настроен."""

    @act
    def send(self, subject: Subject, body: Body, files: list[FilePath]) -> bool:
        """Письмо на сам ящик с вложениями. Ящика нет — `failed{why: no_box}`;
        не ушло — `failed{why: send}`."""

    @act
    def resume_tick(self) -> ResumeReport:
        """Такт писем с кодом выхода: непрочитанные письма — в коды, коды —
        модулю подписок. Приостановок с кодом нет или выход письмом выключен —
        ящик не опрашивается."""
