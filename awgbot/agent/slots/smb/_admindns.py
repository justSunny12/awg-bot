"""_admindns.py — резолвер администратора: поставить на старте, следить за здоровьем."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.chan._ports import DnsError
from awgbot.agent.slots.chan.live import DNS_ALERT, DNS_FAIL, log
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan


def ensure(c: "Chan") -> None:
    """Старт бота: резолвер администратора — на хосте со своим резолвером
    пользователей; переезд адреса резолвера пользователей тянет server=. Затем —
    файл записей (тумблер мог быть включён до перезапуска)."""
    # перехват :53 обвязки маршрутизации (с исключением адреса резолвера администратора) —
    # таблица nftables у службы хоста; здесь она ставится заново: адрес резолвера
    # пользователей мог смениться. Где обвязка не закреплена, служба хоста её не ставит
    if c.p.site.routing_enabled():
        try:
            if c.p.dns.intercept_refresh():
                log.info("перехват DNS пользователей: таблица поставлена по текущим настройкам")
        except DnsError as e:
            log.warning("перехват DNS пользователей не обновлён: %s", e)
    if not c.p.dns.resolver_installed():
        return
    addrs = c.p.dns.resolver_addrs()
    was = c.p.dns.admin_installed()
    try:
        c.p.dns.admin_ensure(addrs[0] if addrs else "")
    except DnsError as e:
        log.warning("резолвер админа не поставлен: %s", e)
        return
    if not was and c.p.dns.admin_installed():
        # правило «:53 резолвера администратора — только устройствам администратора» — в
        # таблицу сразу: до перерисовки его пускало бы общее «:53 из туннеля»
        c.p.slots.firewall_refresh()
    c.p.hooks.smb_sync(force=True)


def fail_set(c: "Chan", value: str) -> None:
    """Отметка «молчал прошлый тик» — записью только при смене значения."""
    if (c.store.get(DNS_FAIL) or "0") != value:
        c.p.hooks.silence_put(value)


def health_tick(c: "Chan") -> list[Notification]:
    """Резолвер администратора поставлен — обязан отвечать: от него DNS всех
    устройств администратора с конфигом, выданным после его установки, тумблер тут
    ни при чём. Обычным уведомлением, не критическим: ломает DNS только
    администратору. Тревога — только если молчал и прошлый тик. Отметка «сказано» —
    по факту доставки. Заодно — файл записей
    (слоты, замолчавшие дольше суток, выпадают; фильтр выключили — снимается)."""
    if not c.p.dns.admin_installed():
        fail_set(c, "0")                              # снят и поставлен заново — счёт молчания с нуля
        return []
    c.p.hooks.smb_sync()
    alive = c.p.dns.admin_probe()
    said = c.store.get(DNS_ALERT) == "1"
    if alive:
        fail_set(c, "0")
    elif not said and c.store.get(DNS_FAIL) != "1":
        # первый тик отказа — ждём второго, как у резолвера пользователей
        fail_set(c, "1")
        log.warning("резолвер админа не ответил — проверю на следующем тике")
        return []
    if alive and said:
        return [Notification(c.p.site.admin_id(), "✅ Резолвер администратора снова отвечает",
                             on_sent=c.armer(DNS_ALERT, "0"), kind=ev.evt_dns_admin_resolver_restored)]
    if not alive and not said:
        return [Notification(c.p.site.admin_id(),
                             f"🔴 Резолвер администратора <code>{c.p.dns.admin_addr()}</code> не отвечает — "
                             "у устройств администратора нет DNS и имён SMB в туннеле",
                             on_sent=c.armer(DNS_ALERT, "1"), kind=ev.evt_dns_admin_resolver_down)]
    return []
