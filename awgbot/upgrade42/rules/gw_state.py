"""gw_state.py — ключи состояния шлюза, кроме серий монитора: хост, линк, свои списки, копия настроек, подключение.

Переносится то, чего шлюзу никто не вернёт: счёт месяца, свои правки списков, отказы по ним. Присланное сервером —
документ, канон отложенный, фиды, записи соседей — и ошибки его применения остаются: первая же сессия сверит отпечатки
и пришлёт заново. Перенести отпечаток без файлов, которые у 5.0.0 лежат в другом каталоге, нельзя: сервер счёл бы
присланное доставленным, и шлюз остался бы без списков.
"""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Final

from ..source.state import State
from .keys import (Around, Fates, Json, Put, Rule, arr, count, flag, from_epoch, iso, month, obj, port, reject_why, same,
                   whole)
from .st_service import RULES as _SAME_AS_SERVER

_KINDS: Final = ("vpn", "ru")
_HASH: Final = re.compile(r"([0-9a-f]{64})?")
_VERSION: Final = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}")
_NAME_MAX: Final = 64
_NETS_MAX: Final = 64
# из чего 5.0.0 складывает одну запись «что сервер сказал о себе»
SERVER: Final = ("gwlink_role", "gwlink_standby", "gwlink_slot_name", "gwlink_server_version", "gwlink_lan_virtual")


