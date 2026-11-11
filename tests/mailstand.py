"""Стенд модуля почты агента: пустая база ядра с таблицами состояния и служб,
часы под рукой теста, подставные транспорт, настройки, тексты писем и модуль
подписок.

Транспорт помнит каждый вызов (каким ящиком входили, что слали, что читали);
отказ сервера задаётся текстом, письма ящика — темами.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.mail.model import Checked, Draft
from awgbot.agent.notify.mail.ops import Conf, Mail, Ports
from awgbot.agent.subscription.model import Resumed

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)
PASSWORD = "DUMMY-mail-password"
BOX = Draft(login="box@example.org", password=PASSWORD, imap_host="imap.example.org", imap_port=993,
            smtp_host="smtp.example.org", smtp_port=587)


class Transport:
    def __init__(self) -> None:
        self.checks: list[Draft] = []
        self.sent: list[tuple[str, str, str, str, list[str]]] = []
        self.polls = 0
        self.check_fail = ("", "")                 # (why, текст сервера); пусто — вход удался
        self.send_fail = ""
        self.poll_fail = ""
        self.letters: list[str] = []               # темы непрочитанных писем
        self.replied: list[str] = []               # темы писем, на которые ушёл ответ

    def check(self, box: Draft) -> Checked:
        self.checks.append(box)
        why, text = self.check_fail
        return Checked(ok=False, why=why, detail=text) if text else Checked(ok=True, why="", detail="")

    def send(self, box: Draft, to: str, subject: str, body: str, files: Sequence[str]) -> str | None:
        if self.send_fail:
            return self.send_fail
        self.sent.append((box.login, to, subject, body, list(files)))
        return None

    def poll(self, box: Draft, on_code: Callable[[str], bool]) -> str | None:
        self.polls += 1
        for subject in self.letters:
            if on_code(subject):
                self.replied.append(subject)
        self.letters = []
        return self.poll_fail or None


class Settings:
    def __init__(self) -> None:
        self.now = Conf()
        self.forgot = 0

    def conf(self) -> Conf:
        return self.now

    def servers_put(self, imap_host: str, imap_port: int, smtp_host: str, smtp_port: int) -> None:
        self.now = replace(self.now, imap_host=imap_host, imap_port=imap_port, smtp_host=smtp_host,
                           smtp_port=smtp_port)

    def servers_forget(self) -> None:
        self.forgot += 1
        self.now = replace(self.now, imap_host="", smtp_host="")

    def resume_address_put(self, address: str) -> None:
        self.now = replace(self.now, resume_address=address)


class Letters:
    def probe(self) -> tuple[str, str]:
        return "probe-subject", "probe-body"


class Resumer:
    """Модуль подписок: живые коды → профиль."""

    def __init__(self) -> None:
        self.codes: dict[str, int] = {}
        self.asked: list[str] = []
        self.live_asked = 0

    def code_live(self) -> bool:
        self.live_asked += 1
        return bool(self.codes)

    def resume_by_code(self, code: str) -> Resumed | None:
        self.asked.append(code)
        profile = self.codes.pop(code, None)
        return None if profile is None else Resumed(profile=profile, days=1, end=None, tell=[])


class Stand:
    def __init__(self, path: Path, *, resumer: bool = True) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.transport = Transport()
        self.settings = Settings()
        self.resumer = Resumer() if resumer else None
        self.clock = Clock(now=lambda: self.at)
        self.mail = Mail(self.kernel, clock=self.clock,
                         ports=Ports(transport=self.transport, settings=self.settings, letters=Letters(),
                                     resumer=self.resumer))

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def plant(self, box: Draft = BOX) -> None:
        self.mail.put(box)

    def dump(self) -> list[tuple[Any, ...]]:
        """Все строки всех таблиц базы — искать в них секрет."""
        con = self.kernel.conn()
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return [tuple(r) for n in names for r in con.execute(f"SELECT * FROM {n}")]

    def close(self) -> None:
        self.kernel.close()
