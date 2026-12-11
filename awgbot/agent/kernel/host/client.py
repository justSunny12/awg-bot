"""client.py — вызывающая сторона к службе хоста: один объект на процесс агента.

Берут клиента только стороны хоста модулей (`agent/<модуль>/_host/core.py`; сторож — закрытый
перечень импортёров `kernel.host`). Агент импортирует из службы хоста только договоры
`awgbot.core.<модуль>.api`, `.model`, общий `awgbot/core/model.py` (исход `Ran[H]`: агент решает по
`end`, `how`, `why`, `warns`, вывод не разбирает). Модульного глобала и `use()` нет: подставной клиент тестам — аргументом (`tests/corekit.core_over`).
"""
from __future__ import annotations

import contextlib
import functools
import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Final, Iterator, Mapping, Sequence, TypeVar, cast

from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller, Result
from awgbot.proto.transport.patient import Answers, Patient
from awgbot.proto.transport.pool import Pool
from awgbot.proto.transport.sync import SyncClient

from .errors import HostRefused, gone, refusal

T = TypeVar("T")
log = logging.getLogger("awgbot.kernel.host")

CONNECTIONS = 4                       # соединений обычных вызовов
JOB_CONNECTIONS: Final = 2            # соединений ожиданий заданий (`job.wait`, до 50 с каждое)
LONG_CONNECTIONS: Final = 2           # соединений длинного чтения: по интерфейсу сервера (основной и окно переезда)
JOB_WAIT: Final = "job.wait"
VIA: Final = "core"
PART: Final = "agent"                 # часть, которой агент здоровается со службой хоста


class Flight:
    """Начатая работа процесса: вызов провода агента, ход такта, долгая задача (`work`) и вызов службы хоста вне
    такой работы. Остановка процесса ждёт, пока её нет (`settle`), а не обрывает: служба хоста начатое доделает и
    без агента, а ответ клиенту и запись агента между вызовами (транзакция над несколькими шагами) должны лечь до
    закрытия соединений и базы — и у работы, что к службе хоста ещё не ходила. Длинное чтение (`park`) остановку
    не держит: оно ждёт перемены, а не делает работу, и его поток на это время не в счёте. Перечня мест нет —
    работу открывают вход провода, планировщик и сам клиент службы хоста на каждом вызове."""

    def __init__(self) -> None:
        self._cond: Final = threading.Condition()
        self._open = 0                                   # потоков с начатой работой (вложенная — тот же поток)
        self._mine: Final = threading.local()

    def _count(self, step: int) -> None:
        with self._cond:
            self._open += step
            self._cond.notify_all()

    @contextlib.contextmanager
    def work(self) -> Iterator[None]:
        depth = getattr(self._mine, "depth", 0)
        if not depth:
            self._count(1)
        self._mine.depth = depth + 1
        try:
            yield
        finally:
            self._mine.depth = depth
            if not depth:
                self._count(-1)

    @contextlib.contextmanager
    def park(self) -> Iterator[None]:
        depth = getattr(self._mine, "depth", 0)
        if depth:
            self._count(-1)
        self._mine.depth = 0
        try:
            yield
        finally:
            self._mine.depth = depth
            if depth:
                self._count(1)

    def busy(self) -> bool:
        with self._cond:
            return bool(self._open)

    def settle(self, limit: float) -> bool:
        """Ждать, пока начатой работы нет, не дольше `limit` секунд; `False` — не дождался."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._open, timeout=max(0.0, limit))


def _met(e: RemoteError) -> bool:
    """Отказ — ответ службы хоста, а не свой: правило транспорта (`proto/transport/patient.py`). По `unavailable` и
    `timeout` не видно, есть ли она (свой таймаут сокета, отказ до отправки), `busy{why: pool}` — заняты свои
    соединения; такой отказ её возвратом не считается."""
    return e.name not in ("unavailable", "timeout") and not (e.name == "busy" and e.data.get("why") == "pool")


class _Presence:
    """Пропала ли служба хоста и когда вернулась. Пропажа — отказ транспорта (`errors.gone`); возврат — первый ответ
    после неё: удача или отказ, который транспорт считает ответом соседа (`_met`). Возврат зовёт подписчиков (`HostClient.on_back`) в потоке
    ответившего вызова: такт, чей повтор после сбоя ждёт шага, узнаёт об этом сразу, а не по шагу — задание могло
    кончиться, пока службы хоста не было."""

    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._away = False
        self._back: list[Callable[[], None]] = []

    def subscribe(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._back.append(fn)

    def gone(self) -> None:
        with self._lock:
            self._away = True

    def answered(self) -> None:
        if not self._away:                               # обычный путь — без замка: флаг читается одним словом
            return
        with self._lock:
            if not self._away:
                return
            self._away = False
            back = list(self._back)
        for fn in back:
            try:
                fn()
            except Exception:                            # noqa: BLE001 — подписчик не роняет вызов, который ответил
                log.exception("служба хоста вернулась: подписчик упал")


class _Refusing:
    """Договор модуля службы хоста, чей любой отказ — `HostRefused` (одна форма у всех модулей). Вызов — работа
    (`Flight.work`), у длинного чтения (`long`) — ожидание вне счёта (`Flight.park`); исход каждого вызова —
    отметка пропажи или ответа (`_Presence`)."""

    def __init__(self, target: object, module: str, flight: Flight, long: bool, presence: _Presence) -> None:
        self._target: Final = target
        self._module: Final = module
        self._flight: Final = flight
        self._long: Final = long
        self._presence: Final = presence

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._target, name)
        if not callable(attr):
            return attr
        op = f"{self._module}.{name}"

        @functools.wraps(attr)
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                with self._flight.park() if self._long else self._flight.work():
                    got = attr(*args, **kwargs)
            except RemoteError as e:
                r = refusal(op, e)
                if gone(r):
                    self._presence.gone()
                elif _met(e):
                    self._presence.answered()
                raise HostRefused(r) from None
            self._presence.answered()
            return got
        return call


class _Absent:
    """Договор модуля службы хоста, которой нет: любой вызов — отказ провода `unavailable`."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> Any:
            raise RemoteError("unavailable", {"why": "absent"}, via=VIA)
        return call


