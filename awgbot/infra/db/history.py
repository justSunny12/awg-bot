"""history.py — архивация в *_histories (аудит): снимки эпизодов и сущностей
перед изменением или удалением, очистка по ретеншну. Помесячные снимки
трафика и итог сервера пишет хранилище модуля трафика.
"""

from __future__ import annotations

from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)

from .schema import _CLIENTS_V, HISTORY_TABLES


class HistoryMixin:

    @property
    def _subs(self):
        """Хранилище модуля подписок на ядре этой базы — одно на экземпляр."""
        store = self.__dict__.get("_subscription_store")
        if store is None:
            from awgbot.agent.subscription.store import Store
            store = self.__dict__["_subscription_store"] = Store(self._kernel)
        return store

    # ── Архивация в историю (аудит) ──────────────────────────────────────────
    # Явные типизированные методы: статичный SQL, читают активную строку → пишут
    # в *_histories с метаполями archived_at/close_reason → удаляют активную (для
    # эпизодов). Всё в переданном курсоре — вызывающий оборачивает в транзакцию,
    # чтобы переезд INSERT→DELETE был атомарным. reason — причина закрытия.
    # Срок, приостановку, отсрочку и квоту снимают хранилища модулей подписок и
    # трафика (столбцы историй — у владельцев таблиц) транзакцией ядра: внутри
    # внешней она её часть, курсор им не нужен; отсюда — только момент снимка
    # (время слоя базы).

    def archive_pause(self, client_id: int, reason: str) -> None:
        """Полностью закрыть паузу: снимок идущего эпизода → историю + удалить
        активную строку (сброс used_days)."""
        with self._tx():
            self._subs.pause_archive(client_id, reason, _now_iso())

    def archive_grace(self, client_id: int, reason: str) -> None:
        """Закрыть эпизод отсрочки: перенести строку client_grace → историю."""
        with self._tx():
            self._subs.grace_archive(client_id, reason, _now_iso())

    def archive_subscription(self, client_id: int, reason: str) -> None:
        """Снять СНИМОК текущей подписки в историю (строку client_subscription НЕ
        удаляем — подписка 1:1 всегда есть, меняется на новый период на месте)."""
        with self._tx():
            self._subs.sub_archive(client_id, reason, _now_iso())

    def archive_quota(self, client_id: int, reason: str) -> None:
        """Снять СНИМОК текущей квоты в историю (строку client_quota НЕ удаляем)."""
        self._tstore.quota_archive(client_id, reason, _now_iso())

    def archive_friend(self, device_id: int, reason: str, cur=None) -> None:
        """Закрыть гостевой доступ: эпизод — в историю, ожидающий код гаснет.
        client_id владельца берём из devices для сшивки. Кому передавали —
        привязкой словом (`telegram:<id>`); сам код в историю не идёт: его в
        базе нет, там хэш."""
        if cur is None:
            with self._tx() as c:
                return self.archive_friend(device_id, reason, c)

        owner = cur.execute(
            "SELECT d.client_id, h.tg_id AS holder_tg FROM devices d "
            f"LEFT JOIN {_CLIENTS_V} h ON h.id = d.holder_client_id WHERE d.id = ?",
            (device_id,)).fetchone()
        if self._ident.claim_of("holder", int(device_id)) is not None:
            who, status = None, "pending"
        elif owner is not None and owner["holder_tg"] is not None:
            who, status = f"telegram:{int(owner['holder_tg'])}", "active"    # держатель — эпизод дружбы
        else:
            return
        # эпизод передачи пишет слой базы: состояние кода передачи — колонка идентичности
        cur.execute(
            """INSERT INTO device_friend_histories
               (device_id, client_id, who, friend_status, archived_at, close_reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (device_id, owner["client_id"] if owner else None, who, status, _now_iso(), reason))
        self._ident.claim_drop_target("holder", int(device_id))

    def archive_block(self, client_id: int, mask: int, reason: str, cur=None) -> None:
        """Записать снятый эпизод блокировки пользователя (какая маска была снята)."""
        if cur is None:
            with self._tx() as c:
                return self.archive_block(client_id, mask, reason, c)

        if not mask:
            return
        cur.execute(
            """INSERT INTO client_block_histories
               (client_id, block_reason, archived_at, close_reason)
               VALUES (?, ?, ?, ?)""",
            (client_id, int(mask), _now_iso(), reason))

    def archive_client_snapshot(self, client_id: int, reason: str, cur=None) -> None:
        """Снимок пользователя перед удалением (identity на момент смерти)."""
        if cur is None:
            with self._tx() as c:
                return self.archive_client_snapshot(client_id, reason, c)

        row = cur.execute(f"SELECT c.* FROM {_CLIENTS_V} c WHERE c.id = ?", (client_id,)).fetchone()
        if row is None:
            return
        who = None if row["tg_id"] is None else f"telegram:{int(row['tg_id'])}"
        cur.execute(
            """INSERT INTO clients_histories
               (client_id, who, name, device_limit, block_reason, is_service,
                created_at, archived_at, close_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], who, row["name"], row["device_limit"],
             row["block_reason"], row["is_service"], row["created_at"],
             _now_iso(), reason))

    def archive_device_snapshot(self, device_id: int, reason: str, cur=None) -> None:
        """Снимок устройства перед удалением."""
        if cur is None:
            with self._tx() as c:
                return self.archive_device_snapshot(device_id, reason, c)

        row = cur.execute(
            "SELECT d.*, t.traffic_limit AS t_limit FROM devices d "
            "JOIN device_traffic t ON t.device_id = d.id WHERE d.id = ?",
            (device_id,)).fetchone()
        if row is None:
            return
        self._devices.archive(row, row["t_limit"], _now_iso(), reason)

    def archived_device_names_by_address(self, addresses) -> dict[str, str]:
        """{адрес: имя} удалённых устройств по адресу — последняя запись истории
        на адрес; адрес без записи в ответ не попадает."""
        return self._devices.archived_names_by_address([str(a) for a in addresses][:64])

    def purge_histories(self, cutoff_iso: str, batch_size: int = 500) -> dict[str, int]:
        """Удалить исторические записи старше cutoff (по archived_at) из ВСЕХ
        таблиц реестра HISTORY_TABLES. Дженерик: имена берутся из своего реестра
        (не из пользовательского ввода), SQL по archived_at универсален и
        безопасен. Удаляем БАТЧАМИ (LIMIT в цикле), чтобы не держать долгую
        блокировку на большой истории. Каждый батч — отдельная короткая транзакция.
        Возвращает {таблица: удалено_строк}."""
        removed: dict[str, int] = {}
        for table in HISTORY_TABLES:
            total = 0
            while True:
                with self._tx() as cur:
                    cur.execute(
                        f"DELETE FROM {table} WHERE rowid IN ("
                        f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                        (cutoff_iso, batch_size))
                    n = cur.rowcount
                total += n
                if n < batch_size:
                    break
            if total:
                removed[table] = total
        return removed
