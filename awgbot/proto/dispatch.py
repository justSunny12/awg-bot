"""dispatch.py — диспетчер: имя `модуль.метод` → метод `Api` модуля.

Один у службы хоста и у агента. По порядку: привет, операция и класс клиента, актор, права (`authorize` — до
разбора аргументов, `authorize_args` — после), разбор аргументов по сигнатуре, идемпотентность действия, вызов,
кодирование ответа. Наружу выходит только `ApiError`; исключение исполнителя, которое узнал хук `refuse`, уходит
клиенту его отказом (у агента: `WriteHeld` → отказ порта `Writes.held()`, `HostRefused` → `unavailable{via:
core, …}`); прочее — `internal` с записью в журнал исполнителя.

Метод `Api` объявляет вид декоратором: `@read` — чтение, `@act` — действие (меняет состояние, несёт ключ
идемпотентности; хук `on_act` зовётся, когда об исходе нужна строка журнала действий — `ops.journaled`).
Публичный метод без декоратора — ошибка регистрации.

Правило для авторов `Api`: под ключом идемпотентности хранится исход
исполненного действия — успех и предметный отказ `failed`. Любой другой отказ
значит «не исполнено», и повтор с тем же ключом исполнит метод заново. Метод,
который уже изменил состояние, отвечает успехом или `failed`, а не `busy`,
`unavailable` или `stale`. Исключение — действие с ответом-дескриптором:
дескриптор второй раз не отдать, поэтому его исход не хранится и повтор
исполнит действие заново; такое действие обязано быть повторяемым само.
Ответ-секрет (`@act(secret=True)` либо ответ с `WgPriv`/`Hidden()` в типе) под
ключом не хранится: повтор получает `failed{why: shown_once}`.

Декоратор называет и класс времени операции (`read` — 5 с, `apply` — 60 с,
`script` — 120 с, `wait` — 30 с): столько ждёт ответа заглушка клиента, если
вызывающий не назвал свой потолок. Исполнитель начатое не прерывает, но о
превышении своего класса пишет в журнал.

Запрос с адресатом (`Meta.to` — слот шлюза) исполнитель не исполняет: после привета и проверки актора его (и пачку
целиком) получает крюк `forward` (у сервера — `agent/serve.py`). Крюка нет, адресаты в пачке разные, запрос с
адресатом — извещение или с дескрипторами — отказ `frame{why: to}`: ни местного исполнения, ни догадки, кому.

Ключей API нет: у `Session` нет актора ключа, привет ключа не принимает; актора
называет запрос, а вправе ли класс его назвать — правило `actor_rules`.
"""
from __future__ import annotations

import contextlib
import contextvars
import itertools
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError, RemoteError, clip
from awgbot.proto.frame import Request, Response
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import OpKind, journal_of, journaled, kind_of, ops_of, same_signature, secret_of, time_ms
from awgbot.proto.idem import IdemStore, MemoryIdem, Outcome, fingerprint
from awgbot.proto.transport.fds import close_all, is_open
from awgbot.proto.types import SHAPES, Actor

log = logging.getLogger("awgbot.proto")

_RID_LINKS: Final = 6          # сколько звеньев цепочки запроса остаётся в журнале


class Session:
    """Соединение глазами исполнителя. Класс клиента задаёт транспорт (по
    сокету и правам подключившегося), а не сам клиент."""

    def __init__(self, client: str) -> None:
        self.client: Final[str] = client
        self.part: str = ""               # что клиент назвал в привете
        self.role: str = ""
        self.adapter: str = ""
        self.greeted: bool = False
        self.lock: Final = threading.Lock()         # привет — один, даже если пришли два разом
        self.counter: Final = itertools.count(1)    # номера извещений в журнале
        self._noted: dict[str, int] = {}

    def note(self, kind: str) -> bool:
        """Событие, которое вызывает сам клиент (отказ, превышение): счётчик на
        соединение — итогом при закрытии; в журнал такие события идут редкой
        строкой на вид. Возвращает, первое ли оно на соединении."""
        with self.lock:
            self._noted[kind] = self._noted.get(kind, 0) + 1
            return self._noted[kind] == 1

    def noted(self) -> dict[str, int]:
        with self.lock:
            return dict(self._noted)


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
    """Зарегистрированная операция: имя, исполнитель, разбор, вид, классы клиентов, потолок класса времени."""
    name: str
    fn: Callable[..., Any]
    codec: MethodCodec
    kind: OpKind
    clients: frozenset[str]
    limit_ms: int                         # потолок по классу времени операции
    secret: bool = False                  # ответ — секрет на один показ: под ключом не хранится
    journal: bool = True                  # исход действия — строкой журнала действий (`ops.journal_of`)


