"""
admindns.py — резолвер админа: второй экземпляр dnsmasq на собственном адресе
(по умолчанию 10.255.53.53/32), только для устройств админа. Отдаёт записи
SMB локальных сетей шлюзов под awg.internal («SMB в туннеле»), остальное —
резолверу пользователей. Конфиг и юнит ведёт install/awg-admin-dns-setup.sh,
запускает его служба хоста (`dns.admin_ensure`), файл записей ставит она же
(`dns.records_put`); здесь — просьбы к ней и проба.
"""
from __future__ import annotations

import ipaddress
import logging
from pathlib import Path

from awgbot.common import config, settings

log = logging.getLogger(__name__)

DEFAULT_ADDR = "10.255.53.53"
# частные диапазоны — те же, что проверяет awg-bot.sh (admin_dns_addr); is_private
# у ipaddress шире: документационные и служебные сети он тоже считает частными
_RFC1918 = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
ADMIN_DIR = Path("/etc/awgbot-admin-dns")
CONF_PATH = ADMIN_DIR / "dnsmasq.conf"
UNIT = "awgbot-admin-dns"
TAIL_LINES = 3                           # строк вывода скрипта в тексте отказа
GUEST_REFUSED = "гостевой экземпляр резолвером администратора не управляет"


class AdminDnsError(RuntimeError):
    """Скрипт резолвера админа отказал; текст — его последние строки."""


def addr() -> str:
    """Адрес резолвера админа (app.client_config.admin_dns). Годится только
    частный адрес вне подсетей пользователей: адрес из них (например, резолвер
    пользователей) правило «:53 — только админу» отрезало бы от DNS всех. Иначе —
    умолчание с предупреждением в журнале."""
    raw = str(settings.get("app.client_config.admin_dns", DEFAULT_ADDR) or DEFAULT_ADDR).strip()
    try:
        ip = ipaddress.IPv4Address(raw)
    except ValueError:
        log.warning("app.client_config.admin_dns «%s» — не адрес, беру %s", raw, DEFAULT_ADDR)
        return DEFAULT_ADDR
    if not any(ip in n for n in _RFC1918) or _in_client_nets(ip):
        log.warning("app.client_config.admin_dns %s — нужен частный адрес вне подсетей пользователей, беру %s",
                    ip, DEFAULT_ADDR)
        return DEFAULT_ADDR
    return str(ip)


def _in_client_nets(ip) -> bool:
    try:
        from awgbot.infra import nftguard
        nets = nftguard.tunnel_nets()
    except Exception:                                     # noqa: BLE001
        return False
    for n in nets:
        try:
            if ip in ipaddress.ip_network(n, strict=False):
                return True
        except ValueError:
            continue
    return False


def run(mode: str, arg: str = "") -> str:
    """`install <адрес резолвера пользователей>` — скриптом резолвера администратора у
    службы хоста (`dns.admin_ensure`); адрес экземпляра — из настройки (`addr()`),
    каталог — её константа. Возвращает вывод скрипта. AdminDnsError — скрипт ответил
    ненулевым кодом (текст — его последние строки), не уложился в срок, служба хоста
    отказала, занята или недоступна. Иных режимов из бота нет: записи ставит
    `apply_records`, снимает резолвер человек (`awg-bot resolver admin remove`).
    Гостевой экземпляр к службе хоста не ходит — у него резолвера администратора нет."""
    if config.GUEST:
        raise AdminDnsError(GUEST_REFUSED)
    if mode != "install":
        raise AdminDnsError(f"резолвер администратора: режима «{mode}» у службы хоста нет")
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    what = "резолвер администратора"
    try:
        got = coreclient.dns().admin_ensure(arg, addr())      # type: ignore[arg-type]
    except RemoteError as e:
        raise AdminDnsError(corewords.refusal(what, e)) from None
    except ValueError as e:                            # аргумент не по договору — до службы хоста не дошёл
        raise AdminDnsError(f"{what}: {e}") from None
    out, how = str(got.out).strip(), str(got.how)
    if got.ok:
        return out
    if how.startswith("rc "):                          # скрипт отработал и отказал: слова — его
        raise AdminDnsError("\n".join(out.splitlines()[-TAIL_LINES:]) or f"код {how[3:]}")
    if how == "timeout":
        raise AdminDnsError(out or "скрипт резолвера администратора не уложился в срок")
    raise AdminDnsError(f"{what}: служба хоста отказала ({', '.join(w for w in (how, out) if w)})")


