"""checks.py — имена проверок и битов питания шлюза: одни на карточке, в «🩺 Здоровье» и в «🔀 VPN за шлюзом».

Коды — договор шлюза (`gw.mon.model`): полноту сверяет тест. Код, которого бот не знает (шлюз новее), называется общим
словом: проверка не прошла — и это сказано, хоть и без имени.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

# код проверки → имя; перечень кодов — договор шлюза, полноту сверяет тест
CHECKS: Final[Mapping[str, str]] = {
    "guard": "Обвязка", "ip_forward": "Пересылка пакетов", "masq_isolation": "Изоляция маскарада",
    "chains": "Цепочки файервола", "forward_policy": "Политика пересылки", "unit": "Автозапуск обвязки",
    "uplink_policy": "Маршрут через аплинк", "uplink_masq": "Маскарад аплинка", "client_masq": "Маскарад пользователей",
    "router_masq": "Маскарад к роутеру", "tg_route": "Маршруты Telegram", "gh_route": "Маршруты GitHub",
    "peer_nets": "Подсети других шлюзов", "link": "Линк", "module": "Модуль AWG", "egress": "Выход наружу",
    "lists_script": "Скрипт списков", "transit": "VPN за шлюзом", "resolver": "Резолвер", "upstream": "Вышестоящий DNS",
    "lan_table": "Таблица локальной сети", "lists": "Списки локальной сети", "lan_traffic": "Трафик из локальной сети",
    "lan_dns": "DNS из локальной сети", "own_lists": "Свои списки", "smb_own": "SMB: свои", "smb_peers": "SMB: внешние",
    "ssh_port": "Порт SSH", "ssh_filter": "Фильтр SSH",
}
THROTTLE: Final[Mapping[str, str]] = {
    "under_voltage": "недонапряжение", "freq_capped": "частота ограничена", "throttled": "троттлинг",
    "soft_temp_limit": "мягкий предел температуры",
}
OTHER: Final = "Другая проверка"


def name(code: str) -> str:
    return CHECKS.get(code, OTHER)


def throttle(codes: Iterable[str]) -> str:
    """Что взведено в слове питания; незнакомый бит — кодом."""
    return "; ".join(THROTTLE.get(c, c) for c in codes)


__all__ = ["CHECKS", "OTHER", "THROTTLE", "name", "throttle"]
