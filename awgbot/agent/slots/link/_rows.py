"""_rows.py — слоты шлюзов: состав для маршрутизации, активный, предпочтительный и
первый слот, имя и подпись для текстов, номер нового слота, строка нового слота и
замена устройства в нём, конфиг аплинка, адреса администратора."""
from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.models import Gateway
from awgbot.common import gwlink as _gwlink
from awgbot.render.slots import gateways_full

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

RT_ACTIVE_KEY = "routing_active_gateway"


def rt_slots(m: Link) -> list[Any]:
    """Слоты для маршрутизации: из БД и последним виртуальный — у гостя на резерве
    запасной «шлюзы резерва» (reserve/rfzone), у хоста «шлюзы второго сервера»
    (reserve/rfpeer): последний кандидат, не липкий."""
    slots = list(m.p.rows.gateways())
    spare = m.p.nb.guest_rf_spare() if m.p.nb.has("guest_rf_spare") else None
    if spare is None and m.p.nb.has("rt_peer_slot"):
        spare = m.p.nb.rt_peer_slot()                    # у хоста — «шлюзы второго сервера» (reserve/rfpeer)
    if spare is not None and slots:
        slots.append(spare)
    return slots


def active_gateway(m: Link, slots: list[Any] | None = None) -> Any:
    """Слот, который несёт трафик: из состояния; ключа нет или слот убран —
    первый по порядку (предпочтительный, затем номер). slots — уже
    прочитанный состав (такт живости: активный — из того же списка)."""
    slots = m.p.h.rt_slots() if slots is None else slots
    if not slots:
        return None
    raw = m.store.get(RT_ACTIVE_KEY)
    if raw:
        for g in slots:
            if str(g.id) == raw:
                return g
    return slots[0]


def preferred_gateway(m: Link) -> Any:
    return next((g for g in m.p.rows.gateways() if g.preferred), None)


def first_slot(m: Link) -> Any:
    """Слот 1 — тот, что достался из прежней схемы с одним шлюзом."""
    slots = m.p.rows.gateways()
    return next((g for g in slots if g.id == 1), slots[0] if slots else None)


def gw_slot(m: Link, slot_id: Optional[int]) -> Any:
    """Слот по номеру (без номера — первый). Слотов нет вовсе — заглушка на
    линке обвязки: бандл без назначенного устройства собирался и до слотов
    (ключи линка есть, устройства ещё нет)."""
    gw = m.p.rows.gateway(slot_id) if slot_id else m.first_slot()
    if gw is None:
        if slot_id:
            raise ServiceError("Такого шлюза нет")
        s = m.p.setup
        return Gateway(id=1, device_id=0, link_if=s.gw_interface() or "awglink",
                       link_port=s.link_ports()[0], link_cidr=s.link_cidrs()[0], preferred=1)
    return gw


def trusted_ips(m: Link) -> set[str]:
    """Адреса ADMIN_IPS, которым доверяют шлюзы (admin4 в таблице): шлюзы
    доверяют адресу, а не устройству. Освободившийся адрес админа нельзя
    отдать следующему устройству любого пользователя, пока список у шлюзов не
    сменится — иначе чужой пользователь получит доступ к шлюзу и его сети.
    Источник — снимок канала (что реально стоит в обвязке); шлюз,
    подключаемый командой, адресов админа до документа не знает вовсе."""
    out: set[str] = set()
    for g in m.p.rows.gateways():
        snap = m.p.nb.gwlink_snapshot(g.id) if m.p.nb.has("gwlink_snapshot") else {}
        if isinstance(snap.get("bundle"), dict):
            out.update(x for x in str(snap["bundle"].get(_gwlink.snap_field("ADMIN_IPS")) or "").split() if x)
    return out


def gw_name(m: Link, gw: Any) -> Any:
    if not gw.device_id and gw.label:
        return gw.label                                  # запасной слот «шлюзы резерва» (гость)
    dev = m.p.rows.get_device(gw.device_id)
    return dev.name if dev is not None else f"шлюз {gw.id}"


def display(m: Link, gw: Any) -> Any:
    """«Pi4 (ЕК-22П10)» — имя и подпись, сырое: экранирует слой текстов."""
    if virtual(gw) and gw.label:
        return gw.label                                  # «шлюзы «Beta»» — имени устройства нет
    name = m.gw_name(gw)
    return name + (f" ({gw.label})" if gw.label and gw.device_id else "")


