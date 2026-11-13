"""
agentports_mail.py — модуль почты агента над прежним слоем: порты и сборка.

Почтовый транспорт остаётся в `infra` (вход по IMAP и SMTP только по IPv4,
чтение ящика с кодами выхода): порт зовёт его функции по имени модуля при
каждом вызове, поэтому подмены `infra.mail.*` и `infra.email_resume.*` в
тестах доходят и до модуля агента. Серверы ящика и прочие настройки почты —
в `conf/email.yaml` и `conf/notifications.yaml`, их читает и пишет порт
настроек. Снятие приостановки кодом из письма — модуль подписок агента.

Почта есть у обеих ролей. У сервера модуль собирается в агенте
(`Services.agent.mail`), у шлюза агента нет — модуль почты собирается один над
его базой, без модуля подписок: писем с кодом шлюз не читает.
"""
from __future__ import annotations

import imaplib
import os
import smtplib
import threading
from typing import Callable, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.notify.mail import ops as mail_ops
from awgbot.agent.notify.mail.model import LOGIN, UNREACHABLE, Checked, Draft
from awgbot.agent.subscription.model import Resumed
from awgbot.common import settings
from awgbot.infra import email_resume, mail
from awgbot.proto.types import Port
from awgbot.util import timeutil


def account(box: Draft) -> mail.MailAccount:
    """Ящик договора — в учётную запись прежнего транспорта."""
    return mail.MailAccount(login=box.login, password=box.password, imap_host=box.imap_host,
                            imap_port=int(box.imap_port), smtp_host=box.smtp_host, smtp_port=int(box.smtp_port))


def draft_of(acc) -> Draft:
    """Учётная запись прежнего слоя — в ящик договора."""
    return Draft(login=acc.login, password=acc.password, imap_host=acc.imap_host, imap_port=Port(int(acc.imap_port)),
                 smtp_host=acc.smtp_host, smtp_port=Port(int(acc.smtp_port)))


def _why(e: mail.MailError) -> str:
    """Отказ сервера кодовым словом: имя или пароль не приняты — `login`, прочее — до сервера не дойти."""
    return LOGIN if isinstance(e.__cause__, (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError)) else UNREACHABLE


class Transport:
    """Почтовый сервер — функциями `infra.mail` и `infra.email_resume`."""

    def check(self, box: Draft) -> Checked:
        acc = account(box)
        try:
            mail.check_imap(acc)
            mail.check_smtp(acc)
        except mail.MailError as e:
            return Checked(ok=False, why=_why(e), detail=str(e))
        return Checked(ok=True, why="", detail="")

    def send(self, box: Draft, to: str, subject: str, body: str, files: Sequence[str]) -> str | None:
        acc = account(box)
        kw = {}
        if files:
            att = []
            for path in files:
                with open(path, "rb") as f:
                    att.append((os.path.basename(path), f.read()))
            kw["attachments"] = att
        try:
            mail.send_mail(acc, to, subject, body, **kw)
        except mail.MailError as e:
            return str(e)
        return None

    def poll(self, box: Draft, on_code: Callable[[str], bool]) -> str | None:
        # ответ отправителю принятого кода шлёт сам обход ящика (send_success_reply)
        try:
            email_resume.poll_once(account(box), on_code)
        except Exception as e:                                # noqa: BLE001 — сеть, TLS, IMAP: такт не роняется
            return str(e) or type(e).__name__
        return None


class Settings:
    """Настройки почты — `common.settings` (горячо: правка из чата действует сразу)."""

    def conf(self) -> mail_ops.Conf:
        return mail_ops.Conf(
            imap_host=str(settings.get("email.imap_host", "") or ""),
            imap_port=settings.get_int("email.imap_port", 993),
            smtp_host=str(settings.get("email.smtp_host", "") or ""),
            smtp_port=settings.get_int("email.smtp_port", 587),
            resume_on=settings.get_bool("email.resume_enabled", True),
            resume_address=str(settings.get("email.resume_address", "") or ""),
            fallback_on=settings.get_bool("notifications.email_fallback", False))

    def servers_put(self, imap_host: str, imap_port: int, smtp_host: str, smtp_port: int) -> None:
        settings.set_value("email.imap_host", imap_host)
        settings.set_value("email.imap_port", int(imap_port))
        settings.set_value("email.smtp_host", smtp_host)
        settings.set_value("email.smtp_port", int(smtp_port))

    def servers_forget(self) -> None:
        for key in ("email.imap_host", "email.smtp_host"):
            try:
                settings.set_value(key, "")
            except settings.SettingsWriteError:
                pass

    def resume_address_put(self, address: str) -> None:
        settings.set_value("email.resume_address", address)


class Letters:
    """Тексты писем — прежние, из переходника почты."""

    def probe(self) -> tuple[str, str]:
        from awgbot.domain import mailmix
        return mailmix.probe_letter()


class Resumer:
    """Снятие приостановки кодом из письма — модулем подписок агента. Слова модуля
    о снятых приостановках копятся здесь до конца такта: переходник такта забирает
    их (`drain`) и говорит о них событиями, только если ящик дочитан, — оборванный
    такт их выбрасывает (о снятом до обрыва не говорится)."""

    def __init__(self, services) -> None:
        self._s = services
        self._told: list = []
        self._lock = threading.Lock()

    def code_live(self) -> bool:
        return bool(self._s.db.any_active_resume_code())     # то же условие, что у `subscription.code_live`

    def resume_by_code(self, code: str) -> Resumed | None:
        # о снятой — не сразу: переходник такта скажет после дочитанного ящика
        got = self._s.agent.subscription.resume_by_code((code or "").strip(), tell=False)
        if got is None:
            return None
        with self._lock:
            self._told.append(got.tell)
        return got

    def drain(self) -> list:
        """Слова снятых с прошлого забора — списком на каждое снятие."""
        with self._lock:
            out, self._told = self._told, []
        return out


def resumer_for(services) -> Resumer:
    """Порт снятия приостановки сервера — один на экземпляр прежнего слоя: его
    слова забирает переходник такта того же экземпляра."""
    got = services.__dict__.get("_mail_resumer")
    if got is None:
        got = services.__dict__.setdefault("_mail_resumer", Resumer(services))
    return got


def ports(*, resumer: Resumer | None) -> mail_ops.Ports:
    return mail_ops.Ports(transport=Transport(), settings=Settings(), letters=Letters(), resumer=resumer)


def mail_of(services) -> mail_ops.Mail:
    """Модуль почты роли. У сервера — из собранного агента; у шлюза агента нет —
    модуль один над его базой, собирается при первом обращении и живёт с экземпляром."""
    from awgbot.domain.services.base import ServicesBase
    if isinstance(services, ServicesBase):
        return services.agent.mail
    got = services.__dict__.get("_agent_mail")
    if got is None:
        got = mail_ops.Mail(services.db._kernel, clock=Clock(now=lambda: timeutil.now()), ports=ports(resumer=None))
        got = services.__dict__.setdefault("_agent_mail", got)
    return got
