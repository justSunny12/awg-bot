"""relay.py — части большой передачи шлюз → сервер: резервная копия сервера, присланная в чат бота шлюза,
едет серверу словами `rst_part` с контрольной суммой и пределом размера.

Тело части: `{"id": 12 hex, "i": номер, "n": частей, "size": байт, "sha": sha256 hex, "name": имя файла ≤ 128,
"z": base64 части}`. Нарезка на шлюзе и сборка на сервере обязаны совпадать — поэтому здесь. Повтор части не
ломает сборку (та же часть — та же), чужой `id` начинает сборку заново, обрыв сессии стирает собранное. Что
делать с собранным (осмотр копии, ограничения частоты, ответ `rst_done`) — правило `backups` (порт
`slots.Rider` семейства `restore`), не провод.
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
from typing import Final, Literal, Mapping

from awgbot.agent.wire.gwchan.kinds import Json

CAP: Final = "restore1"                          # сервер принимает копию через шлюз
MAX_BYTES: Final = 20 * 1024 * 1024              # как у файла из чата бота сервера (предел Bot API)
PART: Final = 96 * 1024                          # 96 КБ — 128 КБ base64 с конвертом: строка канала в пределе
MIN_BYTES: Final = 2048                          # короче настоящей копии — отказ до осмотра
NAME_MAX: Final = 128
_ID_RE: Final = re.compile(r"[0-9a-f]{12}")
_SHA_RE: Final = re.compile(r"[0-9a-f]{64}")

# big — больше 20 МБ; empty — файл пуст; marks — нет опознавательных знаков передачи (id, sha); broken — часть
# испорчена или не той длины; damaged — собранное не сходится с суммой
RelayWhy = Literal["big", "empty", "marks", "broken", "damaged"]


class RelayError(ValueError):
    def __init__(self, why: RelayWhy) -> None:
        super().__init__(why)
        self.why: RelayWhy = why


def split(blob: bytes, name: str) -> list[dict[str, Json]]:
    """Тела частей одной передачи (сторона шлюза)."""
    if not blob:
        raise RelayError("empty")
    if len(blob) > MAX_BYTES:
        raise RelayError("big")
    tid = secrets.token_hex(6)
    sha = hashlib.sha256(blob).hexdigest()
    chunks = [blob[i:i + PART] for i in range(0, len(blob), PART)]
    return [{"id": tid, "i": i, "n": len(chunks), "size": len(blob), "sha": sha, "name": str(name or "")[:NAME_MAX],
             "z": base64.b64encode(c).decode()} for i, c in enumerate(chunks)]


class Assembly:
    """Сборка одной передачи (сторона сервера): `add` — часть принята; `done` — всё на месте; `blob` —
    собранное со сверкой суммы."""

    def __init__(self, first: Mapping[str, Json]) -> None:
        """По первой части; без опознавательных знаков — `RelayError("marks")`, размер вне предела —
        `big`, число частей не по размеру — `broken`."""
        self._id = str(first.get("id") or "")
        self._sha = str(first.get("sha") or "")
        name = first.get("name")
        self._name = name[:NAME_MAX] if isinstance(name, str) else ""
        n, size = first.get("n"), first.get("size")
        if _ID_RE.fullmatch(self._id) is None or _SHA_RE.fullmatch(self._sha) is None:
            raise RelayError("marks")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_BYTES:
            raise RelayError("big")
        if not isinstance(n, int) or isinstance(n, bool) or n != -(-size // PART):
            raise RelayError("broken")
        self._n, self._size = n, size
        self._parts: dict[int, bytes] = {}

    def same(self, part: Mapping[str, Json]) -> bool:
        """Часть той же передачи (тот же `id`)."""
        return str(part.get("id") or "") == self._id

    def add(self, part: Mapping[str, Json]) -> None:
        """Принять часть; не по форме или другая на том же месте — `RelayError("broken")`."""
        i = part.get("i")
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < self._n:
            raise RelayError("broken")
        if part.get("n") != self._n or part.get("size") != self._size or part.get("sha") != self._sha:
            raise RelayError("broken")
        try:
            raw = base64.b64decode(str(part.get("z") or ""), validate=True)
        except ValueError as e:
            raise RelayError("broken") from e
        want = PART if i < self._n - 1 else self._size - PART * (self._n - 1)
        if len(raw) != want or (i in self._parts and self._parts[i] != raw):
            raise RelayError("broken")
        self._parts[i] = raw

    @property
    def name(self) -> str:
        return self._name

    @property
    def done(self) -> bool:
        return len(self._parts) == self._n

    def blob(self) -> bytes:
        """Собранное; сумма не сошлась — `RelayError("damaged")`."""
        data = b"".join(self._parts[i] for i in range(self._n))
        if len(data) != self._size or hashlib.sha256(data).hexdigest() != self._sha:
            raise RelayError("damaged")
        return data