def stored(value: Json) -> str:
    """Запись JSON тем же видом, каким её пишут модули шлюза 5.0.0: то же значение второй раз не записывается."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


# ── хост ────────────────────────────────────────────────────────────────────

def _traffic(value: str, _around: Around) -> str:
    got = obj(value)
    if not month(str(got.get("month"))):
        raise ValueError
    return stored({"month": got["month"], **{k: whole(got.get(k, 0)) for k in ("rx", "tx", "last_rx", "last_tx")}})


def _issued(value: str, around: Around) -> str | None:
    """Когда выпущено применённое: секунды — моментом; `0` — метки нет."""
    return None if value == "0" else from_epoch(value, around)


# ── локальная сеть ──────────────────────────────────────────────────────────

def _counters(value: str, _around: Around) -> str:
    """Пакеты из локальной сети и когда их число менялось: по ним 5.0.0 видит, что роутер молчит."""
    got, out = obj(value), dict[str, Json]()
    for name in ("lan", "dns"):
        if name in got:
            out[name], at = whole(got[name]), got.get(f"{name}_at")
            if at:
                iso(str(at))
                out[f"{name}_at"] = at
    return stored(out)


def _fails(value: str, _around: Around) -> str:
    if not count(value):
        raise ValueError
    return stored({"n": int(value)})


# ── свои списки ─────────────────────────────────────────────────────────────

def _domains(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict) or any(k not in _KINDS for k in value.values()):
        raise ValueError
    return value


def _base(value: str, _around: Around) -> str:
    """Последний применённый канон: по нему отличают правку человека от присланного."""
    got = obj(value)
    if not isinstance(got.get("gen"), str) or not _HASH.fullmatch(str(got.get("hash"))):
        raise ValueError
    return stored({"gen": got["gen"], "ver": whole(got.get("ver")), "hash": got["hash"], "items": _domains(got.get("items"))})


def _pending(value: str, _around: Around) -> str:
    """Свои правки, которых сервер ещё не учёл, с их номерами: по номерам он отличает повтор."""
    got = obj(value)
    run, events = got.get("run"), got.get("ev")
    if not isinstance(run, str) or not isinstance(events, list):
        raise ValueError
    for e in events:
        if not isinstance(e, list) or len(e) != 4 or not isinstance(e[1], str) or e[2] not in (*_KINDS, "del") \
                or not isinstance(e[3], bool):
            raise ValueError
        whole(e[0])
    out: dict[str, Json] = {"run": run, "n": whole(got.get("n")), "ev": events}
    if got.get("sent_at"):
        iso(str(got["sent_at"]))
        out["sent_at"] = got["sent_at"]
    return stored(out)


def _rejected(value: str, _around: Around) -> str | None:
    """Домены, которые сервер не взял. Второй раз он их не назовёт, пока канон прежний, — поэтому и незнакомая причина
    остаётся отказом."""
    out: list[Json] = []
    for one in arr(value):
        if not isinstance(one, list) or len(one) != 2 or not all(isinstance(x, str) for x in one):
            raise ValueError
        out.append([one[0], reject_why(str(one[1])) or "unknown"])
    return stored(out) if out else None


def _services(value: str, _around: Around) -> str:
    """Серверы SMB своей сети: без них первая сессия сняла бы их имена у соседей до следующего обзора."""
    out = arr(value)
    for one in out:
        if not isinstance(one, dict) or not all(isinstance(one.get(k), str) for k in ("t", "n", "h", "a")):
            raise ValueError
        whole(one.get("p"))
    return stored(out)


# ── копия настроек на сервере ───────────────────────────────────────────────

def _one(value: str, _around: Around) -> str:
    if value != "1":
        raise ValueError
    return value


def _sent(value: str, _around: Around) -> str:
    """Какой счёт месяца ушёл последним. Месяц пуст, когда с блоком счёта не было."""
    got = obj(value)
    iso(str(got.get("at")))
    if got.get("month") != "" and not month(str(got.get("month"))):
        raise ValueError
    return stored({"at": got["at"], "due": whole(got.get("due")), "sum": whole(got.get("sum")), "month": got["month"]})


RULES: Final[dict[str, Rule]] = {
    "db_line": _SAME_AS_SERVER["db_line"],
    "host_boot_id": _SAME_AS_SERVER["host_boot_id"],
    "gwst_hi_<r>": Rule("st_health", same(count), to="res_hi_<r>"),
    "gwst_lo_<r>": Rule("st_health", same(count), to="res_lo_<r>"),
    "gwst_armed_<r>": Rule("st_health", same(flag), to="res_alert_<r>"),
    "gw_traffic": Rule("st_gw_host", _traffic, to="month"),
    "gw_keep_traffic_got": Rule("st_gw_host", same(month), to="month_got"),
    "gw_bundle_issued_at": Rule("st_gw_host", _issued, to="issued_at"),
    "gw_ssh_port_seen": Rule("st_gw_sshaccess", same(port), to="port_seen"),
    "gw_lan_counters": Rule("st_gw_lan", _counters, soft=True, to="counters"),
    "gw_lan_lists_fails": Rule("st_gw_lan", _fails, soft=True, to="lists_fails"),
    "gw_own_base": Rule("st_gw_own", _base, to="base"),
    "gw_own_pending": Rule("st_gw_own", _pending, to="pending"),
    "gw_own_fp": Rule("st_gw_own", same(_HASH.fullmatch), soft=True, to="files_print"),
    "gw_own_rej": Rule("st_gw_own", _rejected, soft=True, to="rejected"),
    "gw_svc_local": Rule("st_gw_svc", _services, soft=True, to="local"),
    "gw_keep_synced": Rule("st_gw_keep", _one, to="synced"),
    "gw_keep_fw_pending": Rule("st_gw_keep", _one, to="fw_pending"),
    "gw_keep_traffic": Rule("st_gw_keep", _sent, soft=True, to="sent"),
    "agent_first_start_at": Rule("st_gw_join", same(iso), to="first_start"),
    "gwlink_installed_sent": Rule("st_gw_join", same(iso), to="installed_sent"),
}
# знакомо, но 5.0.0 не нужно: почта, бот и вопросы человеку (всё это теперь у сервера), прежний документ, присланное
# сервером, команды обновления, следы экранов
LEFT: Final = frozenset({
    "nav_history:<chat>", "list_snap:<snap>", "list_snap:m:<chat>:<mid>", "update_report_msgs", "restart_wait",
    "email_login", "email_password", "email_check", "backup_passphrase", "backup_key", "last_backup",
    "updates_muted", "update_notified_tag", "update_pending", "update_available_tag", "update_meta", "update_releases",
    "update_installed_digest", "update_installed_digest_prev", "gw_upd", "gw_upd_ack",
    "gwlink_server_bot", "gwlink_server_caps", "gw_server_name", "gw_first_panel_sent", "gw_status",
    "gwcfg_gen", "gwcfg_hash", "gwcfg_keep", "gwcfg_wait", "gwcfg_pending", "gwcfg_ack_pending", "cfg_token_note",
    "gw_keep_base", "gw_keep_acked", "gw_keep_ask", "gw_keep_answered", "gw_keep_msg",
    "gwlink_lists_hash", "gwlink_lists_at", "gwlink_lists_confirmed",
    "gw_own_defer", "gw_own_err", "gw_own_nudge",
    "gw_peer_svc", "gw_peer_svc_pending", "gw_peer_svc_err", "gw_peer_svc_nudge",
})


def made(around: Around) -> list[Put]:
    """Шлюз с линком — не новая пустая установка: сервер не предложит ему прежнюю копию настроек."""
    return [Put("st_gw_keep", "synced", "1")] if around.linked else []


# ── что сервер сказал о себе ────────────────────────────────────────────────

def _nets(value: str) -> list[Json]:
    """Адреса локальной сети в туннеле: 5.0.0 из-за одной негодной сети не показала бы ни одной."""
    out: list[Json] = []
    for word in value.split():
        try:
            net = ipaddress.IPv4Network(word)
        except ValueError:
            continue
        if 16 <= net.prefixlen <= 30 and str(net) not in out:
            out.append(str(net))
    return out[:_NETS_MAX]


def server(state: State, fates: Fates) -> list[Put]:
    """Одна запись из пяти ключей; ни одного — записи нет. Чего сервер не говорил или сказал не по форме — `null`."""
    said = {form: key.value for form in SERVER for key in state.of(form)}
    if not said:
        return []
    role, standby, name, version, nets = (said.get(form, "") for form in SERVER)
    good = _nets(nets)
    for form in said:
        fates.add("unread" if form == "gwlink_lan_virtual" and len(good) < len(set(nets.split())) else "moved", form)
    return [Put("st_gw_channel", "server", stored({
        "role": role if role in ("active", "standby") else None, "standby": {"1": True, "0": False}.get(standby),
        "slot_name": name[:_NAME_MAX], "version": version if _VERSION.fullmatch(version) else None,
        "lan_virtual": good, "turn": 0}))]
