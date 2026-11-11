"""ops.py — исполнение договора модуля notify.mail: ящик установки.

Ящик — логин и пароль (ключи состояния модуля) и серверы IMAP и SMTP (они в
настройках установки: их читает и пишет сборка портом). Почтовый транспорт —
вход, отправка, чтение непрочитанных — тоже порт сборки: модуль решает, что
делать, а соединяется с почтовым сервером она.

Пароль идёт только внутрь: в записи и в проверке ящика до записи. Ни в один
ответ, ни в отказ, ни в журнал он не попадает; ответ почтового сервера, если
сервер вернул пароль в тексте ошибки, уходит дальше с вымаранным паролем.

Текстов писем у модуля нет: тему и тело даёт вызывающий, тестового письма —
сборка портом `Letters`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, Protocol, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.mail import _resume
from awgbot.agent.notify.mail.api import Resumer
from awgbot.agent.notify.mail.model import (NO_BOX, SEND, UNREACHABLE, Body, Box, Checked, CheckMark, Draft,
                                            FilePath, ResumeReport, ResumeWhere, Subject)
from awgbot.agent.notify.mail.store import Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

# предел текста ответа сервера в ответе и отказе — `Detail` договора
DETAIL_MAX: Final = 300
# пароль короче — не вымарывается: однобуквенный «пароль» съел бы буквы из
# любого ответа сервера, а угадывать его по ответу и так незачем
HIDE_MIN: Final = 4
HIDDEN: Final = "***"


@dataclass(frozen=True)
class Conf:
    """Настройки почты установки: серверы ящика, выход из приостановки письмом,
    запасной канал критичных сообщений. Читаются при каждом обращении — правка
    из чата действует без перезапуска."""
    imap_host: str = ""
    imap_port: int = 993
    smtp_host: str = ""
    smtp_port: int = 587
    resume_on: bool = True                      # выход из приостановки письмом с кодом
    resume_address: str = ""                    # куда слать код; пусто — на сам ящик
    fallback_on: bool = False                   # критичное — письмом, когда Telegram недоступен


class Settings(Protocol):
    """Настройки почты — порт сборки (модулю настройки установки закрыты)."""

    def conf(self) -> Conf: ...

    def servers_put(self, imap_host: str, imap_port: int, smtp_host: str, smtp_port: int) -> None: ...

    def servers_forget(self) -> None:
        """Стереть серверы IMAP и SMTP; не записалось — не беда, без логина ящика нет."""

    def resume_address_put(self, address: str) -> None: ...


class Transport(Protocol):
    """Почтовый сервер — порт сборки. Отказ сервера — значение, а не исключение:
    модуль сам решает, отказ это или ответ."""

    def check(self, box: Draft) -> Checked:
        """Вход по IMAP, затем по SMTP, без отправки."""

    def send(self, box: Draft, to: str, subject: str, body: str, files: Sequence[str]) -> str | None:
        """Письмо с ящика `box`; `None` — ушло, иначе — что ответил сервер."""

    def poll(self, box: Draft, on_code: Callable[[str], bool]) -> str | None:
        """Обойти непрочитанные письма ящика: тема каждого — в `on_code`, письмо —
        прочитанным; принятому коду (`True`) — ответ отправителю. `None` — ящик
        прочитан, иначе — почему нет."""


class Letters(Protocol):
    """Тексты писем модуля — порт сборки."""

    def probe(self) -> tuple[str, str]:
        """Тема и тело тестового письма."""


@dataclass(frozen=True)
class Ports:
    """Что модулю отдаёт сборка. `resumer` — модуль подписок; у роли без
    подписок его нет, и такт писем с кодом ящик не читает."""
    transport: Transport
    settings: Settings
    letters: Letters
    resumer: Resumer | None = None


def _hide(text: str, password: str) -> str:
    """Ответ сервера без пароля и не длиннее предела договора."""
    if len(password) >= HIDE_MIN:
        text = text.replace(password, HIDDEN)
    return text[:DETAIL_MAX]


def _no_box() -> ApiError:
    return ApiError("failed", {"why": NO_BOX})


class Mail:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._transport: Final = ports.transport
        self._settings: Final = ports.settings
        self._letters: Final = ports.letters
        self._resumer: Final = ports.resumer

    # ── ящик ─────────────────────────────────────────────────────────────────
    def box(self) -> Box | None:
        found = self.draft()
        if found is None:
            return None
        return Box(login=found.login, imap_host=found.imap_host, imap_port=found.imap_port,
                   smtp_host=found.smtp_host, smtp_port=found.smtp_port)

    def put(self, draft: Draft) -> Box:
        # порядок прежний: учётная запись, серверы, адрес для кода, сброс отметки
        # проверки — записанный ящик ещё не проверялся
        login = draft.login.strip()
        with self._store.tx():
            self._store.creds_put(login, draft.password)
        box = Box(login=login, imap_host=draft.imap_host.strip(), imap_port=Port(int(draft.imap_port)),
                  smtp_host=draft.smtp_host.strip(), smtp_port=Port(int(draft.smtp_port)))
        self._settings.servers_put(box.imap_host, box.imap_port, box.smtp_host, box.smtp_port)
        if not self._settings.conf().resume_address.strip():
            self._settings.resume_address_put(login)
        with self._store.tx():
            self._store.check_drop()
        return box

    def forget(self) -> bool:
        with self._store.tx(immediate=True):
            was = bool(self._store.login() or self._store.password())
            self._store.forget()
        self._settings.servers_forget()
        return was

    def check(self, draft: Draft | None = None) -> Checked:
        box = draft if draft is not None else self.draft()
        if box is None:
            raise _no_box()
        got = self._transport.check(box)
        detail = "" if got.ok else _hide(got.detail, box.password)
        out = Checked(ok=got.ok, why="" if got.ok else (got.why or UNREACHABLE), detail=detail)
        if draft is None:
            self.mark(out.ok, out.detail)
        return out

    def last_check(self) -> CheckMark:
        with self._store.snapshot():
            state, at, detail = self._store.check()
        if state == "ok":
            return CheckMark(state="ok", at=Moment(at) if at else None, detail="")
        if state == "fail":
            return CheckMark(state="fail", at=Moment(at) if at else None, detail=detail[:DETAIL_MAX])
        return CheckMark(state="none", at=None, detail="")

    def send_test(self) -> bool:
        box = self.draft()
        if box is None:
            raise _no_box()
        subject, body = self._letters.probe()
        # отказ тестового письма — тоже итог проверки: иначе под только что
        # показанным отказом ящик значился бы «ещё не проверялся»
        self.deliver(box, box.login, subject, body, [], remember_fail=True)
        return True

    def resume_where(self) -> ResumeWhere:
        conf = self._settings.conf()
        enabled = self.draft(conf) is not None and conf.resume_on
        with self._store.snapshot():
            login = self._store.login()
        return ResumeWhere(enabled=enabled, address=conf.resume_address.strip() or login)

    # ── для модулей агента ───────────────────────────────────────────────────
    def fallback_on(self) -> bool:
        conf = self._settings.conf()
        return conf.fallback_on and self.draft(conf) is not None

    def send(self, subject: Subject, body: Body, files: list[FilePath]) -> bool:
        box = self.draft()
        if box is None:
            raise _no_box()
        self.deliver(box, box.login, subject, body, files)
        return True

    def resume_tick(self) -> ResumeReport:
        conf = self._settings.conf()
        box = self.draft(conf)
        report, why = _resume.tick(box, conf.resume_on, self._resumer, self._transport)
        if why is not None and box is not None:
            raise ApiError("failed", {"why": UNREACHABLE, "detail": _hide(why, box.password)})
        return report

    # ── прежнему слою в процессе (в договор не входит, на провод не идёт) ─────
    def draft(self, conf: Conf | None = None) -> Draft | None:
        """Ящик с паролем; не настроен или настроен не до конца — `None`."""
        conf = conf if conf is not None else self._settings.conf()
        with self._store.snapshot():
            login, password = self._store.login(), self._store.password()
        if not (login and password and conf.imap_host and conf.smtp_host):
            return None
        return Draft(login=login, password=password, imap_host=conf.imap_host, imap_port=Port(conf.imap_port),
                     smtp_host=conf.smtp_host, smtp_port=Port(conf.smtp_port))

    def login(self) -> str:
        """Логин ящика, даже настроенного не до конца."""
        with self._store.snapshot():
            return self._store.login()

    def deliver(self, box: Draft, to: str, subject: str, body: str, files: Sequence[str], *,
                remember_fail: bool = False) -> None:
        """Письмо с ящика `box`: ушло — ящик отмечен рабочим; нет — `failed{why:
        send}` с ответом сервера (`remember_fail` — и отметка неудачи)."""
        why = self._transport.send(box, to, subject, body, files)
        if why is not None:
            detail = _hide(why, box.password)
            if remember_fail:
                self.mark(False, detail)
            raise ApiError("failed", {"why": SEND, "detail": detail})
        self.mark(True)

    def mark(self, ok: bool, detail: str = "") -> None:
        """Отметить итог проверки ящика: письмо ушло — он рабочий, не только по
        кнопке «Проверить» и автопроверке."""
        with self._store.tx():
            self._store.check_put(ok, self._clock.moment(), detail)
