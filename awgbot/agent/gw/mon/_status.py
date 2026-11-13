"""_status.py — сводка шлюза: живой снимок, кэш статики, снимок для панели, имя сервера, потребление."""
from __future__ import annotations

import json
import socket
import time
from typing import TYPE_CHECKING

from awgbot.agent.gw.host._link import _STATIC_TTL
from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.mon import _egress
from awgbot.agent.gw.mon._ports import Check, Status
from awgbot.agent.gw.mon.keys import _SERVER_NAME_KEY, _SNAPSHOT_KEY, _TRAFFIC_KEY
from awgbot.common.gwchan import gwchecks as gc

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon



def server_name(m: "Mon") -> str:
    """Имя ВПС для «Линк до …»: явная настройка → имя из бандла → «ВПС»."""
    return (str(m.p.settings.get("app.gateway.server_name", "") or "").strip()
            or (m.p.db.get_state(_SERVER_NAME_KEY) or "").strip()
            or "сервера AWG")


def account_traffic(m: "Mon", rx: int, tx: int) -> tuple[int, int]:
    """Месячный итог трафика линка: накопитель дельт — `util/monthacc`
    (там же — почему счётчик меньше прошлого значит «обнулился»)."""
    acc = m.p.month.account(m.p.db.get_state_json(_TRAFFIC_KEY, {}), rx, tx,
                            m.clock.now().strftime("%Y-%m"))
    m.p.db.set_state(_TRAFFIC_KEY, json.dumps(acc))
    return acc["rx"], acc["tx"]


def invalidate_static(m: "Mon") -> None:
    """Сбросить кэш статических проб: «Статус», «Монитор здоровья», старт."""
    m.p.mem.pop("_static_cache", None)
    m.p.mem.pop("_unit_enabled_cache", None)
    m.p.hooks.invalidate_ssh_static()


def static(m: "Mon") -> tuple[tuple[str, str], tuple[list[str], int], str | None]:
    facts, mem = m.p.facts, m.p.mem
    c = mem.get("_static_cache")
    if c and time.monotonic() - c[0] < _STATIC_TTL:
        return c[1], c[2], c[3]
    before = facts.refusals()
    ver, cov, smart = m.p.hooks.versions(), m.p.hooks.kernel_coverage(), facts.read_smart_health()
    # Модуль и SMART читает служба хоста. Не ответила (перезапуск при обновлении, занята) —
    # это «не узнать», а не «модуля нет» и не «SMART не о чем спрашивать»: такой ответ
    # в кэш не кладём, иначе пустая строка прожила бы в панели 45 минут. Следующий тик спросит снова.
    if facts.refusals() == before:
        mem.put("_static_cache", (time.monotonic(), ver, cov, smart))
    return ver, cov, smart


def module_label(m: "Mon", modinfo_version: str) -> str:
    """Что назвать модулем на экранах: ТЕГ собранного модуля, как на экране
    сервера ВПС — version.h апстрим бампает не на каждый выпуск
    (0827…0906 несут «3.1.20260812»); тега нет — строка modinfo.
    srcversion рядом остаётся: он различает сборки."""
    return m.p.facts.built_module_tag() or m.p.facts.module_tag() or modinfo_version


