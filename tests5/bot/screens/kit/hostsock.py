"""Служба хоста стенда за сокетом: модель хоста отвечает роли через настоящий шов агента.

Роль в своём процессе ходит к службе хоста настоящим клиентом (`HostClient.connect(<сокет>)`), а модель хоста
остаётся у мира — в процессе тестов. Здесь — сторона сокета: настоящий диспетчер службы хоста (классы клиентов,
правила реестра владения, привет, перечень операций роли), чьи исполнители — подставная служба хоста модели (`FakeHost`), собранная по
договорам `awgbot/core/*/api.py`.

    server = serve(model.fake(), path, "server")
    await server.start()
    …                                          # роль: HostClient.connect(path)
    await server.close()

Почему не пересылка вызова мимо провода: аргументы и ответы проходят кодек договора так же, как в работе. Ответ
модели не по договору — отказ роли (`unavailable`, причина `internal`), а не значение, которого служба хоста не
отдала бы; дескриптор (`update.apply`, `unit.adapter_put`) приходит своей копией, как от ядра.

Исходы те же, что у `FakeHost` в процессе: ответ модели; отказ модели (`HostRefused`) — отказ провода того же
кода с `why`, `detail`, `path`, который клиент ядра переводит обратно в ту же `HostRefusal`; операция без ответа
(`Unprogrammed`) — отказ `internal`. Журнал пробелов (`agent._missing`) подменяет `take` сценария, поэтому
исполнитель берёт `take` в момент вызова, а не при сборке: запись ложится до отказа, как в процессе.
"""
from __future__ import annotations

import contextlib
import functools
import importlib
import os
from pathlib import Path
from typing import Any, Callable, Final, Mapping

import awgbot.core
from awgbot.agent.kernel.host import HostRefused
from awgbot.core import dispatch as core_dispatch
from awgbot.core.os.base import Built, Role
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.local import UnixServer
from tests5.kit.host import FakeHost, core_api
from tests5.kit.neighbour import bind_args
from tests5.kit.script import Unprogrammed

# модули службы хоста — по договорам в дереве: новый модуль ядра стенд берёт сам, без перечня
MODULES: Final = tuple(sorted(p.parent.name for p in Path(awgbot.core.__file__).parent.glob("*/api.py")))
UNPROGRAMMED: Final = "unprogrammed"          # причина отказа `internal`: у модели нет ответа на операцию


def _method(fake: FakeHost, op: str, fn: Callable[..., Any], fds: tuple[str, ...]) -> Callable[..., Any]:
    # подпись и типы — договора (`__wrapped__`): диспетчер сверяет исполнителя с договором при регистрации
    @functools.wraps(fn)
    def method(self: Any, *args: Any, **kwargs: Any) -> Any:
        named = bind_args("core", op, fn, args, kwargs)
        try:
            return fake._script.take(op, named)
        finally:
            # дескриптор, который диспетчер отдал исполнителю, — его: модели читают свою копию (`os.dup`,
            # `os.pread`) и не держат его после ответа
            for name in fds:
                with contextlib.suppress(OSError):
                    os.close(named[name])
    return method


def _executor(fake: FakeHost, module: str, api: type) -> object:
    """Исполнитель договора модуля: каждая операция — исход сценария модели."""
    members: dict[str, Any] = {}
    for name, fn in ops_of(api, module).items():
        members[name] = _method(fake, f"{module}.{name}", fn, tuple(MethodCodec(fn, owner=module).fd_params))
    return type(f"Hosted_{module}", (), members)()


def refuse(e: BaseException) -> ApiError | None:
    """Хук отказов исполнителя: отказ модели — отказ провода того же вида; пробел модели — `internal`. Прочее
    (сбой модели, `assert` мира) — `None`: диспетчер отдаёт `internal` и пишет трассу в журнал процесса тестов."""
    if isinstance(e, HostRefused):
        r = e.refusal
        return ApiError(r.code, {"why": r.why, "detail": r.detail, "path": r.path})
    if isinstance(e, Unprogrammed):
        return ApiError("internal", {"why": UNPROGRAMMED})
    return None


def served_of(module: str) -> Mapping[str, frozenset[str]]:
    """Операции модуля по ролям хоста — перечень `SERVED` его договора."""
    found: Mapping[str, frozenset[str]] = importlib.import_module(f"awgbot.core.{module}.api").SERVED
    return found


def dispatcher(fake: FakeHost, role: Role) -> Dispatcher:
    """Диспетчер службы хоста роли `role` над моделью — сборкой самой службы хоста (`core.dispatch.assemble`):
    классы, привет, права и перечень операций роли — её, исполнители — сценарий `fake`, отказы — хуком `refuse`."""
    built = [Built(module, core_api(module), _executor(fake, module, core_api(module)), served_of(module))
             for module in MODULES]
    return core_dispatch.assemble(built, role=role, refuse=refuse).dispatcher


def serve(fake: FakeHost, path: str, role: Role) -> UnixServer:
    """Слушатель службы хоста роли `role` стенда на `path` (каталог — процесса, путь короче предела AF_UNIX). Класс
    `agent` — по uid процесса тестов: роль стенда — его же пользователь. Юнит процесса не читается: стенд не под
    systemd."""
    return UnixServer(path, dispatcher(fake, role), part="core",
                      classify=core_dispatch.classify(os.getuid(), unit=lambda pid: None),
                      shares=core_dispatch.SHARES, mode=0o660)


__all__ = ["MODULES", "UNPROGRAMMED", "dispatcher", "refuse", "serve", "served_of"]
