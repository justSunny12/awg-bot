"""_ports.py — что копии настроек шлюза нужно от соседей, которые ещё в прежнем слое.

Настройки установки, файл файервола шлюза, почта, перезапуск обвязки, памятка
«оставить своё» документа — у прежнего слоя; порт зовёт их в момент вызова.
Сбор настроек (`keep_collect`) тесты подменяют на экземпляре — тело зовёт его
через порт, а прежний метод — тело модуля напрямую.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from awgbot.agent.gw._kit import DbOf, Rec


class Account(Protocol):
    @property
    def login(self) -> str: ...
    @property
    def password(self) -> str: ...
    @property
    def imap_host(self) -> str: ...
    @property
    def imap_port(self) -> int: ...
    @property
    def smtp_host(self) -> str: ...
    @property
    def smtp_port(self) -> int: ...


class Svc(Protocol):
    def keep_collect(self) -> Rec: ...

    def has_cfg_keep(self) -> bool:
        """У объекта есть памятка документа (`cfg_keep`)."""

    def cfg_keep(self) -> Rec: ...

    def cfg_keep_put(self, value: Rec) -> None:
        """Памятка документа — целиком, тем же ключом и формой."""

    def email_account(self) -> Account | None: ...

    def email_save(self, login: str, password: str, imap_host: str, imap_port: int, smtp_host: str,
                   smtp_port: int) -> None: ...

    def can_reassert(self) -> bool:
        """У объекта есть перезапуск обвязки (`reassert_guarded`)."""

    def reassert_guarded(self, why: str) -> tuple[bool, str]: ...

    def reassert_throttled(self, why: str) -> bool:
        """Перезапуск обвязки с общим троттлингом такта; нет его — False."""


class Host(Protocol):
    settings_error: type[Exception]                  # отказ записи настроек — как есть

    def setting(self, key: str) -> Any: ...

    def setting_put(self, key: str, value: Any) -> None: ...

    def settings_drop(self, keys: list[str]) -> None: ...

    def fw_env(self) -> dict[str, str]:
        """Файл файервола шлюза."""

    def fw_check(self, key: str, value: str) -> None:
        """Значение строки файла файервола; не годится — ValueError."""

    def fw_write(self, values: dict[str, str]) -> None: ...

    def jitter(self, seconds: float) -> float: ...

    def keep_failed(self, why: str) -> str:
        """Слова «настройки с сервера не применены»."""

    def keep_received(self, groups: list[str], at_iso: str) -> str:
        """Слова «настройки получены с сервера»."""


@dataclass(frozen=True)
class Ports:
    db: DbOf
    svc: Svc
    host: Host
