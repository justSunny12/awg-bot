"""Догадки тестов модуля `fw` о том, чего договор не называет, — одним местом (на стыке
правится здесь).

Договор называет таблицы (`inet awg_bot_guard`, `inet awg_bot_acct`, `inet awg_gw_guard`,
`inet awg_lan`), операции и ответы. Не называет — и тесты берут отсюда:
- таблицу и набор блокировок: тесты их не называют, а находят в ядре по адресу
  (`Nft.find_set`) после первой постановки;
- файл загрузки таблицы хоста: тесты его не называют, а находят под `/etc` по содержимому
  (файл, чей текст — поставленная в ядро таблица);
- `FW_ENV` — путь файла локальных настроек файервола шлюза (договор: «`firewall.env`»);
- `NFT_CONF` — главный конфиг службы nftables, в котором закрепляется загрузка при старте;
- чтение чужой цепочки FORWARD — `nft list chain ip filter FORWARD` (политика) и
  `iptables -S FORWARD` (наши разрешения: `-A FORWARD -i|-o <линк> [-m comment …] -j ACCEPT`).
Перезапуск службы хоста — новая сборка над тем же окружением (`LazyCore`), как процесс
после рестарта юнита.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from awgbot.core.fw.model import HostSpec

from tests5.core.fw._nft import Nft
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.fixtures import LazyCore
from tests5.kit.core.system import CORE_STATE

GUARD = "inet awg_bot_guard"
ACCT = "inet awg_bot_acct"
GW_GUARD = "inet awg_gw_guard"
GW_LAN = "inet awg_lan"
FW_ENV = "/etc/awg-gw/firewall.env"
NFT_CONF = "/etc/nftables.conf"
HOST_STATE_DIR = CORE_STATE                    # каталог состояния службы хоста сервера

# спецификация таблицы хоста: сервер с фильтром, порт 2222, подсеть туннеля и устройство администратора
SPEC = HostSpec(ssh_port=2222, ssh_allow4=("203.0.113.7/32",), tunnel_nets4=("10.8.1.0/24",),
                tunnel_admin4=("10.8.1.2",), tunnel_ifs=("awg0",), udp_ports=(51820,), nat_exclude_ifs=("awg0",),
                wan_ifs=("eth0",))
OTHER = replace(SPEC, tunnel_admin4=("10.8.1.2", "10.8.1.3"))
TRY = replace(SPEC, ssh_allow4=("198.51.100.9/32",))
TRY2 = replace(SPEC, ssh_allow4=("198.51.100.10/32",))


def host(system: Any) -> Nft:
    """Хост сервера для таблицы файервола: ядро nft и systemd, который соглашается."""
    nft = Nft(system)
    system.program("systemctl", out="")
    return nft


def restarted(env: dict[str, str]) -> tuple[LazyCore, CoreCaller]:
    """Служба хоста после перезапуска юнита: новая сборка над тем же хостом и каталогом состояния.
    Остановить — `lazy.close()`."""
    lazy = LazyCore(env)
    return lazy, CoreCaller(lazy, "agent")


def placed(nft: Nft, key: str = GUARD) -> list[str]:
    """Тексты, которые ядро приняло постановкой (без проверок) и в которых есть таблица `key`."""
    return [e["text"] for e in nft.loads(check=False, ok=True) if f"table {key}" in (e["text"] or "")]


def checked(nft: Nft, key: str = GUARD) -> list[str]:
    return [e["text"] for e in nft.loads(check=True) if f"table {key}" in (e["text"] or "")]


def load_file(system: Any, text: str) -> str | None:
    """Файл под `/etc` с этим текстом (файл загрузки таблицы при старте системы)."""
    found = [p for p, data in system.tree("/etc").items() if p != NFT_CONF and data.decode("utf-8", "replace") == text]
    return found[0] if found else None


__all__ = ["GUARD", "ACCT", "GW_GUARD", "GW_LAN", "FW_ENV", "NFT_CONF", "HOST_STATE_DIR", "SPEC", "OTHER", "TRY", "TRY2", "host",
           "restarted", "placed", "checked", "load_file"]
