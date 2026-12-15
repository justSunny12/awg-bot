"""run.py — один вызов: строка провода агента → сверка актора → диспетчер агента → строка ответа.

Сверка до диспетчера — своя у шлюза, сверх правил операций: актор только человек из чата (поставщик `model.PERSON`; без
актора, цикл интерфейса, терминал — `denied{why: actor}`), и он администратор по перечню участников этого шлюза
(иначе `denied{why: role}` — даже там, где правило операции пускает и не администратора: сервер, который выдумал бы
нажатие пользователя, дальше этого не пройдёт). Операция с дескриптором в аргументах или в ответе — `invalid{why:
fd_signature}` до исполнения: дескриптор по каналу не едет.

Ответ не длиннее `wire.gwchan.calls.RPC_MAX`: длиннее — каждому запросу отказ `limit{why: line}` вместо ответа,
строка не обрезается. Действие такой отказ уже исполнило; повтор тем же ключом получит тот же исход и тот же отказ.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from awgbot.agent.gw.calls.model import ADMIN, PERSON
from awgbot.agent.identity import api as identity_api
from awgbot.agent.wire.gwchan.calls import RPC_MAX
from awgbot.proto import frame
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Broken, Request, Response
from awgbot.proto.transport.fds import close_all

_PREFIX = PERSON + ":"


@dataclass(frozen=True)
class Done:
    """Исход вызова: ответ строкой провода (`None` — ответа нет: одни извещения) и было ли исполнено действие
    (тогда ответ обязан дойти)."""
    text: str | None
    act: bool


def execute(disp: Dispatcher, session: Session, identity: identity_api.Api, line: str) -> Done:
    try:
        got = frame.parse(line.encode("utf-8"))
    except ApiError as e:
        return Done(encode([Response(e.ident, error=e)], single=True), False)
    if isinstance(got, list):
        return _batch(disp, session, identity, got)
    if isinstance(got, Response):
        return Done(encode([Response(got.id, error=ApiError("frame", {"why": "message"}))], single=True), False)
    refusal = refused(disp, identity, got)
    if refusal is not None:
        return Done(None if got.id is None else encode([Response(got.id, error=refusal)], single=True), False)
    resp, fds = disp.handle(session, got)
    close_all(fds)
    return Done(None if resp is None else encode([resp], single=True), _is_act(disp, got))


def refuse_all(line: str, error: ApiError) -> str | None:
    """Каждому запросу строки — один и тот же отказ, ничего не исполняя (занято, диспетчера нет, сбой)."""
    try:
        got = frame.parse(line.encode("utf-8"))
    except ApiError as e:
        return encode([Response(e.ident, error=e)])
    items: Sequence[Any] = got if isinstance(got, list) else [got]
    out = [Response(i.id, error=error.copy()) for i in items if i.id is not None]
    return encode(out, single=not isinstance(got, list)) if out else None


def refused(disp: Dispatcher, identity: identity_api.Api, req: Request) -> ApiError | None:
    actor = req.meta.actor
    if actor is None or not actor.startswith(_PREFIX) or len(actor) == len(_PREFIX):
        return ApiError("denied", {"why": "actor"})
    found = identity.of_binding(PERSON, actor[len(_PREFIX):])
    if found is None or ADMIN not in found.roles:
        return ApiError("denied", {"why": "role"})
    op = disp.ops.get(req.method)
    if op is not None and (op.codec.fd_params or op.codec.fd_result):
        return ApiError("invalid", {"path": "$", "why": "fd_signature"})
    return None


def _batch(disp: Dispatcher, session: Session, identity: identity_api.Api, items: list[Any]) -> Done:
    out: list[Response] = []
    run: list[Request] = []
    for item in items:
        if isinstance(item, Broken):
            if item.id is not None:
                out.append(Response(item.id, error=item.error))
        elif isinstance(item, Response):
            if item.id is not None:
                out.append(Response(item.id, error=ApiError("frame", {"why": "message"})))
        else:
            refusal = refused(disp, identity, item)
            if refusal is None:
                run.append(item)
            elif item.id is not None:
                out.append(Response(item.id, error=refusal))
    if run:
        out.extend(disp.handle_batch(session, run))
    act = any(_is_act(disp, r) for r in run)
    return Done(encode(out) if out else None, act)


def _is_act(disp: Dispatcher, req: Request) -> bool:
    op = disp.ops.get(req.method)
    return op is not None and op.kind == "act"


def encode(resps: list[Response], *, single: bool = False) -> str:
    """Ответ строкой провода: один (`single`) или пачкой. Не укладывается в `RPC_MAX` (или в кадр) — тем же
    номерам отказ `limit`, не обрезка."""
    try:
        line = frame.dump(resps[0].to_wire() if single else [r.to_wire() for r in resps])
        if len(line) - 1 <= RPC_MAX:
            return line[:-1].decode("utf-8")
    except ApiError:
        pass
    over = [Response(r.id, error=ApiError("limit", {"why": "line", "max": RPC_MAX})) for r in resps]
    line = frame.dump(over[0].to_wire() if single else [r.to_wire() for r in over])
    return line[:-1].decode("utf-8")


__all__ = ["Done", "encode", "execute", "refuse_all", "refused"]
