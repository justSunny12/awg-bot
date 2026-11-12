"""_status.py — VPN-транзит: блок панели и проверки, свои домены из чата, списки, рецепт роутера."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw.lan import _feeds
from awgbot.agent.gw.lan._ports import Check, Rec
from awgbot.agent.gw.lan.keys import _LAN_FAILS_KEY, _LAN_LAST_KEY
from awgbot.agent.gw.mon.keys import _SNAPSHOT_KEY
from awgbot.common.gwchan import gwchecks as gc
from awgbot.common.gwchan import gwownlists

if TYPE_CHECKING:
    from awgbot.agent.gw.lan.ops import Lan

_LAN_QUIET_SECONDS: Final = 24 * 3600          # столько без пакетов из LAN — «роутер не заворачивает»


def reassert_throttled(n: "Lan", why: str) -> bool:
    return n.p.hooks._reassert_throttled(why)


def upstream_verdict(n: "Lan") -> bool | None:
    """Отвечает ли апстрим — по статистике dnsmasq, без запроса наружу.

    За тик росли отказы и не росли успешные отправки — апстрим молчит.
    Запросов не было вовсе (локальная сеть спит) — держим прошлый вердикт: ждать
    ответа некому, а спрашивать ради проверки значит завести маячок."""
    mem = n.p.mem
    stats = n.p.guard.upstream_stats()
    if not stats:
        return None
    sent = sum(v[0] for v in stats.values())
    failed = sum(v[1] for v in stats.values())
    prev = mem.get("_upstream_prev")
    mem.put("_upstream_prev", (sent, failed))
    if prev is None or sent < prev[0] or failed < prev[1]:
        # первый взгляд (или dnsmasq перезапустился) — по накопленному с
        # его старта: ни одного ответа на все отправленные — апстрим молчит
        if sent == 0:
            first: bool = mem.setdefault("_upstream_ok", True)
            return first
        ok: bool = failed < sent
        mem.put("_upstream_ok", ok)
        return ok
    d_sent, d_failed = sent - prev[0], failed - prev[1]
    if d_sent == 0 and d_failed == 0:
        held: bool = mem.get("_upstream_ok", True)
        return held
    ok = d_failed < d_sent or d_failed == 0
    mem.put("_upstream_ok", ok)
    return ok


def lan_status(n: "Lan") -> tuple[Rec, list[Check]]:
    """(блок для панели, проверки) — только при LAN_MODE=1 в юните; иначе
    ({}, []). Счётчики заворота и DNS — по разности с прошлым тиком:
    растут — роутер шлёт; не растут дольше _LAN_QUIET_SECONDS — нет."""
    g, check, db, times = n.p.guard, n.p.kinds.check, n.p.db, n.p.times
    if not g.lan_mode():
        return {}, []
    st = g.script_status()
    iface, addr = st.get("LAN_IF", ""), st.get("LAN_ADDR", "")
    resolver = g.unit_env("RESOLVER")
    nets_all = g.unit_env("LAN_SUBNETS").split()
    info: Rec = {"iface": iface, "addr": addr, "resolver": resolver or "1.1.1.1 (запасной)",
                 "subnet": nets_all[0] if nets_all else "",
                 "uplink": st.get("UPLINK_IF", "")}
    checks: list[Check] = []
    # скрипта списков нет — фиды применить нечем, ни свои, ни из канала
    if not n.p.files.exists(g.LAN_LISTS_SCRIPT):
        checks.append(check(gc.CHECK_LISTS_SCRIPT, False,
                            "скрипт обновления списков РФ-доступа не найден — «🚑 Восстановить»"))
    # скрипт обвязки не смог применить раздел — причина в статусе, а не «перевыпусти»
    err = st.get("LAN_ERROR", "")
    if err:
        checks.append(check(gc.CHECK_TRANSIT, False, err))
    # интерфейс переехал (OMV собрал bridge/bond — адрес теперь на br0): правила
    # остались на старом имени, весь LAN идёт мимо маркировки. Перевыставить.
    nets = g.unit_env("LAN_SUBNETS").split()
    if nets and iface:
        live = g.iface_for_subnet(nets[0])
        if live and live[0] != iface:
            reassert_throttled(n, f"локальная сеть переехала {iface} → {live[0]}")
            checks.append(check(gc.CHECK_TRANSIT, False,
                                f"адрес подсети теперь на {live[0]}, правила стоят на {iface}; {gc.SELF_HEAL_TAIL}"))
    # резолвер
    active = g.dnsmasq_active()
    checks.append(check(gc.CHECK_RESOLVER, active, "" if active else
                        ("dnsmasq не запущен: journalctl -u dnsmasq -o short-iso -e" if active is False
                         else "systemctl не ответил")))
    up = upstream_verdict(n) if active else None
    checks.append(check(gc.CHECK_UPSTREAM, up,
                        "" if up else
                        (f"{info['resolver']} не отвечает через аплинк: аплинк или резолвер сервера"
                         if up is False else ("резолвер не запущен — не проверяли" if not active
                                              else "статистика dnsmasq не прочиталась"))))
    # таблица и наборы
    home: Rec | None
    try:
        home = g.lan_table_info()
    except g.Error:
        home = None
    table_ok = home is not None and "prerouting" in home["chains"]
    if not table_ok and not err:
        # таблицу снёс кто-то посторонний (nftables.service с flush ruleset,
        # ручной nft) — вернёт юнит; перевыпуск тут ни при чём
        reassert_throttled(n, "таблицы awg_lan нет")
        checks.append(check(gc.CHECK_LAN_TABLE, False, f"таблицы awg_lan нет; {gc.SELF_HEAL_TAIL}"))
    else:
        checks.append(check(gc.CHECK_LAN_TABLE, table_ok, "" if table_ok else err))
    ls = g.lists_status()
    info["domains"] = int(ls.get("domains") or 0)
    info["nets"] = int(ls.get("nets") or 0)
    info["updated_at"] = _feeds.lists_seen_at(n, ls.get("updated_at", ""))
    info["own_vpn"], info["own_ru"] = g.lan_own_lists()
    lists_ok = table_ok and (info["nets"] > 0 or info["domains"] > 0)
    checks.append(check(gc.CHECK_LISTS, lists_ok, "" if lists_ok else
                        "списки не загружены: обновление не прошло"))
    # заворот и DNS с роутера — по росту счётчиков
    if home is not None:
        last: Rec = db.get_state_json(_LAN_LAST_KEY, {})
        now = n.clock.now()
        cur = {"lan": home["lan_pkts"], "dns": home["dns_pkts"]}
        for key, name, why in (("lan", gc.CHECK_LAN_TRAFFIC,
                                 "роутер не отправляет трафик на шлюз (🛜 Роутер)"),
                                ("dns", gc.CHECK_LAN_DNS,
                                 "DHCP роутера раздаёт не адрес шлюза")):
            prev = int(last.get(key, -1))
            at = last.get(f"{key}_at") or ""
            ok: bool | None
            if prev < 0 or cur[key] > prev or cur[key] < prev:      # первый тик / рост / сброс
                at = times.to_iso(now)
                ok = True if prev >= 0 else None
                detail = "" if prev >= 0 else gc.FIRST_TICK_DETAIL
            else:
                try:
                    quiet = times.elapsed(times.parse_iso(at), now) if at else 0.0
                except ValueError:
                    quiet = 0.0
                ok = quiet < _LAN_QUIET_SECONDS
                detail = "" if ok else (f"пакетов из локальной сети нет с "
                                        f"{times.iso_dt(at, '?')}: {why}")
            info[f"{key}_pkts"] = cur[key]
            last[key] = cur[key]
            last[f"{key}_at"] = at
            checks.append(check(name, ok, detail))
        if json.dumps(last) != (db.get_state(_LAN_LAST_KEY) or ""):
            db.set_state(_LAN_LAST_KEY, json.dumps(last))   # запись только при изменении
    for c in checks:
        c.group = "lan"
    return info, checks


def lan_domains(n: "Lan", cmd: str, domains: list[str]) -> tuple[bool, str]:
    """Свои списки из чата: add | ru | del. Разбор и денилист — в скрипте.
    Счётчики в снимке панели — сразу, не ждать тика монитора."""
    ok, out = n.p.guard.run_lan_domain(cmd, domains)
    if ok:
        n.p.hooks.lan_own_counts_refresh()
    return ok, out


def lan_own_counts_refresh(n: "Lan") -> None:
    """Обновить в снимке последнего тика счётчики своих списков: панель
    рисуется из снимка, и после правки списка показывала бы прежние числа
    до следующего тика монитора."""
    raw = n.p.db.get_state(_SNAPSHOT_KEY)
    if not raw:
        return
    try:
        st = n.p.kinds.status_json(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return
    lan: Any = getattr(st, "lan", None)
    if not lan:
        return
    lan["own_vpn"], lan["own_ru"] = n.p.guard.lan_own_lists()
    n.p.db.set_state(_SNAPSHOT_KEY, st.to_json())


def lan_own_lists(n: "Lan") -> list[tuple[str, str]]:
    """[(vpn|ru, домен)] из скрипта списков."""
    ok, out = n.p.guard.run_lan_domain("list", [])
    return [(k, d) for d, k in gwownlists.parse_list(out).items()] if ok else []


def lan_lists_now(n: "Lan") -> tuple[bool, str]:
    """Обновить списки (кнопка и задача): (ok, хвост вывода); счётчик
    провалов подряд ведётся здесь, чтобы ручной успех его сбрасывал."""
    ok, tail = n.p.guard.run_lan_lists()
    fails = 0 if ok else int(n.p.db.get_state(_LAN_FAILS_KEY) or 0) + 1
    n.p.db.set_state(_LAN_FAILS_KEY, str(fails))
    return ok, tail


def lan_router_params(n: "Lan") -> tuple[str, str]:
    """(подсеть, адрес шлюза) для рецепта роутера — их знает только шлюз:
    подсеть из юнита обвязки, адрес из статуса скрипта. Подсетей соседей
    рецепт не берёт: сам роутер открывает им маскарад шлюза."""
    g = n.p.guard
    nets = g.unit_env("LAN_SUBNETS").split()
    addr: Any = g.script_status().get("LAN_ADDR", "")
    return (nets[0] if nets else ""), addr
