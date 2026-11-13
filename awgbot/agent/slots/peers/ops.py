"""ops.py — VPN-транзит слота и связь подсетей за шлюзами (её часть: слоты с
VPN-транзитом связаны всегда, подсети соседей — их префиксы в туннеле).

Тела короткие и живут здесь же; исполнитель отвечает прежними словарями и
отказами `ServiceError` прежними словами.
"""
from __future__ import annotations

from typing import Any, Final, Iterable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.link._ports import Ports, Rec, log
from awgbot.agent.slots.link.store import Store
from awgbot.agent.slots.model import LAN_NEEDED, NO_DEVICE, NO_SLOT, SlotId
from awgbot.proto.errors import ApiError

__all__ = ["Peers", "transit_slots"]

# отказ включения VPN-транзита словами прежнего слоя — по коду договора
_MODE_REFUSED: Final = {LAN_NEEDED: "сначала задай локальную подсеть шлюза: по ней шлюз находит свой адрес",
                        NO_DEVICE: "у слота нет устройства — без аплинка VPN-транзит не работает"}


def transit_slots(gateways: Iterable[Any]) -> list[Any]:
    """Кто считается шлюзом с VPN-транзитом: транзит включён и подсети заданы
    (без них адресов в туннеле нет, а включение транзита их и так требует).
    Одно правило на бота и CLI `awg-bot firewall` (tools/firewall.py) — иначе
    форвардинг линк ↔ линк у них разошёлся бы."""
    return [g for g in gateways if g.lan_mode and g.lan_subnets]


