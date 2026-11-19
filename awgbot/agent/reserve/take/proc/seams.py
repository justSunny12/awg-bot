"""seams.py — настоящие швы процесса открытия: вход (файл службы хоста или stdin), ход агенту (сокет слушателя агента,
класс `open`), DNS-запись (провайдеры записи и чтение у авторитетного сервера).

Вход — запись `model.OpenData` кодеком данных автоматов одной строкой (`fsm.codec.dump(data)`: датаклассы входа с
сохранением типов; кодек провода `proto.codec` вложенных пар точек не везёт): так его пишет агент в `zone.open_start`
и терминал прямой формы. Файл от службы хоста читается и удаляется; без файла — первая строка stdin. Вторая строка
(конверт ключа пакета) — файл рядом, когда он появится, или следующая строка stdin, не дольше срока; строка — hex
конверта либо объект `{"sealed": hex}` (форма `take.model.SealedK`).
"""
from __future__ import annotations

import json
import logging
import os
import select
import sys
from typing import Any, Callable, Final, TextIO, cast

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve import api as reserve_api
from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.fsm import codec
from awgbot.agent.reserve.guest import layout
from awgbot.agent.reserve.record import dnsapi
from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.model import AUTH_FAULT, DnsConf, DnsProbed
from awgbot.agent.reserve.take.proc import files
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import STEP_BUDGET_S, STEP_RETRY_S, OpenData, Started
from awgbot.common.dnsauth import DnsFault, Names
from awgbot.core.zone.model import OPEN_INPUT_MAX, OPEN_LINE_MAX
from awgbot.proto.client import remote
from awgbot.proto.transport.base import Caller
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.reserve.take.proc")

LINE_POLL_S: Final = 0.2                  # как часто смотреть, не легла ли вторая строка


class FileIntake:
    """`Intake` над файлом службы хоста (`input`, `line`) или stdin (ручной запуск)."""

    def __init__(self, input_file: str | None, line_file: str | None, *, store: str, stdin: TextIO = sys.stdin,
                 mono: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._input: Final = input_file
        self._line: Final = line_file
        self._store: Final = store
        self._stdin: Final = stdin
        self._mono: Final = mono
        self._sleep: Final = sleep

    def data(self) -> OpenData:
        if self._input is None:
            self._fresh()
            raw = self._stdin.readline(OPEN_INPUT_MAX + 1)
        else:
            try:
                raw = _take(self._input, OPEN_INPUT_MAX)
            except OSError:
                raise Fail("input") from None
        try:
            got = codec.load(raw.strip())
        except (codec.CodecError, RecursionError):
            raise Fail("input") from None
        if not isinstance(got, OpenData):
            raise Fail("input")
        return got

    def _fresh(self) -> None:
        """Ручной запуск: смонтированное хранилище, в котором есть что-то кроме пустых каталогов свежего
        монтирования, — отказ до любой записи (его оставил прежний гость, и ссылки в нём процесс прошёл бы)."""
        try:
            if os.path.ismount(self._store) and not files.fresh(self._store, layout.FRESH):
                raise Fail("store")
        except OSError:
            raise Fail("store") from None

    def line(self, budget_s: float) -> str | None:
        deadline = self._mono() + budget_s
        while True:
            left = deadline - self._mono()
            if self._line is not None:
                if os.path.exists(self._line):
                    try:
                        return _sealed(_take(self._line, OPEN_LINE_MAX))
                    except OSError:
                        return None
                if left <= 0:
                    return None
                self._sleep(min(left, LINE_POLL_S))
                continue
            if left <= 0:
                return None
            ready, _w, _x = select.select([self._stdin], [], [], min(left, 5.0))
            if ready:
                got = self._stdin.readline(OPEN_LINE_MAX + 1)
                return _sealed(got) if got else None


def _take(path: str, limit: int) -> str:
    """Файл от службы хоста — прочитать и удалить: секреты дольше нужного не лежат."""
    try:
        return files.read_data(path, limit).decode("utf-8")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _sealed(text: str) -> str | None:
    text = text.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            return text
        got = obj.get("sealed") if isinstance(obj, dict) else None
        return got.strip() if isinstance(got, str) else text
    return text or None


class AgentSteps:
    """`Steps` над слушателем агента (класс клиента `open`): `reserve.open_step(oid, step)`; агент не ответил —
    повтор с паузой `STEP_RETRY_S` не дольше `STEP_BUDGET_S`, затем дальше без него. Строка хода — и в stdout (вид
    шага, у срыва — его код)."""

    def __init__(self, caller: Caller, started: Started, *, mono: Callable[[], float],
                 sleep: Callable[[float], None], out: TextIO = sys.stdout) -> None:
        # договор — протокол: заглушке провода он нужен классом
        self._api: Final = cast(reserve_api.Api, remote(cast("type[Any]", reserve_api.Api), "reserve", caller))
        self._started: Final = started
        self._mono: Final = mono
        self._sleep: Final = sleep
        self._out: Final = out

    def started(self) -> Started:
        return self._started

    def step(self, step: OpenStep) -> None:
        try:
            print(step.kind if step.fail is None else f"fail {step.fail}", file=self._out, flush=True)
        except OSError:
            pass
        deadline = self._mono() + STEP_BUDGET_S
        while True:
            try:
                self._api.open_step(self._started.oid, step)
                return
            except Exception as e:                        # noqa: BLE001 — агент молчит: итог узнает по коду юнита
                left = deadline - self._mono()
                if left <= 0:
                    log.info("ход «%s» агенту не сказан (%s) — дальше без него", step.kind, type(e).__name__)
                    return
                self._sleep(min(left, STEP_RETRY_S))


class NetDns:
    """`ProcDns` над провайдерами записи (`record.dnsapi`) и чтением у авторитетного сервера (`common.dnsauth`)."""

    def __init__(self, names: Names, http: Http, clock: Clock, mono: Callable[[], float]) -> None:
        self._names: Final = names
        self._http: Final = http
        self._clock: Final = clock
        self._mono: Final = mono

    def _auth(self, name: str, budget_s: float) -> tuple[tuple[str, ...], int]:
        return self._names.read(name, budget_s=budget_s)

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        dnsapi.make(conf.provider, http=self._http, auth=self._auth, monotonic=self._mono).put(conf, ip)

    def apply_s(self, conf: DnsConf) -> int:
        return dnsapi.apply_s(conf.provider)

    def probe(self, name: str, want: Addr4) -> DnsProbed:
        del want
        at = self._clock.moment()
        try:
            addrs, ttl = self._names.read(name)
        except DnsFault as e:
            return DnsProbed(name=name, addrs=(), ttl=0, at=at, fault=AUTH_FAULT.get(e.code, "server_silent"))
        ipv4 = tuple(Addr4(a) for a in addrs if a.count(".") == 3)[:16]
        return DnsProbed(name=name, addrs=ipv4, ttl=max(0, int(ttl)), at=at)


__all__ = ["AgentSteps", "FileIntake", "LINE_POLL_S", "NetDns"]
