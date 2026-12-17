"""frame.py — кадр: одна строка JSON на сообщение, форма JSON-RPC 2.0.

    запрос     {"jsonrpc":"2.0","id":17,"method":"devices.add","params":{"@":{…},"profile":12}}
    ответ      {"jsonrpc":"2.0","id":17,"result":{…}}
    отказ      {"jsonrpc":"2.0","id":17,"error":{"code":-32010,"message":"busy","data":{…}}}
    пачка      [ запрос, запрос, … ]
    извещение  запрос без "id" — ответа не ждут

Служебный раздел `"@"` в `params` — актор, ключ идемпотентности, потолок
времени, идентификатор для журнала, число приложенных дескрипторов, адресат.
Адресат (`to`) — номер слота шлюза: запрос с ним исполняет не получатель, а агент
шлюза этого слота (получатель отдаёт его каналу слота, `agent/serve.py`); без
адресата — сам получатель. Имя `@`
не может быть именем аргумента Python, так что с сигнатурой не столкнётся. У
ответа с дескрипторами раздел `"@"` стоит рядом с `result`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Final

from awgbot.proto.errors import ApiError, clip

MAX_LINE: Final[int] = 1 << 20          # потолок строки, байт
MAX_BATCH: Final[int] = 64              # запросов в пачке
MAX_FDS: Final[int] = 16                # дескрипторов при одном сообщении
MAX_CONTAINERS: Final[int] = 1 << 16    # объектов и списков в строке: пустой занимает в памяти в десятки раз больше своих двух байт
MAX_ID: Final[int] = 10 ** 12 - 1       # номер запроса: двенадцать цифр — столько держит звено идентификатора журнала
MAX_TO: Final[int] = 64                 # адресат — номер слота шлюза (потолок номера — `slots.model.SlotId`)
META: Final[str] = "@"

_METHOD = re.compile(r"[a-z][a-z0-9_]{0,31}(\.[a-z][a-z0-9_]{0,31}){0,3}")
_IDEM = re.compile(r"[\x21-\x7e]{1,128}")                # ключ идемпотентности: печатные знаки ASCII без пробела
_RID = re.compile(r"[a-z?][0-9]{1,12}(>[a-z?][0-9]{1,12}){0,7}")


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


@dataclass(frozen=True)
class Meta:
    actor: str | None = None      # кто действует (proto.types.Actor)
    idem: str | None = None       # ключ идемпотентности действия
    dl: int | None = None         # потолок времени вызова, мс
    rid: str | None = None        # идентификатор для журнала: «b17», «b17>a52»
    fds: int = 0                  # сколько дескрипторов приложено к сообщению
    to: int | None = None         # адресат: номер слота шлюза, чей агент исполняет запрос

    def to_wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.actor is not None:
            out["actor"] = self.actor
        if self.idem is not None:
            out["idem"] = self.idem
        if self.dl is not None:
            out["dl"] = self.dl
        if self.rid is not None:
            out["rid"] = self.rid
        if self.fds:
            out["fds"] = self.fds
        if self.to is not None:
            out["to"] = self.to
        return out

    @classmethod
    def from_wire(cls, wire: object) -> "Meta":
        if wire is None:
            return cls()
        if type(wire) is not dict:
            raise ApiError("frame", {"why": "meta"})
        extra = set(wire) - {"actor", "idem", "dl", "rid", "fds", "to"}
        if extra:
            raise ApiError("frame", {"why": "meta_extra", "key": clip(sorted(extra, key=str)[0])})
        actor, idem, dl, rid, fds, to = (wire.get(k) for k in ("actor", "idem", "dl", "rid", "fds", "to"))
        if actor is not None and (type(actor) is not str or not 0 < len(actor) <= 96):
            raise ApiError("frame", {"why": "actor"})
        if idem is not None and (type(idem) is not str or _IDEM.fullmatch(idem) is None):
            raise ApiError("frame", {"why": "idem"})          # ключ ляжет в базу и в журнал: только печатное
        if dl is not None and (not _is_int(dl) or dl < 1):
            raise ApiError("frame", {"why": "dl"})
        if rid is not None and (type(rid) is not str or _RID.fullmatch(rid) is None):
            raise ApiError("frame", {"why": "rid"})
        if fds is None:
            fds = 0
        if not _is_int(fds) or not 0 <= fds <= MAX_FDS:
            raise ApiError("frame", {"why": "fds"})
        if to is not None and (not _is_int(to) or not 1 <= to <= MAX_TO):
            raise ApiError("frame", {"why": "to"})
        return cls(actor, idem, dl, rid, fds, to)

    def checked(self) -> "Meta":
        """Та же проверка, что у получателя, — до отправки: отказ `frame` виден сразу и у себя."""
        return Meta.from_wire(self.to_wire())


@dataclass(frozen=True)
class Request:
    method: str
    params: dict[str, Any] = field(default_factory=dict)   # без раздела @
    meta: Meta = field(default_factory=Meta)
    id: int | None = None                                   # None — извещение

    def to_wire(self) -> dict[str, Any]:
        params = dict(self.params)
        meta = self.meta.to_wire()
        if meta:
            params[META] = meta
        out: dict[str, Any] = {"jsonrpc": "2.0", "method": self.method, "params": params}
        if self.id is not None:
            out["id"] = self.id
        return out


@dataclass(frozen=True)
class Response:
    id: int | None                      # None — отказ на сообщение, у которого номер не разобрать
    result: Any = None
    error: ApiError | None = None
    fds: int = 0

    def to_wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {"jsonrpc": "2.0", "id": self.id}
        if self.error is not None:
            err: dict[str, Any] = {"code": self.error.code, "message": self.error.name}
            if self.error.data:
                err["data"] = self.error.data
            out["error"] = err
        else:
            out["result"] = self.result
            if self.fds:
                out[META] = {"fds": self.fds}
        return out


Message = Request | Response


@dataclass(frozen=True)
class Broken:
    """Элемент пачки, не прошедший кадр."""
    id: int | None
    error: ApiError


def containers(line: bytes) -> int:
    """Сколько в строке объектов и списков — оценка сверху: скобки внутри
    строковых значений тоже в счёт (большой текст едет дескриптором, а не строкой)."""
    return line.count(b"{") + line.count(b"[")


def weight(line: bytes) -> int:
    """Оценка сверху памяти, которую строка займёт после разбора: её байты и
    цена каждого значения — 96 на объект или список, 40 на элемент, 72 на
    пару «ключ — значение», 28 на кавычку (две на строку). По ней, а не по
    длине, соединение считает необработанное: короткие значения весят в
    памяти в десятки раз больше, чем на проводе. Коэффициенты подобраны
    измерением так, чтобы оценка не была ниже факта ни для одной формы
    (пустые объекты, вложенные списки, короткие строки, числа, ключи)."""
    return (len(line) + 96 * containers(line) + 40 * line.count(b",")
            + 72 * line.count(b":") + 28 * line.count(b'"'))


def _fits(line: bytes) -> None:
    if len(line) + 1 > MAX_LINE:
        raise ApiError("limit", {"why": "line", "max": MAX_LINE})
    if containers(line) > MAX_CONTAINERS:
        raise ApiError("limit", {"why": "containers", "max": MAX_CONTAINERS})


def dump(wire: Any) -> bytes:
    """Одна строка провода; длиннее потолка или с числом объектов и списков
    сверх потолка — отказ `limit` у отправителя."""
    try:
        line = json.dumps(wire, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise ApiError("internal", {"why": "not_json"}) from None
    _fits(line)
    return line + b"\n"


def valid_method(name: str) -> bool:
    """Имя операции, которое пропустит кадр."""
    return _METHOD.fullmatch(name) is not None


def _one(wire: object) -> Message:
    try:
        return _message(wire)
    except ApiError as e:
        # запрос с читаемым номером получает отказ под своим номером, а не «неизвестно кому»
        if type(wire) is dict and "method" in wire and _is_int(wire.get("id")) and 0 <= wire["id"] <= MAX_ID:
            e.ident = wire["id"]
        raise


def _message(wire: object) -> Message:
    if type(wire) is not dict:
        raise ApiError("frame", {"why": "message"})
    if wire.get("jsonrpc") != "2.0":
        raise ApiError("frame", {"why": "jsonrpc"})
    ident = wire.get("id")
    if ident is not None and (not _is_int(ident) or not 0 <= ident <= MAX_ID):
        raise ApiError("frame", {"why": "id"})
    if "method" in wire:
        extra = set(wire) - {"jsonrpc", "id", "method", "params"}
        if extra:
            raise ApiError("frame", {"why": "request_extra", "key": clip(sorted(extra, key=str)[0])})
        method = wire["method"]
        if type(method) is not str or _METHOD.fullmatch(method) is None:
            raise ApiError("frame", {"why": "method"})
        params = wire.get("params", {})
        if type(params) is not dict:
            raise ApiError("frame", {"why": "params"})
        body = {k: v for k, v in params.items() if k != META}
        return Request(method, body, Meta.from_wire(params.get(META)), ident)
    has_result, has_error = "result" in wire, "error" in wire
    if has_result == has_error:
        raise ApiError("frame", {"why": "result_xor_error"})
    extra = set(wire) - {"jsonrpc", "id", "result", "error", META}
    if extra:
        raise ApiError("frame", {"why": "response_extra", "key": clip(sorted(extra, key=str)[0])})
    if has_error:
        err = wire["error"]
        if type(err) is not dict or META in wire:
            raise ApiError("frame", {"why": "error"})
        return Response(ident, error=ApiError.from_wire(err.get("code"), err.get("message"), err.get("data")))
    if ident is None:
        raise ApiError("frame", {"why": "response_id"})
    return Response(ident, result=wire["result"], fds=Meta.from_wire(wire.get(META)).fds)


def parse(line: bytes) -> "Message | list[Message | Broken]":
    """Строка провода → сообщение или пачка. Не JSON — `parse`, не кадр — `frame`.
    Потолки строки проверяются до разбора: память под негодное не выделяется."""
    _fits(line)
    try:
        wire = json.loads(line)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ApiError("parse") from None
    if type(wire) is list:
        if not 0 < len(wire) <= MAX_BATCH:
            raise ApiError("frame", {"why": "batch_size", "max": MAX_BATCH})
        return [_item(item) for item in wire]
    return _one(wire)


def _item(wire: object) -> "Message | Broken":
    """Элемент пачки: негодный не роняет разбор остальных — он остаётся
    отказом под своим номером (если номер читается)."""
    try:
        return _one(wire)
    except ApiError as e:
        return Broken(e.ident, e)
