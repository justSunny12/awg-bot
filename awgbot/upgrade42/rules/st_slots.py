"""st_slots.py — ключи слотов шлюзов: линк, снимок, копия настроек, свои списки, доставки.

Всё, что говорило о сессии и документе 4.2.0, остаётся: первый же шлюз 5.0.0 пришлёт полный снимок и получит новый
документ. Снимок и копия настроек чистятся до полей, которые 5.0.0 знает: в прежних лежат бот шлюза и его пароль почты.
"""
from __future__ import annotations

import json
import re
from hashlib import sha256
from typing import Final

from .keys import (Around, Fates, Json, Put, Rule, arr, as_moment, count, dumps, from_epoch, is_arr, is_obj, iso, month, obj,
                   pair, port, same)

NEED: Final = "5.0.0"                                       # выпуск, которого слоту не хватает

_SNAP: Final = ("bundle", "link_contract", "mark_status", "agent_version", "awg_generation", "cfg", "peer_nets",
                "egress_ok", "lan_addr", "rev", "ts", "boot_id", "srv_ep")
_BUNDLE: Final = ("admin_ips", "lan_subnets", "lan_mode", "resolver", "peer_lan_nets")
_CFG: Final = ("gen", "env", "link", "uplink", "watch", "admin", "server")
_FW: Final = ("ADMIN_IPS_EXTRA", "SSH_FILTER", "SSH_ALLOW")
_FW_VALUE: Final = re.compile(r"[A-Za-z0-9 .:/_-]{0,2048}")
_REJECTED: Final = ((re.compile("не домен"), "not_domain"), (re.compile("хост сервера"), "server_host"),
                    (re.compile(r"максимум \d+ доменов"), "limit"))


def _only(value: Json, keys: tuple[str, ...]) -> dict[str, Json] | None:
    return {k: value[k] for k in keys if k in value} if isinstance(value, dict) else None


def snap(value: str, _around: Around) -> str:
    """Снимок шлюза: отбор полей. Формы значений те же — при приёме 4.2.0 чистила их теми же правилами."""
    got = _only(obj(value), _SNAP) or {}
    for name, keys in (("bundle", _BUNDLE), ("cfg", _CFG)):
        if got.get(name) is not None:
            got[name] = _only(got[name], keys)
    if not got:
        raise ValueError
    return dumps(got)


def _number(value: Json) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError
    return value


def _traffic(value: Json) -> Json:
    """Счёт месяца; не по форме — счёта нет, настройки от этого не страдают."""
    if not isinstance(value, dict) or not month(str(value.get("month"))):
        return None
    try:
        return {"month": value["month"], "rx": _number(value.get("rx", 0)), "tx": _number(value.get("tx", 0))}
    except ValueError:
        return None


def rules_of_entry(value: Json) -> dict[str, Json]:
    """Правила SSH-доступа шлюза: три имени, адреса IPv6 сняты, пробелы свёрнуты."""
    src = value if isinstance(value, dict) else {}
    out: dict[str, Json] = {}
    for name in _FW:
        v = src.get(name)
        if isinstance(v, str) and _FW_VALUE.fullmatch(v):
            out[name] = " ".join(w for w in v.split() if ":" not in w)
    return out


def keep(value: str, _around: Around) -> str:
    """Копия настроек шлюза: из прежней берутся правила входа и счёт месяца. Почта, настройки наблюдения и вопрос
    человеку не переносятся — у 5.0.0 их источник сервер. Отпечаток — от нового состава."""
    got = obj(value)
    traffic = _traffic(got.get("traffic"))
    out: dict[str, Json] = {}
    had = got.get("items")
    if isinstance(had, dict):
        items: dict[str, Json] = {"fw": rules_of_entry(had.get("fw"))}
        out = {"v": 1, "hash": sha256(dumps(items).encode()).hexdigest()[:16], "items": items,
               **{k: str(got.get(k) or "") for k in ("at", "got", "dev")}, "agent": str(got.get("agent") or "")[:32]}
    if traffic is not None:
        out["traffic"] = traffic
    if not out:
        raise ValueError
    return dumps(out)


def ack(value: str, _around: Around) -> str:
    """Ответ шлюза на доставку. Текст отказа 4.2.0 остаётся; отказ от этого отказом быть не перестаёт."""
    got = obj(value)
    iso(str(got.get("at")))
    return dumps({"ok": got.get("ok") is True, "hash": str(got.get("hash") or ""), "n": _number(got.get("n", 0)),
                  "at": got["at"]})


