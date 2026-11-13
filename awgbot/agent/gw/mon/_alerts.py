"""_alerts.py — гистерезис тревог и тик монитора шлюза.

Серии замеров (линк, выход наружу, обвязка, VPN-транзит, ядра, питание,
температура, нагрузка) и разовые слова тика выпускаются событиями очереди: имя —
литералом на месте выпуска, «взведено» серии ставит действие после доставки
(`streak_told`), у шлюза без бота — сам выпуск. Звук тревоги линка решает настройка
«простой со звуком»: она выбирает вариант события (`loud` — срочно, `calm` — по тихим
часам), письмо «сразу» у обоих.
"""
from __future__ import annotations

import socket
from typing import TYPE_CHECKING, Callable

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.mon import _adopt
from awgbot.agent.gw.mon._ports import Status
from awgbot.agent.gw.mon.streaks import SERIES_OF, STREAK_EVENTS
from awgbot.agent.kernel.transit import Notification
from awgbot.common.gwchan.gwchecks import CHECK_EGRESS, CHECK_GROUPS_SOFT
from awgbot.proto import events as ev
from awgbot.render.gateway import own as _own_words

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon


def streak_alert(m: "Mon", key: str, bad: bool | None, streak: int,
                 on_text: str, off_text: str, loud: bool = True,
                 critical: bool = True) -> list[Notification]:
    """Гистерезис по стрикам — общий с основным ботом (domain/alerts):
    алерт после N плохих замеров подряд, отбой после N хороших, «взведён»
    — по факту доставки."""
    kind_on, kind_off, variant = STREAK_EVENTS.get(key, ("", "", ""))
    return m.p.alerts.streak((f"gwst_hi_{key}", f"gwst_lo_{key}", f"gwst_armed_{key}"),
                             bad, streak, on_text, off_text, loud=loud, critical=critical,
                             kind_on=kind_on, kind_off=kind_off, variant=variant)


def streak_word(m: "Mon", key: str, bad: bool | None, streak: int) -> str | None:
    """Серия `key` событиями: тот же гистерезис и те же ключи состояния, что у
    `streak_alert`, но вместо уведомления — слово, которое пора сказать (`high`,
    `recovered`, `None`). «Взведено» здесь не пишется: его ставит доставка события.
    `None` — замера нет: счётчики стоят («не смог посмотреть» — не норма и не отказ)."""
    if bad is None:
        return None
    db = m.p.db
    hi = int(db.get_state(f"gwst_hi_{key}") or 0)
    lo = int(db.get_state(f"gwst_lo_{key}") or 0)
    armed = db.get_state(f"gwst_armed_{key}") == "1"
    hi, lo, word = m.p.alerts.advance(hi, lo, bad, armed, streak)
    db.set_state(f"gwst_hi_{key}", str(hi))
    db.set_state(f"gwst_lo_{key}", str(lo))
    return word


def streak_told(m: "Mon", kind: str, variant: str, armed: bool) -> None:
    """Действие после доставки тревоги («взведено») и отбоя («снято») серии: серию
    называет событие. Событие не серии — строка ошибки: повторять подтверждение
    бесполезно, отметке ставиться некуда."""
    key = SERIES_OF.get((kind, variant))
    if key is None:
        log.error("gateway: событие %s%s — не серия монитора, «взведено» не поставлено",
                  kind, "." + variant if variant else "")
        return
    m.p.db.set_state(f"gwst_armed_{key}", "1" if armed else "0")


def _series(m: "Mon", key: str, bad: bool | None, streak: int,
            high: Callable[[], object], back: Callable[[], object]) -> None:
    """Шаг серии: пора — выпустить тревогу (`high`) или отбой (`back`)."""
    word = streak_word(m, key, bad, streak)
    if word == "high":
        high()
    elif word == "recovered":
        back()