class _ByOp:
    """Вызывающая сторона обычных вызовов: ожидание задания — по своему малому пулу, прочее — по общему.
    Четыре одновременных ожидания по общему пулу заняли бы его на десятки секунд, и любое чтение службы
    хоста за это время получало бы `busy`; ожиданиям же не стоять за обычными вызовами."""

    def __init__(self, calls: Caller, jobs: Caller) -> None:
        self._calls: Final = calls
        self._jobs: Final = jobs

    @property
    def via(self) -> str:
        return self._calls.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        lane = self._jobs if method == JOB_WAIT else self._calls
        return lane.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)


@dataclass(frozen=True)
class Lanes:
    """Вызывающие стороны клиента над одной фабрикой соединений: `calls` — обычные вызовы (ожидания
    заданий внутри неё идут своим пулом), `long` — длинные чтения, `parts` — пулы соединений, их закрывает клиент."""
    calls: Caller
    long: Caller
    parts: tuple[Pool, ...]


def lanes(one: Callable[[], Caller], *, connections: int = CONNECTIONS, jobs: int = JOB_CONNECTIONS,
          long: int = LONG_CONNECTIONS) -> Lanes:
    """Пулы соединений клиента: `connections` — обычных вызовов, `jobs` — ожиданий заданий, `long` —
    длинных чтений; `one()` — новое соединение (у сокета — `SyncClient`: один вызов за раз). Сумма — не
    больше доли потоков класса `agent` у службы хоста: ждущий вызов держит её поток.

    Возврат службы хоста у обеих сторон общий (`Answers`): обычно первым его замечает длинное чтение (оно
    висит всё время), и без общего счёта обычный вызов после возврата ещё отказывал бы `absent` без пробы,
    пока не выйдет его отступ, — такт, разбуженный возвратом (`HostClient.on_back`), уходил бы на свой долгий
    повтор. Счёт растёт в самом ответившем вызове, до побудки подписчиков (она — после его возврата)."""
    common = Pool(one, connections, via=VIA)
    waits = Pool(one, jobs, via=VIA)
    reads = Pool(one, long, via=VIA)
    host = Answers()
    return Lanes(calls=Patient(_ByOp(common, waits), answers=host), long=Patient(reads, answers=host),
                 parts=(common, waits, reads))


