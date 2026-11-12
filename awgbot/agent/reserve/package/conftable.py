"""
conftable.py — где лежат настройки, которые едут в пакете переезда: ключ нынешнего
каталога настроек → часть пакета, файл каталога части и ключ в нём.

Части настроек пакета (`conf.agent`, `conf.bot`, `app_guest`) разложены сразу по
файлам каталогов частей (`agent/…yaml`, `bot/display.yaml`, `bot/bot.env`), а
не по разделам нынешнего единого файла: внутри части — словарь «имя файла → его
содержимое». Сами настройки пока лежат прежним каталогом, поэтому основа собирает
части из него по этой таблице, а процесс открытия на резерве раскладывает их
гостю обратно ею же (`confparts`). Таблица — только данные: она же назовёт, куда
переезжает каждый ключ, когда будет делиться сам каталог.

Строка — (файл каталога, ключ, часть, файл части, ключ в нём). Ключ — путь
точками; пусто — файл целиком. Раздел маршрутизации едет по ключам: настройки
РФ-доступа — в `routing.yaml`, проб шлюзов, переключения, линков и локальных
сетей — в `gateways.yaml` (гость ведёт живость шлюзов и переключение цифрами
основы); пути (`dnsmasq_conf`, `dnsmasq_service`) — не едут. Номер аккаунта
администратора не едет: участники и их привязки — в реплике.
"""
from __future__ import annotations

from typing import Final

Entry = tuple[str, str, str, str, str]

AGENT: Final = "conf.agent"
BOT: Final = "conf.bot"
GUEST: Final = "app_guest"
ENV: Final = "env"                                       # «файл» окружения установки: секрет бота

MAP: Final[tuple[Entry, ...]] = (
    # файлы бизнес-правил — как есть
    ("subscription.yaml", "", AGENT, "agent/subscription.yaml", ""),
    ("grace.yaml", "", AGENT, "agent/grace.yaml", ""),
    ("limits.yaml", "", AGENT, "agent/limits.yaml", ""),
    ("pause.yaml", "", AGENT, "agent/pause.yaml", ""),
    ("resource_alerts.yaml", "", AGENT, "agent/resource_alerts.yaml", ""),
    ("email.yaml", "", AGENT, "agent/mail.yaml", ""),
    # показ — один файл бота с разделами
    ("quiet_hours.yaml", "", BOT, "bot/display.yaml", "quiet_hours"),
    ("notifications.yaml", "", BOT, "bot/display.yaml", "notifications"),
    ("bot_identity.yaml", "", BOT, "bot/display.yaml", "bot_identity"),
    (ENV, "BOT_TOKEN", BOT, "bot/bot.env", "BOT_TOKEN"),
    # конфиги устройств и пояс показа
    ("app.yaml", "client_config", AGENT, "agent/network.yaml", "client_config"),
    ("app.yaml", "timezone", AGENT, "agent/schedule.yaml", "timezone"),
    # РФ-доступ и списки
    ("app.yaml", "routing.enabled", AGENT, "agent/routing.yaml", "routing.enabled"),
    ("app.yaml", "routing.gw_interface", AGENT, "agent/routing.yaml", "routing.gw_interface"),
    ("app.yaml", "routing.client_subnet", AGENT, "agent/routing.yaml", "routing.client_subnet"),
    ("app.yaml", "routing.table", AGENT, "agent/routing.yaml", "routing.table"),
    ("app.yaml", "routing.fwmark", AGENT, "agent/routing.yaml", "routing.fwmark"),
    ("app.yaml", "routing.lists_home_urls", AGENT, "agent/routing.yaml", "routing.lists_home_urls"),
    ("app.yaml", "routing.lists_refresh_hours", AGENT, "agent/routing.yaml", "routing.lists_refresh_hours"),
    ("app.yaml", "routing.user_domains_max", AGENT, "agent/routing.yaml", "routing.user_domains_max"),
    ("app.yaml", "routing.denylist", AGENT, "agent/routing.yaml", "routing.denylist"),
    # шлюзы: пробы, переключение, линки, локальные сети, SMB в туннеле
    ("app.yaml", "routing.probe_targets", AGENT, "agent/gateways.yaml", "routing.probe_targets"),
    ("app.yaml", "routing.probe_port", AGENT, "agent/gateways.yaml", "routing.probe_port"),
    ("app.yaml", "routing.probe_seconds", AGENT, "agent/gateways.yaml", "routing.probe_seconds"),
    ("app.yaml", "routing.probe_idle_multiplier", AGENT, "agent/gateways.yaml", "routing.probe_idle_multiplier"),
    ("app.yaml", "routing.failover", AGENT, "agent/gateways.yaml", "routing.failover"),
    ("app.yaml", "routing.link_ports", AGENT, "agent/gateways.yaml", "routing.link_ports"),
    ("app.yaml", "routing.link_cidrs", AGENT, "agent/gateways.yaml", "routing.link_cidrs"),
    ("app.yaml", "routing.gateways_max", AGENT, "agent/gateways.yaml", "routing.gateways_max"),
    ("app.yaml", "routing.lan_space", AGENT, "agent/gateways.yaml", "routing.lan_space"),
    ("app.yaml", "routing.link_channel_port", AGENT, "agent/gateways.yaml", "routing.link_channel_port"),
    ("app.yaml", "routing.smb_tunnel", AGENT, "agent/gateways.yaml", "routing.smb_tunnel"),
    # ключи разделов хоста, без которых гость не соберёт ссылки и конфиги (только скаляры без путей)
    ("app.yaml", "awg.protocol_id", GUEST, "agent/network.yaml", "awg.protocol_id"),
    ("app.yaml", "network.server_host", GUEST, "agent/network.yaml", "network.server_host"),
    ("app.yaml", "network.server_port", GUEST, "agent/network.yaml", "network.server_port"),
    ("app.yaml", "network.subnet_prefix", GUEST, "agent/network.yaml", "network.subnet_prefix"),
    ("app.yaml", "network.subnet_cidr", GUEST, "agent/network.yaml", "network.subnet_cidr"),
    ("app.yaml", "network.ip_host_start", GUEST, "agent/network.yaml", "network.ip_host_start"),
    ("app.yaml", "network.ip_host_end", GUEST, "agent/network.yaml", "network.ip_host_end"),
    # цифры кворума основы и порт её ответчика — гость ведёт её линию ими
    ("reserve.yaml", "quorum", GUEST, "agent/reserve.yaml", "quorum"),
    ("reserve.yaml", "rf_block_minutes", GUEST, "agent/reserve.yaml", "rf_block_minutes"),
)
