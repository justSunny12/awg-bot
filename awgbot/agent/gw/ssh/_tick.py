"""_tick.py — SSH-доступ шлюза на такте монитора: порт как факт, событие «фильтр
последовал за портом sshd», проверки монитора."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import log
from awgbot.agent.gw.ssh import _act, _read
from awgbot.agent.gw.ssh._ports import Check, Fact, Rec
from awgbot.agent.gw.ssh.keys import _SSH_PORT_SEEN_KEY, _SSH_REASSERT_RETRY, LOCK
from awgbot.common.gwchan import gwchecks as gc
from awgbot.proto import events as ev
from awgbot.render import firewall as _fw_words

if TYPE_CHECKING:
    from awgbot.agent.gw.ssh.ops import Ssh


def reconcile(s: "Ssh", info: Rec | None = None, fact: Fact | None = None) -> None:
    """Порт как факт: sshd слушает не то, что в firewall.env → записать,
    перевыставить таблицу сразу (одно событие, не стрик), сказать один
    раз на значение (событием очереди). Таблица всё ещё не на порту sshd
    (реассерт не прошёл) — повторять не чаще раза в 10 минут. Затем —
    наборы с динамикой. После --rollback (юнита нет) — ничего не пишем.

    Факт порта снимается здесь, под замком, и кладётся в память процесса
    (`_ssh_fact`): им же живут проверки и панель — снятый до замка факт при
    смене порта из чата в тот же момент откатывал бы порт."""
    g, mem, db = s.p.guard, s.p.mem, s.p.db
    if not g.plumbing_installed():
        return
    with LOCK:
        env = g.read_env()
        port, _ports = fact if fact is not None else _read.port_fact(s, env)
        mem.put("_ssh_fact", (port, _ports))      # снят под замком — им же живут проверки и панель
        if port is not None:
            cur = env.get("SSH_PORT", "")
            if str(port) != cur:
                try:
                    g.write_env(SSH_PORT=str(port))
                except (OSError, ValueError) as e:
                    log.warning("gateway: SSH_PORT не записан: %s", e)
                else:
                    ok = True
                    # Пустой файл и порт 22 — первый тик после обновления на
                    # машине «как сегодня»: таблица и так на 22, реассерт лишний.
                    if cur or port != 22:
                        ok, err = s.p.hooks.reassert_guarded("порт sshd изменился")
                        mem.set_attr("_ssh_last_reassert", time.monotonic())
                        if not ok:
                            log.warning("gateway: реассерт после смены порта sshd: %s", err)
                        info = None                 # таблица переставлена — снимок устарел
                    seen = db.get_state(_SSH_PORT_SEEN_KEY) or ""
                    if cur and seen != str(port):
                        _read.invalidate_static(s)  # порт сменил, возможно, новый владелец
                        port_followed(s, cur, port, ok)
                    db.set_state(_SSH_PORT_SEEN_KEY, str(port))
            else:
                held = (info or {}).get("ssh_ports", {}).get("tunnel_in") if info else None
                last = float(mem.attr("_ssh_last_reassert", float("-inf")))
                if info and held is not None and held != port \
                        and time.monotonic() - last >= _SSH_REASSERT_RETRY:
                    # файл верный, таблица нет — прошлый реассерт не прошёл
                    ok, err = s.p.hooks.reassert_guarded("таблица не на порту sshd")
                    mem.set_attr("_ssh_last_reassert", time.monotonic())
                    log.warning("gateway: таблица держит порт %s, sshd на %s — реассерт %s",
                                held, port, "прошёл" if ok else f"не прошёл: {err}")
                    info = None
        try:
            _act.sync_sets(s, info)
        except Exception as e:                            # noqa: BLE001
            log.warning("gateway: ssh sets: %s", e)


def port_followed(s: "Ssh", cur: str, port: int, ok: bool) -> None:
    """Событие «фильтр последовал за портом sshd» (один раз на значение — отметку держит
    реконсайл). Кто сменил порт — код владельца конфига: OMV, иная программа, правка мимо
    бота; не узнать — не называем никого. `ok` ложь — таблицу перевыставить не удалось."""
    sshd = s.p.sshd
    fields: dict[str, object] = {"before": int(cur) if cur.isdigit() else 0, "after": int(port)}
    try:
        owner = sshd.owner()
        fields["owner"] = ((_fw_words.GW_OWNER_OMV if owner.kind == 'omv' else _fw_words.GW_OWNER_OTHER)
                           if owner else _fw_words.GW_OWNER_MANUAL)
    except sshd.Error as e:                           # кто сменил — не узнать: не называем никого
        log.warning("gateway: владелец sshd_config не прочитан: %s", e)
    if ok:
        s.events.emit(ev.evt_firewall_ssh_port_followed, "gateway", fields)
    else:
        s.events.emit(ev.evt_firewall_ssh_port_followed, "reassert_failed", fields)


def checks(s: "Ssh", info: Rec | None, fact: Fact | None = None) -> list[Check]:
    """Проверки монитора: таблица держит порт sshd; фильтр снаружи (если
    включён) действительно стоит. ok=None — sshd не запущен."""
    check = s.p.kinds.check
    out: list[Check] = []
    port, _ = fact if fact is not None else _read.port_fact(s)
    table_ports = (info or {}).get("ssh_ports", {})
    held = table_ports.get("tunnel_in")
    if port is None:
        # sshd выключен (в OMV — штатно): строка SSH панели это показывает,
        # в «🩺 Здоровье» строка не идёт и не считается (off)
        out.append(check(gc.CHECK_SSH_PORT, None, "sshd не запущен", group="ssh", off=True))
    elif info is None:
        pass                                           # таблицы нет — своя проверка выше
    else:
        ok = held == port
        out.append(check(gc.CHECK_SSH_PORT, ok, "" if ok else
                         f"sshd слушает {port}, таблица держит {held or '?'}: "
                         "реассерт не прошёл (🚑 Восстановить)"))
    if s.p.guard.read_env().get("SSH_FILTER") == "1" and info is not None:
        if "ssh_in" not in info["chains"]:
            out.append(check(gc.CHECK_SSH_FILTER, False,
                             "включён, а цепочки ssh_in в таблице нет — «🚑 Восстановить»"))
        else:
            ok = table_ports.get("input") == (port if port is not None else held)
            out.append(check(gc.CHECK_SSH_FILTER, ok, "" if ok else
                             "включён, а перехода на цепочку ssh_in в таблице нет "
                             "(🚑 Восстановить)"))
    return out
