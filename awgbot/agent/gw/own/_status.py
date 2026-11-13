"""_status.py — свои списки в мониторе: блок панели и проверка группы «own»."""
from __future__ import annotations

from typing import TYPE_CHECKING, Final

from awgbot.agent.gw.own import _events, _nudge
from awgbot.agent.gw.own._ports import Check, Rec
from awgbot.agent.gw.own.keys import _OWN_ERR_KEY, _OWN_NUDGE_KEY, _OWN_REJ_KEY
from awgbot.common.gwchan import gwchecks as gc
from awgbot.common.gwchan import gwownlists
from awgbot.common.gwchan.gwchecks import failure_detail

if TYPE_CHECKING:
    from awgbot.agent.gw.own.ops import Own

_OWN_STALE_SERVER_S: Final = 600                # правки без ответа сервера дольше — «обнови основной бот»


def own_status(o: "Own") -> tuple[Rec, list[Check]]:
    """(блок панели, проверки группы «own»): видны в мониторе, уведомлений не
    шлют. state: synced | pending | no_link | stale_server | failed | rejected | old_script | off."""
    h, g, db, times, check, plural = o.p.hooks, o.p.guard, o.p.db, o.p.times, o.p.kinds.check, o.p.plural
    info: Rec = {"active": h.own_active()}
    checks: list[Check] = []
    if not info["active"]:
        info["state"] = "off"
        return info, checks
    p = _events.pending_raw(o)
    info["pending"] = len(p.get("ev") or [])
    info["err"] = db.get_state(_OWN_ERR_KEY) or ""
    # причина поломки записи — кодом (слово errno): экран выбирает совет по нему, а не по словам ошибки
    info["err_os"] = _nudge.noted_os(db.get_state_json(_OWN_NUDGE_KEY, {}), info["err"])
    info["rej"] = db.get_state_json(_OWN_REJ_KEY, [])
    info["synced"] = bool(h.own_base())
    online = bool(getattr(o.p.mem.attr("channel", None), "online", False))
    info["online"] = online
    waited = 0.0
    if p.get("sent_at"):
        try:
            waited = times.elapsed(times.parse_iso(p["sent_at"]))
        except ValueError:
            waited = 0.0
    n = info["pending"]
    n_word = f"{n} " + plural(n, "правка", "правки", "правок")
    if not g.lan_domain_has_sync():
        info["state"] = "old_script"
        checks.append(check(gc.CHECK_OWN_LISTS, None, "скрипт старого образца — обвязка перевыставляется"))
    elif info["err"]:
        info["state"] = "failed"
        checks.append(check(gc.CHECK_OWN_LISTS, False, failure_detail("не применились", info["err"])))
    elif n and online is False:
        info["state"] = "no_link"
        checks.append(check(gc.CHECK_OWN_LISTS, None, f"ждут синхронизации ({n_word}): нет связи с сервером AWG"))
    elif n and waited > _OWN_STALE_SERVER_S:
        info["state"] = "stale_server"
        checks.append(check(gc.CHECK_OWN_LISTS, None,
                            f"сервер AWG не отвечает на правки {int(waited // 60)} мин: обнови бот сервера AWG"))
    elif n:
        info["state"] = "pending"
        checks.append(check(gc.CHECK_OWN_LISTS, None, f"ждут синхронизации ({n_word}): сервер AWG ещё не ответил"))
    elif info["rej"]:
        info["state"] = "rejected"
        k = len(info["rej"])
        d, why = info["rej"][0]
        checks.append(check(gc.CHECK_OWN_LISTS, None,
                            f"сервер AWG не принял {k} " + plural(k, "домен", "домена", "доменов")
                            + f": {d} — {gwownlists.reject_human(why)}"))
    else:
        info["state"] = "synced"
        checks.append(check(gc.CHECK_OWN_LISTS, True, "синхронизированы с сервером AWG"
                            if info["synced"] else "ждут первой синхронизации с сервером AWG"))
    for c in checks:
        c.group = "own"
    return info, checks
