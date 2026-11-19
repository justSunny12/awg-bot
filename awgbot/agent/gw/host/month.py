"""month.py — месячный счёт линка: накопитель дельт счётчиков интерфейса.

Счётчики `rx`/`tx` живут от подъёма интерфейса и обнуляются каждым его перезапуском. Накопитель копит дельты
в месячный итог: счётчик меньше прошлого — значит, обнулился, и дельта — весь текущий. Новый календарный месяц
начинает итог заново; записанный месяц новее «сейчас» (пояс сменился на западный в первые часы месяца) — итог
тот же, не обнуляется. После переустановки счёт того же месяца продолжается цифрами блока копии с сервера —
один раз на месяц: `rx`/`tx` складываются, прошлый замер — свой (счётчики нового интерфейса).

Месяц счёта — календарный в поясе показа установки (`Conf.tz()`), как у счёта трафика пользователей: на шлюзе
восточнее пояса хранения первые часы месяца иначе ушли бы в счёт прошлого. Пояс не разобрать — пояс хранения.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.host.store import Store
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.common.clock import show_zone


def _int(v: object) -> int:
    try:
        return int(v) if isinstance(v, (int, str)) and not isinstance(v, bool) else 0
    except ValueError:
        return 0


def account(acc: Mapping[str, object], rx: int, tx: int, month: str) -> dict[str, object]:
    """Состояние накопителя после замера `rx`/`tx` в месяце `month` («ГГГГ-ММ»). Ключи: `month`, `rx`, `tx` —
    итог месяца; `last_rx`, `last_tx` — прошлый замер."""
    out: dict[str, object] = dict(acc)
    if str(out.get("month") or "") < month:
        out = {"month": month, "rx": 0, "tx": 0, "last_rx": out.get("last_rx", 0), "last_tx": out.get("last_tx", 0)}
    last_rx, last_tx = _int(out.get("last_rx")), _int(out.get("last_tx"))
    d_rx = rx - last_rx if rx >= last_rx else rx
    d_tx = tx - last_tx if tx >= last_tx else tx
    out["rx"] = _int(out.get("rx")) + max(0, d_rx)
    out["tx"] = _int(out.get("tx")) + max(0, d_tx)
    out["last_rx"], out["last_tx"] = int(rx), int(tx)
    return out


def merge(acc: Mapping[str, object], month: str, rx: int, tx: int) -> dict[str, object]:
    """Счёт того же месяца продолжает цифры блока: итог растёт на них, прошлый замер — прежний."""
    out: dict[str, object] = dict(acc)
    if str(out.get("month") or "") != month:
        out = {"month": month, "rx": 0, "tx": 0, "last_rx": out.get("last_rx", 0), "last_tx": out.get("last_tx", 0)}
    out["rx"] = _int(out.get("rx")) + max(0, int(rx))
    out["tx"] = _int(out.get("tx")) + max(0, int(tx))
    return out


class Month:
    def __init__(self, *, store: Store, clock: Clock, conf: Conf) -> None:
        self._store: Final = store
        self._clock: Final = clock
        self._conf: Final = conf

    def now(self) -> str:
        """Месяц счёта «сейчас» — по часам ядра в поясе показа (читается на каждом вызове)."""
        return self._clock.now().astimezone(show_zone(self._conf.tz(), STORE_TZ)).strftime("%Y-%m")

    def current(self) -> tuple[str, int, int]:
        """Счёт месяца «сейчас» без замера: записанный того же месяца или нули."""
        acc, month = self._store.month(), self.now()
        if str(acc.get("month") or "") != month:
            return month, 0, 0
        return month, _int(acc.get("rx")), _int(acc.get("tx"))

    def count(self, rx: int, tx: int) -> tuple[str, int, int]:
        """Досчитать замер; ответ — месяц и итог. Пишет в транзакции вызывающего."""
        acc = account(self._store.month(), int(rx), int(tx), self.now())
        self._store.month_put(acc)
        return str(acc["month"]), _int(acc["rx"]), _int(acc["tx"])

    def merge(self, month: str, rx: int, tx: int) -> bool:
        """Цифры блока копии того же месяца — один раз за месяц; другой месяц или уже перенесено — `False`."""
        now = self.now()
        if month != now or self._store.month_got() == now or rx < 0 or tx < 0:
            return False
        with self._store.tx():
            self._store.month_put(merge(self._store.month(), now, rx, tx))
            self._store.month_got_put(now)
        return True


__all__ = ["Month", "account", "merge"]
