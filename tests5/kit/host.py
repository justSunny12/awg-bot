"""Подставная служба хоста: объект на месте `kernel.host.HostClient` по договорам `awgbot/core/**`.

Сторона хоста модуля (`agent/<модуль>/_host/core.py`) получает клиента и берёт договор модуля
службы хоста: `client.of("iface", iface_api.Api)`. Подставной клиент отдаёт объект, который
отвечает ровно на операции этого `Api`:

- модуль и класс сверяются — `of("iface", fw_api.Api)` или модуль, которого в службе хоста нет, —
  `AssertionError`; операции нет в договоре — `AttributeError`;
- аргументы проходят подпись и кодек провода операции (не по договору — `AssertionError`);
- исход задаёт тест: `answer` — ответ операции (у операций с исходом исполнения — `Ran[...]`,
  его инварианты проверит кодек), `answer_with` — функцией аргументов, `refuse` — отказ службы
  хоста: `HostRefused(HostRefusal(op, code, why, detail, path, kind))`, ровно как отдаёт клиент ядра;
- незаданный исход — `Unprogrammed` с именем операции;
- журнал вызовов — `calls` (`Call(op, args)`, `op` — «модуль.операция»), `ops()`, `calls_of(op)`.

    host = FakeHost()
    host.answer("host.sshd_listening", (22,))
    host.refuse("host.port_busy", "failed", why="exit", detail="DUMMY")
    side = sshaccess_host.Core(host)          # сторона хоста модуля поверх подставного клиента
"""
from __future__ import annotations

import importlib
from typing import Any, Callable, Mapping, TypeVar

from awgbot.agent.kernel.host import HostRefused, api_error
from awgbot.proto.errors import ApiError, HostCode, HostRefusal

from .neighbour import bind_args, check_wire, methods_of
from .script import Call, Outcome, Script

T = TypeVar("T")


def core_api(module: str) -> type:
    """Класс `Api` договора модуля службы хоста `awgbot.core.<module>.api`."""
    try:
        mod = importlib.import_module(f"awgbot.core.{module}.api")
    except ModuleNotFoundError:
        raise AssertionError(f"в службе хоста нет модуля {module!r}") from None
    api = getattr(mod, "Api", None)
    if not isinstance(api, type):
        raise AssertionError(f"awgbot.core.{module}.api: нет класса Api")
    return api


class _Side:
    """Договор одного модуля службы хоста глазами агента."""

    def __init__(self, host: "FakeHost", module: str, api: type, waiting: bool) -> None:
        self._host = host
        self._module = module
        self._methods = methods_of(api)
        self._waiting = waiting

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)
        fn = self._methods.get(name)
        if fn is None:
            raise AttributeError(f"core.{self._module}: в договоре нет операции {name!r}")
        op = f"{self._module}.{name}"

        def call(*args: Any, **kwargs: Any) -> Any:
            named = bind_args("core", op, fn, args, kwargs)
            check_wire("core", op, fn, args=named)
            if self._waiting:
                self._host.long_reads.append(op)
            return self._host._script.take(op, named)

        call.__name__ = name
        return call


class FakeHost:
    """Подставной клиент службы хоста (на месте `HostClient`)."""

    def __init__(self) -> None:
        self._script = Script("core")
        self.long_reads: list[str] = []          # операции, позванные по соединению длинного чтения
        self.closed = False

    # ── поверхность HostClient ───────────────────────────────────────────────
    def of(self, module: str, api: Callable[..., T]) -> T:
        want = core_api(module)
        if api is not want:
            raise AssertionError(f"of({module!r}, …): договор не того модуля службы хоста — "
                                 f"{getattr(api, '__module__', '?')}.{getattr(api, '__qualname__', api)}")
        side: Any = _Side(self, module, want, waiting=False)
        return side                                # type: ignore[no-any-return]

    def waiting(self, module: str, api: Callable[..., T]) -> T:
        want = core_api(module)
        if api is not want:
            raise AssertionError(f"waiting({module!r}, …): договор не того модуля службы хоста")
        side: Any = _Side(self, module, want, waiting=True)
        return side                                # type: ignore[no-any-return]

    def close(self) -> None:
        self.closed = True

    # ── сценарий ─────────────────────────────────────────────────────────────
    def _fn(self, op: str) -> Callable[..., Any]:
        module, _, name = op.rpartition(".")
        if not module or not name:
            raise AssertionError(f"операция службы хоста — «модуль.операция», а не {op!r}")
        fn = methods_of(core_api(module)).get(name)
        if fn is None:
            raise AttributeError(f"core.{module}: в договоре нет операции {name!r}")
        return fn

    def answer(self, op: str, value: Any = None) -> "FakeHost":
        """Ответ операции «модуль.операция» (проверен кодеком её ответа)."""
        check_wire("core", op, self._fn(op), result=value, check_result=True)
        self._script.add(op, Outcome(value=value))
        return self

    def answer_with(self, op: str, fn: Callable[..., Any]) -> "FakeHost":
        self._fn(op)
        self._script.add(op, Outcome(fn=fn))
        return self

    def refuse(self, op: str, code: HostCode, *, why: str = "", detail: str = "", path: str = "",
               kind: str = "") -> "FakeHost":
        """Отказ службы хоста — так, как его отдаёт клиент ядра модулю."""
        self._fn(op)
        refusal = HostRefusal(op=op, code=code, why=why, detail=detail, path=path, kind=kind)
        self._script.add(op, Outcome(error=HostRefused(refusal)))
        return self

    def reset(self, op: str) -> "FakeHost":
        """Забыть заданные исходы операции (журнал вызовов остаётся): сценарии «служба хоста ответила,
        затем отказала» и «после перезапуска ответ другой» иначе встают в очередь за прежним исходом."""
        self._fn(op)
        self._script.reset(op)
        return self

    def programmed(self, op: str) -> bool:
        """Задан ли тестом исход операции: стенд модуля подставляет нейтральный ответ только туда, где тест молчит."""
        self._fn(op)
        return self._script.programmed(op)

    # ── журнал ───────────────────────────────────────────────────────────────
    @property
    def calls(self) -> list[Call]:
        return list(self._script.calls)

    def ops(self) -> list[str]:
        return self._script.ops()

    def calls_of(self, op: str) -> list[Mapping[str, Any]]:
        self._fn(op)
        return self._script.of(op)


def refused(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> ApiError:
    """Отказ операции модуля так, как его получит клиент. Тест зовёт исполнитель модуля мимо диспетчера, а отказ
    службы хоста, который тело отпустило (`HostRefused`), клиенту отдаёт хук диспетчера агента формой
    `kernel.host.api_error` — `unavailable{via: core, …}`; `ApiError` тела — как есть. Операция не отказала —
    `AssertionError`."""
    try:
        fn(*args, **kwargs)
    except ApiError as e:
        return e
    except HostRefused as e:
        return api_error(e.refusal)
    raise AssertionError(f"{getattr(fn, '__name__', fn)}: операция не отказала")


__all__ = ["FakeHost", "core_api", "refused"]
