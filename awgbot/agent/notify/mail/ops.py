"""ops.py — исполнение договора модуля notify.mail: ящик установки.

Ящик — логин и пароль (ключи состояния модуля) и серверы IMAP и SMTP (свои настройки модуля).
Почтовый сервер — своя сеть модуля (`_net`): модуль решает, что делать, а соединяется она.

Пароль идёт только внутрь: в записи и в проверке ящика до записи.
Ни в один ответ, ни в отказ, ни в журнал он не попадает; ответ
почтового сервера, если сервер вернул пароль в тексте ошибки, уходит дальше с вымаранным паролем.

Итог проверки ящика — не только кнопкой «Проверить» и автопроверкой: удачная отправка отмечает
ящик рабочим, отказ тестового письма — тоже итог проверки (иначе под только что показанным отказом
ящик значился бы «ещё не проверялся»).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
from pathlib import Path
from typing import Any, Final, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.errors import ConfUnwritable
from awgbot.agent.notify.mail._net import Net, NetError
from awgbot.agent.notify.mail._words import Words
from awgbot.agent.notify.mail.model import (FALLBACK, IMAP_HOST, IMAP_PORT, NO_BOX, NO_FILE, NO_MAILBOX,
                                            PROVIDERS, READ, RESUME_ADDRESS, RESUME_ON, SEND, SMTP_HOST, SMTP_PORT,
                                            Body, Box, CheckMark, Checked, Draft, FilePath, Letter, LetterKind,
                                            Provider, ResumeWhere, Subject)
from awgbot.agent.notify.mail.store import Store
from awgbot.agent.settings.model import Setting
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port, SysText, sys_text

# пароль короче — не вымарывается: однобуквенный «пароль» съел бы буквы из любого ответа сервера, а
# угадывать его по ответу и так незачем
HIDE_MIN: Final = 4
HIDDEN: Final = "***"
FILES_MAX: Final = 8


def hide(text: str, password: str) -> SysText:
    """Ответ сервера без пароля, одной строкой и не длиннее поля."""
    if len(password) >= HIDE_MIN:
        text = text.replace(password, HIDDEN)
    return SysText(sys_text(text))


def _no_box() -> ApiError:
    return ApiError("failed", {"why": NO_BOX})


class Mail:
    def __init__(self, *, store: Store, conf: Conf, clock: Clock, net: Net, words: Words, copies: Path | None) -> None:
        self._store: Final = store
        self._conf: Final = conf
        self._clock: Final = clock
        self._net: Final = net
        self._words: Final = words
        self._copies: Final = copies
        self._lock: Final = threading.Lock()
        self._key: Final = secrets.token_bytes(32)
        self._passed: tuple[bytes, Moment] | None = None    # ящик, чей вход прошёл до записи: отпечаток и когда
        self._last: tuple[Letter, ...] = ()           # последняя выдача `unread_take`: на неё отвечает `reply`

    # ── ящик ─────────────────────────────────────────────────────────────────

    def box(self) -> Box | None:
        found = self._secret()
        if found is None:
            return None
        return Box(login=found.login, imap_host=found.imap_host, imap_port=found.imap_port,
                   smtp_host=found.smtp_host, smtp_port=found.smtp_port)

    def put(self, draft: Draft) -> Box:
        """Записать ящик. Серверы — файл настроек, учётная запись — база: одной фиксацией их не записать.
        Пароль снимается до серверов и встаёт после них: отказ записи настроек посередине оставляет ящик
        без пароля (не настроен), а не новый пароль при прежних серверах — следующее письмо понесло бы его
        прежнему провайдеру. Цена — окно: пока пишутся настройки, ящика нет, и `send`, `send_test`,
        `reply` отвечают `no_box`, `unread_take` — пусто.

        Адрес для писем с кодом заполняется логином, только если пуст: заданный адрес смена ящика не
        трогает. Отметка проверки — о записанном ящике: этот самый ящик только что прошёл проверку до записи — она
        и есть его отметка, моментом той проверки; иначе ящик ещё не проверялся, и отметка сбрасывается."""
        passed = self._passed
        login = draft.login.strip()
        was = (self._store.login(), self._store.password())
        with self._store.tx():
            self._store.creds_put(login, "")
        box = Box(login=login, imap_host=draft.imap_host.strip(), imap_port=Port(int(draft.imap_port)),
                  smtp_host=draft.smtp_host.strip(), smtp_port=Port(int(draft.smtp_port)))
        try:
            self._conf.put(IMAP_HOST, box.imap_host)
        except ConfUnwritable:
            # файл сломан руками, и в нём не тронуто ничего: прежний ящик цел вместе с серверами — вернуть и пароль
            with self._store.tx():
                self._store.creds_put(*was)
            raise
        self._conf.put(IMAP_PORT, int(box.imap_port))
        self._conf.put(SMTP_HOST, box.smtp_host)
        self._conf.put(SMTP_PORT, int(box.smtp_port))
        if not str(self._conf.get(RESUME_ADDRESS) or "").strip():
            self._conf.put(RESUME_ADDRESS, login)
        with self._store.tx():
            self._store.creds_put(login, draft.password)
            if passed is not None and hmac.compare_digest(passed[0], self._print(draft)):
                self._store.check_put(True, passed[1], "")
            else:
                self._store.check_drop()
        self._passed = None
        return box

    def forget(self) -> bool:
        with self._store.tx(immediate=True):
            was = bool(self._store.login() or self._store.password())
            self._store.forget()
        # аварии на e-mail без ящика не живут: сверка файлов назвала бы оставшийся тумблер непринятой правкой
        blank: tuple[tuple[Setting[Any], object], ...] = ((FALLBACK, False), (IMAP_HOST, ""), (SMTP_HOST, ""))
        for decl, value in blank:
            if decl is FALLBACK and not self._conf.get(FALLBACK):
                continue
            try:
                self._conf.put(decl, value)
            except OSError:
                pass                                     # не записалось — не беда: без логина ящика нет
        return was

    def check(self, draft: Draft | None = None) -> Checked:
        box = draft if draft is not None else self._secret()
        if box is None:
            raise _no_box()
        try:
            self._net.check(box)
            out = Checked(ok=True, why="", said=SysText(""))
        except NetError as e:
            out = Checked(ok=False, why=e.why, said=hide(e.said, box.password))
        if draft is None:
            self._mark(out.ok, out.said)
        else:
            self._passed = (self._print(draft), self._clock.moment()) if out.ok else None
        return out

    def _print(self, d: Draft) -> bytes:
        """Отпечаток ящика на ключе процесса: самих данных входа между вызовами модуль не держит."""
        parts = (d.login, d.password, d.imap_host, str(int(d.imap_port)), d.smtp_host, str(int(d.smtp_port)))
        return hmac.new(self._key, "\0".join(parts).encode(), hashlib.sha256).digest()

    def last_check(self) -> CheckMark:
        with self._store.snapshot():
            state, at, said = self._store.check()
        if state == "ok":
            return CheckMark(state="ok", at=Moment(at) if at else None, said=SysText(""))
        if state == "fail":
            return CheckMark(state="fail", at=Moment(at) if at else None, said=SysText(sys_text(said)))
        return CheckMark(state="none", at=None, said=SysText(""))

    def send_test(self) -> bool:
        box = self._secret()
        if box is None:
            raise _no_box()
        subject, body = self._words.probe_letter()
        self._deliver(box, box.login, subject, body, (), remember_fail=True)
        return True

    def provider(self, address: str) -> Provider | None:
        # домен в адресе пишут как угодно (`Box@Gmail.COM`), таблица — строчными
        local, at, domain = address.strip().rpartition("@")
        if not at or not local:
            return None
        return PROVIDERS.get(domain.lower())

    def resume_where(self) -> ResumeWhere:
        enabled = self._secret() is not None and bool(self._conf.get(RESUME_ON))
        with self._store.snapshot():
            login = self._store.login()
        address = str(self._conf.get(RESUME_ADDRESS) or "").strip() or login
        return ResumeWhere(enabled=enabled, address=address[:254])

    def _secret(self) -> Draft | None:
        """Ящик с паролем; не настроен или настроен не до конца — `None`."""
        with self._store.snapshot():
            login, password = self._store.login(), self._store.password()
        imap_host, smtp_host = str(self._conf.get(IMAP_HOST) or ""), str(self._conf.get(SMTP_HOST) or "")
        if not (login and password and imap_host and smtp_host):
            return None
        return Draft(login=login, password=password, imap_host=imap_host, imap_port=Port(int(self._conf.get(IMAP_PORT))),
                     smtp_host=smtp_host, smtp_port=Port(int(self._conf.get(SMTP_PORT))))

    # ── модулям своего процесса ──────────────────────────────────────────────

    def fallback_on(self) -> bool:
        return bool(self._conf.get(FALLBACK)) and self._secret() is not None

    def send(self, kind: LetterKind, subject: Subject, body: Body, files: list[FilePath], to: str = "") -> bool:
        box = self._secret()
        if box is None:
            raise _no_box()
        attached = self._attachments(files)
        self._deliver(box, to.strip() or box.login, subject, body, attached)
        return True

    def unread_take(self, limit: int = 50) -> list[Letter]:
        box = self._secret()
        if box is None:
            return []
        try:
            got = self._net.unread(box, max(1, min(int(limit), 50)))
        except NetError as e:
            raise ApiError("failed", {"why": READ, "check": e.why, "detail": hide(e.said, box.password)}) from None
        letters = tuple(Letter(n=i, subject=subject, sender=sender) for i, (subject, sender) in enumerate(got, 1))
        with self._lock:
            self._last = letters
        return list(letters)

    def reply(self, letter: Letter, kind: LetterKind, subject: Subject, body: Body) -> bool:
        with self._lock:
            known = letter in self._last
        if not known or not letter.sender:
            return False                                 # ответ — только отправителю последней выдачи
        box = self._secret()
        if box is None:
            raise _no_box()
        self._deliver(box, letter.sender, subject, body, ())
        return True

    # ── проверка владельца ключа ─────────────────────────────────────────────

    def _fallback_check(self, text: str) -> object:
        """`notifications.email_fallback`: аварии на e-mail без подключённого ящика не включаются —
        письму некуда уйти, а человек думал бы, что подстрахован."""
        on = text.strip().lower() == "true"
        if on and self._secret() is None:
            raise ApiError("failed", {"why": NO_MAILBOX})
        return on

    # ── отправка ─────────────────────────────────────────────────────────────

    def _attachments(self, files: Sequence[str]) -> tuple[tuple[str, bytes], ...]:
        """Вложения — файлы каталога резервных копий по полному пути (ссылки — по их цели)."""
        out: list[tuple[str, bytes]] = []
        root = self._copies.resolve() if self._copies is not None else None
        for name in files[:FILES_MAX]:
            path = Path(name)
            try:
                real = path.resolve(strict=True)
            except OSError:
                raise ApiError("failed", {"why": NO_FILE}) from None
            if root is None or not path.is_absolute() or root not in real.parents or not real.is_file():
                raise ApiError("failed", {"why": NO_FILE})
            try:
                out.append((os.path.basename(name), real.read_bytes()))
            except OSError:
                raise ApiError("failed", {"why": NO_FILE}) from None
        return tuple(out)

    def _deliver(self, box: Draft, to: str, subject: str, body: str, files: Sequence[tuple[str, bytes]], *,
                 remember_fail: bool = False) -> None:
        """Письмо с ящика: ушло — ящик отмечен рабочим; нет — `failed{why: send, check, detail}`
        (`remember_fail` — и отметка неудачи)."""
        try:
            self._net.send(box, to, subject, body, files)
        except NetError as e:
            said = hide(e.said, box.password)
            if remember_fail:
                self._mark(False, said)
            raise ApiError("failed", {"why": SEND, "check": e.why, "detail": said}) from None
        self._mark(True)

    def _mark(self, ok: bool, said: str = "") -> None:
        with self._store.tx():
            self._store.check_put(ok, self._clock.moment(), said)


__all__ = ["Mail", "hide"]