def rejected(value: str, _around: Around) -> str | None:
    """Домены, которые сервер не взял: причина — кодом. Незнакомая причина — пары нет."""
    out: list[Json] = []
    for one in arr(value):
        if isinstance(one, list) and len(one) == 2 and all(isinstance(x, str) for x in one):
            out += [[one[0], code] for said, code in _REJECTED if said.fullmatch(str(one[1]))]
    return dumps(out) if out else None


def _i1(value: str, _around: Around) -> str:
    got = obj(value)
    _number(got.get("tries", 0))
    if got.get("next_at"):
        iso(str(got["next_at"]))
    return dumps({**got, "rid": got.get("rid") or ""})


def _upto(value: str, _around: Around) -> str | None:
    """Докуда разобраны правки шлюза. Пустой запуск (` 0`) 4.2.0 пишет шлюзу, который просил канон, но сам ничего не
    правил: разобранного нет — нет и ключа."""
    if value == " 0":
        return None
    if not re.fullmatch(r"\S+ \d+", value, re.ASCII):
        raise ValueError
    return value


RULES: Final[dict[str, Rule]] = {
    "gw_removed": Rule("st_slots", same(is_arr)),
    "gw_chport_cur": Rule("st_slots", same(port)),
    "gw_chport_prev": Rule("st_slots", same(pair(port, "|", iso))),
    "gw_i1_none_told": Rule("st_slots", same(lambda v: v == "1")),
    "gwlink_own_lists": Rule("st_slots", same(is_obj)),
    "gwlink_lan_feeds_checked": Rule("st_slots", from_epoch, soft=True),
    "gw_link_port_hand_<N>": Rule("st_slots", same(port)),
    "routing_gw_ping_<N>": Rule("st_slots", same(pair(count, " ", iso))),
    "gwcfg_gen_<N>": Rule("st_slots", same(count)),
    "gwlink_svc_<N>": Rule("st_slots", same(is_arr)),
    "gwlink_own_upto_<N>": Rule("st_slots", _upto),
    "gwlink_i1_<N>": Rule("st_slots", _i1),
    "gwlink_snap_<N>": Rule("st_slots", snap, soft=True),
    "gwlink_snap_at_<N>": Rule("st_slots", as_moment, soft=True),
    "gwlink_snap_ts_<N>": Rule("st_slots", as_moment, soft=True),
    "gwlink_seen_<N>": Rule("st_slots", as_moment, soft=True),
    "gwkeep_<N>": Rule("st_slots", keep, soft=True),
    "gwlink_lists_<N>": Rule("st_slots", ack, soft=True),
    "gwlink_peer_svc_<N>": Rule("st_slots", ack, soft=True),
    "gwlink_own_ack_<N>": Rule("st_slots", ack, soft=True),
    "gwlink_own_rej_<N>": Rule("st_slots", rejected, soft=True),
}
LEFT: Final = frozenset({
    "gw_claim_nonces", "lanmap_text", "lanmap_error", "smb_tunnel_applied", "gw_drift_notified_<N>", "gw_token_push_<N>",
    "gwcfg_token_failed_told_<N>", "gw_bot_me_<N>", "gwcfg_uplink_declined_told_<N>", "gwcfg_ack_<N>",
    "gwlink_snap_rev_<N>", "gw_join_<N>", "gwlink_rekey_<N>", "gwlink_rekey_cancel_<N>", "gwlink_session_<N>",
    "gwlink_caps_<N>", "gwlink_error_<N>", "gwcfg_link_err_<N>", "gwcfg_uplink_err_<N>", "gwcfg_env_err_<N>",
    "gwcfg_hash_<N>", "gwcfg_backup_q_nudged_<N>", "gwlink_own_cap_<N>", "gwlink_ack_<N>", "gwlink_applied_<N>",
    "gwlink_bundle_msg_<N>",
})


def settled(puts: list[Put], fates: Fates) -> list[Put]:
    """Моменты снимка без самого снимка ни о чём не говорят — вместе с ним и уходят."""
    have = {p.key for p in puts}
    out = []
    for p in puts:
        about = re.fullmatch(r"(gwlink_snap_(?:at|ts)_)(\d+)", p.key)
        if about and f"gwlink_snap_{about[2]}" not in have:
            fates.turn("moved", "unread", f"{about[1]}<N>")
        else:
            out.append(p)
    return out


def made(around: Around) -> list[Put]:
    """Каждому слоту — «шлюзу нужен выпуск 5.0.0». Его версии сервер не знает: её назовёт сам шлюз."""
    line = json.dumps({"version": None, "line": None, "need": NEED, "gateway": True, "since": around.at, "told": False},
                      separators=(",", ":"), sort_keys=True)
    return [Put("st_slots", f"gwlink_line_{n}", line) for n in sorted(around.slots)]
