"""hello.py — привет: первым запросом соединения.

Клиент называет версию, отпечаток поставки и свою часть; исполнитель сверяет
с собственными. Разошлись — отказ `version`, сессия закрывается, клиент
повторяет с отступом: в окне обновления части перезапускаются по очереди. В
ответе — возможности набора роли исполнителя: клиент ветвится по ним, а не по
собственным догадкам о роли.

Ключей API нет: кто действует, решает класс клиента (по сокету и юниту
подключившегося) и актор вызова; поля ключа в привете нет — привет с ним не по
сигнатуре.
"""
from __future__ import annotations

import functools
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Final, Mapping

from awgbot.common import version as _version
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.types import Max

if TYPE_CHECKING:
    from awgbot.proto.dispatch import Session

PACKAGE: Final[Path] = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Welcome:
    v: str                         # версия исполнителя
    build: str                     # отпечаток его поставки
    part: str                      # его часть: core, agent, bot
    caps: tuple[str, ...] = ()     # возможности набора роли: migration, backups, reserve, slots, gateway, guest


@functools.lru_cache(maxsize=4)
def fingerprint(package: Path = PACKAGE) -> str:
    """Отпечаток поставки: sha256 по путям и содержимому кода пакета. У частей
    одной установки он один; разный — часть осталась от прежней поставки.
    Считается раз на процесс, по файлам на диске в момент первого вызова:
    точка входа части зовёт его при старте, до остальной работы, — иначе
    процесс со старым кодом в памяти, посчитав отпечаток после замены файлов,
    назовётся новой поставкой."""
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*")):
        if path.suffix not in (".py", ".toml") or "__pycache__" in path.parts or not path.is_file():
            continue
        digest.update(path.relative_to(package).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def version() -> str:
    return _version.current()


_WORD: Final = re.compile(r"[a-z][a-z0-9_-]*")     # часть, роль, адаптер — короткое слово


def _signature(v: Annotated[str, Max(32)], build: Annotated[str, Max(64)], part: Annotated[str, Max(16)],
               role: Annotated[str, Max(32)] = "", adapter: Annotated[str, Max(32)] = "") -> Welcome:
    raise NotImplementedError                          # только сигнатура привета — для кодека


_CODEC: Final = MethodCodec(_signature, owner="hello")


def request_params(part: str, *, role: str = "", adapter: str = "",
                   v: str | None = None, build: str | None = None) -> dict[str, Any]:
    """Аргументы привета клиента."""
    said = {"v": v if v is not None else version(), "build": build if build is not None else fingerprint(),
            "part": part, "role": role, "adapter": adapter}
    return _CODEC.encode_params(said)


def welcome_of(wire: Any) -> Welcome:
    """Ответ на привет с провода."""
    out: Welcome = _CODEC.decode_result(wire)
    return out


class Greeter:
    """Сторона исполнителя: сверка привета и ответ."""

    def __init__(self, part: str, *, parts: Mapping[str, frozenset[str]], caps: tuple[str, ...] = (),
                 v: str | None = None, build: str | None = None) -> None:
        """`parts` — какой частью вправе назваться клиент каждого класса
        (`{"bot": {"bot"}, "cli": {"cli"}}`); класс без записи не вправе никакой.
        Отпечаток поставки снимается здесь — при сборке исполнителя, до первого
        соединения: код, подменённый под работающим процессом, его не изменит."""
        self._part: Final = part
        self._caps: Final = caps
        self._parts: Final = parts
        self._v: Final = v if v is not None else version()
        self._build: Final = build if build is not None else fingerprint()

    def greet(self, session: "Session", params: Any) -> Welcome:
        said = _CODEC.decode_params(params)
        if said["v"] != self._v or said["build"] != self._build:
            raise ApiError("version", {"v": self._v, "build": clip(self._build, 12)})
        role, adapter = said.get("role", ""), said.get("adapter", "")
        if any(word and _WORD.fullmatch(word) is None for word in (role, adapter)):
            raise ApiError("invalid", {"path": "$", "why": "word"})
        if said["part"] not in self._parts.get(session.client, frozenset()):
            raise ApiError("denied", {"why": "part"})
        with session.lock:                                       # привет — один на соединение, и два разом тоже
            if session.greeted:
                raise ApiError("denied", {"why": "hello"})
            session.part, session.role, session.adapter = said["part"], role, adapter
            session.greeted = True
        return Welcome(self._v, self._build, self._part, self._caps)

    def encode(self, welcome: Welcome) -> Any:
        return _CODEC.encode_result(welcome)
