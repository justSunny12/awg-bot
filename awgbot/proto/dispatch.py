"""dispatch.py — диспетчер: имя `модуль.метод` → метод `Api` модуля.

Один у core и у агента. По порядку: привет, класс клиента, актор, права,
разбор аргументов по сигнатуре, идемпотентность действия, вызов, кодирование
ответа. Наружу выходит только `ApiError`; всё прочее — `internal` с записью в
журнал исполнителя.

Метод `Api` объявляет вид декоратором: `@read` — чтение, `@act` — действие
(меняет состояние: несёт ключ идемпотентности и попадает в журнал действий).
Публичный метод без декоратора — ошибка регистрации.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Final, Literal, Mapping, Protocol, Sequence, TypeVar

from awgbot.common import log as reqlog
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Request, Response
from awgbot.proto.hello import Greeter, Welcome
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import SHAPES, Actor

log = logging.getLogger("awgbot.proto")

OpKind = Literal["read", "act"]
F = TypeVar("F", bound=Callable[..., Any])
_KIND_ATTR: Final = "__op_kind__"


def read(fn: F) -> F:
    """Операция-чтение: состояния не меняет."""
    setattr(fn, _KIND_ATTR, "read")
    return fn


def act(fn: F) -> F:
    """Операция-действие: меняет состояние."""
    setattr(fn, _KIND_ATTR, "act")
    return fn


class Session:
    """Соединение глазами исполнителя. Класс клиента задаёт транспорт (по
    сокету и правам подключившегося), а не сам клиент."""

    def __init__(self, client: str) -> None:
        self.client: Final[str] = client
        self.part: str = ""               # что клиент назвал в привете
        self.role: str = ""
        self.adapter: str = ""
        self.greeted: bool = False


@dataclass(frozen=True)
class Call:
    """Текущий вызов — для метода, которому нужен актор или идентификатор запроса."""
    session: Session
    op: str
    actor: str | None
    rid: str
    idem: str | None


_call: contextvars.ContextVar[Call | None] = contextvars.ContextVar("awgbot_call", default=None)


def current_call() -> Call:
    """Вызов, внутри которого исполняется метод `Api`."""
    found = _call.get()
    if found is None:
        raise RuntimeError("вне вызова диспетчера")
    return found


@dataclass(frozen=True)
class Op:
    name: str
    fn: Callable[..., Any]
    codec: MethodCodec
    kind: OpKind
    clients: frozenset[str] | None        # None — все классы этого исполнителя


@dataclass(frozen=True)
class Outcome:
    """Исход действия под ключом идемпотентности: ответ провода или отказ."""
    result: Any = None
    error: ApiError | None = None


class IdemStore(Protocol):
    def begin(self, key: str, print_: str) -> Outcome | None:
        """Занять ключ. Исход прежнего такого же запроса — вернуть; тот же ключ у
        другого запроса — `conflict`; запрос ещё исполняется — `busy`."""
    def finish(self, key: str, outcome: Outcome) -> None: ...
    def drop(self, key: str) -> None: ...


class MemoryIdem:
    """Исходы последних ключей в памяти процесса. Агент на этапе модулей
    заменяет его таблицей: исход должен пережить перезапуск."""

    def __init__(self, *, ttl: float = 24 * 3600.0, limit: int = 4096) -> None:
        self._ttl, self._limit = ttl, limit
        self._lock = threading.Lock()
        self._items: dict[str, tuple[str, Outcome | None, float]] = {}

    def begin(self, key: str, print_: str) -> Outcome | None:
        now = time.monotonic()
        with self._lock:
            found = self._items.get(key)
            if found is not None and now - found[2] <= self._ttl:
                if found[0] != print_:
                    raise ApiError("conflict", {"why": "ключ идемпотентности занят другим запросом"})
                if found[1] is None:
                    raise ApiError("busy", {"retry": True})
                return found[1]
            if len(self._items) >= self._limit:
                for old in sorted(self._items, key=lambda k: self._items[k][2])[: self._limit // 4]:
                    del self._items[old]
            self._items[key] = (print_, None, now)
            return None

    def finish(self, key: str, outcome: Outcome) -> None:
        with self._lock:
            found = self._items.get(key)
            if found is not None:
                self._items[key] = (found[0], outcome, found[2])

    def drop(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)


Authorize = Callable[[Session, str | None, Op], None]
OnAct = Callable[[Call, Mapping[str, Any], Outcome], None]
# Под ключом хранится только исход исполненного действия: успех и предметный
# отказ `failed`. Любой другой отказ метода (занято, устарело, нет соседа,
# потолок, сбой) значит «не исполнено» — повтор с тем же ключом идёт заново.
_KEPT_ERRORS: Final = frozenset({"failed"})


class Dispatcher:
    def __init__(self, *, classes: frozenset[str], greeter: Greeter | None = None,
                 actor_rules: Mapping[str, tuple[str, ...]] | None = None,
                 authorize: Authorize | None = None, idem: IdemStore | None = None,
                 on_act: OnAct | None = None,
                 read_scope: Callable[[], ContextManager[None]] | None = None) -> None:
        """`classes` — классы клиентов этого исполнителя. `actor_rules` — кто
        какого актора вправе назвать (`{"bot": ("telegram:",), "cli": ("cli:root",)}`);
        `None` — акторов нет вовсе (core). `authorize` — права актора на операцию.
        `read_scope` — одна читающая транзакция на пачку чтений."""
        self._classes: Final = classes
        self._greeter: Final = greeter
        self._actor_rules: Final = actor_rules
        self._authorize: Final = authorize
        self._idem: Final[IdemStore] = idem if idem is not None else MemoryIdem()
        self._on_act: Final = on_act
        self._read_scope: Final = read_scope
        self._ops: dict[str, Op] = {}

    # ── регистрация ──────────────────────────────────────────────────────────
    def add(self, module: str, api: object, *, clients: Mapping[str, frozenset[str]] | None = None) -> None:
        """Все операции объекта `Api` модуля под именами `модуль.метод`.
        `clients` — классы клиентов по операциям (из реестра владения)."""
        grants = dict(clients or {})
        found = 0
        for name in sorted(dir(type(api))):
            if name.startswith("_"):
                continue
            fn = getattr(api, name)
            if not callable(fn):
                continue
            kind = getattr(fn, _KIND_ATTR, None)
            op_name = f"{module}.{name}"
            if kind not in ("read", "act"):
                raise TypeError(f"{op_name}: у операции нет вида — @read или @act")
            if op_name in self._ops:
                raise TypeError(f"{op_name}: операция уже есть")
            allowed = grants.pop(op_name, None)
            if allowed is not None and not allowed <= self._classes:
                raise TypeError(f"{op_name}: неизвестный класс клиента {sorted(allowed - self._classes)}")
            self._ops[op_name] = Op(op_name, fn, MethodCodec(fn, owner=module), kind, allowed)
            found += 1
        if grants:
            raise TypeError(f"{module}: классы заданы несуществующим операциям {sorted(grants)}")
        if not found:
            raise TypeError(f"{module}: у Api нет операций")

    @property
    def ops(self) -> Mapping[str, Op]:
        return self._ops

    # ── вызов ────────────────────────────────────────────────────────────────
    def handle(self, session: Session, req: Request, fds: Sequence[int] = ()) -> tuple[Response | None, list[int]]:
        """Запрос → ответ и дескрипторы к нему. Извещению (без номера) ответа нет.
        Приложенные к запросу дескрипторы переходят методу; не дошло до метода —
        диспетчер закрывает их сам."""
        rid = req.meta.rid or reqlog.origin(session.part or session.client, req.id or 0)
        handed = [False]
        with reqlog.request(rid):
            try:
                result, out_fds = self._call(session, req, fds, rid, handed)
            except ApiError as e:
                if e.name == "internal":
                    log.error("%s: внутренний отказ %r", req.method, e.data)
                return (None if req.id is None else Response(req.id, error=e)), []
            except Exception:                                    # noqa: BLE001 — граница провода
                log.exception("%s: сбой исполнителя", req.method)
                err = ApiError("internal", {"rid": rid})
                return (None if req.id is None else Response(req.id, error=err)), []
            finally:
                if not handed[0]:
                    close_all(fds)
            if req.id is None:
                return None, []
            return Response(req.id, result=result, fds=len(out_fds)), out_fds

    def handle_batch(self, session: Session, reqs: Sequence[Request]) -> list[Response]:
        """Пачка: одни чтения — в одной читающей транзакции; с действием — по
        запросу. Дескрипторов в пачке нет."""
        for r in reqs:
            if r.meta.fds:
                return [Response(q.id, error=ApiError("frame", {"why": "дескрипторы в пачке"}))
                        for q in reqs if q.id is not None]
        all_reads = all((op := self._ops.get(r.method)) is not None and op.kind == "read" for r in reqs)
        scope: ContextManager[None] = (self._read_scope() if all_reads and self._read_scope is not None
                                       else contextlib.nullcontext())
        out: list[Response] = []
        with scope:
            for r in reqs:
                resp, _ = self.handle(session, r)
                if resp is not None:
                    out.append(resp)
        return out

    def _call(self, session: Session, req: Request, fds: Sequence[int], rid: str,
              handed: list[bool]) -> tuple[Any, list[int]]:
        if req.method == "hello":
            return self._hello(session, req), []
        if self._greeter is not None and not session.greeted:
            raise ApiError("denied", {"why": "hello"})
        op = self._ops.get(req.method)
        if op is None:
            raise ApiError("unknown_op", {"op": req.method})
        allowed = op.clients if op.clients is not None else self._classes
        if session.client not in allowed:
            raise ApiError("denied", {"why": "class", "op": op.name})
        actor = self._actor(session, req)
        if self._authorize is not None:
            self._authorize(session, actor, op)
        if len(fds) != req.meta.fds:
            raise ApiError("frame", {"why": "число дескрипторов"})
        kwargs = op.codec.decode_params(req.params)
        if len(fds) != len(op.codec.fd_params):
            raise ApiError("invalid", {"path": "$", "why": "число дескрипторов не по сигнатуре"})
        used: set[int] = set()
        for name in op.codec.fd_params:
            index = kwargs[name]
            if index >= len(fds) or index in used:
                raise ApiError("invalid", {"path": f"$.{name}", "why": "нет такого дескриптора"})
            used.add(index)
            kwargs[name] = fds[index]
        call = Call(session, op.name, actor, rid, req.meta.idem)
        key = self._idem_key(session, actor, req) if op.kind == "act" and req.meta.idem else None
        if key is not None:
            kept = self._idem.begin(key, _print(req))
            if kept is not None:
                if kept.error is not None:
                    raise kept.error
                return kept.result, []
        started = time.monotonic()
        token = _call.set(call)
        try:
            handed[0] = True                                     # дальше дескрипторами владеет метод
            value = op.fn(**kwargs)
            out_fds = [value] if op.codec.fd_result else []
            wire = op.codec.encode_result(0 if op.codec.fd_result else value)
            outcome = Outcome(result=wire)
        except ApiError as e:
            outcome = Outcome(error=e)
            out_fds = []
        except BaseException:
            if key is not None:
                self._idem.drop(key)
            raise
        finally:
            _call.reset(token)
        if key is not None:
            if outcome.error is not None and outcome.error.name not in _KEPT_ERRORS or out_fds:
                self._idem.drop(key)                             # дескриптор второй раз не отдать — исход не храним
            else:
                self._idem.finish(key, outcome)
        if op.kind == "act":
            took = int((time.monotonic() - started) * 1000)
            log.info("%s %s: %s, %d мс", op.name, actor or session.client,
                     outcome.error.name if outcome.error is not None else "ok", took)
            if self._on_act is not None:
                self._on_act(call, kwargs, outcome)
        if outcome.error is not None:
            raise outcome.error
        return outcome.result, out_fds

    def _hello(self, session: Session, req: Request) -> Any:
        if self._greeter is None:
            raise ApiError("unknown_op", {"op": "hello"})
        welcome: Welcome = self._greeter.greet(session, req.params)
        return self._greeter.encode(welcome)

    def _actor(self, session: Session, req: Request) -> str | None:
        actor = req.meta.actor
        if self._actor_rules is None:
            if actor is not None:
                raise ApiError("denied", {"why": "actor"})
            return None
        if actor is None or not SHAPES[Actor](actor):
            raise ApiError("denied", {"why": "actor"})
        prefixes = self._actor_rules.get(session.client, ())
        if not any(actor == p or (p.endswith(":") and actor.startswith(p)) for p in prefixes):
            raise ApiError("denied", {"why": "actor"})
        return actor

    @staticmethod
    def _idem_key(session: Session, actor: str | None, req: Request) -> str:
        return f"{session.client}|{actor or ''}|{req.meta.idem}"


def _print(req: Request) -> str:
    body = json.dumps([req.method, req.params], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
