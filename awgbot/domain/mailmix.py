"""
mailmix.py — почтовый канал как часть сервисов: аккаунт, сохранение, проверка.

Переходник к модулю почты агента (`agent/notify/mail`): ящик, его проверка,
отметка проверки и отправка — у модуля, здесь — прежние имена и прежние
ответы для экранов, шлюза и планировщика, тексты писем и перевод отказов
модуля в `MailError` с прежними словами. Общий для обеих ролей.

Креды — в БД (состояние модуля почты): БД и так хранит приватные ключи
устройств, лежит под root с правами 600 и в бэкап уходит только шифрованной;
отдельный ключ ради пароля ящика ничего бы не добавил. Серверы и параметры
функций — в conf/email.yaml через settings (горячо, с комментариями).

Раньше креды жили в /etc/awg-bot/env: их читал только старт, и любая правка
требовала SSH и рестарта.
"""
from __future__ import annotations

import html
import logging
import re
import socket

from awgbot.agent.notify.mail import store as mail_store
from awgbot.agent.notify.mail.model import NO_BOX, Draft
from awgbot.common.alertmail import WHY_GW_NOBOT
from awgbot.infra import mail
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port
from awgbot.util import timeutil

log = logging.getLogger("awgbot.mail")


def _stamp() -> str:
    return timeutil.fmt_dt_ui(timeutil.now(), year=True)


def probe_letter() -> tuple[str, str]:
    """Тема и тело тестового письма."""
    return "awg-bot: тестовое письмо", f"Почтовый канал бота работает. {_stamp()}"


def reserve_code_letter(code: str) -> tuple[str, str]:
    """Тема и тело письма с аварийным кодом резерва."""
    return ("awg-bot: аварийный код резерва",
            "Аварийный код резерва:\n\n" + code + "\n\n"
            "Нужен, только если голосов для переезда не хватит: его вводит администратор основного сервера в боте "
            "резерва. Код меняется после переезда по коду и по кнопке «🔄 Сменить код» — тогда это письмо "
            f"устарело\n\n{_stamp()}")


def _gw_name() -> str:
    """Имя шлюза — то, каким он называет себя в уведомлениях (имя хоста)."""
    return socket.gethostname()


def _queued_line(queued: str) -> str:
    """Строка о моменте постановки в очередь (ISO); момент не разобрать — строки нет."""
    try:
        at = timeutil.parse_iso(queued)
    except (TypeError, ValueError):
        return ""
    return f"\nПисьмо ждало отправки с {timeutil.fmt_dt_ui(at, year=True)}"