def monitor_tick(m: "Mon") -> list[Notification]:
    """Один проход: снять всё, сохранить снимок для панели, выпустить тревоги.

    Отказ линка — ГРОМКИЙ и с коротким стриком: шлюз существует ради линка,
    и час тишины здесь равен часу неработающего РФ-доступа у всех. Остальное
    — обычные события с обычными стриками. Ответ — прежней формы, пустой
    перечень: всё сказано событиями (и «фильтр последовал за портом sshd» —
    реконсайл SSH внутри снимка).
    """
    h, mem = m.p.hooks, m.p.mem
    streak = m.p.settings.get_int("app.monitoring.alert_streak", 5)

    # Весь тик — одной транзакцией: снимок для панели, месячный трафик,
    # стрики и события серий. Было три коммита за тик (снимок, трафик,
    # стрики) — на флеш шлюза это три fsync каждые три минуты; стал один.
    with m.p.db.transaction():
        _adopt.adopt(m)                          # до снимка: он перепишет снимок, по которому видны причины
        st = h.snapshot()
        tick_alerts(m, st, streak)

    try:
        h.tg_mark_ensure(st.tg_missing)          # без повторной пробы
    except Exception as e:                          # noqa: BLE001
        log.warning("gateway: tg_mark_ensure: %s", e)
    fixed: list[str]
    try:
        fixed = h.uplink_policy_heal()
    except Exception as e:                          # noqa: BLE001
        log.warning("gateway: uplink_policy_heal: %s", e)
        fixed = []
    if mem.pop("_masq_stale", False):
        h._reassert_throttled("маскарад пользователей не на интерфейсе маршрута по умолчанию")
    # перепроверка — exec'ы nft и ip: только когда реассерт вообще не под троттлингом
    if mem.pop("_router_masq_stale", False) and h._reassert_due() and h._router_masq_stale_now():
        h._reassert_throttled("маскарад подсетей других шлюзов к роутеру разошёлся с маршрутом по умолчанию")
    try:
        h.keep_fw_finish()                       # файервол с сервера ждал перезапуска обвязки
    except Exception as e:                          # noqa: BLE001
        log.warning("gateway: keep_fw_finish: %s", e)
    # Реконсайл SSH прошёл внутри status() — до проверок, чтобы снимок не
    # называл «реассерт не прошёл» то, что ещё не пробовали; его слово о
    # смене порта уже в очереди событий.
    if fixed:
        # Одно событие на факт: пропажа правила — событие (обычно
        # перезапуск systemd-networkd), о котором стоит знать, а не стрик.
        m.events.emit(ev.evt_gateway_tg_route_healed, "", {"rules": [str(r) for r in fixed]})

    return []


