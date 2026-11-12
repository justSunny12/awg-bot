"""_ports.py — что сопряжению на агенте шлюза нужно от прежнего слоя.

Файл сопряжения и файл хода, env агента, имя хоста, обвязка после сопряжения —
у прежнего слоя (пути — атрибуты прежнего объекта и модуля: их подменяют
тесты и терминал). Эфемерная пара и ключ сопряжения живут в памяти процесса у
прежнего объекта (`_join_eph`, `_join_kp` его `__dict__`): их читает и
подкладывает прежний код и тесты, поэтому модуль берёт их портом, а не
полем. Шаги, которые тесты подменяют на экземпляре (`join_state`,
`_join_save`, отметка первого старта), тело зовёт через порт.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from awgbot.agent.gw._kit import Rec


class Files(Protocol):
    def read(self) -> Rec:
        """Файл сопряжения; нет или не объект — пусто."""

    def write(self, data: Rec) -> None: ...

    def remove(self) -> None:
        """Файл сопряжения — прочь; отказ ОС — `OSError`."""

    def status_read(self) -> Rec: ...

    def status_write(self, data: Rec) -> None:
        """Ход для терминала — целиком, атомарно, 0600; отказ — `OSError`."""

    def hostname(self) -> str: ...

    def join_finish(self, channel_port: int) -> tuple[bool, str]:
        """Обвязка полным прогоном после сопряжения."""

    def bot_token(self) -> str:
        """Токен бота шлюза из настроек процесса (пусто — режим сопряжения)."""


class Session(Protocol):
    """Память процесса сессии сопряжения."""

    def eph(self) -> tuple[bytes, bytes] | None: ...

    def eph_put(self, pair: tuple[bytes, bytes]) -> None: ...

    def kp(self) -> bytes | None: ...

    def kp_put(self, key: bytes) -> None: ...

    def drop(self) -> None:
        """Пара и ключ сопряжения — прочь."""


class Svc(Protocol):
    def join_state(self) -> Rec: ...

    def join_save(self, data: Rec) -> None: ...

    def rekey_state(self) -> Rec | None:
        """Состояние смены ключей линка; у объекта нет этой части — None."""

    def env_set(self, key: str, value: str | None) -> None:
        """Строка env агента — атомарно, прочие строки как были (`None` — строки
        ключа прочь); отказ — `OSError`."""

    def first_start_note(self, fresh_db: bool) -> None: ...

    def installed_report_done(self) -> None: ...

    def token_note_clear(self) -> None:
        """«Бот на новом токене» — прочь, если у объекта есть документ."""

    def bot_username(self) -> str: ...


@dataclass(frozen=True)
class Ports:
    files: Files
    session: Session
    svc: Svc