def alert_letter(text: str, *, why: str = "", queued: str = "") -> tuple[str, str]:
    """Тема и тело критичного сообщения письмом: разметка Telegram снята, сущности
    HTML раскрыты (в письме — знаки, а не коды). Без причины — запасной канал бота
    (Telegram не ответил); `WHY_GW_NOBOT` — шлюз без бота: Telegram тут ни при чём,
    тема называет шлюз. Тело одно у обеих. `queued` — момент постановки в очередь
    (ISO) у письма, ушедшего не с первой попытки: последней строкой, после момента
    отправки."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    if why == WHY_GW_NOBOT:
        name = " ".join(_gw_name().split())
        subject = f"awg-bot: критичный алерт шлюза {name}" if name else "awg-bot: критичный алерт шлюза"
    else:
        subject = "awg-bot: критичный алерт (Telegram недоступен)"
    return subject, plain + f"\n\n{_stamp()}" + (_queued_line(queued) if queued else "")


def _detail(e: ApiError) -> str:
    return str(e.data.get("detail") or "")


class MailMixin:
    _MAIL_LOGIN_KEY = mail_store.LOGIN
    _MAIL_PASSWORD_KEY = mail_store.PASSWORD
    _MAIL_CHECK_KEY = mail_store.CHECK          # "ok|<iso>" / "fail|<iso>|<текст>"
    # отказы писем этого переходника — модулям агента, которые зовут его на своём пространстве имён
    # (резерв: аварийный код письмом) и не знают почтового слоя
    email_errors: tuple[type[Exception], ...] = (mail.MailError,)

    @property
    def _mail(self):
        from awgbot.domain.services import agentports_mail
        return agentports_mail.mail_of(self)

    # ── аккаунт ──────────────────────────────────────────────────────────────

    def email_account(self):
        """MailAccount или None, если чего-то не хватает."""
        from awgbot.domain.services import agentports_mail
        box = self._mail.draft()
        return None if box is None else agentports_mail.account(box)

    def email_configured(self) -> bool:
        return self.email_account() is not None

    def email_save(self, login: str, password: str, imap_host: str, imap_port: int,
                   smtp_host: str, smtp_port: int) -> None:
        """Сохранить ящик: креды — в БД, серверы — в email.yaml. Адрес для писем
        от пользователей по умолчанию — сам ящик, если раньше не задан."""
        self._mail.put(Draft(login=login, password=password, imap_host=imap_host, imap_port=Port(int(imap_port)),
                             smtp_host=smtp_host, smtp_port=Port(int(smtp_port))))

    def email_forget(self) -> None:
        self._mail.forget()

    # ── проверка и тест ──────────────────────────────────────────────────────

    def email_check(self, acc=None) -> tuple[bool, str]:
        """Вход по IMAP и SMTP. (ok, текст). Итог запоминается для экрана."""
        from awgbot.domain.services import agentports_mail
        m = self._mail
        if acc is None:
            try:
                got = m.check()
            except ApiError as e:
                if e.data.get("why") == NO_BOX:
                    return False, "ящик не настроен"
                raise
        else:
            got = m.check(agentports_mail.draft_of(acc))
            # прежний итог запоминается и у проверки ящика до записи (шаг мастера):
            # экран раздела показывает последний ответ сервера, каким бы ящиком ни входили
            m.mark(got.ok, got.detail)
        if not got.ok:
            return False, got.detail
        return True, "IMAP и SMTP отвечают, вход выполнен"

    def email_last_check(self) -> tuple[str, str, str]:
        """(ok|fail|"", iso, детали)."""
        got = self._mail.last_check()
        return ("" if got.state == "none" else got.state), (got.at or ""), got.detail

    def _email_deliver(self, acc, subject: str, body: str, *, remember_fail: bool = False) -> None:
        """Письмо на сам ящик `acc` (учётная запись прежнего слоя): отметка проверки —
        у модуля; не ушло — `MailError` с ответом сервера."""
        from awgbot.domain.services import agentports_mail
        try:
            self._mail.deliver(agentports_mail.draft_of(acc), acc.login, subject, body, [],
                               remember_fail=remember_fail)
        except ApiError as e:
            raise mail.MailError(_detail(e)) from None

    def email_send_test(self) -> None:
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не настроен")
        subject, body = probe_letter()
        # отказ — тоже итог проверки: шапка раздела иначе осталась бы
        # «ещё не проверялось» сразу под только что показанным отказом
        self._email_deliver(acc, subject, body, remember_fail=True)

    def _email_mark_ok(self) -> None:
        """Письмо ушло — ящик рабочий: статус проверки обновляется и от
        отправки, не только от кнопки «Проверить» и автопроверки."""
        self._mail.mark(True)

    # ── функции на канале ────────────────────────────────────────────────────

    def email_resume_enabled(self) -> bool:
        """Аварийный выход из паузы: ящик настроен И рубильник включён."""
        return self._mail.resume_where().enabled

    def email_mailbox(self) -> str:
        """Логин ящика — он же адрес по умолчанию для кода из паузы."""
        return self._mail.login()

    def email_resume_address(self) -> str:
        """Куда пользователь шлёт код: алиас из conf, иначе сам ящик."""
        return self._mail.resume_where().address

    def email_resume_poll(self) -> list:
        """Такт писем с кодом выхода из паузы: о снятых паузах — событиями владельцу
        и держателям после дочитанного ящика; уведомлений не возвращает.
        Ящик не прочитан — `MailError` с причиной (такт её только пишет в журнал);
        что успели снять до обрыва, уже снято, слов о том нет — как и прежде."""
        from awgbot.domain.services import agentports_mail
        resumer = agentports_mail.resumer_for(self)
        resumer.drain()
        try:
            self._mail.resume_tick()
        except ApiError as e:
            resumer.drain()
            raise mail.MailError(_detail(e) or e.name) from None
        for told in resumer.drain():
            self.agent.subscription.say(told, how="email_code")
        return []

    # ── запасной канал для алертов ───────────────────────────────────────────

    def email_alert_fallback_enabled(self) -> bool:
        return self._mail.fallback_on()

    def email_send_reserve_code(self, code: str) -> str:
        """Аварийный код резерва — письмом на сам ящик (кнопка под сообщением с кодом);
        возвращает адрес. Код в письме — решение админа: ящик его же."""
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не подключён")
        self._email_deliver(acc, *reserve_code_letter(code))
        return acc.login

    def email_send_alert(self, text: str, *, why: str = "", queued: str = "") -> None:
        """Критичный алерт админу письмом — когда Telegram не отвечает; `why` — причина
        письма, `queued` — момент постановки в очередь (см. `alert_letter`)."""
        acc = self.email_account()
        if acc is None:
            raise mail.MailError("ящик не настроен")
        self._email_deliver(acc, *alert_letter(text, why=why, queued=queued))