class HostClient:
    """Клиент службы хоста. Перезапуск службы хоста вызов пережидает
    (`proto/transport/patient.py`); частью в привете называет ту, что служба хоста разрешит
    классу процесса по его юниту (класс `agent`)."""

    def __init__(self, make: Callable[[str, type[Any], bool], object], close: Callable[[], None], *,
                 flight: Flight | None = None) -> None:
        """Собирает `connect`: `make(модуль, Api, длинное)` — исполнитель договора; `flight` — начатая работа
        процесса (один на процесс: его ждёт остановка), не назван — свой."""
        self._make: Final = make
        self._close: Final = close
        self._lock: Final = threading.Lock()
        self._stubs: dict[tuple[str, bool], object] = {}
        self._presence: Final = _Presence()
        self.flight: Final = flight if flight is not None else Flight()

    def _stub(self, module: str, api: Callable[..., T], waiting: bool) -> T:
        with self._lock:
            got = self._stubs.get((module, waiting))
            if got is None:
                # `api` — класс-протокол договора (см. `of`): заглушке провода он и нужен классом
                contract = cast("type[Any]", api)
                got = self._stubs[(module, waiting)] = _Refusing(self._make(module, contract, waiting), module,
                                                               self.flight, waiting, self._presence)
        return cast(T, got)

    @classmethod
    def connect(cls, path: str, *, connections: int = CONNECTIONS, flight: Flight | None = None) -> "HostClient":
        """Над сокетом службы хоста (сервер, шлюз). Сверх `connections` — малый пул под ожидания
        заданий (`job.wait`) и малый пул под длинные чтения (`iface.conf_wait`, срок 10 с, по одному на
        интерфейс сервера): ожидания не занимают соединений обычных вызовов (`lanes`). `flight` — как у
        конструктора."""
        got = lanes(lambda: SyncClient(path, part=PART, via=VIA), connections=connections)

        def make(module: str, api: type[Any], waiting: bool) -> object:
            return remote(api, module, got.long if waiting else got.calls)

        def close() -> None:
            for pool in got.parts:
                pool.close()
        return cls(make, close, flight=flight)

    @classmethod
    def absent(cls) -> "HostClient":
        """Клиент без службы хоста: любой вызов — отказ `unavailable` (`why: absent`), соединений нет. Им
        собирается роль там, где службы хоста у процесса нет (слияние копии вне процесса агента): модуль
        отвечает «не узнать», исход не выдумывает."""
        return cls(lambda module, api, waiting: _Absent(), lambda: None)

    def of(self, module: str, api: Callable[..., T]) -> T:
        """Договор модуля службы хоста (`awgbot.core.<модуль>.api.Api`): заглушка по сокету.
        Отказ любого вызова — `HostRefused`. `api` — класс-протокол
        договора как есть (`client.of("iface", iface_api.Api)`): ответ — объект этого протокола.
        Параметр назван вызываемым, а не `type[T]`: протокол — не конкретный класс, и проверка
        типов отвергла бы такой вызов на каждой стороне хоста; создавать его клиент не станет."""
        return self._stub(module, api, False)

    def waiting(self, module: str, api: Callable[..., T]) -> T:
        """То же по отдельным соединениям длинного чтения (у процесса — до `LONG_CONNECTIONS` таких
        вызовов разом: их держит долгая задача стороны хоста `peers`, по одному на интерфейс)."""
        return self._stub(module, api, True)

    def on_back(self, fn: Callable[[], None]) -> None:
        """Звать `fn` (без аргументов, в потоке ответившего вызова; лёгкая) на первый ответ службы хоста после её
        пропажи (отказ транспорта: перезапуск, падение) — на любом вызове любого модуля. Отказ `fn` — строка
        журнала, вызов отвечает как ответил."""
        self._presence.subscribe(fn)

    def close(self) -> None:
        self._close()


__all__ = ["CONNECTIONS", "Flight", "HostClient", "JOB_CONNECTIONS", "LONG_CONNECTIONS", "Lanes", "lanes"]
