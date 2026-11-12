"""slots.py — слоты шлюзов, переключение трафика, пинг, состояние для экранов.

Тело — у модуля слотов агента (`agent/slots/link/`); состав слотов для автомата,
активный слот, переключение и сводка шапки — у модуля маршрутизации
(`agent/routing/_active.py`). Здесь прежние имена методов и имена ключей, которые
читают маршрутизация, резерв и экраны (ключи — те же объекты, что у маршрутизации).
"""

from __future__ import annotations

from typing import Optional
from awgbot.agent.routing import _active
from awgbot.agent.slots.link.ops import Link
from . import slotkeys


class SlotsMixin:
    """Слоты шлюзов, переключение трафика, пинг, состояние для экранов."""
    # ── слоты ────────────────────────────────────────────────────────────────
    _RT_ACTIVE_KEY = _active.RT_ACTIVE_KEY

    def rt_slots(self) -> list:
        """Слоты для маршрутизации: из БД и последним виртуальный — у гостя на резерве
        запасной «шлюзы резерва», у хоста «шлюзы второго сервера»."""
        return self.agent.routing.own_rt_slots()

    def active_gateway(self, slots: list | None = None):
        """Слот, который несёт трафик: из состояния; ключа нет или слот убран —
        первый по порядку. slots — уже прочитанный состав."""
        return self.agent.routing.active_gateway(slots)

    def preferred_gateway(self):
        return self.agent.link.preferred_gateway()

    def gateway_first_slot(self):
        """Слот 1 — тот, что достался из прежней схемы с одним шлюзом."""
        return self.agent.link.first_slot()

    def _gw_slot(self, slot_id: Optional[int]):
        """Слот по номеру (без номера — первый, слотов нет — заглушка на линке обвязки)."""
        return self.agent.link.gw_slot(slot_id)

    def _gw_slot_key(self, key: str, slot_id: int) -> str:
        return slotkeys.key(key, slot_id)

    def gateway_trusted_ips(self) -> set[str]:
        """Адреса ADMIN_IPS, которым доверяют шлюзы, — из снимков канала."""
        return self.agent.link.trusted_ips()

    def _gw_name(self, gw) -> str:
        return self.agent.link.gw_name(gw)

    def _gw_display(self, gw) -> str:
        """«Pi4 (ЕК-22П10)» — имя и подпись, сырое: экранирует слой текстов."""
        return self.agent.link.gw_display(gw)

    def _gw_display_h(self, gw) -> str:
        """То же, экранированное для текста, который уходит сообщением как HTML."""
        return self.agent.link.gw_display_h(gw)

    def _gw_card_link(self, gw, label: str = "в карточке шлюза") -> str:
        """Ссылка на карточку слота с произвольной подписью; у виртуального слота карточки нет."""
        return self.agent.link.card_link(gw, label)

    @staticmethod
    def _gw_virtual(gw) -> bool:
        """Виртуальный слот (без строки в gateways): «шлюзы второго сервера» и запасной зоны."""
        return Link.virtual(gw)

    def _gw_link(self, gw) -> str:
        """Имя шлюза в уведомлении — ссылка на карточку слота (gw-<слот>)."""
        return self.agent.link.gw_link(gw)

    def gateway_next_slot(self) -> tuple[int, str, int, str]:
        """(номер, интерфейс, порт, /30) для нового слота; потолок — отказ."""
        return self.agent.link.next_slot()

    def gateway_slot_add(self, device_id: int, link_if: str, port: int, cidr: str, *, slot_id: int):
        """Строка нового слота на устройстве: копия по событию «назначение»."""
        return self.agent.link.slot_add(device_id, link_if, port, cidr, slot_id=slot_id)

    def gateway_device_replace(self, slot_id: int, device_id: int) -> None:
        """Устройство слота — другое: строка на новое, копия по событию «замена»,
        снимок, сессия и документ прежнего — вон."""
        self.agent.link.device_replace(slot_id, device_id)

    # ── переключение трафика ─────────────────────────────────────────────────
    _RT_SWITCHED_KEY = _active.RT_SWITCHED_KEY

    SWITCH_WAIT_S = _active.SWITCH_WAIT_S   # сколько кнопка ждёт замок переключения, занятый автоматом

    def gateway_switch(self, slot_id: int, *, manual: bool, wait: bool = False):
        """Переложить трафик на слот под замком переключения; manual — рукой,
        wait — ждать замок сколько надо, иначе SWITCH_WAIT_S и отказ."""
        return self.agent.routing.gateway_switch(slot_id, manual=manual, wait=wait)

    # ── пинг до шлюза и его внешний IP: кэш на сутки, лениво ─────────────────
    _GW_PING_KEY = "routing_gw_ping"

    def _gw_ping_forget(self, slot_id: int) -> None:
        self.agent.link.ping_forget(slot_id)

    def gateway_external_ip(self, slot_id: int) -> Optional[str]:
        """Внешний адрес шлюза — эндпоинт пира линка с последнего хендшейка."""
        return self.agent.link.external_ip(slot_id)

    def gateway_ping_cached(self, slot_id: int) -> Optional[tuple[int, str]]:
        """(мс, когда) из кэша, если ему меньше суток."""
        return self.agent.link.ping_cached(slot_id)

    def gateway_ping(self, slot_id: int) -> Optional[int]:
        """Пинг с ВПС до шлюза: успех — в кэш, отказ — помнится."""
        return self.agent.link.ping(slot_id)

    def gateway_ping_failed_recently(self, slot_id: int) -> bool:
        return self.agent.link.ping_failed_recently(slot_id)

    # ── состояние для экранов ────────────────────────────────────────────────
    def gateway_states(self) -> list[dict]:
        """По слоту: gateway, device, active, preferred, link_ok, handshake_age,
        down_ticks, display, join."""
        return self.agent.link.gateway_states()

    def routing_admin_status(self) -> Optional[dict]:
        """Сводка для строки РФ-доступа в шапке админа; None — слотов нет."""
        return self.agent.routing.routing_admin_status()

    def gateway_screen_state(self, slot_id: int, *, lazy_ping: bool = True) -> dict:
        """Состояние слота для карточек."""
        return self.agent.link.screen_state(slot_id, lazy_ping=lazy_ping)

    def gateway_uplink_conf(self, dev) -> str:
        """Конфиг аплинка шлюза для бандла (без DNS, Table = off)."""
        return self.agent.link.uplink_conf(dev)

    def _gw_ssh_allow(self) -> list[str]:
        return self.agent.link.ssh_allow()

    # ── слотовые ключи модуля под прежними именами ───────────────────────────
    def _gwlink_slot_keys(self, slot_id: int) -> tuple[str, ...]:
        """Слотовые ключи, которые пишет модуль слотов агента (линк, смена ключей,
        I1, расхождение, бот шлюза), — те же имена, что у прежних миксинов: их
        видит сторож реестра слотовых ключей."""
        return (self._gw_slot_key(self._REKEY_KEY, slot_id), self._gw_slot_key(self._REKEY_CANCEL_KEY, slot_id),
                self._gw_slot_key(self._I1_KEY, slot_id), self._gw_slot_key(self._GW_DRIFT_NOTIFIED_KEY, slot_id),
                self._gw_slot_key(self._GW_BOT_ME_KEY, slot_id), self._gw_slot_key(self._TOKEN_PUSH_KEY, slot_id),
                self._gw_slot_key("gw_link_port_hand", slot_id), self._gw_slot_key(self._GW_PING_KEY, slot_id))