def status(m: "Mon") -> Status:
    """Живой снимок: линк, монитор здоровья, железо — сбор без сохранения.
    Снаружи (кнопки «Статус», «Монитор здоровья», тик) ходят через
    snapshot(): он же сохраняет снимок для панели, иначе панель и здоровье
    показывали разные моменты. Редко меняющееся (модуль, ядра, SMART) — из
    кэша, который кнопки сбрасывают через invalidate_static()."""
    h, mem, facts, check = m.p.hooks, m.p.mem, m.p.facts, m.p.kinds.check
    st = m.p.kinds.status()
    st.link_up, st.handshake_age, st.rx, st.tx = h.link_status()
    checks: list[Check] = list(h.plumbing_checks())
    missing = h.tg_mark_missing(mem.attr("_guard_info"))      # без второго nft
    st.tg_missing = list(missing)
    checks.append(check(gc.CHECK_TG_ROUTE, not missing,
                        "" if not missing else
                        f"нет в таблице {len(missing)} диапазонов; {gc.SELF_HEAL_TAIL}"))
    checks.append(h.gh_route_check(mem.attr("_guard_info")))
    peer_check = h.peer_nets_check(mem.attr("_guard_info"))
    if peer_check is not None:
        checks.append(peer_check)
    try:
        # Порт sshd — один `ss` на тик, и снимается ПОД замком SSH внутри
        # реконсайла: снятый до замка факт при смене порта из чата в тот же
        # момент откатывал бы порт и врал «правили мимо бота». Проверки и
        # панель берут тот же факт. Реассерт внутри реконсайла — перечитать таблицу.
        # Смену порта реконсайл называет событием очереди сам.
        before = mem.attr("_ssh_last_reassert")
        mem.pop("_ssh_fact", None)
        h.ssh_reconcile(mem.attr("_guard_info"))
        fact = mem.pop("_ssh_fact", None) or h.ssh_port_fact()
        if mem.attr("_ssh_last_reassert") != before:
            g = m.p.guard
            try:
                mem.set_attr("_guard_info", g.table_info())
            except g.Error:
                pass
        checks += h.ssh_checks(mem.attr("_guard_info"), fact)
        scr = h.ssh_screen(mem.attr("_guard_info"), fact, conf=False)
        st.ssh = {"port": scr["port"], "owner": scr["owner"], "filter": scr["filter"],
                  "allow": len(scr["allow"]), "sshd_down": scr["sshd_down"],
                  "new_plumbing": scr["new_plumbing"]}
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway: ssh status: %s", e)
    ok_link = st.link_up and st.handshake_age is not None
    checks.append(check(gc.CHECK_LINK, ok_link,
                        f"хендшейк {m.p.times.age_short(st.handshake_age)}" if ok_link else
                        ("интерфейс лежит" if not st.link_up else "хендшейка не было")))
    try:
        st.rsv = m.p.reserve.panel_view()
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway: резерв в снимке: %s", e)
        st.rsv = {}
    try:
        st.quo = m.p.reserve.quorum_panel_view()
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway: кворум в снимке: %s", e)
        st.quo = {}
    if st.rsv:
        # Т-РА2: «резервный линк — «Beta» на связи» / «не отвечает с 13:58»
        name = f"«{st.rsv.get('name') or 'резерв'}»"
        down = st.rsv.get("seen") in ("down", "absent")
        since = str(st.rsv.get("since") or "")
        checks.append(check(gc.CHECK_RSV_LINK, not down,
                            f"{name} на связи" if not down else f"{name} не отвечает" + (f" с {since[11:16]}" if len(since) >= 16 else ""),
                            group="rsv"))
    # Живьём, без кэша: кэш на 10 минут показывал «модуль: ?» и «ядро без
    # модуля» всё время после обновления модуля — снимок середины операции.
    (st.module_version, st.srcversion), (st.kernels_missing, st.kernels_total), smart = \
        static(m)
    st.module_version = h.module_label(st.module_version)
    checks.append(check(gc.CHECK_MODULE, not st.kernels_missing,
                        f"собран для всех ядер ({st.kernels_total})" if not st.kernels_missing else
                        f"нет для {len(st.kernels_missing)} из {st.kernels_total} ядер "
                        f"({', '.join(st.kernels_missing)}): перезагрузка в такое ядро оставит шлюз без туннелей"))
    st.lan, lan_checks = h.lan_status()
    checks += lan_checks
    if st.lan:
        # сервисы соседних сетей — внутри блока локальной сети, свои проверки
        svc, svc_checks = h.services_status()
        st.lan["svc"] = svc
        checks += svc_checks
        # свои списки, общие для всех шлюзов — там же
        own, own_checks = h.own_status()
        st.lan["own"] = own
        checks += own_checks
    st.egress_ok, st.egress_ms, st.egress_src = _egress.egress_verdict(m, st.rx, st.tx)
    checks.append(check(gc.CHECK_EGRESS, st.egress_ok,
                        ("по обратному трафику пользователей" if st.egress_src == "трафик" else
                         f"{st.egress_ms:.0f} мс через провайдера" if st.egress_ok and st.egress_ms is not None
                         else "" if st.egress_ok else
                         "провайдер не отвечает — РФ-доступ через шлюз не работает")))
    st.checks = checks
    st.temp = facts.read_soc_temp()
    st.throttled = facts.read_pi_throttled()
    # прогрев (первый замер процесса) — мимо снимка: он уходит в state целиком, а прежняя
    # версия, вернувшаяся откатом, лишнего поля снимка не прочтёт
    st.cpu, warmup = facts.read_cpu()
    mem.put("_cpu_warmup", warmup)
    ram = facts.read_ram()
    if ram is not None:
        st.ram, st.ram_free_mb = ram
    ram_mb = facts.read_ram_mb()
    if ram_mb is not None:
        st.ram_used_mb, st.ram_total_mb = ram_mb
    disk = facts.read_disk()
    if disk is not None:
        st.disk, st.disk_free_gb = disk
    st.disks = [[d["used_gb"], d["total_gb"], d["mount"]] for d in facts.read_disks()]
    st.smart = smart
    st.uptime_seconds = facts.read_uptime_seconds()
    st.hostname = socket.gethostname()
    st.server_name = h.server_name()
    st.mark_status = h.gateway_mark_status()
    return st


def link_ok(m: "Mon", st: Status) -> bool:
    return bool(st.link_up and st.handshake_age is not None and
                st.handshake_age <= m.p.settings.get_int("app.gateway.handshake_max_age", 300))


def snapshot(m: "Mon") -> Status:
    """Живой статус + учёт трафика + сохранить как снимок для панели."""
    st = m.p.hooks.status()
    st.month_rx, st.month_tx = account_traffic(m, st.rx, st.tx)
    st.ts = m.p.times.to_iso(m.clock.now())
    m.p.db.set_state(_SNAPSHOT_KEY, st.to_json())
    return st


def panel_status(m: "Mon", fresh: bool) -> Status:
    """Снимок для экранов бота шлюза. fresh — живой снимок (и он же сохраняется для
    следующих показов), статика — живьём; иначе снимок последнего тика, пока он не
    старше двух тиков (пропущенный тик — уже повод сходить живьём, а не показывать
    позавчерашнее), а нет — живой. Шаги — через объект сервисов, как у прежнего экрана."""
    h = m.p.hooks
    if not fresh:
        st = h.cached_status(2 * 60 * m.p.settings.get_int("app.gateway.monitor_minutes", 3))
        if st is not None:
            return st
        return h.snapshot()
    h.invalidate_static()                             # «Статус»: и статику живьём
    return h.snapshot()


def cached_status(m: "Mon", max_age_seconds: float) -> Status | None:
    """Снимок последнего тика, если он не старше max_age; иначе None —
    вызывающий снимет живьём. Панель из снимка стоит ноль проб и рисуется
    мгновенно; свежесть видна строкой «Обновлено …»."""
    raw = m.p.db.get_state(_SNAPSHOT_KEY)
    if not raw:
        return None
    try:
        st = m.p.kinds.status_json(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    age = st.age_seconds()
    if age is None or age > max_age_seconds:
        return None
    return st
