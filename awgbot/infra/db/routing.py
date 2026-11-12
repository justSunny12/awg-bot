"""routing.py — условная маршрутизация: личные списки доменов, наборы адресов
для ipset, устройства и счётчики субъекта.

Личные списки — таблица модуля маршрутизации агента: строки пишет и читает его
хранилище (`agent/routing/store.py`), здесь — прежние имена над ним. Выборки по
устройствам и профилям (режим — колонка записи устройства, разрешение — профиля)
ведёт хранилище модуля устройств.

Администратор в выборках — либо его профиль (`admin_profile`, так спрашивает
модуль маршрутизации: кто администратор — отвечает идентичность), либо, как
прежде, номер его аккаунта Telegram (`admin_tg_id`).
"""

from __future__ import annotations

from typing import Optional

from awgbot.util.timeutil import now_iso as _now_iso  # единый источник времени (хранение — UTC+3)

from .schema import _device_from_row


class RoutingMixin:

    @property
    def _routing(self):
        """Хранилище модуля маршрутизации агента: строки личных списков пишет оно."""
        store = self.__dict__.get("_routing_store")
        if store is None:
            from awgbot.agent.routing.store import Store
            store = self.__dict__["_routing_store"] = Store(self._kernel)
        return store

    # ── Условная маршрутизация ───────────────────────────────────────────────
    # Личные списки доменов и выборка адресов для реконсиляции наборов ipset.
    # Базовая часть (национальные зоны) здесь не живёт: она статична и лежит в
    # conf — в БД хранится только то, что завёл пользователь.

    # Все методы личных списков принимают РЕЖИМ. Списки у режимов раздельные:
    # запись означает «исключение из умолчания», а умолчания противоположны, и
    # перенос записи из одного списка в другой поменял бы её смысл на обратный.
    # Пользователю режим не показывается — он видит свой список того режима,
    # который выбрал админ, и знать про второй ему незачем.
    def move_routing_domains(self, src_client_id: int, dst_client_id: int) -> None:
        """Личный список адресов — с профиля на профиль (гость стал владельцем).
        Дубли у получателя не задваиваются (PK (client_id, domain))."""
        self._routing.move(src_client_id, dst_client_id)

    def list_routing_domains(self, client_id: int) -> list[str]:
        """Личный список пользователя, в порядке добавления."""
        return self._routing.domains(client_id)

    def add_routing_domain(self, client_id: int, domain: str) -> bool:
        """True — добавлен, False — уже был."""
        return self._routing.add(client_id, domain, _now_iso())

    def remove_routing_domain(self, client_id: int, domain: str) -> bool:
        """True — удалён, False — такого и не было."""
        return self._routing.remove(client_id, domain)

    def clear_routing_domains(self, client_id: int) -> int:
        """Очистить список целиком. Возвращает число удалённых записей."""
        return self._routing.clear(client_id)

    def routing_domains_by_client(self) -> dict[int, list[str]]:
        """{client_id: [домены]} по ВСЕМ пользователям — для генерации dnsmasq-конфига.
        Пользователи без личных доменов в результат не попадают."""
        return self._routing.by_profile()

    def routing_allowed_client_ids(self, admin_tg_id: int = 0, *,
                                   admin_profile: Optional[int] = None) -> list[int]:
        """Профили, которым РФ-доступ РАЗРЕШЁН, независимо от их тумблера.

        Отдельно от routing_active_addresses намеренно. Тот отвечает «чей трафик
        метить прямо сейчас» и меняется от каждого нажатия пользователя. Этот —
        «у кого вообще может быть свой набор», и меняется только решением админа.
        На первом держится состав ipset-правил, на втором — конфиг dnsmasq,
        который нельзя дёргать часто: его применение стоит рестарта резолвера.
        """
        rows = self._devices.routing_allowed(admin_tg_id, admin_profile)
        return sorted(int(r["id"]) for r in rows)

    def routing_active_addresses(self, admin_tg_id: int = 0, *,
                                 admin_profile: Optional[int] = None) -> dict[int, list[str]]:
        """{client_id: [адреса]} устройств с ВКЛЮЧЁННЫМ режимом.
        Источник истины для src-наборов ipset.

        Режим — свойство УСТРОЙСТВА, но только поверх разрешения админа: отзыв
        разрешения гасит эффект, не трогая флаги устройств. Вернул разрешение —
        у человека всё как было.

        Заблокированные устройства не отфильтровываем: DROP по адресу стоит
        раньше стадии маркировки, до неё пакет не доходит. Убирать их из набора
        значило бы дублировать инвариант блокировок вторым механизмом, который
        может с ним разойтись.
        """
        # Субъект — ДЕРЖАТЕЛЬ: переданное устройство идёт
        # в набор того, кто им управляет; разрешение — владельца устройства.
        out: dict[int, list[str]] = {}
        for r in self._devices.routing_active(admin_tg_id, admin_profile):
            out.setdefault(int(r["subject"]), []).append(r["address"])
        return out

    # Устройства СУБЪЕКТА маршрутизации — свои, которые никому не переданы, плюс
    # чужие, которые он держит; устройство-шлюз (и его двойник в окне переезда) в
    # РФ-доступе не участвует (условия — у хранилища модуля устройств).

    def routing_device_counts(self, client_id: int, admin_tg_id: int = 0, *,
                              admin_profile: Optional[int] = None) -> tuple[int, int]:
        """(включено, всего) по устройствам СУБЪЕКТА с разрешённым РФ-доступом.

        Состояние профиля ВЫВОДИТСЯ отсюда, отдельной колонки под него нет:
        «профиль включён» ⇔ включено хоть одно устройство. Пока состояние
        хранилось и на профиле, и на устройствах, эти двое могли разойтись —
        а сойтись обратно им было негде.

        Считаем по ВИДИМЫМ строкам: в окне переезда у каждого устройства их две,
        и сырой COUNT показывал бы человеку «включено на 6 из 12» при шести
        устройствах. Флаг у пары синхронный (сеттер парный), поэтому счёт по
        видимой половине точен.
        """
        return self._devices.routing_counts(client_id, admin_tg_id, admin_profile,
                                            self.migration_visibility_running())

    def list_routing_devices(self, client_id: int, admin_tg_id: int = 0, *,
                             admin_profile: Optional[int] = None) -> list:
        """Устройства субъекта для экрана переключателей: свои непереданные,
        затем удерживаемые; только те, чей владелец разрешил РФ-доступ."""
        return [_device_from_row(r) for r in self._devices.routing_rows(
            client_id, admin_tg_id, admin_profile, self.migration_visibility_running())]

    def list_lent_out_devices(self, client_id: int) -> list:
        """Свои устройства профиля, переданные другим (управляет держатель)."""
        return [_device_from_row(r) for r in
                self._devices.rows_lent(client_id, self.migration_visibility_running())]

    def set_owner_devices_routing(self, client_id: int, on: bool) -> int:
        """Все устройства ВЛАДЕЛЬЦА, включая переданные, — при выдаче
        разрешения: держателям обещано «включено для всех твоих устройств»."""
        with self._tx():
            return self._devices.routing_owner_put(client_id, on)
