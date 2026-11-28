"""release.py — выпуск на GitHub и разбор версий; условия выпуска — из его метаданных (`meta.py`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

from awgbot.agent.updates.model import MetaBad
from awgbot.common import version as _version

from . import meta as _meta

_ROLE_KEY = {"gateway": "gw"}              # любая другая роль — сервер AWG


class UpdateError(Exception):
    """Сетевая или протокольная ошибка обновления (гасится вызывающим); текст — для журнала."""


@dataclass(frozen=True)
class Release:
    tag: str                    # как в GitHub, напр. "v5.0.1"
    version: tuple[int, ...]    # (5, 0, 1) — для сравнения
    body: str                   # тело выпуска (список изменений этой версии, без заголовка)
    asset_url: Optional[str]    # адрес архива поставки: прямая ссылка releases/download/… (мимо лимита API)
    sha256: Optional[str]       # эталонный sha256 из assets[].digest (hex)
    title: str = ""             # заголовок выпуска без тега
    meta: Optional[dict[str, Any]] = None  # проверенные метаданные (meta.py) или None
    meta_bad: Literal[MetaBad, ""] = ""  # ассет метаданных есть, но не прочитан — код причины
    # снятый выпуск (prerelease с заголовком «снят: причина»): не цель кнопки и не ступень вверх, но и не барьер —
    # метаданные у него прочитаны; кто на нём — обновляется дальше
    withdrawn: str = ""
    # предварительный выпуск (prerelease без «снят:»): тоже не цель и не ступень
    prerelease: bool = False
    # адрес ассета подписи архива (`<архив>.sig`); нет — у выпуска подписи нет
    sig_url: Optional[str] = None

    @property
    def not_target(self) -> bool:
        """Не цель кнопки и не ступень: снят или предварительный."""
        return bool(self.withdrawn) or self.prerelease

    def usable(self) -> bool:
        """Рассматривается ли выпуск вовсе — целью или звеном цепочки минимумов. Нет — его минимум не учёлся
        бы, и хост перепрыгнул бы ступень."""
        return self.meta is not None

    def awg_generation(self) -> int:
        """Поколение AmneziaWG этой поставки; 0 — не объявлено."""
        return int(self.meta["awg_gen"]) if self.meta is not None else 0

    def line(self) -> str:
        """Линия совместимости выпуска («5.0.0»); пусто — метаданных нет."""
        return _meta.compat_floor(self.meta) if self.meta is not None else ""

    def requires(self, role: str = "") -> Optional[tuple[int, ...]]:
        """Минимальная версия, с которой эта роль прыгает на выпуск напрямую; `None` — выпуск роли не адресован."""
        if self.meta is None:
            return None
        return _meta.requires(self.meta).get(_ROLE_KEY.get(role, "main"))

    def applies_to(self, role: str) -> bool:
        """Выпуск адресован роли (`roles.<main|gw>` метаданных)."""
        return self.meta is not None and _ROLE_KEY.get(role, "main") in _meta.requires(self.meta)


def parse_version(tag: str) -> Optional[tuple[int, ...]]:
    """Разбор номера версии — `awgbot.common.version.parse`."""
    return _version.parse(tag)


def plain(tag: str) -> str:
    """«v5.0.1» → «5.0.1»: версия, как её называют события."""
    return str(tag or "").strip().removeprefix("v")


def tag_of(ver: str) -> str:
    """«5.0.1» → «v5.0.1»: тег выпуска."""
    v = str(ver or "").strip()
    return v if not v or v.startswith("v") else f"v{v}"


__all__ = ["Release", "UpdateError", "parse_version", "plain", "tag_of"]