def installed() -> bool:
    """Конфиг экземпляра лежит — резолвер админа поставлен."""
    return CONF_PATH.exists()


def upstream() -> str:
    """Куда резолвер админа отдаёт всё, кроме awg.internal (server= конфига)."""
    try:
        for line in CONF_PATH.read_text(encoding="utf-8").splitlines():
            if line.startswith("server="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def ensure(client_resolver: str) -> bool:
    """Поставить или подтянуть к адресу резолвера пользователей (переезд меняет его),
    к адресу из настройки и к юниту из поставки. Скрипт зовётся всегда: он
    идемпотентен и трогает демон только при изменении конфига или юнита.
    True — стоит."""
    if not client_resolver:
        return False
    run("install", client_resolver)
    return True


def serving() -> bool:
    """Поставлен и жив: только тогда его адрес идёт в конфиги устройств админа
    (поставленный, но лежащий оставил бы их без DNS)."""
    return installed() and service_active() is True


def apply_records(items, nets, digest: str) -> bool:
    """Записи резолвера администратора — через core: `items` — записи по форме
    (`{"n","h","a","p"}`, как после `gwservices.clean`), `nets` — подсети обзора,
    `digest` — отпечаток источника. True — файл поставлен или снят, False — те же
    записи. Отказ core — `AdminDnsError` словами кода. Гостевой экземпляр к core
    хоста не ходит — у него резолвера администратора нет."""
    if config.GUEST:
        raise AdminDnsError("гостевой экземпляр резолвером администратора не управляет")
    from awgbot.core.dns.model import SmbService
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    services = tuple(SmbService(str(r["n"]), str(r["h"]), str(r["a"]), int(r["p"])) for r in items)
    try:
        return bool(coreclient.dns().records_put(services, tuple(str(n) for n in nets), str(digest)))
    except RemoteError as e:
        raise AdminDnsError(corewords.refusal("записи резолвера администратора", e)
                            + (f" — {e.data.get('cmd')}: {e.data.get('tail')}" if e.data.get("tail") else "")) from None
    except ValueError as e:                        # аргумент не по договору — до core не дошёл
        raise AdminDnsError(f"записи резолвера администратора: {e}") from None


def intercept_refresh() -> bool:
    """Таблицу перехвата DNS пользователей — заново, по текущим настройкам.
    True — поставлена; False — обвязка маршрутизации на хосте не закреплена
    (перехвата там и не должно быть).

    Перехват :53 ведёт запросы пользователей на их резолвер, а адрес резолвера
    админа выводит из-под перехвата — иначе запросы устройств админа уходили бы
    туда, где записей awg.internal нет. Раньше это были правила iptables, и
    исключение бот ставил сам на каждом старте; теперь и перехват, и
    исключение — одна таблица nftables у core. Core держит её сам там, где
    обвязка закреплена; отсюда — только повод поставить её заново: адрес
    резолвера пользователей мог смениться, а таблица называет его прямо.
    Гостевой экземпляр к core хоста не ходит: DNS зоны ведёт её скрипт."""
    if config.GUEST:
        return False
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    try:
        coreclient.dns().intercept_apply()
        return True
    except RemoteError as e:
        why = e.data.get("why")
        if e.name == "unavailable" and why == "not_deployed":
            return False
        raise AdminDnsError(corewords.refusal("перехват DNS", e)) from None


def probe(timeout: float = 2.0) -> bool:
    """Отвечает ли резолвер админа на своём адресе (та же проба, что у резолвера пользователей)."""
    from awgbot.infra import resolver
    return resolver.probe(addr(), timeout=timeout)


def service_active():
    """Жив ли юнит резолвера администратора; None — не узнать (см.
    `resolver.service_active`: отказ службы хоста — не «лежит»)."""
    from awgbot.infra import resolver
    return resolver.service_active(UNIT)