SHOWN_ONCE: Final = "shown_once"          # причина `failed`: секрет действия уже показан — повтор его не отдаёт

Authorize = Callable[[Session, str | None, Op], None]
AuthorizeArgs = Callable[[Session, str | None, Op, Mapping[str, Any]], None]
OnAct = Callable[[Call, Mapping[str, Any], Outcome], None]
# исключение исполнителя → отказ клиенту; `None` — хук его не знает (тогда `internal`)
Refuse = Callable[[BaseException], "ApiError | None"]
# (сессия, актор, запросы одного адресата с номерами, идентификатор журнала) → ответы; `ApiError` — отказ всем
Forward = Callable[[Session, "str | None", Sequence[Request], str], list[Response]]


class Dispatcher:
    def __init__(self, *, classes: frozenset[str], primary: frozenset[str], greeter: Greeter | None = None,
                 actor_rules: Mapping[str, tuple[str, ...]] | None = None,
                 authorize: Authorize | None = None, authorize_args: AuthorizeArgs | None = None,
                 idem: IdemStore | None = None,
                 on_act: OnAct | None = None,
                 read_scope: Callable[[], ContextManager[None]] | None = None,
                 refuse: Refuse | None = None, forward: Forward | None = None) -> None:
        """`classes` — классы клиентов исполнителя; `primary` — те из них, кому
        открыта операция без записи в реестре (остальным — только названное
        явно). `actor_rules` — кто какого актора вправе назвать
        (`{"bot": ("telegram:",), "cli": ("cli:root",)}`); `None` — акторов нет
        вовсе (core). `authorize` — права актора на операцию: зовётся до разбора
        аргументов, чтобы тот, кому операция закрыта, не узнавал, годятся ли его
        аргументы. `authorize_args` — права на цель операции («свой профиль»,
        «своё устройство»): им нужны аргументы, поэтому после разбора и только
        для тех, кого пропустило первое. `read_scope` —
        одна читающая транзакция на пачку чтений. `refuse` — хук отказов
        исполнителя: исключение метода, которое он узнал, уходит клиенту его
        отказом (`None` — любое такое исключение — `internal`). `forward` — исполнитель запросов с адресатом
        (`None` — адресата у этого исполнителя нет: отказ `frame{why: to}`). `greeter=None` —
        только для исполнителя без соединений (вызов в процессе в тестах)."""
        if not primary <= classes:
            raise TypeError(f"основные классы {sorted(primary - classes)} не из классов исполнителя")
        self._classes: Final = classes
        self._primary: Final = primary
        self._greeter: Final = greeter
        self._actor_rules: Final = actor_rules
        self._authorize: Final = authorize
        self._authorize_args: Final = authorize_args
        self._idem: Final[IdemStore] = idem if idem is not None else MemoryIdem()
        self._on_act: Final = on_act
        self._read_scope: Final = read_scope
        self._refuse: Final = refuse
        self._forward: Final = forward
        self._ops: dict[str, Op] = {}
        self._unsaved: set[tuple[str, str]] = set()      # ключи исполненных действий, чей исход записать не удалось
        self._sparse: Final = reqlog.Sparse(log)

    @property
    def greeter(self) -> Greeter | None:
        return self._greeter

    @property
    def classes(self) -> frozenset[str]:
        return self._classes

    # ── регистрация ──────────────────────────────────────────────────────────
    def add(self, module: str, api: object, impl: object | None = None, *,
            clients: Mapping[str, frozenset[str]] | None = None, only: frozenset[str] | None = None) -> None:
        """Все операции модуля под именами `модуль.метод`. `api` — договор:
        класс `Api` модуля (только сигнатуры), `impl` — объект, который их
        исполняет: те же методы с теми же параметрами и типами, иначе сборка
        отказывает. Одним объектом (`add("items", Items())`) — когда договор и
        исполнение в одном классе. `clients` — классы клиентов по операциям (из
        реестра владения); операция без записи открыта только основным классам.
        `only` — имена методов договора, которые этот исполнитель берёт (роль
        исполняет не весь договор): прочих операций у диспетчера нет вовсе — ни в
        `ops`, ни строкой журнала о чужом классе; имя не из договора — ошибка
        регистрации. `None` — весь договор."""
        if isinstance(api, type):
            if impl is None:
                raise TypeError(f"{module}: договору нужен исполнитель")
            if isinstance(impl, type):
                raise TypeError(f"{module}: исполнитель — объект, а не класс {impl.__name__}")
            contract, target = api, impl
        else:
            if impl is not None:
                raise TypeError(f"{module}: договор — класс Api, исполнитель — объект")
            contract, target = type(api), api
        grants = dict(clients or {})
        found = ops_of(contract, module)
        if only is not None and not only <= set(found):
            raise TypeError(f"{module}: в договоре нет операций {sorted(only - set(found))}")
        for name, fn in found.items():
            if only is not None and name not in only:
                continue
            op_name = f"{module}.{name}"
            if op_name in self._ops:
                raise TypeError(f"{op_name}: операция уже есть")
            bound = getattr(target, name, None)
            if not callable(bound):
                raise TypeError(f"{op_name}: у исполнителя нет такого метода")
            if contract is not type(target):
                same_signature(op_name, fn, getattr(type(target), name, bound))
            allowed = grants.pop(op_name, self._primary)
            if not allowed <= self._classes:
                raise TypeError(f"{op_name}: у исполнителя нет класса {sorted(allowed - self._classes)}")
            codec = MethodCodec(fn, owner=module)
            self._ops[op_name] = Op(op_name, bound, codec, kind_of(fn), allowed, time_ms(fn),
                                    secret_of(fn) or codec.secret_result, journal_of(fn))
        if grants:
            raise TypeError(f"{module}: классы заданы несуществующим операциям {sorted(grants)}")

    @property
    def ops(self) -> Mapping[str, Op]:
        return self._ops

    def _seen(self, session: Session, method: str) -> Op | None:
        """Операция, какой её видит класс сессии: чужому классу её нет — так же,
        как несуществующей, и ни один отказ не выдаёт разницы."""
        op = self._ops.get(method)
        return op if op is not None and session.client in op.clients else None

    def fd_arity(self, session: Session, method: str) -> int:
        """Сколько дескрипторов операция берёт у этого класса; у той, которой для
        него нет, — ноль. Соединение по этому числу закрывает лишние сразу, не
        дожидаясь потока."""
        op = self._seen(session, method)
        return len(op.codec.fd_params) if op is not None else 0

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
            except RemoteError as e:
                # отказ соседа вне метода (права, хранилище ключей): его код и данные клиенту не уходят
                err = ApiError("unavailable", {"via": clip(e.via), "code": e.name})
                return (None if req.id is None else Response(req.id, error=err)), []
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
        запросу. Дескрипторов и привета в пачке нет. Срок у пачки общий —
        наибольший из названных её запросами: что не успело, получает `timeout`
        и не исполняется."""
        def refuse(error: ApiError) -> list[Response]:
            return [Response(q.id, error=error.copy()) for q in reqs if q.id is not None]

        if any(r.meta.fds for r in reqs):
            return refuse(ApiError("frame", {"why": "fd_in_batch"}))
        if any(r.method == "hello" for r in reqs):
            return refuse(ApiError("frame", {"why": "hello_in_batch"}))
        if any(r.meta.to is not None for r in reqs):
            rid = self._rid(session, reqs[0])
            with reqlog.request(rid):
                try:
                    return [r for r in self._addressed(session, reqs, rid) if r.id is not None]
                except ApiError as e:
                    return refuse(e)
                except Exception:                                # noqa: BLE001 — граница провода
                    log.exception("пачка с адресатом: сбой исполнителя")
                    return refuse(ApiError("internal", {"rid": rid}))
        ops = [self._seen(session, r.method) for r in reqs]
        all_reads = all(op is not None and op.kind == "read" for op in ops)
        deadline = time.monotonic() + max(timeouts.call_ms(r.meta.dl) for r in reqs) / 1000
        out: list[Response] = []
        with contextlib.ExitStack() as stack:
            if all_reads and self._read_scope is not None:
                try:
                    stack.enter_context(self._read_scope())
                except Exception:                                # noqa: BLE001 — база занята, сбой транзакции
                    log.exception("пачка чтений: читающая транзакция не открылась")
                    return refuse(ApiError("busy", {"retry": True, "why": "read_scope"}))
            for r, op in zip(reqs, ops):
                if op is not None and (op.codec.fd_result or op.codec.fd_params):
                    resp: Response | None = Response(r.id, error=ApiError("invalid", {"path": "$", "why": "fd_in_batch"}))
                elif time.monotonic() > deadline:
                    resp = Response(r.id, error=ApiError("timeout", {"op": clip(r.method)}))
                else:
                    resp, out_fds = self.handle(session, r)
                    close_all(out_fds)                           # дескриптору в пачке ехать не с чем
                if resp is not None and r.id is not None:
                    out.append(resp)
            try:
                stack.close()
            except Exception:                                    # noqa: BLE001 — ответы уже собраны
                log.exception("пачка чтений: читающая транзакция не закрылась")
        return out

    def _rid(self, session: Session, req: Request) -> str:
        """Идентификатор запроса для журнала. Своё звено исполнитель собирает
        сам — буква по сессии и номер запроса; от цепочки клиента остаются
        только прежние звенья, коротким хвостом."""
        letter = reqlog.LETTERS.get(session.part or session.client, "?")
        number = req.id if req.id is not None else next(session.counter)
        own = f"{letter}{number % 10 ** 12}"
        before = req.meta.rid.split(">")[:-1][-(_RID_LINKS - 1):] if req.meta.rid else []
        return ">".join([*before, own])

    def _call(self, session: Session, req: Request, fds: Sequence[int], rid: str,
              handed: list[bool]) -> tuple[Any, list[int]]:
        if req.method == "hello":
            return self._hello(session, req), []
        if self._greeter is not None and not session.greeted:
            raise ApiError("denied", {"why": "hello"})
        if req.meta.to is not None:
            resp = self._addressed(session, [req], rid)[0]
            if resp.error is not None:
                raise resp.error
            return resp.result, []
        op = self._seen(session, req.method)
        if op is None:
            if req.method in self._ops:                          # чужой класс: в журнал — редкой строкой на класс
                session.note("class")
                self._sparse.say(f"class:{session.client}", logging.WARNING,
                                 "%s: класс %s к операции не допущен", req.method, session.client)
            raise ApiError("unknown_op", {"op": clip(req.method)})
        actor = self._actor(session, req)
        if self._authorize is not None:
            self._authorize(session, actor, op)
        if req.meta.fds != len(op.codec.fd_params):
            raise ApiError("invalid", {"path": "$", "why": "fd_signature"})
        if len(fds) != req.meta.fds:
            raise ApiError("frame", {"why": "fds"})
        kwargs = op.codec.decode_params(req.params)
        if self._authorize_args is not None:
            self._authorize_args(session, actor, op, kwargs)
        used: set[int] = set()
        for name in op.codec.fd_params:
            index = kwargs[name]
            if index >= len(fds) or index in used:
                raise ApiError("invalid", {"path": f"$.{name}", "why": "no_such_fd"})
            used.add(index)
            kwargs[name] = fds[index]
        call = Call(session, op.name, actor, rid, req.meta.idem)
        key = f"{actor or ''}|{req.meta.idem}" if op.kind == "act" and req.meta.idem else None
        if key is not None:
            if (session.client, key) in self._unsaved:
                # действие под этим ключом исполнено, а его исход записать не удалось: второй раз не
                # исполняем, чем кончилось — сказать не можем
                raise ApiError("failed", {"why": "interrupted"})
            kept = self._idem.begin(session.client, key, fingerprint(req, op.codec.secret_types))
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
            outcome = Outcome(error=("unavailable", {"via": clip(e.via), "code": e.name}))
        except ApiError as e:
            outcome = Outcome(error=e.pair())
            keep = e.name == "failed"
        except Exception as e:
            known = self._refused(op.name, e)
            if known is None:
                if key is not None:
                    self._idem.drop(session.client, key)
                raise
            # исключение исполнителя, которое узнал хук, — отказ клиенту по тем же правилам, что `ApiError` метода
            outcome = Outcome(error=known.pair())
            keep = known.name == "failed"
        except BaseException:
            if key is not None:
                self._idem.drop(session.client, key)
            raise
        else:
            try:
                if op.codec.fd_result:
                    if not is_open(value):
                        raise ApiError("invalid", {"path": "$", "why": "fd"})
                    outcome, out_fds = Outcome(result=0), [value]
                else:
                    outcome = Outcome(result=op.codec.encode_result(value))
                keep = not out_fds                               # дескриптор второй раз не отдать — исход не храним
            except ApiError as e:
                # действие исполнено, а ответ не описывается его же сигнатурой: это ошибка исполнителя,
                # и повтор не должен исполнить действие второй раз
                log.error("%s: ответ не по сигнатуре: %r", op.name, e.data)
                outcome = Outcome(error=("internal", {"why": "result_signature", "rid": rid}))
                keep = True
        finally:
            _call.reset(token)
        if key is not None:
            try:
                if keep and op.secret and outcome.error is None:
                    # секрет показан один раз: хранится только факт — повтор его не получит и не исполнит
                    self._idem.finish(session.client, key, Outcome(error=("failed", {"why": "shown_once"})))
                elif keep:
                    self._idem.finish(session.client, key, outcome)
                else:
                    self._idem.drop(session.client, key)
            except Exception:                                    # noqa: BLE001 — действие уже исполнено: ответ и журнал — как есть
                log.exception("%s: исход под ключом не записан", op.name)
                self._unsaved.add((session.client, key))
        took = int((time.monotonic() - started) * 1000)
        if took > op.limit_ms:
            session.note("overrun")
            self._sparse.say(f"overrun:{op.name}", logging.WARNING,
                             "%s: исполнялась %d мс при потолке своего класса %d мс", op.name, took, op.limit_ms)
        if op.kind == "act":
            log.info("%s %s: %s, %d мс", op.name, actor or session.client,
                     outcome.error[0] if outcome.error is not None else "ok", took)
            if self._on_act is not None and journaled(op.journal, None if outcome.error is None else outcome.error[0]):
                try:
                    self._on_act(call, kwargs, outcome)
                except Exception:                                # noqa: BLE001 — действие уже исполнено
                    log.exception("%s: запись о действии не сделана", op.name)
        if outcome.error is not None:
            close_all(out_fds)
            outcome.unwrap()
        return outcome.result, out_fds

    def _addressed(self, session: Session, reqs: Sequence[Request], rid: str) -> list[Response]:
        """Крюку `forward` (шапка файла); ответ — на каждый запрос, под его номером."""
        if self._greeter is not None and not session.greeted:
            raise ApiError("denied", {"why": "hello"})
        # адресату дескрипторы не едут (канал до шлюза — строки), извещению ответ не нужен — некуда и отдавать
        if self._forward is None or any(r.id is None or r.meta.fds for r in reqs) or len({r.meta.to for r in reqs}) > 1:
            raise ApiError("frame", {"why": "to"})
        actors = {self._actor(session, r) for r in reqs}
        if len(actors) != 1:
            raise ApiError("denied", {"why": "actor"})
        got = {r.id: r for r in self._forward(session, actors.pop(), reqs, rid)}
        return [got.get(r.id) or Response(r.id, error=ApiError("internal", {"rid": rid})) for r in reqs]

    def _refused(self, op: str, e: Exception) -> ApiError | None:
        """Отказ хука `refuse` по исключению исполнителя; хука нет, он не узнал или сам упал — `None`."""
        if self._refuse is None:
            return None
        try:
            return self._refuse(e)
        except Exception:                                        # noqa: BLE001 — хук не роняет ответ: будет `internal`
            log.exception("%s: хук отказов исполнителя упал", op)
            return None

    def _hello(self, session: Session, req: Request) -> Any:
        if self._greeter is None:
            raise ApiError("unknown_op", {"op": "hello"})
        if req.id is None:
            raise ApiError("frame", {"why": "hello_not_request"})
        if req.meta.fds:                                         # привет дескрипторов не берёт — как любая такая операция
            raise ApiError("invalid", {"path": "$", "why": "fd_signature"})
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


__all__ = ["Authorize", "AuthorizeArgs", "Call", "Dispatcher", "Forward", "OnAct", "Op", "Refuse", "SHOWN_ONCE", "Session",
           "current_call"]
