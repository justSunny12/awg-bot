"""relay.py — части большой передачи шлюз → сервер: резервная копия сервера, присланная в чат бота шлюза,
едет серверу словами `rst_part` с контрольной суммой и пределом размера.

Тело части: `{"id": 12 hex, "i": номер, "n": частей, "size": байт, "sha": sha256 hex, "name": имя файла ≤ 128,
"z": base64 части}`. Нарезка на шлюзе и сборка на сервере обязаны совпадать — поэтому здесь. Повтор части не
ломает сборку (та же часть — та же), чужой `id` начинает сборку заново, обрыв сессии стирает собранное. Что
делать с собранным (осмотр копии, ограничения частоты, ответ `rst_done`) — правило `backups` (порт
`slots.Rider` семейства `restore`), не провод.
"""
from __future__ import annotations

from typing import Final, Literal, Mapping

from awgbot.agent.wire.gwchan.kinds import Json

CAP: Final = "restore1"                          # сервер принимает копию через шлюз
MAX_BYTES: Final = 20 * 1024 * 1024              # как у файла из чата бота сервера (предел Bot API)
PART: Final = 96 * 1024                          # 96 КБ — 128 КБ base64 с конвертом: строка канала в пределе
MIN_BYTES: Final = 2048                          # короче настоящей копии — отказ до осмотра
NAME_MAX: Final = 128

# big — больше 20 МБ; empty — файл пуст; marks — нет опознавательных знаков передачи (id, sha); broken — часть
# испорчена или не той длины; damaged — собранное не сходится с суммой
RelayWhy = Literal["big", "empty", "marks", "broken", "damaged"]


class RelayError(ValueError):
    def __init__(self, why: RelayWhy) -> None:
        super().__init__(why)
        self.why: RelayWhy = why


def split(blob: bytes, name: str) -> list[dict[str, Json]]:
    """Тела частей одной передачи (сторона шлюза)."""
    ...


class Assembly:
    """Сборка одной передачи (сторона сервера): `add` — часть принята; `done` — всё на месте; `blob` —
    собранное со сверкой суммы."""

    def __init__(self, first: Mapping[str, Json]) -> None:
        """По первой части; без опознавательных знаков — `RelayError("marks")`, размер вне предела —
        `big`, число частей не по размеру — `broken`."""

    def same(self, part: Mapping[str, Json]) -> bool:
        """Часть той же передачи (тот же `id`)."""
        ...

    def add(self, part: Mapping[str, Json]) -> None:
        """Принять часть; не по форме или другая на том же месте — `RelayError("broken")`."""

    @property
    def name(self) -> str:
        ...

    @property
    def done(self) -> bool:
        ...

    def blob(self) -> bytes:
        """Собранное; сумма не сошлась — `RelayError("damaged")`."""
        ...
