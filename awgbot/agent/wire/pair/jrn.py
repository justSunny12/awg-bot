"""jrn.py — слова журнала данных пары (`jev`, `jack`, `jneed`, `jstale`, `jcnt`, `jcack`, `jtail`, `jtail_ok`, `jc9none`):
те же виды ходят каналом пары и локальным каналом гостя. Не эпизодные."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, ClassVar, Final, Literal

from awgbot.proto.types import Max

MAX_BLOB: Final = 64 * 1024 * 2           # = words.MAX_BLOB
JrnLine = Annotated[str, Max(16)]         # линия базы
Blob = Annotated[str, Max(MAX_BLOB)]
At = Annotated[str, Max(32)]              # момент с поясом (ISO 8601)


@dataclass(frozen=True)
class JEv:
    KIND: ClassVar = "jev"
    line: JrnLine
    e: int
    frm: int                              # на проводе `from`
    n: int
    blob: Blob


@dataclass(frozen=True)
class JAck:
    KIND: ClassVar = "jack"
    line: JrnLine
    i: int


@dataclass(frozen=True)
class JNeed:
    KIND: ClassVar = "jneed"
    line: JrnLine
    frm: int


@dataclass(frozen=True)
class JStale:
    """«Эпоха `e` уже не твоя»: точка расхождения `fork` и, если держатель эпохи `e` открыт аварийным кодом, граница
    `cut` — решения бывшего держателя не раньше неё отбрасываются."""
    KIND: ClassVar = "jstale"
    line: JrnLine
    e: int
    fork: int | None = None
    cut: At | None = None


@dataclass(frozen=True)
class JCnt:
    KIND: ClassVar = "jcnt"
    line: JrnLine
    side: Literal["a", "b"]
    s: int
    blob: Blob


@dataclass(frozen=True)
class JCAck:
    KIND: ClassVar = "jcack"
    line: JrnLine
    side: Literal["a", "b"]
    s: int


@dataclass(frozen=True)
class JTail:
    KIND: ClassVar = "jtail"
    line: JrnLine
    e: int
    fork: int
    part: int
    parts: int
    blob: Blob


@dataclass(frozen=True)
class JTailOk:
    KIND: ClassVar = "jtail_ok"
    line: JrnLine
    e: int
    fork: int
    moved: int
    disputed_n: int
    more: int
    part: int
    parts: int
    blob: Blob


@dataclass(frozen=True)
class JC9None:
    KIND: ClassVar = "jc9none"
    line: JrnLine
    e: int
    last: int


__all__ = ["At", "Blob", "JAck", "JC9None", "JCAck", "JCnt", "JEv", "JNeed", "JStale", "JTail", "JTailOk", "JrnLine"]
