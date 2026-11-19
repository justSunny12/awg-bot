"""Подъём строки пары и итогов трафика через второй сервер (`reserve/pair/store`) для тестов.

Договор (`pair/store/api.py`): сборка `build(kernel)` подпакета; операторы создания `reserve_peer` и
`reserve_traffic_monthly` — `pair/store/schema.py` (`TABLES`, форма `kernel.schema.Table`).

Ядро — над временной базой схемой ядра (`tests5.kit.kernel_db`); таблицы пары создаются отдельно (их нет в схеме ядра
без модуля резерва). Откат «транзакции вызывающего» — исключением `Rollback` внутри `kernel.tx()`.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from awgbot.agent.kernel.db import Kernel
from tests5.kit import kernel_db

TABLE_NAMES = ("reserve_peer", "reserve_traffic_monthly")


class Rollback(Exception):
    """Вызывающий передумал: транзакция откатывается."""


def _tables() -> list[Any]:
    from awgbot.agent.reserve.pair.store.schema import TABLES
    found = [t for t in TABLES if t.name in TABLE_NAMES]
    assert len(found) == len(TABLE_NAMES), f"в схеме подпакета не обе таблицы: {[t.name for t in TABLES]}"
    return found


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
    from awgbot.agent.reserve.pair.store import build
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
