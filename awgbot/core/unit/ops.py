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
from typing import Callable, Final, cast, get_args

from awgbot.common import timeouts
from awgbot.core.os.host import Done, Host, exit_failed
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
    def __init__(self, host: Host, *, bot_conf: str,
                 bot_ids: Callable[[], tuple[int, int] | None] | None = None) -> None:
        """`bot_conf` — каталог части бота (файл адаптера), `bot_ids` — владелец файла адаптера
        (по умолчанию — пользователь части бота)."""
        self._host: Final = host
        # юнит адаптера перезапускается и останавливается по тем же правилам, что `restart`
        self._adapters: Final = Adapters(host, restart=self._restart, no_wait=NO_WAIT, queue_s=QUEUE_S,
                                         wait_s=RESTART_S, folder=bot_conf, ids=bot_ids)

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

    def adapter_settle(self, adapter: Adapter, accepted: bool) -> Settle:
        return self._adapters.settle(adapter, accepted)

    def adapter_off(self, adapter: Adapter) -> bool:
        return self._adapters.off(adapter)

    # ── systemd ──────────────────────────────────────────────────────────────
    def _show(self, unit: str) -> UnitState:
        """Состояние со слов systemd; не ответил — поля пусты (так говорит договор). Слово вне
        перечня договора — тоже пусто: systemd новее перечня."""
        try:
            done = self._host.run(["systemctl", "show", unit, "--property=ActiveState",
                                   "--property=UnitFileState", "--property=Result"], timeout=SHOW_S, ok=range(256))
        except ApiError as e:
            log.debug("юнит %s: состояние не прочитано (%s %s)", unit, e.name, e.data.get("why") or "")
            return UnitState("", "", "")
        got = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
        active, state, result = got.get("ActiveState", ""), got.get("UnitFileState", ""), got.get("Result", "")
        return UnitState(cast(ActiveState, active if active in _ACTIVE else ""),
                         cast(FileState, state if state in _FILE else ""),
                         cast(UnitResult, result if result in _RESULT else ""))

    def _restart(self, unit: str) -> None:
        if unit in NO_WAIT:
            done = self._host.run(["systemctl", "--no-block", "restart", unit], timeout=QUEUE_S, ok=range(256))
            if done.code != 0:
                raise _restart_failed(done)
            log.info("юнит %s: перезапуск поставлен в очередь", unit)
            return
        try:
            done = self._host.run(["systemctl", "restart", unit], timeout=RESTART_S, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                # юнит ещё работает, а не отказал: вызывающий обязан ждать, а не откатывать поверх
                raise ApiError("timeout", {"seconds": int(RESTART_S)}) from None
            raise
        if done.code != 0:
            raise _restart_failed(done)


def _restart_failed(done: Done) -> ApiError:
    """`systemctl restart` ответил не нулём: `failed{why: restart}` с кодом и текстом системы."""
    refusal = exit_failed("systemctl", done)
    return ApiError("failed", {**refusal.data, "why": "restart"})
