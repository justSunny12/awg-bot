"""policy.py — наблюдение за состоянием и сборка политики: правило, маршрут таблицы, MSS-клэмп, включение маркировки."""

from __future__ import annotations

from typing import Optional

from awgbot.common import config

from . import backend, base, marking
from . import slots as slotpolicy       # параметр ensure_policy тоже зовётся slots
from .base import log

# ── Наблюдение за состоянием (только чтение; для диагностики) ────────────────

def rule_present() -> bool:
    """Стоит ли ip rule — постоянная обвязка, не рубильник."""
    return marking._rule_present()


def hook_present() -> bool:
    """Стоит ли РУБИЛЬНИК: заходит ли трафик пользователей в правила маркировки."""
    return marking._hook_present()


def table_route() -> Optional[str]:
    """Маршрут по умолчанию в таблице фичи, как его показывает ядро."""
    proc = base._host(["ip", "route", "show", "default", "table",
                  str(config.ROUTING_TABLE)], check=False, timeout=base._PROBE_TIMEOUT)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode(errors="replace").strip() or None


def mss_clamp_present(iface: str = "") -> bool:
    iface = iface or base._active_if()
    if not iface:
        return False
    return iface in backend.get().seen().clamps


def set_count(name: str) -> int:
    """Сколько адресов в наборе — для диагностики.

    Пустой набор не авария (правило метит то, что В НАБОРЕ, значит из пустого
    следует «на шлюз не идёт ничего»), но означает, что режим не работает: либо
    списки не скачаны, либо резолвер не может писать в набор — а это самый
    молчаливый из отказов, резолв при нём исправен."""
    try:
        return int(backend.get().seen().sets.get(name, 0))
    except base.RoutingError:
        return 0


def ensure_mss_clamp(iface: str = "") -> None:
    """Подрезать MSS у соединений, уходящих на шлюз. Идемпотентно.

    Путь на шлюз инкапсулирован ДВАЖДЫ: устройство → ВПС (AmneziaWG) и ВПС → шлюз
    (второй туннель со своей обфускацией). Заголовков набегает заметно больше,
    чем на обычном пути, а устройство об этом не знает — оно согласовало MSS под MTU
    своего туннеля. Крупные сегменты упираются в лимит уже за ВПС.

    Само по себе это лечится PMTU Discovery, но он держится на ICMP «fragmentation
    needed», который должен пройти обратно через оба туннеля и провайдера
    шлюза. На практике эти ICMP теряются, и получается худший вид поломки:
    хендшейк и DNS проходят (пакеты мелкие), а страницы не открываются — со
    стороны «интернет отвалился», хотя связь есть.

    Поэтому не надеемся на ICMP, а подрезаем MSS в SYN. Правило — в цепочке
    пересылки таблицы транзита: на входе пакета исходящий интерфейс ещё не
    известен, а маркировка живёт именно там.
    """
    iface = iface or base._active_if()
    if not iface:
        return
    if backend.get().clamp_add(iface):
        log.info("routing: включён MSS-кламп на %s", iface)


def ensure_policy(active_iface: str = "", slots=()) -> None:
    """Статическая часть политики: маршрут, ip rule и MSS-кламп. Идемпотентно.

    Раньше правило и маршрут ставились вместе с включением режима и снимались
    вместе с ним. Из-за этого зонд живости не мог проверить путь в состоянии
    деградации: маршрут в шлюз лежит в таблице фичи, а выбирает её как раз это
    правило — снят рубильник, и проверять стало нечем, то есть вернуться из
    деградации бот мог только вслепую.

    Поэтому маршрут с правилом — постоянная обвязка (сами по себе они трафик
    никуда не уводят: в цепочку никто не прыгает, метить некому), а рубильником
    служит ХУК в PREROUTING.

    active_iface — линк, который несёт трафик; slots — [(slot_id, iface)]
    всех слотов: у каждого своя таблица (зонд резерва и адреса в туннеле его
    локальных сетей) и MSS-кламп на своём линке. Маршрутов настоящих подсетей
    в основной таблице больше нет: в сеть шлюза ведёт адрес в туннеле через
    метку слота (таблица inet awg_lan_map, routing/lanmap). Без слотов (до
    первого назначения) — только маршрут и кламп по интерфейсу конфига.
    """
    active_iface = active_iface or base._active_if()
    if not active_iface:
        return
    # Каждый шаг — в своём try: лежащий линк активного слота (маршрут таблицы
    # фичи не ставится) не должен оставлять без таблиц и правил остальные
    # слоты — на них держатся адреса в туннеле их сетей. Отказы — одной ошибкой
    # в конце; нет инструментов — RoutingUnavailable, как раньше.
    errors: list[base.RoutingError] = []

    def step(fn, *args) -> None:
        try:
            fn(*args)
        except base.RoutingError as e:
            errors.append(e)
    step(marking.ensure_route, active_iface)
    if slots:
        for sid, iface in slots:
            step(slotpolicy.ensure_slot_policy, sid, iface)
            step(ensure_mss_clamp, iface)
    else:
        step(ensure_mss_clamp, active_iface)
    step(lambda: marking._rule_present() or base._host(["ip", "rule", "add", *marking._RULE]))
    if errors:
        cls = base.RoutingUnavailable if any(isinstance(e, base.RoutingUnavailable) for e in errors) \
            else base.RoutingError
        raise cls("; ".join(str(e) for e in errors))


def set_marking_enabled(on: bool) -> None:
    """Главный рубильник: заходит ли трафик пользователей в правила маркировки.

    Выключение — механизм ГРАЦИОЗНОЙ ДЕГРАДАЦИИ при непроходимом шлюзе: метить
    перестаём, трафик уходит обычным путём с зарубежным адресом. Пользователь
    видит «банк ругается на IP», а не «интернета нет». Идемпотентно.

    Включение ставит только то, без чего метка никуда не ведёт: правило выбора
    таблицы и — если в таблице НЕТ маршрута вовсе — маршрут в линк по
    умолчанию. Стоящий маршрут не трогается: его ведёт переключение слотов, и
    перезапись линком из настроек уводила трафик на первый шлюз при любом
    активном (пока такт не вернёт) — в лежащий линк, если первый шлюз лежит.
    """
    if not config.ROUTING_GW_INTERFACE:
        return
    subnets = marking._subnets()
    if not on:
        if backend.get().hooks_put(()):
            log.info("routing: маркировка снята (деградация)")
        return
    if marking._hook_present():
        return
    if not marking._rule_present():
        base._host(["ip", "rule", "add", *marking._RULE])
    if table_route() is None:
        marking.ensure_route()
    backend.get().hooks_put(subnets)
    log.info("routing: маркировка включена (%d подсет.)", len(subnets))