def tick_alerts(m: "Mon", st: Status, streak: int) -> list[Notification]:
    """Серии одного такта — событиями очереди. Ответ — прежней формы, пустой перечень."""
    h, settings, events = m.p.hooks, m.p.settings, m.events
    hs_bad = not h.link_ok(st)
    # Хвост «РФ-доступ у пользователей не работает» решает сторона доклада (`_rf_note`), звук —
    # настройка «простой со звуком»: выключена — тревога та же, но по тихим часам (вариант calm)
    def _link_rf() -> dict[str, object]:
        return {"rf_down": True} if h._rf_note(_own_words.LINK_DOWN_RF) else {}
    if settings.get_bool("app.gateway.link_alert_loud", True):
        def link_down() -> object:
            return events.emit(ev.evt_gateway_link_down, "loud", _link_rf())
    else:
        def link_down() -> object:
            return events.emit(ev.evt_gateway_link_down, "calm", _link_rf())
    _series(m, "link", hs_bad, settings.get_int("app.gateway.link_alert_streak", 2), link_down,
            lambda: events.emit(ev.evt_gateway_link_up))

    # Лежащий канал шлюза для РФ-доступа равносилен лежащему линку —
    # тот же короткий стрик, а не общий на пять тиков. Хвост «РФ-доступ не
    # работает» решает сторона доклада (`_rf_note`): есть хвост — поле события.
    host = socket.gethostname()
    _series(m, "egress", st.egress_ok is False, settings.get_int("app.gateway.egress_alert_streak", 2),
            lambda: events.emit(ev.evt_gateway_uplink_down, "",
                                {"rf_down": True} if h._rf_note(_own_words.UPLINK_DOWN_RF) else {}),
            lambda: events.emit(ev.evt_gateway_uplink_up, "", {"host": host}))

    # выход наружу — своя тревога строкой выше (и свой, короткий стрик): в перечень неисправностей
    # обвязки его проверка не идёт, иначе одна беда приходит двумя сообщениями (у шлюза без бота —
    # двумя письмами)
    broken = [c for c in st.checks
              if c.ok is False and c.group not in CHECK_GROUPS_SOFT and c.name != CHECK_EGRESS]
    _series(m, "plumbing", bool(broken), streak,
            lambda: events.emit(ev.evt_gateway_plumbing_broken, "",
                                {"checks": [f"{c.name} — {c.detail}" for c in broken[:3]]}),
            lambda: events.emit(ev.evt_gateway_plumbing_restored))
    # локальная сеть без VPN — отдельно и не критично: тишина в пустой
    # локальной сети или упавший резолвер — не «РФ-доступ у всех лёг»
    lan_broken = [c for c in st.checks if c.ok is False and c.group == "lan"]
    subnet = (st.lan or {}).get("subnet", "") or ""
    _series(m, "lan", bool(lan_broken), streak,
            lambda: events.emit(ev.evt_gateway_transit_broken, "",
                                {"checks": [f"{c.name} — {c.detail}" for c in lan_broken[:3]]}),
            lambda: events.emit(ev.evt_gateway_transit_restored, "",
                                {"host": host} | ({"subnet": str(subnet)} if subnet else {})))

    _series(m, "kernels", bool(st.kernels_missing), streak,   # не критично: стреляет только на ребуте
            lambda: events.emit(ev.evt_health_kernel_module_missing, "",
                                {"kernels": [str(k) for k in st.kernels_missing]}),
            lambda: events.emit(ev.evt_health_kernel_module_restored))

    under_now = bool(st.throttled and st.throttled.get("now"))
    _series(m, "power", under_now, 2,
            lambda: events.emit(ev.evt_health_power_low, "",
                                {"flags": [str(f) for f in (st.throttled or {}).get("now", [])]}),
            lambda: events.emit(ev.evt_health_power_restored))

    # градусы — целым, как их показывали слова (округление то же, что у «{:.0f}»)
    temp = st.temp
    heat = {} if temp is None else {"temperature": round(temp)}
    _series(m, "temp", None if temp is None else temp >= settings.get_int("app.gateway.temp_alert_c", 75), streak,
            lambda: events.emit(ev.evt_health_overheat, "", heat),
            lambda: events.emit(ev.evt_health_overheat_cleared))

    # алерты хоста — общим тумблером и порогами с основным ботом; первый замер процесса
    # снят во время его же старта (hostmetrics.read_cpu) — в счёт не идёт ни один ресурс такта.
    # Слова и события — шлюза (`gateway_load`), не тревоги ресурсов сервера.
    warmup = bool(m.p.mem.pop("_cpu_warmup", False))
    if settings.get_bool("resource_alerts.enabled", True) and not warmup:
        load: tuple[tuple[str, float | None, Callable[[int], object], Callable[[], object]], ...] = (
            ("cpu", st.cpu, lambda v: events.emit(ev.evt_health_gateway_load_high, "cpu", {"value": v}),
             lambda: events.emit(ev.evt_health_gateway_load_recovered, "cpu")),
            ("ram", st.ram, lambda v: events.emit(ev.evt_health_gateway_load_high, "ram", {"value": v}),
             lambda: events.emit(ev.evt_health_gateway_load_recovered, "ram")),
            ("disk", st.disk, lambda v: events.emit(ev.evt_health_gateway_load_high, "disk", {"value": v}),
             lambda: events.emit(ev.evt_health_gateway_load_recovered, "disk")))
        for name, val, high, back in load:
            bad = None if val is None else \
                val >= settings.get_int(f"resource_alerts.thresholds_percent.{name}", 80)
            value = 0 if val is None else round(val)
            _series(m, name, bad, streak, lambda: high(value), back)

    return []
