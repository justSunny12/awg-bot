"""mixin.py — часть пакета schema (см. __init__): SchemaMixin с init_schema,
служебным пользователем и линией базы (db_line)."""
from __future__ import annotations

import logging
import secrets

from awgbot.agent.kernel import migrate as _migrate
from awgbot.agent.kernel import state as _state
from awgbot.agent.kernel import tables as _tables
from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)

from .ddl import statements as _statements
from .selects import LEGACY_SERVICE_CLIENT_NAME, SERVICE_CLIENT_NAME

log = logging.getLogger("awgbot.db")


class SchemaMixin:
    """Инициализация схемы. Требует ядро (_connection/_tx) и _insert_guest
    из ClientsMixin (служебный пользователь)."""

    # ── Инициализация ────────────────────────────────────────────────────────

    def migrate_schema(self) -> _migrate.Report:
        """Довести живую базу до схемы кода односторонними шагами. Зовёт только
        старт службы, до `init_schema` и до любого чтения данных: перед стартом
        обновление берёт снимок данных, по которому шаг откатывают. Провал шага —
        исключение, база остаётся как была."""
        from awgbot.common import config
        return _migrate.run(self._kernel, admin_id=config.ADMIN_ID, schema=tuple(_statements()))

    @staticmethod
    def schema_statements() -> tuple[str, ...]:
        """Операторы схемы кода — те же, что получает шаг схемы на старте службы: ими же
        переводится база резервной копии прежней схемы (над файлом копии, не над этой базой)."""
        return tuple(_statements())

    def init_schema(self) -> None:
        """Создаёт схему пустой базы (сразу последнюю, одной транзакцией),
        гарантирует служебного пользователя и линию базы.

        Схема нормализована (identity/подписка/квота/grace/pause разведены по
        таблицам). Боевую БД не пересоздаём и шагов схемы здесь не исполняем:
        база со схемой старше кода — отказ «сначала запусти сервис» (шаги
        исполняет старт службы — `migrate_schema`), новее кода и созданная не
        до конца — тоже отказ. На базе своей схемы — только идемпотентное
        досоздание. Копии ниже версии совместимости (core/compat) не
        применяются вовсе — схему копии сторожит её версия, а не колонки.
        """
        conn = self._connection()
        _migrate.require_current(conn)
        fresh = _migrate.shape(conn) == "empty"
        # Свежая база — одной транзакцией вместе с номером схемы и с замком записи с первой
        # строки: оборванное создание не оставляет половину таблиц, которую следующий старт
        # принял бы за живую базу прежней схемы. На живой базе операторы ничего не пишут —
        # замок записи ей не нужен (инструмент терминала не ждёт работающую службу).
        with (self._tx(immediate=True) if fresh else self._tx()) as cur:
            for statement in _statements():
                cur.execute(statement)
            conn = self._connection()
            _tables.ensure_state(conn)
            _tables.ensure_identity(conn)
            _tables.ensure_services(conn)
            _tables.ensure_journal(conn)
            if fresh:
                _migrate.stamp(conn)
        self.ensure_twin_unique()
        self._ensure_service_client()
        self._ensure_db_line()
        self._ensure_jrn_meta()
        self._jrn_triggers()                              # первый старт: таблиц до этого не было; соединения других потоков, открытые раньше, — доустановят

    TWIN_UNIQUE_INDEX = "idx_devices_twin_uniq"

    def twin_duplicates(self) -> dict[int, list[int]]:
        """Исходные устройства, у которых двойников больше одного: {id исходного:
        [id двойников по возрастанию]}. Такие пары рождали параллельные
        включения рычага прежних выпусков."""
        out: dict[int, list[int]] = {}
        for r in self._connection().execute(
                "SELECT id, twin_of FROM devices WHERE twin_of IS NOT NULL AND twin_of IN "
                "(SELECT twin_of FROM devices WHERE twin_of IS NOT NULL GROUP BY twin_of HAVING COUNT(*) > 1) "
                "ORDER BY twin_of, id"):
            out.setdefault(int(r["twin_of"]), []).append(int(r["id"]))
        return out

    def ensure_twin_unique(self) -> bool:
        """Единственность двойника — частичным уникальным индексом по twin_of.
        Прежний неуникальный idx_devices_twin снимается: уникальный покрывает
        те же запросы — и тогда, когда уникальный уже стоит: откат на выпуск
        ниже 4.2.0 кладёт прежний заново своим ddl. На базе с дублями индекс
        не встаёт (CREATE отказал бы) — тогда False и строка в журнал, прежний
        остаётся: дубли чистит старт бота (migration_dedup_twins — ему нужен
        awg, которого у базы нет), после чего зовёт снова. Идемпотентно, без
        записи, когда снимать и ставить нечего."""
        conn = self._connection()
        have = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name IN (?, 'idx_devices_twin')",
            (self.TWIN_UNIQUE_INDEX,))}
        if self.TWIN_UNIQUE_INDEX in have:
            if "idx_devices_twin" in have:
                with self._tx() as cur:
                    cur.execute("DROP INDEX IF EXISTS idx_devices_twin")
            return True
        dup = self.twin_duplicates()
        if dup:
            log.warning("переезд: у %d устройств по несколько двойников (%s) — уникальный индекс "
                        "twin_of отложен до расчистки", len(dup),
                        ", ".join(f"{o}: {twins}" for o, twins in sorted(dup.items())[:10]))
            return False
        with self._tx() as cur:
            cur.execute("DROP INDEX IF EXISTS idx_devices_twin")
            cur.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {self.TWIN_UNIQUE_INDEX} "
                        "ON devices(twin_of) WHERE twin_of IS NOT NULL")
        return True

    def _ensure_jrn_meta(self) -> None:
        """Строка эпохи (держатель — этот процесс, пока передачи не было); на
        старте applying — 0: отметка, по ошибке ушедшая в коммит, не должна
        заглушить запрет."""
        with self._tx() as cur:
            cur.execute("INSERT OR IGNORE INTO jrn_meta (id) VALUES (1)")
            cur.execute("UPDATE jrn_meta SET applying = 0 WHERE id = 1 AND applying <> 0")

    DB_LINE_KEY = "db_line"

    def _ensure_db_line(self) -> None:
        """Линия базы — случайная метка, которую база получает один раз и
        уносит с собой при восстановлении: по ней восстановление отличает
        «тот же сервер или его продолжение» от нового сервера и чужой копии."""
        if not _state.get(self._connection(), self.DB_LINE_KEY):
            with self._tx() as c:
                _state.put(c, self.DB_LINE_KEY, secrets.token_hex(8))

    def _ensure_service_client(self) -> None:
        """Служебный пользователь «Устройства без пользователя» — ровно один, создаётся один раз.

        К нему цепляются подхваченные с сервера пиры, пока админ не привяжет их к реальному
        пользователю. У него нет tg_id/периода, is_service=1, и логика уведомлений/
        блокировок его игнорирует. Подписка/квота (1:1) создаются вместе с ним.
        """
        row = self._connection().execute(
            "SELECT id, name FROM clients WHERE is_service = 1 LIMIT 1"
        ).fetchone()
        if row is None:
            with self._tx() as cur:
                cur.execute(
                    """INSERT INTO clients
                       (name, device_limit, activation_status, is_service, created_at)
                       VALUES (?, 0, 'active', 1, ?)""",
                    (SERVICE_CLIENT_NAME, _now_iso()),
                )
                cid = cur.lastrowid
                cur.execute(
                    "INSERT INTO client_subscription (client_id, period_start, "
                    "period_end, period_kind, status) VALUES (?, NULL, NULL, NULL, 'active')",
                    (cid,))
                cur.execute("INSERT INTO client_quota (client_id) VALUES (?)", (cid,))
        elif row[1] == LEGACY_SERVICE_CLIENT_NAME:
            # прежнее имя — только если админ его не менял; имя сверяется тем же SELECT, а не
            # условием UPDATE: пустой UPDATE на каждом старте всё равно открывал бы транзакцию
            # (коммит и сброс кэша доступа). Один раз — и строка в журнал: иначе факт виден только базой
            with self._tx() as cur:
                cur.execute("UPDATE clients SET name = ? WHERE id = ? AND name = ?",
                            (SERVICE_CLIENT_NAME, row[0], LEGACY_SERVICE_CLIENT_NAME))
            log.info("служебная группа «%s» переименована в «%s»", LEGACY_SERVICE_CLIENT_NAME, SERVICE_CLIENT_NAME)
