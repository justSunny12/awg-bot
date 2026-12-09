"""ops.py — исполнение операций модуля unit.

Юниты — только из закрытого перечня договора (`UnitName`) и штатный подъём интерфейса AWG
(`awg-quick@<интерфейс>`, `iface_state`): о них служба хоста отвечает состоянием, а
перезапускает только юниты частей (`Restartable`). Юнит самого агента — без ожидания итога:
перезапуска просит он же, приказ ставится в очередь systemd (`--no-block`), и ответ уходит
раньше, чем агента остановят; встал ли он, видно по состоянию юнита и по тому, что новый
процесс вышел на связь. Юнит части бота перезапускается с ожиданием: если он не поднялся,
вызывающий узнаёт это отказом.

Файл и юнит адаптера части бота (`adapter_*`) — в `adapter.py`.
"""
from __future__ import annotations

import logging
from typing import Final, cast, get_args

from awgbot.common import timeouts
from awgbot.core.os.host import Done, Host, tail
from awgbot.core.unit._res import AGENT_UNIT, IFACE_UNIT
from awgbot.core.unit.adapter import Adapters
from awgbot.core.unit.model import (ActiveState, Adapter, AdapterPut, FileState, Restartable, Settle, UnitName,
                                    UnitResult, UnitState)
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Fd, IfName

log = logging.getLogger("awgbot.core")

UNITS: Final = frozenset(get_args(UnitName))
RESTARTABLE: Final = frozenset(get_args(Restartable))
NO_WAIT: Final = frozenset({AGENT_UNIT})
QUEUE_S: Final = 20.0                              # постановка приказа в очередь: работы systemd не ждёт
SHOW_S: Final = timeouts.LOCAL_READ - 1.0
RESTART_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4   # перезапуск с ожиданием — меньше класса операции
_ACTIVE: Final = frozenset(get_args(ActiveState))
_FILE: Final = frozenset(get_args(FileState))
_RESULT: Final = frozenset(get_args(UnitResult))


class Units:
    def __init__(self, host: Host, *, core_conf: str, scale: float = 1.0) -> None:
        """`core_conf` — каталог настроек службы хоста (файл адаптера части бота); `scale` —
        множитель сроков процесса (ожидание замка адаптера)."""
        self._host: Final = host
        # юнит адаптера перезапускается и останавливается по тем же правилам, что `restart`
        self._adapters: Final = Adapters(host, restart=self._restart, no_wait=NO_WAIT, queue_s=QUEUE_S,
                                         wait_s=RESTART_S, folder=core_conf, scale=scale)

    def state(self, name: UnitName) -> UnitState:
        if name not in UNITS:                          # кодек пускает только перечень; второй рубеж
            raise invalid("name", "unknown")
        return self._show(name)

    def iface_state(self, iface: IfName) -> UnitState:
        return self._show(IFACE_UNIT.format(iface=iface))

    def restart(self, name: Restartable) -> None:
        if name not in RESTARTABLE:
            raise invalid("name", "unknown")
        self._restart(name)

    def adapter_put(self, adapter: Adapter, secret: Fd) -> AdapterPut:
        return self._adapters.put(adapter, secret)

    def adapter_on(self, adapter: Adapter) -> None:
        self._adapters.on(adapter)

    def adapter_settle(self, adapter: Adapter, accepted: bool) -> Settle:
        return self._adapters.settle(adapter, accepted)

    def adapter_off(self, adapter: Adapter) -> bool:
        return self._adapters.off(adapter)

    # ── systemd ──────────────────────────────────────────────────────────────
    def _show(self, unit: str) -> UnitState:
        """Состояние со слов systemd; не ответил — поля пусты (так говорит договор). Слово вне
        перечня договора — тоже пусто: systemd новее перечня. `Job` — номер задания юнита; нет
        задания — пусто (у старых systemd — `0`)."""
        try:
            done = self._host.run(["systemctl", "show", unit, "--property=ActiveState",
                                   "--property=UnitFileState", "--property=Result", "--property=Job"],
                                  timeout=SHOW_S, ok=range(256))
        except ApiError as e:
            log.debug("юнит %s: состояние не прочитано (%s %s)", unit, e.name, e.data.get("why") or "")
            return UnitState("", "", "")
        got = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
        active, state, result = got.get("ActiveState", ""), got.get("UnitFileState", ""), got.get("Result", "")
        job = got.get("Job", "").strip()
        return UnitState(cast(ActiveState, active if active in _ACTIVE else ""),
                         cast(FileState, state if state in _FILE else ""),
                         cast(UnitResult, result if result in _RESULT else ""), job=job not in ("", "0"))

    def _restart(self, unit: str) -> None:
        queued = unit in NO_WAIT
        argv, limit = ((["systemctl", "--no-block", "restart", unit], QUEUE_S) if queued
                       else (["systemctl", "restart", unit], RESTART_S))
        try:
            done = self._host.run(argv, timeout=limit, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                # юнит ещё работает, а не отказал: вызывающий обязан ждать, а не откатывать поверх
                raise ApiError("timeout", {"why": "unit", "program": "systemctl", "seconds": int(limit)}) from None
            raise
        if done.code != 0:
            raise _restart_failed(done)
        if queued:
            log.info("юнит %s: перезапуск поставлен в очередь", unit)


def _restart_failed(done: Done) -> ApiError:
    """`systemctl restart` ответил не нулём: `failed{why: restart}` с кодом и текстом системы."""
    return ApiError("failed", {"why": "restart", "program": "systemctl", "code": done.code,
                               "detail": tail(done.err or done.out)})
