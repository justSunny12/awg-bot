"""
mailmix.py — почтовый канал как часть сервисов: аккаунт, сохранение, проверка.

Креды — в БД (server_state): БД и так хранит приватные ключи устройств, лежит
под root с правами 600 и в бэкап уходит только шифрованной; отдельный ключ ради
пароля ящика ничего бы не добавил. Серверы и параметры функций — в
conf/email.yaml через settings (горячо, с комментариями).

Раньше креды жили в /etc/awg-bot/env: их читал только старт, и любая правка
требовала SSH и рестарта.
"""
from __future__ import annotations

import logging

from awgbot.common import settings
from awgbot.infra import mail
from awgbot.util import timeutil

log = logging.getLogger("awgbot.mail")


class MailMixin:
    _MAIL_LOGIN_KEY = "email_login"
    _MAIL_PASSWORD_KEY = "email_password"
    _MAIL_CHECK_KEY = "email_check"          # "ok|<iso>" / "fail|<iso>|<текст>"

    # ── аккаунт ──────────────────────────────────────────────────────────────

    def email_account(self):
        """MailAccount или None, если чего-то не хватает."""
        login = self.db.get_state(self._MAIL_LOGIN_KEY) or ""
        password = self.db.get_state(self._MAIL_PASSWORD_KEY) or ""
        acc = mail.MailAccount(
            login=login, password=password,
            imap_host=str(settings.get("email.imap_host", "") or ""),
            imap_port=settings.get_int("email.imap_port", 993),
            smtp_host=str(settings.get("email.smtp_host", "") or ""),
            smtp_port=settings.get_int("email.smtp_port", 587))
        return acc if acc.complete() else None

    def email_configured(self) -> bool:
        return self.email_account() is not None

    def email_save(self, login: str, password: str, imap_host: str, imap_port: int,
                   smtp_host: str, smtp_port: int) -> None:
        """Сохранить ящик: креды — в БД, серверы — в email.yaml. Адрес для писем
        от пользователей по умолчанию — сам ящик, если раньше не задан."""
        self.db.set_state(self._MAIL_LOGIN_KEY, login.strip())
        self.db.set_state(self._MAIL_PASSWORD_KEY, password)
        settings.set_value("email.imap_host", imap_host.strip())
        settings.set_value("email.imap_port", int(imap_port))
        settings.set_value("email.smtp_host", smtp_host.strip())
        settings.set_value("email.smtp_port", int(smtp_port))
        if not str(settings.get("email.resume_address", "") or "").strip():
            settings.set_value("email.resume_address", login.strip())
        self.db.set_state(self._MAIL_CHECK_KEY, "")

    def email_forget(self) -> None:
        self.db.set_state(self._MAIL_LOGIN_KEY, "")
        self.db.set_state(self._MAIL_PASSWORD_KEY, "")
        self.db.set_state(self._MAIL_CHECK_KEY, "")
        for key in ("email.imap_host", "email.smtp_host"):
            try:
                settings.set_value(key, "")
            except settings.SettingsWriteError:
                pass

    # ── проверка и тест ──────────────────────────────────────────────────────

    def email_check(self, acc=None) -> tuple[bool, str]:
        """Вход по IMAP и SMTP. (ok, текст). Итог запоминается для экрана."""
        acc = acc or self.email_account()
        if acc is None:
            return False, "ящик не настроен"
        try:
            mail.check_imap(acc)
            mail.check_smtp(acc)
        except mail.MailError as e:
            self.db.set_state(self._MAIL_CHECK_KEY, f"fail|{timeutil.now_iso()}|{e}")
            return False, str(e)
        self.db.set_state(self._MAIL_CHECK_KEY, f"ok|{timeutil.now_iso()}")
        return True, "IMAP и SMTP отвечают, вход выполнен"

    def email_last_check(self) -> tuple[str, str, str]:
        """(ok|fail|"", iso, детали)."""
        raw = self.db.get_state(self._MAIL_CHECK_KEY) or ""
        parts = raw.split("|", 2)
        if len(parts) < 2:
            return "", "", ""
        return parts[0], parts[1], (parts[2] if len(parts) > 2 else "")

    def email_send_test(self) -> None:
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не настроен")
        try:
            mail.send_mail(acc, acc.login, "awg-bot: тестовое письмо",
                           f"Почтовый канал бота работает. {timeutil.fmt_dt_ui(timeutil.now(), year=True)}")
        except mail.MailError as e:
            # отказ — тоже итог проверки: шапка раздела иначе осталась бы
            # «ещё не проверялось» сразу под только что показанным отказом
            self.db.set_state(self._MAIL_CHECK_KEY, f"fail|{timeutil.now_iso()}|{e}")
            raise
        self._email_mark_ok()

    def _email_mark_ok(self) -> None:
        """Письмо ушло — ящик рабочий: статус проверки обновляется и от
        отправки, не только от кнопки «Проверить» и автопроверки."""
        self.db.set_state(self._MAIL_CHECK_KEY, f"ok|{timeutil.now_iso()}")

    # ── функции на канале ────────────────────────────────────────────────────

    def email_resume_enabled(self) -> bool:
        """Аварийный выход из паузы: ящик настроен И рубильник включён."""
        return (self.email_account() is not None
                and settings.get_bool("email.resume_enabled", True))

    def email_mailbox(self) -> str:
        """Логин ящика — он же адрес по умолчанию для кода из паузы."""
        return self.db.get_state(self._MAIL_LOGIN_KEY) or ""

    def email_resume_address(self) -> str:
        """Куда пользователь шлёт код: алиас из conf, иначе сам ящик."""
        alias = str(settings.get("email.resume_address", "") or "").strip()
        return alias or (self.db.get_state(self._MAIL_LOGIN_KEY) or "")

    # ── запасной канал для алертов ───────────────────────────────────────────

    def email_alert_fallback_enabled(self) -> bool:
        return (settings.get_bool("notifications.email_fallback", False)
                and self.email_account() is not None)

    def email_send_reserve_code(self, code: str) -> str:
        """Аварийный код резерва — письмом на сам ящик (кнопка под сообщением с кодом);
        возвращает адрес. Код в письме — решение админа: ящик его же."""
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не подключён")
        mail.send_mail(acc, acc.login, "awg-bot: аварийный код резерва",
                       "Аварийный код резерва:\n\n" + code + "\n\n"
                       "Нужен, только если голосов для переезда не хватит: его вводит администратор основного сервера в боте "
                       "резерва. Код меняется после переезда по коду и по кнопке «🔄 Сменить код» — тогда это письмо "
                       f"устарело\n\n{timeutil.fmt_dt_ui(timeutil.now(), year=True)}")
        self._email_mark_ok()
        return acc.login

    def email_send_alert(self, text: str) -> None:
        """Критичный алерт админу письмом — когда Telegram не отвечает."""
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не настроен")
        import re
        plain = re.sub(r"<[^>]+>", "", text)
        mail.send_mail(acc, acc.login, "awg-bot: критичный алерт (Telegram недоступен)",
                       plain + f"\n\n{timeutil.fmt_dt_ui(timeutil.now(), year=True)}")
        self._email_mark_ok()

