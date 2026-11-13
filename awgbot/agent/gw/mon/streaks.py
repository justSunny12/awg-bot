"""streaks.py — серии монитора шлюза: какие события несёт тревога и отбой каждой серии.

Открытая таблица: монитор выпускает эти события (имя — литералом на месте выпуска,
таблица с ним сверена тестом), отметка «взведено» по доставке находит по событию
свою серию, а почта шлюза без бота узнаёт тревоги, которые монитор пересобирает
сам каждый такт. Нагрузка шлюза — свои события, а не тревоги ресурсов сервера:
слова другие, и у сервера свои действия после доставки.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto import events as ev

# ключ стрика → (событие тревоги, событие отбоя, вариант). Ключ и есть то, что
# измеряют, — имена берутся по нему, подпись streak_alert при этом не растёт.
STREAK_EVENTS: Final[dict[str, tuple[str, str, str]]] = {
    "link": (ev.evt_gateway_link_down, ev.evt_gateway_link_up, ""),
    "egress": (ev.evt_gateway_uplink_down, ev.evt_gateway_uplink_up, ""),
    "plumbing": (ev.evt_gateway_plumbing_broken, ev.evt_gateway_plumbing_restored, ""),
    "lan": (ev.evt_gateway_transit_broken, ev.evt_gateway_transit_restored, ""),
    "kernels": (ev.evt_health_kernel_module_missing, ev.evt_health_kernel_module_restored, ""),
    "power": (ev.evt_health_power_low, ev.evt_health_power_restored, ""),
    "temp": (ev.evt_health_overheat, ev.evt_health_overheat_cleared, ""),
    "cpu": (ev.evt_health_gateway_load_high, ev.evt_health_gateway_load_recovered, "cpu"),
    "ram": (ev.evt_health_gateway_load_high, ev.evt_health_gateway_load_recovered, "ram"),
    "disk": (ev.evt_health_gateway_load_high, ev.evt_health_gateway_load_recovered, "disk"),
}

# варианты тревоги серии, когда они не общие с отбоем: тревога линка — громкая или по тихим часам (звук
# решает настройка «простой со звуком»), а отбой у неё один, без варианта
ALARM_VARIANTS: Final[dict[str, tuple[str, ...]]] = {"link": ("loud", "calm")}

# (событие, вариант) тревоги или отбоя → ключ серии: действие после доставки ставит её «взведено»
SERIES_OF: Final[dict[tuple[str, str], str]] = {
    pair: key for key, (on, off, variant) in STREAK_EVENTS.items()
    for pair in ((off, variant), *((on, v) for v in ALARM_VARIANTS.get(key, (variant,))))}
