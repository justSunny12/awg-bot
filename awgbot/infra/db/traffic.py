"""traffic.py — трафик: накопление и сброс счётчиков, слияние пары переезда,
traffic_samples как база для дельт опросчика.

Счётчики, пределы и базы дельт — таблицы модуля трафика агента: прежние имена
пишут и читают их его хранилищем (`agent/traffic/store.py`), а не своим SQL.
Здесь остаётся то, что знает о чужих таблицах: какие устройства чьи и какие
стоят в слотах шлюзов.
"""

from __future__ import annotations

from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)


class DbJournal:
    """События журнала пары, которых триггер не видит (дельты счётчиков, сброс
    месяца и периода, сложение пары), — писателями базы на соединении текущей
    транзакции (порт хранилища модуля трафика)."""

    def __init__(self, db) -> None:
        self._db = db

    def op(self, name: str, args) -> None:
        self._db._jrn_op(self._db._connection(), name, dict(args))

    def counts(self, rows) -> None:
        self._db._jrn_counts(self._db._connection(), list(rows))


class TrafficMixin:

    @property
    def _tstore(self):
        """Хранилище модуля трафика на ядре этой базы — одно на экземпляр."""
        store = self.__dict__.get("_traffic_store")
        if store is None:
            from awgbot.agent.traffic.store import Store
            store = self.__dict__["_traffic_store"] = Store(self._kernel, DbJournal(self))
        return store

    # ── Трафик: накопление и сброс ───────────────────────────────────────────

    def merge_traffic(self, src_device_id: int, dst_device_id: int) -> None:
        """Сложить счётчики src в dst. Нужен на завершении переезда: потребление
        человека в окне размазано по паре строк, и удаление старой без слияния
        унесло бы половину месяца — молча и в пользу нарушителя лимита.

        Складываем, а не переносим: у двойника уже есть свой накопленный трафик.
        """
        self._tstore.merge(int(src_device_id), int(dst_device_id))

    def reset_month_traffic_all(self, month: str = "") -> None:
        """Сброс месячных счётчиков у всех устройств (1-го числа 00:00 по поясу бота).
        Отметка месяца сброса (`last_monthly_reset`) — той же транзакцией: по ней
        метятся дельты счётчиков журнала (до сброса — прошлый месяц)."""
        from awgbot.util import timeutil
        self._tstore.month_zero(month or timeutil.now().strftime("%Y-%m"))

    def reset_period_traffic(self, client_id: int) -> None:
        """Сброс ПЕРИОДНЫХ счётчиков устройств пользователя (при новом периоде).
        Месячные НЕ трогаем — у них свой цикл."""
        with self._tx():
            ids = [int(r["id"]) for r in self._connection().execute(
                "SELECT id FROM devices WHERE client_id = ?", (client_id,))]
            self._tstore.period_zero(int(client_id), ids)

    def _owned_not_gateway(self, client_id: int) -> list[int]:
        """Устройства профиля (обе записи пары), кроме слотов шлюзов и их двойников."""
        return [int(r["id"]) for r in self._connection().execute(
            f"SELECT d.id FROM devices d WHERE d.client_id = ? AND {self._NOT_GATEWAY_SQL}", (client_id,))]

    def get_client_traffic(self, client_id: int) -> dict[str, int]:
        """Суммарный трафик пользователя по устройствам (месяц + период)."""
        rows = self._tstore.counters(self._owned_not_gateway(client_id)).values()
        return {"rx_month": sum(c.rx_month for c in rows), "tx_month": sum(c.tx_month for c in rows),
                "rx_period": sum(c.rx_period for c in rows), "tx_period": sum(c.tx_period for c in rows)}

    def get_total_month_traffic(self) -> dict[str, int]:
        """Суммарное месячное потребление по ВСЕМ устройствам (для админ-панели)."""
        rx, tx = self._tstore.month_sums()
        return {"rx": rx, "tx": tx}

    # ── учёт РФ-трафика ──────────────────────────

    _NOT_GATEWAY_SQL = """NOT EXISTS
                 (SELECT 1 FROM gateways g WHERE g.device_id = d.id
                     OR (d.twin_of IS NOT NULL AND g.device_id = d.twin_of))"""

    def rf_acct_devices(self) -> list[tuple[int, str]]:
        """[(device_id, address)] — все устройства, кроме шлюзов и их двойников:
        им счётчики в ядре; кто из них имеет доступ к функции, решает интерфейс."""
        return [(int(r["id"]), str(r["address"] or "")) for r in self._connection().execute(
            f"SELECT d.id, d.address FROM devices d WHERE {self._NOT_GATEWAY_SQL} ORDER BY d.id")]

    def rf_samples_all(self) -> dict[int, tuple[int, int]]:
        return self._tstore.rf_samples()

    def rf_set_samples(self, rows: list[tuple[int, int, int]]) -> None:
        self._tstore.rf_samples_put(rows, _now_iso())

    def rf_add_bulk(self, rows: list[tuple[int, int, int]]) -> None:
        """Батч дельт РФ: [(device_id, d_up, d_dn)]; ↑ устройства — rf_rx, ↓ — rf_tx."""
        self._tstore.rf_add(rows)

    def get_client_rf(self, client_id: int) -> tuple[int, int]:
        """(rx, tx) РФ профиля за месяц — сумма по устройствам владельца без шлюзов."""
        rows = self._tstore.counters(self._owned_not_gateway(client_id)).values()
        return sum(c.rf_rx for c in rows), sum(c.rf_tx for c in rows)

    def rf_by_client(self) -> dict[int, tuple[int, int]]:
        """client_id → (rx, tx) РФ за месяц, без шлюзов; профили без строк счётчиков не называются."""
        owner = {int(r["id"]): int(r["client_id"]) for r in self._connection().execute(
            f"SELECT d.id, d.client_id FROM devices d WHERE {self._NOT_GATEWAY_SQL}")}
        out: dict[int, tuple[int, int]] = {}
        for dev, c in self._tstore.counters(owner).items():
            rx, tx = out.get(owner[dev], (0, 0))
            out[owner[dev]] = (rx + c.rf_rx, tx + c.rf_tx)
        return dict(sorted(out.items()))

    def get_total_month_rf(self) -> tuple[int, int]:
        """(rx, tx) — сумма РФ по всем устройствам (сверка с итогом сервера: «вне профилей»)."""
        return self._tstore.rf_sums()

    # ── traffic_samples: база для дельт ──────────────────────────────────────

    def get_samples_all(self) -> dict[int, tuple[int, int]]:
        """device_id → (last_rx, last_tx) одним запросом — для опроса трафика."""
        return self._tstore.samples()

    def set_samples(self, rows: list[tuple[int, int, int]]) -> None:
        """Батч: [(device_id, last_rx, last_tx)] одним executemany."""
        self._tstore.samples_put(rows, _now_iso())

    def add_traffic_bulk(self, rows: list[tuple[int, int, int]]) -> None:
        """Батч дельт: [(device_id, d_rx, d_tx)] одним executemany."""
        self._tstore.add(rows)
