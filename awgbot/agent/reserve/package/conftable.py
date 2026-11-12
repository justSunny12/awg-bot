"""
conftable.py — где лежат настройки, которые едут в пакете переезда: ключ нынешнего
каталога настроек → часть пакета, файл каталога части и ключ в нём.

Части настроек пакета (`conf.agent`, `conf.bot`, `app_guest`) разложены сразу по
файлам каталогов частей (`agent/…yaml`, `bot/display.yaml`, `bot/bot.env`), а
не по разделам нынешнего единого файла: внутри части — словарь «имя файла → его
содержимое». Основа собирает части из каталога настроек по этой таблице, а
процесс открытия на резерве раскладывает их гостю обратно ею же (`confparts`).

Таблица пакета решает только, ЧТО едет и в какой части; КУДА ложится ключ (файл
части и ключ в нём) — по общей раскладке настроек (`common/conflayout`), той же,
по которой делится сам каталог: второй копии раскладки здесь нет.

Строка — (файл каталога, ключ, часть, файл части, ключ в нём). Ключ — путь
точками; пусто — файл целиком. Раздел маршрутизации едет по ключам: настройки
РФ-доступа — в `routing.yaml`, проб шлюзов, переключения, линков и локальных
сетей — в `gateways.yaml` (гость ведёт живость шлюзов и переключение цифрами
основы); пути (`dnsmasq_conf`, `dnsmasq_service`) — не едут. Номер аккаунта
администратора не едет: участники и их привязки — в реплике.
"""
from __future__ import annotations

from typing import Final

from awgbot.common import conflayout

Entry = tuple[str, str, str, str, str]

AGENT: Final = "conf.agent"
BOT: Final = "conf.bot"
GUEST: Final = "app_guest"
ENV: Final = conflayout.ENV                              # «файл» окружения установки: секрет бота

# (файл каталога, ключ, часть) — что едет и в какой части
_PICK: Final[tuple[tuple[str, str, str], ...]] = (
    # файлы бизнес-правил — как есть
    ("subscription.yaml", "", AGENT),
    ("grace.yaml", "", AGENT),
    ("limits.yaml", "", AGENT),
    ("pause.yaml", "", AGENT),
    ("resource_alerts.yaml", "", AGENT),
    ("email.yaml", "", AGENT),
    # показ — один файл бота с разделами
    ("quiet_hours.yaml", "", BOT),
    ("notifications.yaml", "", BOT),
    ("bot_identity.yaml", "", BOT),
    (ENV, "BOT_TOKEN", BOT),
    # конфиги устройств и пояс показа
    ("app.yaml", "client_config", AGENT),
    ("app.yaml", "timezone", AGENT),
    # РФ-доступ и списки
    *(("app.yaml", f"routing.{k}", AGENT) for k in (
        "enabled", "gw_interface", "client_subnet", "table", "fwmark", "lists_home_urls", "lists_refresh_hours",
        "user_domains_max", "denylist")),
    # шлюзы: пробы, переключение, линки, локальные сети, SMB в туннеле
    *(("app.yaml", f"routing.{k}", AGENT) for k in (
        "probe_targets", "probe_port", "probe_seconds", "probe_idle_multiplier", "failover", "link_ports",
        "link_cidrs", "gateways_max", "lan_space", "link_channel_port", "smb_tunnel")),
    # ключи разделов хоста, без которых гость не соберёт ссылки и конфиги (только скаляры без путей)
    ("app.yaml", "awg.protocol_id", GUEST),
    *(("app.yaml", f"network.{k}", GUEST) for k in (
        "server_host", "server_port", "subnet_prefix", "subnet_cidr", "ip_host_start", "ip_host_end")),
    # цифры кворума основы и порт её ответчика — гость ведёт её линию ими
    ("reserve.yaml", "quorum", GUEST),
    ("reserve.yaml", "rf_block_minutes", GUEST),
)

MAP: Final[tuple[Entry, ...]] = tuple((sfile, skey, part, *conflayout.place(sfile, skey))
                                      for sfile, skey, part in _PICK)
