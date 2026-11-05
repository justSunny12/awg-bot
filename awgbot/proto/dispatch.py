"""dispatch.py — диспетчер: имя `модуль.метод` → метод `Api` модуля.

Один у core и у агента. По порядку: привет, операция и класс клиента, актор,
права, разбор аргументов по сигнатуре, идемпотентность действия, вызов,
кодирование ответа. Наружу выходит только `ApiError`; всё прочее — `internal`
с записью в журнал исполнителя.

Метод `Api` объявляет вид декоратором: `@read` — чтение, `@act` — действие
(меняет состояние: несёт ключ идемпотентности и попадает в журнал действий).
Публичный метод без декоратора — ошибка регистрации.

Правило для авторов `Api`: под ключом идемпотентности хранится исход
исполненного действия — успех и предметный отказ `failed`. Любой другой отказ
значит «не исполнено», и повтор с тем же ключом исполнит метод заново. Метод,
который уже изменил состояние, отвечает успехом или `failed`, а не `busy`,
`unavailable` или `stale`.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import inspect
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Final, Literal, Mapping, Protocol, Sequence, TypeVar

from awgbot.common import log as reqlog
from awgbot.proto import frame
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Request, Response
from awgbot.proto.hello import Greeter
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import SHAPES, Actor

log = logging.getLogger("awgbot.proto")

OpKind = Literal["read", "act"]
F = TypeVar("F", bound=Callable[..., Any])
_KIND_ATTR: Final = "__op_kind__"
_RID_LINKS: Final = 6          # сколько звеньев чужой цепочки запроса остаётся в журнале


def read(fn: F) -> F:
    """Операция-чтение: состояния не меняет."""
    setattr(fn, _KIND_ATTR, "read")
    return fn


def act(fn: F) -> F:
    """Операция-действие: меняет состояние."""
    setattr(fn, _KIND_ATTR, "act")
    return fn


def ops_of(api: type, module: str) -> dict[str, Callable[..., Any]]:
    """Операции класса `Api`: публичные функции с видом. Один перечень для
    диспетчера и для заглушки клиента."""
    found: dict[str, Callable[..., Any]] = {}
    for name, fn in inspect.getmembers(api, inspect.isfunction):
        if name.startswith("_"):
            continue
        if getattr(fn, _KIND_ATTR, None) not in ("read", "act"):
            raise TypeError(f"{module}.{name}: у операции нет вида — @read или @act")
        if not frame.valid_method(f"{module}.{name}"):
            raise TypeError(f"{module}.{name}: такое имя кадр не пропустит")
        found[name] = fn
    if not found:
        raise TypeError(f"{module}: у Api нет операций")
    return found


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
    clients: frozenset[str]


@dataclass(frozen=True)
class Outcome:
    """Исход действия под ключом идемпотентности: ответ провода или отказ
    (код и данные — без исключения и его стека)."""
    result: Any = None
    error: tuple[str, dict[str, object]] | None = None

    def unwrap(self) -> Any:
        if self.error is not None:
            raise ApiError(self.error[0], self.error[1])
        return self.result


class IdemStore(Protocol):
    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        """Занять ключ в области класса клиента. Исход прежнего такого же
        запроса — вернуть; тот же ключ у другого запроса — `conflict`; запрос
        ещё исполняется или области некуда расти — `busy`."""
    def finish(self, scope: str, key: str, outcome: Outcome) -> None: ...
    def drop(self, scope: str, key: str) -> None: ...


class MemoryIdem:
    """Исходы последних ключей в памяти процесса, отдельно на класс клиента:
    один класс не вытесняет исходы другого. Агент на этапе модулей заменяет
    его таблицей: исход должен пережить перезапуск."""

    def __init__(self, *, ttl: float = 24 * 3600.0, limit: int = 1024) -> None:
        self._ttl, self._limit = ttl, limit
        self._lock = threading.Lock()
        self._scopes: dict[str, dict[str, tuple[str, Outcome | None, float]]] = {}

    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        now = time.monotonic()
        with self._lock:
            items = self._scopes.setdefault(scope, {})
            found = items.get(key)
            if found is not None and (found[1] is None or now - found[2] <= self._ttl):
                if found[0] != print_:
                    raise ApiError("conflict", {"why": "ключ идемпотентности занят другим запросом"})
                if found[1] is None:
                    raise ApiError("busy", {"retry": True})
                return found[1]
            if len(items) >= self._limit:
                self._evict(items, now)
            items[key] = (print_, None, now)
            return None

    def _evict(self, items: dict[str, tuple[str, Outcome | None, float]], now: float) -> None:
        """Освободить место: просроченные, затем старейшая четверть завершённых.
        Исполняющиеся не вытесняются никогда."""
        done = sorted((k for k, v in items.items() if v[1] is not None), key=lambda k: items[k][2])
        stale = [k for k in done if now - items[k][2] > self._ttl]
        for k in stale or done[: max(1, self._limit // 4)]:
            del items[k]
        if len(items) >= self._limit:
            raise ApiError("busy", {"retry": True, "why": "слишком много действий в работе"})

    def finish(self, scope: str, key: str, outcome: Outcome) -> None:
        with self._lock:
            items = self._scopes.get(scope, {})
            found = items.get(key)
            if found is not None:
                items[key] = (found[0], outcome, found[2])

    def drop(self, scope: str, key: str) -> None:
        with self._lock:
            self._scopes.get(scope, {}).pop(key, None)


Authorize = Callable[[Session, str | None, Op], None]
OnAct = Callable[[Call, Mapping[str, Any], Outcome], None]


class Dispatcher:
    def __init__(self, *, classes: frozenset[str], primary: frozenset[str], greeter: Greeter | None = None,
                 actor_rules: Mapping[str, tuple[str, ...]] | None = None,
                 authorize: Authorize | None = None, idem: IdemStore | None = None,
                 on_act: OnAct | None = None,
                 read_scope: Callable[[], ContextManager[None]] | None = None) -> None:
        """`classes` — классы клиентов исполнителя; `primary` — те из них, кому
        открыта операция без записи в реестре (остальным — только названное
        явно). `actor_rules` — кто какого актора вправе назвать
        (`{"bot": ("telegram:",), "cli": ("cli:root",)}`); `None` — акторов нет
        вовсе (core). `authorize` — права актора на операцию. `read_scope` —
        одна читающая транзакция на пачку чтений. `greeter=None` — только для
        исполнителя без соединений (вызов в процессе в тестах)."""
        if not primary <= classes:
            raise TypeError(f"основные классы {sorted(primary - classes)} не из классов исполнителя")
        self._classes: Final = classes
        self._primary: Final = primary
        self._greeter: Final = greeter
        self._actor_rules: Final = actor_rules
        self._authorize: Final = authorize
        self._idem: Final[IdemStore] = idem if idem is not None else MemoryIdem()
        self._on_act: Final = on_act
        self._read_scope: Final = read_scope
        self._ops: dict[str, Op] = {}

    @property
    def greeter(self) -> Greeter | None:
        return self._greeter

    # ── регистрация ──────────────────────────────────────────────────────────
    def add(self, module: str, api: object, *, clients: Mapping[str, frozenset[str]] | None = None) -> None:
        """Все операции объекта `Api` модуля под именами `модуль.метод`.
        `clients` — классы клиентов по операциям (из реестра владения);
        операция без записи открыта только основным классам."""
        grants = dict(clients or {})
        for name, fn in ops_of(type(api), module).items():
            op_name = f"{module}.{name}"
            if op_name in self._ops:
                raise TypeError(f"{op_name}: операция уже есть")
            allowed = grants.pop(op_name, self._primary)
            if not allowed <= self._classes:
                raise TypeError(f"{op_name}: у исполнителя нет класса {sorted(allowed - self._classes)}")
            self._ops[op_name] = Op(op_name, getattr(api, name), MethodCodec(fn, owner=module),
                                    getattr(fn, _KIND_ATTR), allowed)
        if grants:
            raise TypeError(f"{module}: классы заданы несуществующим операциям {sorted(grants)}")

    @property
    def ops(self) -> Mapping[str, Op]:
        return self._ops

    # ── вызов ────────────────────────────────────────────────────────────────
    def handle(self, session: Session, req: Request, fds: Sequence[int] = ()) -> tuple[Response | None, list[int]]:
        """Запрос → ответ и дескрипторы к нему. Извещению (без номера) ответа
        нет. Приложенные к запросу дескрипторы переходят методу; не дошло до
        метода — диспетчер закрывает их сам; дескриптор-ответ, который некому
        отдать, — тоже."""
        rid = self._rid(session, req)
        handed = [False]
        out_fds: list[int] = []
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
                close_all(out_fds)                               # извещению дескриптор отдать некому
                return None, []
            return Response(req.id, result=result, fds=len(out_fds)), out_fds

    def handle_batch(self, session: Session, reqs: Sequence[Request]) -> list[Response]:
        """Пачка: одни чтения — в одной читающей транзакции; с действием — по
        запросу. Дескрипторов и привета в пачке нет."""
        def refuse(error: ApiError) -> list[Response]:
            return [Response(q.id, error=ApiError(error.name, error.data)) for q in reqs if q.id is not None]

        if any(r.meta.fds for r in reqs):
            return refuse(ApiError("frame", {"why": "дескрипторы в пачке"}))
        if any(r.method == "hello" for r in reqs):
            return refuse(ApiError("frame", {"why": "привет в пачке"}))
        all_reads = all((op := self._ops.get(r.method)) is not None and op.kind == "read" for r in reqs)
        out: list[Response] = []
        with contextlib.ExitStack() as stack:
            if all_reads and self._read_scope is not None:
                try:
                    stack.enter_context(self._read_scope())
                except Exception:                                # noqa: BLE001 — база занята, сбой транзакции
                    log.exception("пачка чтений: читающая транзакция не открылась")
                    return refuse(ApiError("busy", {"retry": True}))
            for r in reqs:
                resp, _ = self.handle(session, r)
                if resp is not None:
                    out.append(resp)
            try:
                stack.close()
            except Exception:                                    # noqa: BLE001 — ответы уже собраны
                log.exception("пачка чтений: читающая транзакция не закрылась")
        return out

    def _rid(self, session: Session, req: Request) -> str:
        """Идентификатор запроса для журнала. Букву звена ставит исполнитель по
        сессии, а не клиент; от цепочки клиента остаётся короткий хвост."""
        letter = reqlog.LETTERS.get(session.part or session.client, "?")
        if not req.meta.rid:
            return f"{letter}{req.id or 0}"
        links = req.meta.rid.split(">")[-_RID_LINKS:]
        links[-1] = letter + links[-1][1:]
        return ">".join(links)

    def _call(self, session: Session, req: Request, fds: Sequence[int], rid: str,
              handed: list[bool]) -> tuple[Any, list[int]]:
        if req.method == "hello":
            return self._hello(session, req), []
        if self._greeter is not None and not session.greeted:
            raise ApiError("denied", {"why": "hello"})
        op = self._ops.get(req.method)
        if op is None or session.client not in op.clients:
            if op is not None:                                   # чужому классу операции нет — так же, как несуществующей
                log.warning("%s: класс %s к операции не допущен", op.name, session.client)
            raise ApiError("unknown_op", {"op": req.method})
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
        key = f"{actor or ''}|{req.meta.idem}" if op.kind == "act" and req.meta.idem else None
        if key is not None:
            kept = self._idem.begin(session.client, key, _print(req))
            if kept is not None:
                return kept.unwrap(), []
        started = time.monotonic()
        out_fds: list[int] = []
        keep = False
        token = _call.set(call)
        try:
            handed[0] = True                                     # дальше дескрипторами владеет метод
            value = op.fn(**kwargs)
        except RemoteError as e:                                 # отказ соседа, который метод не разобрал сам
            outcome = Outcome(error=("unavailable", {"via": e.via, "code": e.name}))
        except ApiError as e:
            outcome = Outcome(error=(e.name, dict(e.data)))
            keep = e.name == "failed"
        except BaseException:
            if key is not None:
                self._idem.drop(session.client, key)
            raise
        else:
            try:
                outcome = Outcome(result=op.codec.encode_result(0 if op.codec.fd_result else value))
                out_fds = [value] if op.codec.fd_result else []
                keep = not out_fds                               # дескриптор второй раз не отдать — исход не храним
            except ApiError as e:
                # действие исполнено, а ответ не описывается его же сигнатурой: это ошибка исполнителя,
                # и повтор не должен исполнить действие второй раз
                log.error("%s: ответ не по сигнатуре: %r", op.name, e.data)
                if op.codec.fd_result and isinstance(value, int) and not isinstance(value, bool):
                    close_all([value])
                outcome = Outcome(error=("internal", {"why": "ответ не по сигнатуре", "rid": rid}))
                keep = True
        finally:
            _call.reset(token)
        if key is not None:
            if keep:
                self._idem.finish(session.client, key, outcome)
            else:
                self._idem.drop(session.client, key)
        if op.kind == "act":
            took = int((time.monotonic() - started) * 1000)
            log.info("%s %s: %s, %d мс", op.name, actor or session.client,
                     outcome.error[0] if outcome.error is not None else "ok", took)
            if self._on_act is not None:
                try:
                    self._on_act(call, kwargs, outcome)
                except Exception:                                # noqa: BLE001 — действие уже исполнено
                    log.exception("%s: запись о действии не сделана", op.name)
        if outcome.error is not None:
            close_all(out_fds)
            outcome.unwrap()
        return outcome.result, out_fds

    def _hello(self, session: Session, req: Request) -> Any:
        if self._greeter is None:
            raise ApiError("unknown_op", {"op": "hello"})
        if req.id is None:
            raise ApiError("frame", {"why": "привет — запросом"})
        return self._greeter.encode(self._greeter.greet(session, req.params))

    def _actor(self, session: Session, req: Request) -> str | None:
        actor = req.meta.actor
        if self._actor_rules is None:
            if actor is not None:
                raise ApiError("denied", {"why": "actor"})
            return None
        if actor is None or not SHAPES[Actor](actor) or actor.startswith("system:"):
            raise ApiError("denied", {"why": "actor"})           # system:* — только внутри процесса, не с провода
        prefixes = self._actor_rules.get(session.client, ())
        if not any(actor == p or (p.endswith(":") and actor.startswith(p)) for p in prefixes):
            raise ApiError("denied", {"why": "actor"})
        return actor


def _print(req: Request) -> str:
    body = json.dumps([req.method, req.params], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
