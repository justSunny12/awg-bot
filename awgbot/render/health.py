"""health.py — тексты событий здоровья хоста: высокая загрузка и отбой (сервера
AWG и шлюза — разные слова), ядра без модуля awg, питание и перегрев шлюза,
перезагрузка хоста.

Слова те же, что у строк на месте выпуска (`domain/services/health`,
`agent/gw/mon/_alerts`) и у прежней функции текста (`bot/texts/gateway/bundle`):
там они теперь берутся отсюда. Загрузка — число процентов, как в тексте (замер
округлён: с порогом сравнивается сам замер, это решает место выпуска).
"""
from __future__ import annotations

import html
from typing import Callable, Iterable

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.gateways import checks
from awgbot.render.words import items, num

LABELS: dict[str, tuple[str, str]] = {"cpu": ("CPU", "🖥"), "ram": ("RAM", "🧠"), "disk": ("Диск", "💽")}

KERNELS_BACK = "✅ Все установленные ядра покрыты модулем awg"
POWER_BACK = "✅ Питание шлюза в норме"
TEMP_BACK = "✅ Температура процессора в норме"
KERNELS_SHOWN = 4                   # ядер в тревоге — первые четыре


def resource_high(resource: str, value: float, threshold: int, streak: int) -> str:
    label, icon = LABELS[resource]
    return (f"⚠️ {icon} Высокая загрузка: {label} {value:.0f}% "
            f"(порог {threshold}%, держится ≥{streak} замеров)")


def resource_recovered(resource: str, value: float, threshold: int) -> str:
    label, icon = LABELS[resource]
    return f"✅ {icon} {label} вернулся в норму: {value:.0f}% (ниже порога {threshold}%)"


def kernels_missing(kernels: Iterable[str]) -> str:
    return ("⚠️ Ядра без модуля awg: " + ", ".join(html.escape(k, quote=False) for k in list(kernels)[:KERNELS_SHOWN]) +
            ". Ребут в такое ядро оставит шлюз без туннелей")


def power_low(flags: Iterable[str]) -> str:
    return "⚠️ Питание шлюза: " + html.escape(checks.throttle(flags), quote=False) + ". Классика тихой смерти — проверь блок питания"


def overheat(temp: float) -> str:
    return f"🌡 Процессор {temp:.0f} °C — перегрев"


def gateway_resource_high(label: str, value: float, unit: str) -> str:
    return f"📈 {label} шлюза: {value:.0f}{unit} — выше порога"


def gateway_resource_recovered(label: str) -> str:
    return f"✅ {label} шлюза снова в норме"


def host_rebooted(who: str) -> str:
    """«Шлюз перезагрузился — агент шлюза снова на связи» — после всех проверок
    старта; who — «бота» (сервер AWG) / «агента» (шлюз). Бота на шлюзе нет: на
    связь после загрузки выходит его агент. Какой шлюз — сказано первой строкой события (`words.said_by`): имя машины
    рядом с ней было бы вторым именем."""
    if who == "агента":
        return "⚠️ Шлюз перезагрузился — агент шлюза снова на связи"
    return "⚠️ Сервер AWG перезагрузился — бот снова на связи"


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _resource_high(resource: str) -> Callable[[Shown], str]:
    def fn(s: Shown) -> str:
        return resource_high(resource, num(s, "value"), num(s, "threshold"), num(s, "streak"))
    return fn


def _resource_back(resource: str) -> Callable[[Shown], str]:
    def fn(s: Shown) -> str:
        return resource_recovered(resource, num(s, "value"), num(s, "threshold"))
    return fn


def _gateway_high(resource: str) -> Callable[[Shown], str]:
    def fn(s: Shown) -> str:
        return gateway_resource_high(LABELS[resource][0], num(s, "value"), "%")
    return fn


def _gateway_back(resource: str) -> Callable[[Shown], str]:
    def fn(s: Shown) -> str:
        return gateway_resource_recovered(LABELS[resource][0])
    return fn


for _res in LABELS:
    template(ev.evt_health_resource_high, variants=[_res])(_resource_high(_res))
    template(ev.evt_health_resource_recovered, variants=[_res])(_resource_back(_res))
    template(ev.evt_health_gateway_load_high, variants=[_res])(_gateway_high(_res))
    template(ev.evt_health_gateway_load_recovered, variants=[_res])(_gateway_back(_res))


@template(ev.evt_health_kernel_module_missing)
def _kernels(s: Shown) -> str:
    return kernels_missing([str(k) for k in items(s, "kernels")])


@template(ev.evt_health_kernel_module_restored)
def _kernels_back(s: Shown) -> str:
    return KERNELS_BACK


@template(ev.evt_health_power_low)
def _power(s: Shown) -> str:
    return power_low([str(f) for f in items(s, "flags")])


@template(ev.evt_health_power_restored)
def _power_back(s: Shown) -> str:
    return POWER_BACK


@template(ev.evt_health_overheat)
def _overheat(s: Shown) -> str:
    return overheat(num(s, "temperature"))


@template(ev.evt_health_overheat_cleared)
def _overheat_back(s: Shown) -> str:
    return TEMP_BACK


@template(ev.evt_health_host_rebooted, variants=["server"])
def _rebooted_server(s: Shown) -> str:
    return host_rebooted("бота")


@template(ev.evt_health_host_rebooted, variants=["gateway"])
def _rebooted_gateway(s: Shown) -> str:
    return host_rebooted("агента")
