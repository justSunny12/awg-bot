"""_ports.py — что переходу на выпуск копии нужно от прежнего слоя.

План перехода (`plan`): итог прежним словарём и отказ кодом — тем же условием и
в том же порядке, в каком прежний путь выбирает слова отказа. Скачивание
(`fetch`): архив и подпись рядом (`<путь>.sig`) в каталоге резервных копий
прежним путём; отказ — `Refused` с кодом. Подпись рядом с архивом (`sig`) —
файл хоста, читается там же, где его кладёт прежний путь. Набор после
восстановления (`after_restore`) — прежний метод; гостевой экземпляр (`guest`)
набором не управляет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from awgbot.agent.updates.github.release import Release


class Refused(Exception):
    """Скачивание не удалось: `why` — код договора (`github_down` — выпуска в
    плане нет, `fetch_failed` — архив не скачался, sha256 не совпал или архив и
    подпись не записались в каталог резервных копий)."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class Restore(Protocol):
    def plan(self, version: str, digest: str) -> tuple[dict[str, Any], str, dict[str, Any]]:
        """Итог плана (`kind`, `tag`, `version`, `from`, `digest`, `withdrawn`,
        `release` — выпуск или `None`), код отказа (пусто — нет) и данные к нему."""

    def fetch(self, release: Release | None, version: str) -> str:
        """Путь скачанного архива; отказ — `Refused`."""

    def sig(self, path: str) -> bytes:
        """Подпись рядом с архивом `path`; нет — пусто; не читается — `Refused`."""

    def guest(self) -> bool:
        """Гостевой экземпляр (по настройкам установки в момент вызова)."""

    def after_restore(self, version: str) -> None: ...


@dataclass(frozen=True)
class Ports:
    restore: Restore


__all__ = ["Ports", "Refused", "Restore"]