def display_h(m: Link, gw: Any) -> str:
    """То же для текста, который уходит сообщением как HTML прямо отсюда.
    Имя и подпись задаёт человек: `<` или `&` в них без экранирования
    Telegram отвергает, и уведомление не доходит вовсе — ровно тогда,
    когда шлюз лёг."""
    return html.escape(m.p.h.gw_display(gw), quote=False)


def card_link(m: Link, gw: Any, label: str = "в карточке шлюза") -> str:
    """Ссылка на карточку слота с произвольной подписью; у виртуального слота карточки нет."""
    slot = int(getattr(gw, "id", 0) or 0)
    return m.p.nb.link(f"gw-{slot}", label) if slot and not virtual(gw) else label


def virtual(gw: Any) -> bool:
    """Виртуальный слот (без строки в gateways): «шлюзы второго сервера» и запасной зоны."""
    return int(getattr(gw, "id", 0) or 0) >= 29 and not int(getattr(gw, "device_id", 0) or 0)


def gw_link(m: Link, gw: Any) -> str:
    """Имя шлюза в уведомлении — ссылка на карточку слота (gw-<слот>)."""
    slot = int(getattr(gw, "id", 0) or 0)
    bot = m.p.nb.bot_username()
    if not slot or not bot or virtual(gw):
        return m.gw_display_h(gw)
    return f'<a href="https://t.me/{bot}?start=gw-{slot}">{m.gw_display_h(gw)}</a>'


def next_slot(m: Link) -> tuple[int, str, int, str]:
    """(номер, интерфейс, порт, /30) для нового слота. Отказ при потолке
    или когда конфиг не знает порта/подсети для такого номера."""
    s = m.p.setup
    slots = m.p.rows.gateways()
    if len(slots) >= s.gateways_max():
        raise ServiceError(gateways_full(len(slots), s.gateways_max()))
    used_ids = {g.id for g in slots}
    used_if = {g.link_if for g in slots}
    used_port = {g.link_port for g in slots}
    used_cidr = {g.link_cidr for g in slots}
    for n in range(1, s.gateways_max() + 1):
        if n in used_ids:
            continue
        if n > m.p.lan.max_slots():                     # адреса в туннеле — по /16 на слот 1–15
            raise ServiceError(f"шлюзов не больше {m.p.lan.max_slots()}: на каждый — свои адреса в туннеле")
        iface = (s.gw_interface() or "awglink") if n == 1 else f"awglink{n}"
        ports, cidrs = s.link_ports(), s.link_cidrs()
        if n > len(ports) or n > len(cidrs):
            raise ServiceError(f"для шлюза {n} нет порта или подсети линка в routing.link_ports / link_cidrs")
        port, cidr = ports[n - 1], cidrs[n - 1]
        if iface in used_if or port in used_port or cidr in used_cidr:
            raise ServiceError(f"шлюз {n}: интерфейс, порт или подсеть линка уже заняты")
        return n, iface, port, cidr
    raise ServiceError("свободного места для шлюза нет")


def slot_add(m: Link, device_id: int, link_if: str, port: int, cidr: str, *, slot_id: int) -> Any:
    """Строка нового слота на устройстве (верный код сопряжения нового
    слота): копия по событию «назначение»."""
    gw = m.p.rows.gateway_add(int(device_id), link_if, int(port), cidr, slot_id=int(slot_id))
    m.p.h.backup_event(gw.id, "assign")
    return gw


def device_replace(m: Link, slot_id: int, device_id: int) -> None:
    """Устройство слота — другое (верный код замены): строка на новое,
    копия по событию «замена»; снимок, сессия и документ прежнего — вон,
    иначе новое их унаследует, а доверенные адреса шлюзов считались бы по
    обвязке прежнего."""
    m.p.rows.gateway_update(int(slot_id), device_id=int(device_id))
    m.p.h.backup_event(int(slot_id), "replace")
    m.p.nb.gwlink_forget(int(slot_id))
    if m.p.nb.has("_reserve_after_gateway_change"):
        m.p.nb.reserve_after_gateway_change("после замены устройства шлюза")   # у прежнего была доля


def uplink_conf(m: Link, dev: Any) -> str:
    """Конфиг аплинка шлюза для бандла: обычный .conf устройства
    в форме для машины-шлюза (без DNS, Table = off)."""
    cfg = m.p.nb.generate_config(dev.id, for_bundle=True)
    return m.p.host.uplink_conf(cfg["conf"])


def ssh_allow(m: Link) -> list[str]:
    return sorted(set(m.p.rows.admin_device_addresses(m.p.setup.admin_id())))
