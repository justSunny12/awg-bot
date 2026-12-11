"""model.py — типы договора модуля resolver: свои резолверы хоста — пользователей и администратора.

Резолвер пользователей: какие адреса DNS выдаются в конфигах, свой ли это резолвер, решение администратора о
переходе на свой, шаги окна переезда, проба и тревога. Резолвер администратора: адрес в туннеле, постановка, записи
сервисов локальных сетей шлюзов (какие — решает `slots`), проба и тревога.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Addr4, Max, Port

Mode = Literal["private", "public"]                      # оба выдаваемых адреса свои / хотя бы один публичный
Decision = Literal["none", "pending", "dismissed"]       # решение администратора: нет / перейти / не предлагать
Hint = Literal["unit_inactive", "no_answer"]             # почему свой резолвер молчит
# беда привязки своего экземпляра: порт адреса держит чужой процесс / системная служба dnsmasq / она же, и она — DNS
# самого сервера / юнит не запущен / юнит запущен, а адрес не держит никто
BindWhy = Literal["taken", "system_dnsmasq", "host_dns", "unit_inactive", "not_bound"]
Digest = Annotated[str, Max(16)]                         # отпечаток записей резолвера администратора


@dataclass(frozen=True)
class Users:
    """Резолвер пользователей. `dns1`, `dns2` — что выдаётся в конфигах основного интерфейса; `own` — адрес
    своего резолвера для его подсети; `installed` — поставлен; `listen` — адреса, которые он слушает; `active` —
    юнит работает. `None` у поля — не узнать (служба хоста не ответила); у `dns2` `None` —
    второй адрес в настройке пуст."""
    dns1: Addr4
    dns2: Addr4 | None
    own: Addr4
    mode: Mode
    decision: Decision
    installed: bool | None
    listen: list[Addr4] | None
    active: bool | None


@dataclass(frozen=True)
class Dns:
    """Адреса DNS конфига устройства на интерфейсе (`dns_for`): строка `DNS` — оба поля через запятую. `dns2` —
    `None`, когда второй адрес в настройке пуст (так он остаётся, если запись первого не прошла, а второго до
    правки не было)."""
    dns1: Addr4
    dns2: Addr4 | None


@dataclass(frozen=True)
class Admin:
    """Резолвер администратора: адрес в туннеле; поставлен ли; отвечает ли (`None` — не узнать). В конфиг
    устройства адрес идёт только при `installed and serving`."""
    addr: Addr4
    installed: bool | None
    serving: bool | None


@dataclass(frozen=True)
class AdminState:
    """Резолвер администратора без пробы: адрес в туннеле и поставлен ли (`None` — не узнать)."""
    addr: Addr4
    installed: bool | None


@dataclass(frozen=True)
class Record:
    """Сервис локальной сети шлюза для устройств администратора: имя сервиса, метка хоста, адрес и порт."""
    name: Annotated[str, Max(63)]
    host: Annotated[str, Max(63)]
    addr: Addr4
    port: Port


Records = Annotated[list[Record], Max(64)]

ADMIN_DEFAULT: Final = "10.255.53.53"                    # адрес резолвера администратора по умолчанию
# адрес перехвата DNS (dummy-интерфейс, куда перехват DNS ведёт :53 пользователей, у которых в конфиге чужой
# резолвер) — зеркало умолчания `DNS_ADDR` скрипта поставки `install/routing-host-setup.sh` (расхождение ловит тест);
# служебный адрес пространства адресов в туннеле (`slots`)
INTERCEPT_ADDR: Final = "10.255.53.1"
PROBE_S: Final = 2                                       # с на попытку пробы `UDP :53`
PROBE_TRIES: Final = 3
MOVING_S: Final = 240                                    # с — потолок шагов резолвера в окне переезда

# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`) ──
# users_silent: свой резолвер пользователей не отвечает (данные: `addrs` через запятую, `hint` — `Hint`)
# bind_failed: порт 53 адреса своего экземпляра держит не он или юнит не запущен (данные: `why` — `BindWhy`, `addrs`
# через запятую, `proc` — имя держателя, пусто — не узнать)
RemarkCode = Literal["users_silent", "bind_failed"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NOT_INSTALLED: Final = "not_installed"                   # резолвера администратора на хосте нет
RECORD: Final = "record"                                 # запись не по форме или два сервиса на один адрес и порт
SCRIPT: Final = "script"                                 # исполнитель отказал: `data.end`, `data.ran_why`, `data.detail`
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`

# ── настройки ────────────────────────────────────────────────────────────────
# проверки `dns_first`, `dns_second` —
# `Built.setting_checks` модуля; адрес двойников окна переезда пишет сам модуль (`moving_start`, `Conf.put`)
_NET: Final = "agent/network.yaml"
DNS1: Final = Setting("app.client_config.dns1", "1.1.1.1", Limits("str", form="ip"), _NET, settable=True, restore="line")
DNS2: Final = Setting("app.client_config.dns2", "1.0.0.1", Limits("str", form="ip_or_empty"), _NET, settable=True,
                      restore="line")
ADMIN_DNS: Final = Setting("app.client_config.admin_dns", ADMIN_DEFAULT, Limits("str", form="ip"), _NET, restore="line")
MOVING_DNS: Final = Setting("app.awg.migration_dns", "", Limits("str", form="ip_or_empty"), _NET, restore="line")
SETTINGS: Final = (DNS1, DNS2, ADMIN_DNS, MOVING_DNS)
