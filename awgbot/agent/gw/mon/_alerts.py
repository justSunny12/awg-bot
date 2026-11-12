"""_alerts.py — гистерезис тревог и тик монитора шлюза."""
from __future__ import annotations

import html
import socket
from typing import TYPE_CHECKING, Final

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.mon._ports import Status
from awgbot.agent.kernel.transit import Notification
from awgbot.common.gwchan.gwchecks import CHECK_EGRESS, CHECK_GROUPS_SOFT
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon

# ключ стрика → (событие тревоги, событие отбоя, вариант). Ключ и есть то, что
# измеряют, — имена берутся по нему, подпись _streak_alert при этом не растёт.
_STREAK_EVENTS: Final[dict[str, tuple[str, str, str]]] = {
    "link": (ev.evt_gateway_link_down, ev.evt_gateway_link_up, ""),
    "egress": (ev.evt_gateway_uplink_down, ev.evt_gateway_uplink_up, ""),
    "plumbing": (ev.evt_gateway_plumbing_broken, ev.evt_gateway_plumbing_restored, ""),
    "lan": (ev.evt_gateway_transit_broken, ev.evt_gateway_transit_restored, ""),
    "kernels": (ev.evt_health_kernel_module_missing, ev.evt_health_kernel_module_restored, ""),
    "power": (ev.evt_health_power_low, ev.evt_health_power_restored, ""),
    "temp": (ev.evt_health_overheat, ev.evt_health_overheat_cleared, ""),
    "cpu": (ev.evt_health_resource_high, ev.evt_health_resource_recovered, "cpu"),
    "ram": (ev.evt_health_resource_high, ev.evt_health_resource_recovered, "ram"),
    "disk": (ev.evt_health_resource_high, ev.evt_health_resource_recovered, "disk"),
}


def streak_alert(m: "Mon", key: str, bad: bool | None, streak: int,
                 on_text: str, off_text: str, loud: bool = True,
                 critical: bool = True) -> list[Notification]:
    """Гистерезис по стрикам — общий с основным ботом (domain/alerts):
    алерт после N плохих замеров подряд, отбой после N хороших, «взведён»
    — по факту доставки."""
    kind_on, kind_off, variant = _STREAK_EVENTS.get(key, ("", "", ""))
    return m.p.alerts.streak((f"gwst_hi_{key}", f"gwst_lo_{key}", f"gwst_armed_{key}"),
                             bad, streak, on_text, off_text, loud=loud, critical=critical,
                             kind_on=kind_on, kind_off=kind_off, variant=variant)


def monitor_tick(m: "Mon") -> list[Notification]:
    """Один проход: снять всё, сохранить снимок для панели, вернуть алерты.

    Отказ линка — ГРОМКИЙ и с коротким стриком: шлюз существует ради линка,
    и час тишины здесь равен часу неработающего РФ-доступа у всех. Остальное
    — обычные уведомления с обычными стриками.
    """
    h, mem = m.p.hooks, m.p.mem
    notes: list[Notification] = []
    streak = m.p.settings.get_int("app.monitoring.alert_streak", 5)

    # Весь тик — одной транзакцией: снимок для панели, месячный трафик и
    # стрики. Было три коммита за тик (снимок, трафик, стрики) — на флеш
    # шлюза это три fsync каждые три минуты; стал один.
    with m.p.db.transaction():
        st = h.snapshot()
        notes += tick_alerts(m, st, streak)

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
    # называл «реассерт не прошёл» то, что ещё не пробовали; уведомления
    # оттуда забираем здесь.
    notes += mem.pop("_ssh_pending", [])
    if fixed:
        # Одно уведомление на факт: пропажа правила — событие (обычно
        # перезапуск systemd-networkd), о котором стоит знать, а не стрик.
        notes.append(Notification(
            m.p.conf().admin_id,
            "🔧 Политика «Telegram → аплинк» пропала и перевыставлена: "
            + ", ".join(fixed) + ". Обычно так делает перезапуск "
            "<code>systemd-networkd</code> — установщик шлюза запрещает ему трогать "
            "чужие правила; повторится — «🚑 Восстановить»",
            critical=False, kind=ev.evt_gateway_tg_route_healed))

    return [n for n in notes if n.text]


