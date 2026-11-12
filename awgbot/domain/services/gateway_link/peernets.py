"""peernets.py — VPN-транзит слота и связь подсетей за шлюзами (её часть: слоты с
VPN-транзитом связаны всегда, подсети соседей — их префиксы в туннеле).

Тело — у модуля слотов агента (`agent/slots/peers/ops.py`); здесь прежние имена.
"""

from __future__ import annotations

from awgbot.agent.slots.peers.ops import transit_slots  # noqa: F401  — прежнее имя (tools/firewall.py)


class PeerNetsMixin:
    """VPN-транзит слота и связь подсетей за шлюзами."""
    # ── «за шлюзом — без VPN» ───────────────
    def gateway_resolver_addr(self, gw) -> str:
        """Апстрим резолвера шлюза — свой резолвер ВПС из DNS устройства слота;
        пусто — резолвера нет, шлюз возьмёт запасной через аплинк."""
        return self.agent.gwpeers.resolver_addr(gw)

    def _lan_env(self, gw) -> dict:
        """Переменные функций A и B для скрипта обвязки: LAN_MODE, LAN_SUBNETS,
        RESOLVER, PEER_LAN_NETS."""
        return self.agent.gwpeers.lan_env(gw)

    # ── связь подсетей: часть VPN-транзита ───
    def gateway_transit_slots(self) -> list:
        """Слоты с VPN-транзитом — по порядку номеров; слот в замене устройства не входит."""
        return self.agent.gwpeers.transit()

    def gateway_transit_links(self) -> list[str]:
        """Линки слотов с VPN-транзитом — файерволу ВПС для форвардинга линк ↔ линк."""
        return self.agent.gwpeers.transit_links()

    def gateway_peer_nets(self, slot_id: int) -> list[str]:
        """Подсети соседей для слота (PEER_LAN_NETS): префиксы в туннеле других
        слотов с VPN-транзитом; у слота без транзита — пусто."""
        return self.agent.gwpeers.peer_nets(slot_id)

    def gateway_peer_cards(self, slot_id: int) -> list[dict]:
        """Соседи слота по связи подсетей — экрану «весь список» (`list-gwpeers`)."""
        return self.agent.gwpeers.peer_cards(slot_id)

    def gateway_peers_off(self, slot_id: int) -> str:
        """Почему у слота нет связи подсетей: "off", "transit", "few"; "" — связь есть."""
        return self.agent.gwpeers.peers_off(slot_id)

    def gateway_peer_nets_info(self) -> dict:
        """Строка «🔗 Связь подсетей» экрана «Шлюзы»: {'state', …}."""
        return self.agent.gwpeers.peer_nets_info()

    def gateway_set_lan_mode(self, slot_id: int, on: bool) -> dict:
        """Включить/выключить «за шлюзом — без VPN» у слота: {'gateway', 'resolver'}."""
        return self.agent.gwpeers.set_lan_mode(slot_id, on)
