"""Подъём строки пары и итогов трафика через второй сервер (`reserve/pair/store`) для тестов.

Договор (`pair/store/api.py`): сборка `PairStore(kernel)` — `build.build(kernel)` подпакета. Сюда собрано то, чего
договор не называет, а тестам нужно (на стыке правится одно место):

- где лежат операторы создания `reserve_peer` и `reserve_traffic_monthly` — договор называет таблицы, но не файл
  схемы: ищем `TABLES` (форма `kernel.schema.Table`) у схемы подпакета, затем у схемы модуля резерва;
- имя функции сборки — `build` (общий бриф области: «`build.py` подпакета с функцией `build(...)`»).

Ядро — над временной базой схемой ядра (`tests5.kit.kernel_db`); таблицы пары создаются отдельно (их нет в схеме ядра
без модуля резерва). Откат «транзакции вызывающего» — исключением `Rollback` внутри `kernel.tx()`.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from awgbot.agent.kernel.db import Kernel
from tests5.kit import kernel_db

TABLE_NAMES = ("reserve_peer", "reserve_traffic_monthly")

# догадка: где схема подпакета (первая найденная с нужными таблицами)
SCHEMA_CANDIDATES = (
    "awgbot.agent.reserve.pair.store.schema",
    "awgbot.agent.reserve.store.schema",
    "awgbot.agent.reserve.schema",
)


class Rollback(Exception):
    """Вызывающий передумал: транзакция откатывается."""


def _tables() -> list[Any]:
    for name in SCHEMA_CANDIDATES:
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError:
            continue
        found = [t for t in getattr(mod, "TABLES", ()) if getattr(t, "name", "") in TABLE_NAMES]
        if found:
            return found
    raise AssertionError(f"операторы создания {TABLE_NAMES} не найдены ни в одном из {SCHEMA_CANDIDATES}")


def bare_kernel(tmp_path: Path, name: str = "pair.db") -> Kernel:
    """Ядро без таблиц пары (сервер, на котором их ещё нет)."""
    return kernel_db(tmp_path / name)


def with_tables(kernel: Kernel) -> Kernel:
    with kernel.tx(immediate=True) as cur:
        for table in _tables():
            for statement in table.statements:
                cur.execute(statement)
    return kernel


def store(kernel: Kernel) -> Any:
    from awgbot.agent.reserve.pair.store import build   # лениво: тела может ещё не быть
    return build.build(kernel)


@dataclass
class Rig:
    kernel: Kernel
    store: Any

    def rolled_back(self, fn: Any) -> None:
        """Выполнить `fn(cur)` в транзакции вызывающего и откатить её."""
        try:
            with self.kernel.tx(immediate=True, owner="reserve") as cur:
                fn(cur)
                raise Rollback()
        except Rollback:
            pass

    def committed(self, fn: Any) -> Any:
        with self.kernel.tx(immediate=True, owner="reserve") as cur:
            return fn(cur)


def make(tmp_path: Path) -> Rig:
    kernel = with_tables(bare_kernel(tmp_path))
    return Rig(kernel=kernel, store=store(kernel))


# ── данные-заглушки (адреса — документационные сети) ──────────────────────────
PEER = dict(name="Beta", host="beta.example.org", link="awgp0", cidr="198.51.100.4/30", pair_port=47101,
            peer_port=47102, role="acceptor", bot="DUMMY_beta_bot")
FIRST_HOST, SECOND_HOST = "198.51.100.5", "198.51.100.6"


__all__ = ["FIRST_HOST", "PEER", "Rig", "Rollback", "SECOND_HOST", "bare_kernel", "make", "store", "with_tables"]
