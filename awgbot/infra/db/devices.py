"""devices.py — устройства (AWG-пиры): создание, видимость в окне переезда,
держатели и приглашения, когорта переезда, шлюз, точечные обновления,
аллокация IP.

Запросы — у хранилищ модулей-владельцев таблиц (устройства, трафик, слоты,
переезд, идентичность); здесь — прежние имена, транзакции, кэш интерфейсов и
решение, видна ли новая запись пары (состояние переезда держит слой базы).
"""

from __future__ import annotations

from typing import Optional

from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)

from .schema import _device_from_row, _gateway_from_row


class DevicesMixin:

    @property
    def _devices(self):
        """Хранилище модуля устройств агента: записи `devices` и их истории пишет оно."""
        store = self.__dict__.get("_devices_store")
        if store is None:
            from awgbot.agent.devices.store import Store
            store = self.__dict__["_devices_store"] = Store(self._kernel)
        return store

    @property
    def _slots(self):
        """Хранилище модуля слотов агента: строки `gateways` пишет оно."""
        store = self.__dict__.get("_slots_store")
        if store is None:
            from awgbot.agent.slots.store import Store
            store = self.__dict__["_slots_store"] = Store(self._kernel)
        return store

    @property
    def _cohort(self):
        """Хранилище модуля переезда агента: когорту переезда пишет оно."""
        store = self.__dict__.get("_migration_store")
        if store is None:
            from awgbot.agent.migration.store import Store
            store = self.__dict__["_migration_store"] = Store(self._kernel)
        return store

    # ── Устройства ───────────────────────────────────────────────────────────

    def create_device(
        self,
        client_id: int,
        name: str,
        public_key: str,
        preshared_key: str,
        address: str,
        private_key: Optional[str] = None,
        traffic_limit: int = 0,
        iface: str = "",
        twin_of: Optional[int] = None,
        block_reason: int = 0,
    ) -> int:
        """Создаёт устройство. Без private_key — чужой пир из конфига (ключа у нас нет).
        Заводит сопутствующую 1:1 строку счётчиков. Возвращает id устройства.

        block_reason параметром, а не всегда нулём: двойник заблокированного
        устройства обязан родиться заблокированным. Ждать ближайшего
        reconcile_blocks значило бы дарить окно в минуты, за которое переезд
        оказывается амнистией.
        """
        self.__dict__.pop("_ifaces_cache", None)
        with self._tx():
            did = self._devices.insert(client_id, name, private_key, public_key, preshared_key, address,
                                       int(block_reason), iface or "", twin_of, _now_iso())
            self._tstore.counters_new(did, traffic_limit)
            return did

    def get_device(self, device_id: int):
        return _device_from_row(self._devices.row_of(device_id))

    def get_device_by_friend_code(self, code: str):
        return _device_from_row(self._devices.row_by_friend_code(self._code_sha(code)))

    def list_held_devices(self, client_id: int) -> list:
        """Переданные устройства, которые держит профиль (чужие, но управляет он).
        По одной строке на устройство — то же правило видимости, что у списка
        владельца: активная связь при рождении двойника копируется на обе
        строки, и без фильтра друг видел бы устройство дважды — и мог бы
        вытащить конфиг уходящего интерфейса."""
        return [_device_from_row(r) for r in
                self._devices.rows_held(client_id, self.migration_visibility_running())]

    def profiles_of_participant(self, participant: int) -> tuple[Optional[int], Optional[int], str]:
        """Что принадлежит участнику: (свой профиль, профиль-держатель, имя профиля). Профиль у
        участника один. Обычный — свой; он же и держатель, если профилю передавали устройства.
        Профиль вида «гость» — только держатель. Служебный никому не принадлежит."""
        r = self._users.participant_profile(int(participant))
        if r is None:
            return None, None, ""
        pid, name = int(r["id"]), str(r["name"] or "")
        if r["kind"] == "guest":
            return None, pid, name
        return pid, (pid if self._devices.holds(pid) else None), name

    def set_device_holder(self, device_id: int, holder_client_id: Optional[int]) -> None:
        """Назначить держателя (None — устройство снова своё у владельца).
        Ожидающее приглашение при этом снимается: оно исполнено или отменено."""
        with self._tx():
            self._devices.put(int(device_id), {"holder_client_id": holder_client_id})
            self._code_put("holder", device_id, None)

    def set_device_friend(self, device_id: int, *, friend_code=None, friend_status=None) -> None:
        """Ожидающее приглашение на устройстве. Ленивая 1:1: оба поля пусты —
        строку удаляем (приглашения нет); иначе upsert."""
        with self._tx():
            # ожидающее приглашение — живой код передачи у идентичности; без кода его нет
            self._code_put("holder", device_id, friend_code if friend_status is not None else None)

    def move_device_friend(self, source_id: int, target_id: int) -> bool:
        """Ожидающее приглашение устройства `source_id` теперь ведёт на `target_id`
        (двойник переезда и обратно): ссылка у человека прежняя. Код из базы не
        прочитать — в ней хэш, — поэтому переносится сама запись кода. Приглашение
        у `target_id` уже было — гаснет оно. False — у `source_id` приглашения нет."""
        with self._tx(immediate=True):
            row = self._ident.claim_of("holder", int(source_id))
            if row is None:
                return False
            if int(source_id) != int(target_id):
                self._ident.claim_drop_target("holder", int(target_id))
                self._ident.claim_retarget(str(row["code_sha256"]), int(target_id))
            return True

    def list_devices(self, client_id: int, all_rows: bool = False) -> list:
        """Устройства профиля — ПО ОДНОЙ строке на устройство.

        В окне переезда каждое устройство представлено парой строк на двух
        интерфейсах. Показывать обе значит показать человеку шесть устройств
        вместо трёх, а выдать конфиг не той — вручить пира уходящего интерфейса.
        Поэтому видимость решается здесь, а не у двенадцати вызывающих: пропусти
        одного — и он покажет лишнее или выдаст не то.

        Идёт переезд → видна НОВАЯ строка пары. Не идёт → СТАРАЯ: так выглядит
        состояние после отмены, где двойники живы, но выдаются старые конфиги.
        После завершения пар нет вовсе (twin_of обнулён), и правило вырождается.

        all_rows=True — для тех, кому нужны обе: потребление в окне размазано по
        паре, и лимит, посчитанный по одной строке, дал бы двойную квоту.
        """
        running = None if all_rows else self.migration_visibility_running()
        return [_device_from_row(r) for r in self._devices.rows_of(client_id, running)]

    def list_all_devices(self) -> list:
        return [_device_from_row(r) for r in self._devices.rows_all()]

    # ── Когорта переезда ─────────────────────────────────────────────────────

    def cohort_set(self, device_ids) -> None:
        """Заморозить когорту. Идемпотентно: повторное включение рычага после
        сбоя на середине не задваивает и не теряет."""
        self._cohort.cohort_put(device_ids)

    def cohort_ids(self) -> set[int]:
        """id старых устройств когорты. Удалённые выпадают сами — ON DELETE
        CASCADE: устройство, снесённое в окне, не должно вечно держать
        знаменатель и делать завершение недостижимым."""
        return self._cohort.cohort()

    def cohort_clear(self) -> None:
        self._cohort.cohort_drop()

    def twins_by_origin(self) -> dict[int, int]:
        """twin_of → id двойника. Одним запросом вместо обхода: пара нужна и
        прогрессу, и слиянию истории, и парным операциям."""
        return self._devices.twins()

    def normalize_default_iface(self, default: str) -> int:
        """Схлопнуть явное значение iface, равное дефолтному, в пустую строку.

        Эндшпиль переезда: админ переключает awg.interface на новый и
        перезапускает бота — с этого момента явное 'awg1' и пустое '' значат
        одно и то же, а две записи одного смысла это тот класс расхождения,
        который здесь уже стрелял. Зовётся на старте; вне эндшпиля — ноль строк,
        холостой UPDATE.
        """
        with self._tx():
            return self._devices.iface_normalize(default)

    def distinct_ifaces(self) -> list[str]:
        """Сырые значения devices.iface, встречающиеся в базе. Пустая строка в
        выдаче остаётся пустой: разрешать её в имя — дело awg.iface_of, здесь мы
        не знаем и не должны знать, какой интерфейс сейчас дефолтный."""
        import time as _t
        cached = getattr(self, "_ifaces_cache", None)
        if cached and _t.monotonic() - cached[0] < 60:
            return list(cached[1])
        out = self._devices.ifaces()
        self._ifaces_cache = (_t.monotonic(), out)
        return list(out)

    def count_devices(self, client_id: int) -> int:
        """Столько устройств у человека с его точки зрения — по видимым строкам.
        Считать пары значило бы упереться в лимит вдвое раньше, чем следует.
        COUNT, а не len(list_devices): без JOIN и без сборки моделей.

        ШЛЮЗ СЧИТАЕТСЯ. Прежде он вычитался, и счётчик расходился со списком:
        «устройств добавлено 5», а в списке шесть строк. Шлюзом может быть
        только устройство админа, а его профиль безлимитный — прятать одну
        строку ради лимита, которого нет, незачем.
        """
        return self._devices.count(int(client_id), self.migration_visibility_running())

    def device_mask_apply(self, device_id: int, or_bits: int = 0, and_bits: int = -1) -> int:
        """block_reason = (block_reason | or_bits) & and_bits — одним UPDATE:
        чтение-изменение-запись из двух потоков теряло бит. Возвращает новую маску."""
        mask = self._devices.mask(int(device_id), int(or_bits), int(and_bits))
        return 0 if mask is None else mask

    def blocked_addresses(self) -> list[str]:
        """Адреса устройств с любой причиной блокировки — для реконсиляции DROP."""
        return self._devices.blocked_addresses()

    def pending_twins(self) -> list:
        """Двойники переезда без единого хендшейка — те, кого ждёт окно."""
        return [_device_from_row(r) for r in self._devices.rows_pending_twins()]

    def admin_device_addresses(self, admin_tg_id: int) -> list[str]:
        """Адреса (10.8.1.X) всех устройств, чей владелец — админ (по tg_id).
        Источник вайтлиста для пер-пирного SSH-к-хосту (reconcile_ssh_access).
        Служебный пользователь («устройства без профиля») исключён явно: сегодня у него
        нет tg_id, но SSH-вайтлист не должен зависеть от этого неявно."""
        return self._devices.admin_addresses(admin_tg_id)

    def device_names_by_address(self, addresses) -> dict[str, str]:
        """{адрес: имя} живых устройств по списку адресов (как в ADMIN_IPS)."""
        return self._devices.names_by_address([str(a) for a in addresses][:64])

    _DEVICE_FIELD_TABLE = {
        "name": "devices", "private_key": "devices",
        "block_reason": "devices", "client_id": "devices",
        "routing_on": "devices", "holder_client_id": "devices",
        "iface": "devices", "twin_of": "devices",
        "public_key": "devices", "preshared_key": "devices", "address": "devices",
        "traffic_limit": "device_traffic", "traffic_rx_month": "device_traffic",
        "traffic_tx_month": "device_traffic", "traffic_rx_period": "device_traffic",
        "traffic_tx_period": "device_traffic", "last_handshake": "device_traffic",
        "missing_count": "device_traffic",
    }

    def update_device_fields(self, device_id: int, **fields) -> None:
        if "iface" in fields:
            self.__dict__.pop("_ifaces_cache", None)
        """Точечное обновление полей устройства с маршрутизацией: identity/crypto →
        devices, счётчики/лимит → device_traffic. Одна транзакция."""
        by_table: dict[str, dict] = {}
        for k, v in fields.items():
            table = self._DEVICE_FIELD_TABLE.get(k)
            if table is None:
                raise ValueError(f"update_device_fields: неизвестное поле {k!r}")
            by_table.setdefault(table, {})[k] = v
        if not by_table:
            return
        with self._tx() as cur:
            for table, cols in by_table.items():
                if table == "devices":
                    self._devices.put(device_id, cols)
                    continue
                self._tstore.columns_put(table, device_id, cols)     # счётчики и предел — у модуля трафика
            if "last_handshake" in fields and fields["last_handshake"]:
                self._jrn_counts(cur, [(device_id, 0, 0, 0, 0, _hs_int(fields["last_handshake"]))])
            # рукопожатие пишет каждый опрос — счётчик; остальные поля — данные (отметка — после записи)
            self._tx_note(self._TX_COUNTERS if set(fields) <= {"last_handshake"} else self._TX_DATA)

    def claim_first_handshake(self, device_id: int, value: str) -> bool:
        """Записать ПЕРВЫЙ хендшейк устройства; True — только тому, кто записал.

        За этой строкой следят два такта — частый тик переезда и пятиминутный
        опрос трафика, — а «увидел впервые» обязано достаться ровно одному:
        иначе человек получит два одинаковых поздравления. Соединения у потоков
        РАЗНЫЕ (threading.local), так что гонка настоящая, а не теоретическая.

        Условие живёт в самом UPDATE, а не в проверке перед ним: между «прочитал
        пусто» и «записал» второй поток успевает сделать то же самое.
        """
        with self._tx() as cur:
            won = self._tstore.first_handshake(device_id, value)
            if won:
                self._jrn_counts(cur, [(device_id, 0, 0, 0, 0, _hs_int(value))])
            return won

    def missing_counts(self) -> dict[int, int]:
        """Счёт пропаж пира по устройствам, одним запросом — на проход сверки пиров."""
        return self._tstore.missing_counts()

    # ── слоты шлюзов условной маршрутизации ───────
    # Порядок везде один: предпочтительный первым, затем по номеру слота
    # (хранилище модуля слотов). Он же решает споры — кандидат на переключение,
    # одна подсеть у двух слотов.

    def gateways(self) -> list:
        return [_gateway_from_row(r) for r in self._slots.all()]

    def gateway(self, slot_id: int):
        return _gateway_from_row(self._slots.get(int(slot_id)))

    def gateway_by_device(self, device_id: int):
        """Слот устройства; в окне переезда двойник находит слот по оригиналу пары."""
        return _gateway_from_row(self._slots.of_device(int(device_id)))

    def gateway_add(self, device_id: int, link_if: str, link_port: int, link_cidr: str,
                    *, preferred: bool = False, slot_id: Optional[int] = None):
        """Новый слот: номер — следующий свободный (или заданный), предпочтительный
        — если попросили или это первый слот вовсе."""
        with self._tx():
            if slot_id is None:
                slot_id = self._slots.next_id()
            first = self._slots.empty()
            if preferred or first:
                self._slots.preferred_clear()
            self._slots.insert(int(slot_id), int(device_id), link_if, int(link_port), link_cidr,
                               bool(preferred or first), _now_iso())
        return self.gateway(slot_id)

    def gateway_update(self, slot_id: int, **fields) -> None:
        """Точечное обновление: device_id (финал переезда), lan_subnets (список
        или строка), label."""
        allowed = {"device_id", "lan_subnets", "label", "link_port", "lan_mode"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"gateway_update: неизвестные поля {sorted(bad)}")
        if not fields:
            return
        if "lan_subnets" in fields and not isinstance(fields["lan_subnets"], str):
            fields["lan_subnets"] = " ".join(str(n) for n in fields["lan_subnets"])
        with self._tx():
            self._slots.put(int(slot_id), fields)

    def gateway_set_preferred(self, slot_id: Optional[int]) -> None:
        """Снять галочку со всех и поставить одному (None — только снять), одной
        транзакцией: частичный уникальный индекс не даст двух даже на миг."""
        with self._tx():
            self._slots.preferred_clear()
            if slot_id is not None:
                self._slots.preferred_put(int(slot_id))

    def gateway_delete(self, slot_id: int) -> None:
        with self._tx():
            self._slots.delete(int(slot_id))

    def twin_of_device(self, device_id: int):
        """Двойник устройства в окне переезда, если есть."""
        return _device_from_row(self._devices.row_twin(device_id))

    def get_device_by_pubkey(self, public_key: str):
        return _device_from_row(self._devices.row_by_pubkey(public_key))

    def delete_device(self, device_id: int, archive_reason: str = "deleted") -> None:
        """Удаляет устройство. Перед удалением — снимок в историю + закрытие
        friend-эпизода, если archive_reason задан (None у технических откатов)."""
        with self._tx() as cur:
            if archive_reason:
                self.archive_friend(device_id, archive_reason, cur)
                self.archive_device_snapshot(device_id, archive_reason, cur)
            self._devices.delete(int(device_id))

    def reassign_device(self, device_id: int, new_client_id: int) -> None:
        """Привязка устройства без профиля к реальному пользователю."""
        self.update_device_fields(device_id, client_id=new_client_id)

    # ── Аллокация IP ─────────────────────────────────────────────────────────

    def allocate_ip(
        self,
        subnet_prefix: str = "10.8.1",
        occupied_extra: Optional[set[str]] = None,
        start_host: int = 1,
        end_host: int = 254,
    ) -> str:
        """Возвращает первый свободный адрес вида {subnet_prefix}.N.

        Занятые адреса берём из БД И из occupied_extra (адреса из живого awg0.conf,
        чтобы учесть пиры, которых может ещё не быть в БД). Это важно:
        приложение и бот делят один пул и одну логику «первый свободный», поэтому
        источником занятости должен быть реальный конфиг, а не только БД.

        start_host=1 — у прежней раскладки сервер занимает .0, пользователи — с .1.
        """
        occupied: set[str] = self._devices.addresses()
        if occupied_extra:
            occupied |= occupied_extra
        for n in range(start_host, end_host + 1):
            candidate = f"{subnet_prefix}.{n}"
            if candidate not in occupied:
                return candidate
        raise RuntimeError("Пул IP исчерпан")


def _hs_int(v) -> int | None:
    """Рукопожатие для пачки счётчиков — unix-время числом (максимум у получателя)."""
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
