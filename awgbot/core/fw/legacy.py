"""legacy.py — снятие прежних ворот SSH: цепочка iptables `AWGBOT_SSH` с переходами.

Прежде вход по SSH из туннеля фильтровала своя цепочка iptables, в которую
вели переходы из INPUT и FORWARD (её ставила строка `PostUp` конфига
интерфейса). Теперь это держит таблица файервола хоста; цепочка, пережившая
обновление, дублирует её и мешает разбору отказов. Здесь — только ядро:
переходы (сколько бы их ни накопилось), содержимое цепочки и сама цепочка.
Строки `PostUp` из конфигов снимает модуль `iface` (`postup_drop`) — конфиг
интерфейса его.

Снятие идемпотентно. «Перехода нет» и «цепочки нет» — ответы программы (коды
1 и 2), а занятый замок xtables — отказ `busy` (`os/xtables`): по нему нельзя
решить, что снимать нечего, — вызывающий повторит. Нет `iptables` на хосте —
цепочки iptables нет и быть не могло (её ставила та же программа): снимать
нечего, а не отказ — иначе вызывающий повторял бы снятие на каждом старте.
"""
from __future__ import annotations

import logging
import time
from typing import Collection, Final

from awgbot.common import timeouts
from awgbot.core.os import xtables
from awgbot.core.os.gate import APPLY, Gate
from awgbot.core.os.host import Done, Host, tail
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

CHAIN: Final = "AWGBOT_SSH"
HOOKS: Final = ("INPUT", "FORWARD")
DUPES_MAX: Final = 32                           # переходов из одной цепочки больше не бывает; предел — чтобы цикл кончался
RUN_S: Final = timeouts.LOCAL_READ - 1.0        # одной программе: дольше замка xtables (`xtables.WAIT`)
# всей работе под замком: класс «применение» без доли ожидания замка модуля и без срока последней
# программы — отказ обязан успеть уйти ответом
BUDGET_S: Final = timeouts.LOCAL_APPLY - APPLY - 2 * RUN_S
_GONE: Final = (0, 1, 2)                        # 1 — правила или цепочки нет, 2 — цель перехода не найдена (nft-вариант)
_ANY: Final = frozenset(range(256))


class LegacyGate:
    def __init__(self, host: Host) -> None:
        self._host: Final = host
        self._gate: Final = Gate("fw.legacy")

    def drop(self) -> bool:
        """Снять переходы в цепочку и её саму. `True` — что-то снято."""
        with self._gate:
            until = time.monotonic() + BUDGET_S
            changed = False
            for hook in HOOKS:
                for _ in range(DUPES_MAX):
                    try:
                        gone = self._run(["-D", hook, "-j", CHAIN], until, _GONE)
                    except ApiError as e:
                        if e.name == "unavailable" and not changed:
                            return False                            # нет iptables — нет и цепочки
                        raise
                    if gone.code != 0:
                        break
                    changed = True
            if self._run(["-F", CHAIN], until, _GONE).code != 0:
                return changed                          # цепочки нет
            # пустая цепочка без переходов уже ничего не решает: не удалилась (на неё ссылается
            # чужое правило) — строка в журнал, а не отказ, иначе снятие повторялось бы вечно
            gone = self._run(["-X", CHAIN], until, _ANY)
            if gone.code != 0:
                log.warning("прежняя цепочка %s очищена, но не удалена: код %d, %s", CHAIN, gone.code,
                            tail(gone.err or gone.out))
            else:
                log.info("прежняя цепочка %s снята", CHAIN)
            return True

    def _run(self, args: list[str], until: float, ok: Collection[int]) -> Done:
        if time.monotonic() > until:
            # снятое снято, повтор продолжит с того же места
            raise ApiError("failed", {"cmd": "iptables", "why": "timeout"})
        return xtables.run(self._host, args, timeout=RUN_S, ok=ok)
