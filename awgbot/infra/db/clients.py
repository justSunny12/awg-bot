"""clients.py — пользователи: создание/активация, точечные обновления по
нормализованным таблицам, типизированные врайтеры pause/grace, пороги
уведомлений, гостевые профили и имена Telegram.
"""

from __future__ import annotations

from typing import Optional

from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)
from awgbot.agent import models

from .schema import _CLIENT_SELECT, _CLIENTS_V, _client_from_row

# поля профиля, которые теперь живут у идентичности агента: аккаунт Telegram и что он говорит
# об имени — у привязки участника профиля, код приглашения — хэшем в таблице кодов
_IDENTITY_FIELDS = ("tg_id", "invite_code", "tg_name", "tg_name_at", "tg_username")


class ClientsMixin:

    @property
    def _users(self):
        """Хранилище модуля профилей агента: строки `clients` пишет оно (один писатель формы строки)."""
        store = self.__dict__.get("_users_store")
        if store is None:
            from awgbot.agent.users.store import Store
            store = self.__dict__["_users_store"] = Store(self._kernel)
        return store

    # ── Пользователи ─────────────────────────────────────────────────────────

    def create_client(
        self,
        name: str,
        device_limit: int,
        period_start: str,
        period_end: str,
        invite_code: str,
        traffic_limit: int = 0,
        period_kind: Optional[str] = None,
    ) -> int:
        """Создаёт пользователя в статусе pending (ждёт активации инвайта). tg_id пока NULL.
        Заводит сопутствующие 1:1 подписку и квоту. Возвращает id нового пользователя."""
        with self._tx() as cur:
            cid = self._users.insert(name, device_limit, _now_iso())
            self._code_put("profile", cid, invite_code)
            cur.execute(
                "INSERT INTO client_subscription (client_id, period_start, period_end, "
                "period_kind, status) VALUES (?, ?, ?, ?, 'active')",
                (cid, period_start, period_end, period_kind))
            cur.execute(
                "INSERT INTO client_quota (client_id, traffic_limit) VALUES (?, ?)",
                (cid, traffic_limit))
            return cid

    def get_client(self, client_id: int):
        return _client_from_row(self._connection().execute(
            _CLIENT_SELECT + " WHERE c.id = ?", (client_id,)).fetchone())

    def get_client_by_tg(self, tg_id: int):
        return _client_from_row(self._connection().execute(
            _CLIENT_SELECT + " WHERE c.tg_id = ?", (tg_id,)).fetchone())

    def get_client_by_invite(self, invite_code: str):
        """Ищет pending-пользователя по неигашеному инвайт-коду."""
        return _client_from_row(self._connection().execute(
            _CLIENT_SELECT + " WHERE c.id = (SELECT k.target_id FROM claims k WHERE k.code_sha256 = ? "
            "AND k.purpose = 'profile') AND c.activation_status = 'pending'",
            (self._code_sha(invite_code),)).fetchone())

    def list_clients(self, include_service: bool = False,
                     exclude_tg: Optional[int] = None,
                     admin_first_tg: Optional[int] = None,
                     paused_only: bool = False,
                     active_finite_only: bool = False,
                     include_guests: bool = False) -> list:
        """Профили-владельцы. Гости (kind = guest) по умолчанию исключены: у них
        нет подписки, квоты и лимита — проверкам сроков, трафика, спискам админа
        и рассылке там делать нечего."""
        q = _CLIENT_SELECT + " WHERE 1=1"
        params: list = []
        if not include_service:
            q += " AND c.is_service = 0"
        if not include_guests:
            q += " AND c.kind = 'owner'"
        if paused_only:
            q += " AND p.pause_active_since IS NOT NULL"
        if active_finite_only:
            # активированные с конечным периодом — кандидаты проверки сроков;
            # бессрочные и неактивированные в Python отсеивались после полного JOIN
            q += " AND c.activation_status = 'active' AND s.period_end IS NOT NULL"
        if exclude_tg is not None:
            q += " AND (c.tg_id IS NULL OR c.tg_id != ?)"
            params.append(exclude_tg)
        # admin_first_tg: профиль администратора всегда идёт первым в списке.
        if admin_first_tg is not None:
            q += " ORDER BY (c.tg_id = ?) DESC, c.is_service DESC, c.name COLLATE NOCASE"
            params.append(admin_first_tg)
        else:
            q += " ORDER BY c.is_service DESC, c.name COLLATE NOCASE"
        return [_client_from_row(r) for r in
                self._connection().execute(q, params).fetchall()]

    def activate_client(self, client_id: int, tg_id: int) -> None:
        """Привязывает tg_id к пользователю и гасит инвайт-код (одноразовость)."""
        with self._tx(immediate=True) as cur:
            self._profile_bind(cur, client_id, tg_id)
            self._users.state_put(client_id, "active")
            self._code_put("profile", client_id, None)

    # ── идентичность профиля: участник, привязка Telegram, код ────────────────
    # Прежние имена полей (`tg_id`, `tg_name`, `invite_code`) слой базы принимает и отдаёт,
    # как раньше; хранит их идентичность агента. Запись — её хранилищем (`self._ident`).

    @staticmethod
    def _code_sha(code) -> str:
        import hashlib
        return hashlib.sha256(str(code or "").encode("utf-8")).hexdigest()

    def _code_put(self, purpose: str, target: int, code) -> None:
        """Живой код цели: прежний гаснет, новый (если назван) встаёт хэшем. Зовётся в транзакции."""
        try:
            target = int(target)
        except (TypeError, ValueError):
            return                                       # не номер — такой цели нет, как у прежнего `WHERE id = ?`
        self._ident.claim_drop_target(purpose, target)
        if code:
            self._ident.claim_put(self._code_sha(code), purpose, target, "", None, "", _now_iso())

    def _participant_gc(self, cur, pid) -> None:
        """Участник, оставшийся без профиля и без ролей, уходит со своими привязками."""
        if pid is None:
            return
        if cur.execute("SELECT 1 FROM clients WHERE participant_id = ?", (pid,)).fetchone() is None \
                and not self._ident.roles(int(pid)):
            self._ident.participant_drop(int(pid))

    def _profile_bind(self, cur, client_id: int, tg_id) -> None:
        """Профилю — участник с аккаунтом Telegram `tg_id` (None — профиль ничей).
        Аккаунт уже у участника — берётся он; иначе участник заводится. Прежний
        участник профиля, оставшийся ни с чем, убирается."""
        row = cur.execute("SELECT participant_id FROM clients WHERE id = ?", (client_id,)).fetchone()
        if row is None:
            return
        old = row["participant_id"]
        new = None
        if tg_id is not None:
            new = self._ident.owner("telegram", str(int(tg_id)))
            if new is None:
                at = _now_iso()
                new = self._ident.participant_new(at)
                self._ident.bind(new, "telegram", str(int(tg_id)), at)
        if new != old:
            self._users.participant_put(client_id, new)
            self._participant_gc(cur, old)

    def admin_sync(self, tg_id: int) -> bool:
        """Администратор установки — участник с этим аккаунтом Telegram: роль `admin` и
        привязка терминала сервера (`cli:root`) — у него. Пока администратора называет
        окружение установки, роль идёт за ним: свежая установка (шаг схемы на ней не
        исполнялся), смена администратора перенастройкой. Аккаунта у участника ещё нет —
        участник заводится. True — что-то изменилось. Отказ записи (решения этой базы
        сейчас пишет вторая сторона) пробрасывается: решает вызывающий."""
        if not tg_id:
            return False
        changed = False
        with self._tx(immediate=True) as cur:
            subject = str(int(tg_id))
            pid = self._ident.owner("telegram", subject)
            at = _now_iso()
            if pid is None:
                pid = self._ident.participant_new(at)
                self._ident.bind(pid, "telegram", subject, at)
                changed = True
            prev = self._ident.holder("admin")
            if prev != pid:
                if prev is not None:
                    self._ident.ungrant(prev, "admin")
                self._ident.grant(pid, "admin")
                changed = True
            root = self._ident.owner("cli", "root")
            if root != pid:
                if root is not None:
                    self._ident.unbind("cli", "root")
                self._ident.bind(pid, "cli", "root", at)
                changed = True
            if prev is not None and prev != pid:
                self._participant_gc(cur, prev)
        return changed

    def _profile_label(self, cur, client_id: int, fields: dict) -> None:
        """Имя, короткое имя и отметка сверки — у основной привязки Telegram участника профиля."""
        row = cur.execute(
            "SELECT MIN(i.id) AS id FROM clients c JOIN identities i ON i.participant_id = c.participant_id "
            "AND i.provider = 'telegram' WHERE c.id = ?", (client_id,)).fetchone()
        if row is None or row["id"] is None:
            return                                       # у профиля нет аккаунта — имени взяться неоткуда
        cols = {"tg_name": "label", "tg_username": "handle", "tg_name_at": "seen_at"}
        sets = ", ".join(f"{cols[k]} = ?" for k in fields)
        values = [("" if v is None and k != "tg_name_at" else v) for k, v in fields.items()]
        cur.execute(f"UPDATE identities SET {sets} WHERE id = ?", (*values, int(row["id"])))

    # Карта: поле → (таблица, ключевая-колонка, ленивая-ли). Ленивые (grace/pause)
    # создаются строкой при первой записи. Идентити-поля — в clients.
    _CLIENT_FIELD_TABLE = {
        # clients
        "name": "clients", "device_limit": "clients",
        "activation_status": "clients", "block_reason": "clients",
        "routing_allowed": "clients", "kind": "clients",
        # client_subscription
        "period_start": "client_subscription", "period_end": "client_subscription",
        "period_kind": "client_subscription", "status": "client_subscription",
        "notified_thresholds": "client_subscription",
        # client_quota
        "traffic_limit": "client_quota", "bonus_bytes": "client_quota",
        "bonus_granted_month": "client_quota", "traffic_notified": "client_quota",
        # client_grace (ленивая)
        "grace_used": "client_grace", "grace_pending_cut": "client_grace",
        # client_pause (ленивая)
        "pause_active_since": "client_pause", "pause_reserved_days": "client_pause",
        "pause_used_days": "client_pause", "pause_balance_days": "client_pause",
        "pause_mode": "client_pause",
        "pause_saved_end": "client_pause", "resume_code": "client_pause",
    }
    _CLIENT_LAZY = {"client_grace", "client_pause"}
    _CLIENT_KEY = {"clients": "id", "client_subscription": "client_id",
                   "client_quota": "client_id", "client_grace": "client_id",
                   "client_pause": "client_id"}

    # ── Типизированные врайтеры процессов (pause/grace/friend) ───────────────
    # Явная альтернатива update_client_fields(pause_*=...): принимают доменный
    # под-объект целиком, делают семантику видимой в вызывающем коде. clear_*
    # удаляют ленивую строку (технический сброс; аудит идёт отдельно archive_*).

    def save_pause(self, client_id: int, pause: "models.PauseState") -> None:
        """Upsert строки паузы из доменного объекта (ленивая 1:1)."""
        with self._tx() as cur:
            cur.execute(
                """INSERT INTO client_pause
                   (client_id, pause_active_since, pause_reserved_days,
                    pause_used_days, pause_balance_days, pause_mode, pause_saved_end,
                    resume_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(client_id) DO UPDATE SET
                     pause_active_since=excluded.pause_active_since,
                     pause_reserved_days=excluded.pause_reserved_days,
                     pause_used_days=excluded.pause_used_days,
                     pause_balance_days=excluded.pause_balance_days,
                     pause_mode=excluded.pause_mode,
                     pause_saved_end=excluded.pause_saved_end,
                     resume_code=excluded.resume_code""",
                (client_id, pause.active_since, pause.reserved_days,
                 pause.used_days, pause.balance_days, str(pause.mode) if pause.mode else None,
                 pause.saved_end, pause.resume_code))

    def set_pause_balance(self, client_id: int, days: int) -> None:
        """Счёт дней паузы — отдельно от эпизода: строка паузы ленивая, и
        после сброса периода (archive_pause удаляет её) баланс кладётся заново."""
        with self._tx() as cur:
            cur.execute(
                """INSERT INTO client_pause (client_id, pause_balance_days) VALUES (?, ?)
                   ON CONFLICT(client_id) DO UPDATE SET pause_balance_days=excluded.pause_balance_days""",
                (client_id, max(0, int(days))))

    def client_mask_apply(self, client_id: int, or_bits: int = 0, and_bits: int = -1) -> int:
        """block_reason пользователя = (block_reason | or_bits) & and_bits одним UPDATE;
        возвращает новую маску."""
        mask = self._users.mask(int(client_id), int(or_bits), int(and_bits))
        return 0 if mask is None else mask

    def update_client_fields(self, client_id: int, **fields) -> None:
        """Точечное обновление полей пользователя с маршрутизацией по нормализованным
        таблицам. Ленивые таблицы (grace/pause) создаются строкой при первой
        записи (INSERT OR IGNORE), затем UPDATE. Всё — в одной транзакции."""
        # поля идентичности — своим путём (участник, привязка, код), остальные — по таблицам
        ident = {k: fields.pop(k) for k in _IDENTITY_FIELDS if k in fields}
        if ident:
            with self._tx(immediate=True) as cur:
                if "tg_id" in ident:
                    self._profile_bind(cur, client_id, ident["tg_id"])
                if "invite_code" in ident:
                    self._code_put("profile", client_id, ident["invite_code"])
                label = {k: ident[k] for k in ("tg_name", "tg_username", "tg_name_at") if k in ident}
                if label:
                    self._profile_label(cur, client_id, label)
                if fields:
                    self.update_client_fields(client_id, **fields)   # вложенная транзакция — тем же коммитом
            return
        # сгруппировать поля по таблицам
        by_table: dict[str, dict] = {}
        for k, v in fields.items():
            table = self._CLIENT_FIELD_TABLE.get(k)
            if table is None:
                # неизвестное поле — почти всегда опечатка вызывающего; молча
                # проглотить = тихо потерять запись. Падаем громко.
                raise ValueError(f"update_client_fields: неизвестное поле {k!r}")
            by_table.setdefault(table, {})[k] = v
        if not by_table:
            return
        with self._tx() as cur:
            for table, cols in by_table.items():
                key = self._CLIENT_KEY[table]
                if table in self._CLIENT_LAZY:
                    # гарантировать строку ленивой таблицы
                    cur.execute(
                        f"INSERT OR IGNORE INTO {table} ({key}) VALUES (?)", (client_id,))
                assignments = ", ".join(f"{c} = ?" for c in cols)
                values = list(cols.values()) + [client_id]
                cur.execute(f"UPDATE {table} SET {assignments} WHERE {key} = ?", values)

    def delete_client(self, client_id: int, archive_reason: str = "deleted", *, keep_participant: bool = False) -> None:
        """Удаляет пользователя. Устройства уносятся каскадом (ON DELETE CASCADE).
        Служебного пользователя удалять нельзя. Перед удалением — снимки в историю
        (пользователь + все его устройства + их friend-эпизоды), если archive_reason
        задан (None у технических откатов). `keep_participant` — участник профиля
        остаётся, даже оставшись ни с чем: им распоряжается вызывающий (держатель,
        ставший владельцем, активирует им другой профиль)."""
        row = self.get_client(client_id)
        if row and row.is_service:
            raise ValueError("Нельзя удалить служебного пользователя")
        with self._tx() as cur:
            if archive_reason:
                for dr in cur.execute("SELECT id FROM devices WHERE client_id = ?",
                                      (client_id,)).fetchall():
                    self.archive_friend(dr["id"], archive_reason, cur)
                    self.archive_device_snapshot(dr["id"], archive_reason, cur)
                # закрыть/снять все эпизоды пользователя на момент смерти — иначе
                # CASCADE унесёт их без следа в аудите
                self.archive_subscription(client_id, archive_reason, cur)
                self.archive_quota(client_id, archive_reason, cur)
                self.archive_pause(client_id, archive_reason, cur)
                self.archive_grace(client_id, archive_reason, cur)
                self.archive_client_snapshot(client_id, archive_reason, cur)
            owner = cur.execute("SELECT participant_id FROM clients WHERE id = ?", (client_id,)).fetchone()
            self._ident.claim_drop_target("profile", int(client_id))
            for dr in cur.execute("SELECT id FROM devices WHERE client_id = ?", (client_id,)).fetchall():
                self._ident.claim_drop_target("holder", int(dr["id"]))    # коды передачи устройств уходят с ними
            cur.execute("DELETE FROM clients WHERE id = ?", (client_id,))
            if owner is not None and not keep_participant:
                self._participant_gc(cur, owner["participant_id"])

    # ── Пороги уведомлений (запечатаны: наружу — множество int) ───────────────

    def get_notified(self, client_id: int) -> set[int]:
        """Возвращает множество уже отправленных порогов (в днях/условных единицах).

        Внутреннее представление — CSV-строка; наружу отдаём set[int], чтобы
        остальной код не знал про сериализацию. Если однажды заменим на отдельную
        таблицу — меняются только get_notified/add_notified/reset_notified.
        """
        row = self._connection().execute(
            "SELECT notified_thresholds FROM client_subscription WHERE client_id = ?",
            (client_id,)).fetchone()
        if not row or not row["notified_thresholds"]:
            return set()
        return {int(x) for x in row["notified_thresholds"].split(",") if x.strip()}

    def add_notified(self, client_id: int, threshold: int) -> None:
        """Добавляет порог в множество отправленных (идемпотентно)."""
        with self._tx(immediate=True):      # чтение и запись CSV — под одним замком
            current = self.get_notified(client_id)
            if threshold in current:
                return
            current.add(threshold)
            # Храним отсортированно для читабельности файла БД при отладке.
            csv = ",".join(str(x) for x in sorted(current))
            self.update_client_fields(client_id, notified_thresholds=csv)

    def reset_notified(self, client_id: int) -> None:
        """Обнуляет отправленные пороги (вызывается при создании нового периода)."""
        self.update_client_fields(client_id, notified_thresholds="")

    def get_traffic_notified(self, client_id: int) -> set[str]:
        """Множество уже отправленных трафик-уведомлений (строковые метки:
        'cli80','cli_over','bonus','dev80:{id}','dev_over:{id}'). Сбрасывается
        1-го числа вместе с накоплением. CSV внутри — set[str] наружу."""
        row = self._connection().execute(
            "SELECT traffic_notified FROM client_quota WHERE client_id = ?",
            (client_id,)).fetchone()
        if not row or not row["traffic_notified"]:
            return set()
        return {x for x in row["traffic_notified"].split(",") if x.strip()}

    def add_traffic_notified(self, client_id: int, marker: str) -> None:
        """Помечает трафик-уведомление отправленным (идемпотентно)."""
        with self._tx(immediate=True):      # чтение и запись CSV — под одним замком
            cur = self.get_traffic_notified(client_id)
            if marker in cur:
                return
            cur.add(marker)
            self.update_client_fields(client_id, traffic_notified=",".join(sorted(cur)))

    def remove_traffic_notified(self, client_id: int, marker: str) -> None:
        """Снять одну трафик-метку: уведомление сможет прийти снова после
        поднятия лимита и повторного исчерпания (идемпотентно)."""
        with self._tx(immediate=True):      # чтение и запись CSV — под одним замком
            cur = self.get_traffic_notified(client_id)
            if marker not in cur:
                return
            cur.discard(marker)
            self.update_client_fields(client_id, traffic_notified=",".join(sorted(cur)))

    def set_tg_identity(self, client_id: int, name: str, username: str) -> None:
        """Имя и username Telegram-аккаунта на профиле и момент сверки — одной
        записью (её делают middleware по входящему сообщению и суточная задача)."""
        from awgbot.util import timeutil
        self.update_client_fields(client_id, tg_name=name, tg_username=username,
                                  tg_name_at=timeutil.now_iso())

    def reset_traffic_notified(self, client_id: int) -> None:
        """Сброс трафик-меток (1-го числа, новый месяц)."""
        self.update_client_fields(client_id, traffic_notified="")

    _service_client_id: Optional[int] = None      # за жизнь процесса не меняется

    def get_service_client_id(self) -> int:
        if self._service_client_id is not None:
            return self._service_client_id
        found = self._users.service()
        if found is None:
            raise RuntimeError("Служебный клиент не инициализирован — вызовите init_schema()")
        self._service_client_id = found
        return self._service_client_id

    def find_client_by_resume_code(self, code: str) -> "Optional[int]":
        """id пользователя с активной паузой и данным resume-кодом (или None).
        Матч только по активной паузе (pause_active_since NOT NULL) — код вне
        паузы недействителен. Точное сравнение (без LIKE), код чувствителен к
        регистру."""
        if not code:
            return None
        row = self._connection().execute(
            "SELECT client_id FROM client_pause "
            "WHERE resume_code = ? AND pause_active_since IS NOT NULL LIMIT 1",
            (code,)).fetchone()
        return row["client_id"] if row else None

    # ── Гости и имена Telegram ───────────────────────────────────────────────

    def clients_needing_tg_name(self, older_than_iso: str) -> list:
        """Профили с Telegram-аккаунтом, чьё имя аккаунта не знаем или знаем
        давно (tg_name_at < порога) — кандидаты фонового обновления через
        get_chat. Гости включены: их имя показывается владельцу."""
        return [_client_from_row(r) for r in self._connection().execute(
            _CLIENT_SELECT + " WHERE c.tg_id IS NOT NULL AND c.is_service = 0 "
            "AND (c.tg_name = '' OR c.tg_name_at IS NULL OR c.tg_name_at < ?) "
            "ORDER BY c.id", (older_than_iso,)).fetchall()]

    @staticmethod
    def _insert_guest(cur, tg_id: int, name: str) -> int:
        """Строки гостевого профиля: clients + пустые подписка и квота (у гостя
        их нет, но 1:1-таблицы обязаны существовать). Возвращает id."""
        cur.execute(
            """INSERT INTO clients (name, device_limit, activation_status, is_service, created_at, kind)
               VALUES (?, 0, 'active', 0, ?, 'guest')""",
            (name, _now_iso()))
        cid = cur.lastrowid
        cur.execute("INSERT INTO client_subscription (client_id, status) VALUES (?, 'active')", (cid,))
        cur.execute("INSERT INTO client_quota (client_id) VALUES (?)", (cid,))
        return cid

    def create_guest_profile(self, name: str) -> int:
        """Гостевой профиль без участника — его даёт вызывающий в той же транзакции."""
        with self._tx(immediate=True) as cur:
            return self._insert_guest(cur, None, name)

    def create_guest_client(self, tg_id: int, name: str) -> int:
        """Гостевой профиль: без подписки и лимита, сразу
        активен — держит переданные устройства одного владельца."""
        with self._tx(immediate=True) as cur:
            cid = self._insert_guest(cur, tg_id, name)
            self._profile_bind(cur, cid, tg_id)
            return cid

    # ── Чтения по соединению с файлом базы (копия, снимок, база рядом) ────────
    # Планировщику восстановления и сверке слияния нужна другая база, а не эта:
    # Database над ней не открывают (ядро поставило бы на соединение триггеры
    # журнала и крючки коммита этого процесса), но где у профиля
    # Telegram-аккаунт — знает только слой базы.

    @staticmethod
    def profiles_besides_tg(con, tg_id: int) -> int:
        """Профили (кроме служебного), не привязанные к этому Telegram-аккаунту."""
        return int(con.execute(f"SELECT COUNT(*) FROM {_CLIENTS_V} c WHERE c.is_service = 0 "
                               "AND (c.tg_id IS NULL OR c.tg_id != ?)", (tg_id,)).fetchone()[0])

    @staticmethod
    def client_tgs(con) -> dict[int, tuple]:
        """{id профиля: (Telegram-аккаунт или None, имя профиля)} — все профили."""
        return {int(r[0]): (r[1], r[2]) for r in con.execute(f"SELECT c.id, c.tg_id, c.name FROM {_CLIENTS_V} c")}

    def any_active_resume_code(self) -> bool:
        """Есть ли кому присылать код: активная пауза с resume_code. Пока нет —
        опрашивать почту незачем."""
        row = self._connection().execute(
            "SELECT 1 FROM client_pause WHERE pause_active_since IS NOT NULL "
            "AND resume_code IS NOT NULL AND resume_code != '' LIMIT 1").fetchone()
        return row is not None