def tick_alerts(m: "Mon", st: Status, streak: int) -> list[Notification]:
    h, settings = m.p.hooks, m.p.settings
    notes: list[Notification] = []
    hs_bad = not h.link_ok(st)
    notes += h._streak_alert(
        "link", hs_bad, settings.get_int("app.gateway.link_alert_streak", 2),
        "🚨 Линк до сервера AWG мёртв: хендшейка нет дольше допустимого"
        + h._rf_note(". РФ-доступ у пользователей не работает"),
        "✅ Линк до сервера AWG ожил, хендшейк свежий",
        loud=settings.get_bool("app.gateway.link_alert_loud", True))

    # Лежащий канал шлюза для РФ-доступа равносилен лежащему линку —
    # тот же короткий стрик, а не общий на пять тиков.
    host = html.escape(socket.gethostname(), quote=False)
    notes += h._streak_alert(
        "egress", st.egress_ok is False,
        settings.get_int("app.gateway.egress_alert_streak", 2),
        "⚠️ Шлюз не выходит наружу: канал не отвечает"
        + h._rf_note(". РФ-доступ через шлюз не работает"),
        f"✅ Шлюз {host} снова выходит наружу")

    # выход наружу — своя тревога строкой выше (и свой, короткий стрик): в перечень неисправностей
    # обвязки его проверка не идёт, иначе одна беда приходит двумя сообщениями (у шлюза без бота —
    # двумя письмами)
    broken = [c for c in st.checks
              if c.ok is False and c.group not in CHECK_GROUPS_SOFT and c.name != CHECK_EGRESS]
    notes += h._streak_alert(
        "plumbing", bool(broken), streak,
        "⚠️ Обвязка шлюза неисправна: "
        + "; ".join(f"{html.escape(c.name, quote=False)} — {html.escape(c.detail, quote=False)}"
                    for c in broken[:3]),
        "✅ Обвязка шлюза снова в порядке")
    # локальная сеть без VPN — отдельно и не критично: тишина в пустой
    # локальной сети или упавший резолвер — не «РФ-доступ у всех лёг»
    lan_broken = [c for c in st.checks if c.ok is False and c.group == "lan"]
    subnet = html.escape((st.lan or {}).get("subnet", "") or "", quote=False)
    notes += h._streak_alert(
        "lan", bool(lan_broken), streak,
        "⚠️ VPN-транзит: "
        + "; ".join(f"{html.escape(c.name, quote=False)} — {html.escape(c.detail, quote=False)}"
                    for c in lan_broken[:3]),
        f"✅ VPN-транзит ({host}" + (f", <code>{subnet}</code>" if subnet else "")
        + ") снова в порядке", critical=False)

    notes += h._streak_alert(              # не критично: стреляет только на ребуте
        "kernels", bool(st.kernels_missing), streak,
        "⚠️ Ядра без модуля awg: " + ", ".join(html.escape(k, quote=False) for k in st.kernels_missing[:4]) +
        ". Ребут в такое ядро оставит шлюз без туннелей",
        "✅ Все установленные ядра покрыты модулем awg", critical=False)

    under_now = bool(st.throttled and st.throttled.get("now"))
    notes += h._streak_alert(
        "power", under_now, 2,
        "⚠️ Питание шлюза: " + "; ".join((st.throttled or {}).get("now", [])) +
        ". Классика тихой смерти — проверь блок питания",
        "✅ Питание шлюза в норме")

    temp_bad = None if st.temp is None else \
        st.temp >= settings.get_int("app.gateway.temp_alert_c", 75)
    notes += h._streak_alert(
        "temp", temp_bad, streak,
        f"🌡 Процессор {st.temp:.0f} °C — перегрев" if st.temp is not None else "",
        "✅ Температура процессора в норме")

    # алерты хоста — общим тумблером и порогами с основным ботом; первый замер процесса
    # снят во время его же старта (hostmetrics.read_cpu) — в счёт не идёт ни один ресурс такта
    warmup = bool(m.p.mem.pop("_cpu_warmup", False))
    if settings.get_bool("resource_alerts.enabled", True) and not warmup:
        for name, val, label, unit in (("cpu", st.cpu, "CPU", "%"), ("ram", st.ram, "RAM", "%"),
                                       ("disk", st.disk, "Диск", "%")):
            bad = None if val is None else \
                val >= settings.get_int(f"resource_alerts.thresholds_percent.{name}", 80)
            notes += h._streak_alert(
                name, bad, streak,
                f"📈 {label} шлюза: {val:.0f}{unit} — выше порога" if val is not None else "",
                f"✅ {label} шлюза снова в норме")

    return notes