class Peers:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports

    # ── «за шлюзом — без VPN» ───────────────────────────────────────────────
    def resolver_addr(self, gw: Any) -> str:
        """Апстрим резолвера шлюза — свой резолвер ВПС из DNS устройства слота;
        пусто — резолвера нет, шлюз возьмёт запасной через аплинк."""
        dev = self.p.rows.get_device(gw.device_id) if gw.device_id else None
        if dev is None:
            return ""
        dns1, _dns2 = self.p.host.dns_for(getattr(dev, "iface", "") or "")
        return dns1 if self.p.host.resolver_private(dns1) and self.p.host.resolver_installed() else ""

    def lan_env(self, gw: Any) -> Rec:
        """Переменные функций A и B для скрипта обвязки: LAN_MODE, LAN_SUBNETS
        (первая подсеть даёт LAN-интерфейс и адрес резолвера), RESOLVER,
        PEER_LAN_NETS (префиксы в туннеле других слотов с VPN-транзитом — в
        AllowedIPs и файервол)."""
        h = self.p.h
        return {"LAN_MODE": "1" if gw.lan_mode else "0",
                "LAN_SUBNETS": " ".join(gw.lan_subnets),
                "RESOLVER": h.gateway_resolver_addr(gw) if gw.lan_mode else "",
                "PEER_LAN_NETS": " ".join(h.gateway_peer_nets(gw.id))}

    # ── связь подсетей: часть VPN-транзита ──────────────────────────────────
    def transit(self) -> list[Any]:
        """Слоты с VPN-транзитом — по порядку номеров (правило — transit_slots);
        слот в замене устройства (сопряжение) в транзит не входит."""
        nb = self.p.nb
        replacing = nb.has("gwjoin_replacing")
        gws = [g for g in self.p.rows.gateways() if not (replacing and nb.gwjoin_replacing(g.id))]
        return transit_slots(gws)

    def transit_links(self) -> list[str]:
        """Линки слотов с VPN-транзитом — файерволу ВПС для форвардинга
        линк ↔ линк (открыт только между ними и только при двух и больше)."""
        return [g.link_if for g in self.transit()]

    def peer_nets(self, slot_id: int) -> list[str]:
        """Подсети соседей для слота (PEER_LAN_NETS): у слота VPN-транзит —
        префиксы в туннеле (/16) других слотов с VPN-транзитом; иначе пусто.
        От подсетей соседей не зависят: правка подсетей слота документы
        других не меняет, меняет только включение и выключение транзита.
        Пространство неисправно — пусто (адреса в туннеле выключены)."""
        lan = self.p.lan
        me = self.p.rows.gateway(slot_id)
        if me is None or not me.lan_mode or self.p.h.lan_space_problem():
            return []
        return [str(lan.slot_prefix(g.id)) for g in self.transit()
                if g.id != me.id and g.id <= lan.max_slots()]

    def peer_cards(self, slot_id: int) -> list[Rec]:
        """Соседи слота по связи подсетей — экрану «весь список» (`list-gwpeers`):
        {'link': имя-ссылка на карточку соседа (как peer_links карточки слота),
        'label': подпись, 'twins': адреса в туннеле}, по порядку слотов."""
        h = self.p.h
        return [{"link": self.p.nb.link(f"gw-{g.id}", h.gw_name(g)), "label": g.label or "",
                 "twins": [t for _r, t in h.lan_twins(g)]}
                for g in self.transit() if g.id != int(slot_id)]

    def peers_off(self, slot_id: int) -> str:
        """Почему у слота нет связи подсетей: "off" — адреса в туннеле выключены
        целиком, "transit" — у самого слота выключен VPN-транзит, "few" — слотов
        с транзитом меньше двух, "" — связь есть."""
        if self.p.h.lan_space_problem():
            return "off"
        me = self.p.rows.gateway(int(slot_id))
        if me is None or not me.lan_mode:
            return "transit"
        return "few" if len(self.transit()) < 2 else ""

    def peer_nets_info(self) -> Rec:
        """Строка «🔗 Связь подсетей» экрана «Шлюзы»: {'state', …}.
        state: off — адреса в туннеле выключены (пространство или метка, см.
        карточку); few — слотов с VPN-транзитом меньше двух; ok — pairs_named:
        [(имя, подпись, адреса в туннеле)]."""
        h = self.p.h
        if h.lan_space_problem():
            return {"state": "off"}
        transit = self.transit()
        if len(transit) < 2:
            return {"state": "few"}
        return {"state": "ok", "bot_username": self.p.nb.bot_username() or "",
                "pairs_named": [(h.gw_name(g), g.label, [t for _r, t in h.lan_twins(g)]) for g in transit]}

    def mode_refused(self, gw: Any, on: bool) -> str:
        """Почему VPN-транзит слоту не включить (код договора; пусто — можно). Включение требует
        локальной подсети — по ней шлюз находит свой адрес — и устройства слота: без аплинка
        транзиту не работать."""
        if on and not gw.lan_subnets:
            return LAN_NEEDED
        if on and (not gw.device_id or self.p.rows.get_device(gw.device_id) is None):
            return NO_DEVICE
        return ""

    def mode_apply(self, gw: Any, on: bool) -> Any:
        """Записать «за шлюзом — без VPN»: LAN_MODE слота и PEER_LAN_NETS остальных слотов с
        транзитом едут шлюзам каналом сразу, форвардинг линк ↔ линк на ВПС — файерволом. Ответ —
        строка слота после записи."""
        rows = self.p.rows
        rows.gateway_update(gw.id, lan_mode=1 if on else 0)
        gw = rows.gateway(gw.id)
        self.p.nb.channel_touch()                        # LAN_MODE и подсети соседей — шлюзам сразу
        try:
            self.p.nb.reconcile_ssh_access()             # линки транзита — в таблицу файервола ВПС
        except Exception as e:                            # noqa: BLE001
            log.warning("gateway_set_lan_mode: файервол ВПС не перерисован: %s", e)
        return gw

    def set_lan_mode(self, slot_id: int, on: bool) -> Rec:
        """Включить/выключить «за шлюзом — без VPN» у слота (`mode_refused`, `mode_apply`).
        Возвращает {'gateway', 'resolver': адрес или '' (запасной апстрим)}. Связь
        подсетей — часть транзита."""
        gw = self.p.h.gw_slot(slot_id)
        why = self.mode_refused(gw, on)
        if why:
            raise ServiceError(_MODE_REFUSED[why])
        gw = self.mode_apply(gw, on)
        return {"gateway": gw, "resolver": self.p.h.gateway_resolver_addr(gw) if on else ""}

    # ── договор ─────────────────────────────────────────────────────────────
    def lan_mode(self, slot: SlotId, on: bool) -> None:
        """VPN-транзит слота в типах договора: слота нет — `no_slot`, без подсети — `lan_needed`,
        без устройства — `no_device`."""
        host_only(self.p.setup.guest())                  # линки транзита — файервол хоста
        gw = self.p.rows.gateway(int(slot))
        if gw is None:
            raise ApiError("failed", {"why": NO_SLOT})
        why = self.mode_refused(gw, on)
        if why:
            raise ApiError("failed", {"why": why})
        self.mode_apply(gw, on)
