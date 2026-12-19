"""expect.py — каким обязано быть значение 5.0.0 по значению 4.2.0: формы, где «как есть» мало.

Ответ функции: строка — дословно; `Rec` — запись JSON с таким содержимым; `At` — момент; `None` — ключа быть не должно.
Негодное значение — `ValueError` (и прочее из `BAD`).
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any, Callable, Final, NamedTuple

from .frame import as_moment, is_stored


class Rec(NamedTuple):
    value: Any


class At(NamedTuple):
    value: datetime


Want = str | Rec | At | None
BAD: Final = (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, RecursionError)


@dataclass(frozen=True, slots=True)
class About:
    """Что значению нужно сверх него самого."""
    slots: frozenset[int]
    window: bool
    feeds: bool


Expect = Callable[[str, About], Want]


def agrees(got: str, want: Want) -> bool:
    """Записано ли то, чего ждали."""
    if isinstance(want, At):
        return is_stored(got) and as_moment(got) == want.value
    if isinstance(want, Rec):
        try:
            return bool(_typed(json.loads(got)) == _typed(want.value))
        except ValueError:
            return False
    return got == want


def _typed(value: Any) -> Any:
    """В Python `True == 1`; для 5.0.0 это разные записи."""
    if isinstance(value, dict):
        return {k: _typed(v) for k, v in value.items()}
    return [_typed(v) for v in value] if isinstance(value, (list, tuple)) else (type(value).__name__, value)


def _need(good: object) -> None:
    if not good:
        raise ValueError


def _int(value: Any) -> int:
    _need(type(value) is int and value >= 0)
    return int(value)


def _month(value: Any) -> str:
    _need(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value))
    return str(value)


def _dict(value: str) -> dict[str, Any]:
    got = json.loads(value)
    _need(isinstance(got, dict))
    return dict(got)


def month(value: str, _a: About) -> Want:
    return _month(value)


def moment(value: str, _a: About) -> Want:
    return At(as_moment(value))


def epoch(value: str, _a: About) -> Want:
    _need(value.isascii() and value.isdigit())
    return At(as_moment(datetime.fromtimestamp(int(value)).astimezone().isoformat()))


def slot(value: str, a: About) -> Want:
    return value if int(value) in a.slots else None


# ── сервер ──────────────────────────────────────────────────────────────────

def copy_due(value: str, _a: About) -> Want:
    got = _dict(value)
    left = [w for w in got["why"] if w["kind"] not in ("reserve", "token")]
    return Rec({"at": got["at"], "why": left}) if left else None


def _pick(got: dict[str, Any], names: str) -> dict[str, Any]:
    return {k: v for k, v in got.items() if k in names.split()}


def snap(value: str, _a: About) -> Want:
    got = _pick(_dict(value), "bundle link_contract mark_status agent_version awg_generation cfg peer_nets egress_ok lan_addr "
                              "rev ts boot_id srv_ep")
    for part, names in (("bundle", "admin_ips lan_subnets lan_mode resolver peer_lan_nets"),
                        ("cfg", "gen env link uplink watch admin server")):
        if part in got:
            got[part] = _pick(got[part], names) if isinstance(got[part], dict) else None
    _need(got)
    return Rec(got)


def keep(value: str, _a: About) -> Want:
    """Из копии настроек шлюза — правила входа без IPv6 и счёт месяца; отпечаток — от нового состава."""
    got, out = _dict(value), dict[str, Any]()
    if isinstance(got.get("items"), dict):
        entry = got["items"].get("fw")
        rules = {k: v for k, v in (entry if isinstance(entry, dict) else {}).items()
                 if k in ("ADMIN_IPS_EXTRA", "SSH_FILTER", "SSH_ALLOW") and isinstance(v, str)
                 and len(v) <= 2048 and not re.search(r"[^A-Za-z0-9 .:/_-]", v)}
        items = {"fw": {k: " ".join(x for x in v.split() if ":" not in x) for k, v in rules.items()}}
        print_ = sha256(json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
        out = {"v": 1, "hash": print_, "items": items, "agent": str(got.get("agent") or "")[:32],
               **{k: str(got.get(k) or "") for k in ("at", "got", "dev")}}
    try:
        month_ = got["traffic"]
        out["traffic"] = {"month": _month(month_["month"]), "rx": _int(month_.get("rx", 0)), "tx": _int(month_.get("tx", 0))}
    except BAD:
        pass                                               # счёта нет — настройки переносятся и без него
    _need(out)
    return Rec(out)


def ack(value: str, _a: About) -> Want:
    got = _dict(value)
    as_moment(got["at"])
    return Rec({"ok": got.get("ok") is True, "hash": str(got.get("hash") or ""), "n": _int(got.get("n", 0)), "at": got["at"]})


def _why(said: str) -> str | None:
    if re.fullmatch(r"максимум \d+ доменов", said):
        return "limit"
    return {"не домен": "not_domain", "хост сервера": "server_host"}.get(said)


def _refused(value: str) -> list[Any]:
    got = json.loads(value)
    _need(isinstance(got, list))
    return list(got)


def rejected(value: str, _a: About) -> Want:
    pairs = [x for x in _refused(value) if isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)]
    out = [[domain, _why(said)] for domain, said in pairs if _why(said)]
    return Rec(out) if out else None


def first_line(value: str, _a: About) -> Want:
    """Смена первой строки рукопожатия: нет номера запроса — пустой."""
    got = _dict(value)
    return Rec({**got, "rid": got.get("rid") or ""})


def behind(since: str) -> Rec:
    """«Шлюзу нужен выпуск 5.0.0» — слоту, о котором сервер ещё ничего не знает."""
    return Rec({"version": None, "line": None, "need": "5.0.0", "gateway": True, "since": since, "told": False})


# ── шлюз ────────────────────────────────────────────────────────────────────

def traffic(value: str, _a: About) -> Want:
    got = _dict(value)
    return Rec({"month": _month(got["month"]), **{k: _int(got.get(k, 0)) for k in ("rx", "tx", "last_rx", "last_tx")}})


def counters(value: str, _a: About) -> Want:
    got = _dict(value)
    out: dict[str, Any] = {k: _int(got[k]) for k in ("lan", "dns") if k in got}
    for k in tuple(out):
        if got.get(f"{k}_at"):
            as_moment(got[f"{k}_at"])
            out[f"{k}_at"] = got[f"{k}_at"]
    return Rec(out)


def canon(value: str, _a: About) -> Want:
    return Rec(_pick(_dict(value), "gen ver hash items"))


def own_edits(value: str, _a: About) -> Want:
    got = _pick(_dict(value), "run n ev sent_at")
    return Rec({k: v for k, v in got.items() if k != "sent_at" or v})


def own_rejected(value: str, _a: About) -> Want:
    out = [[domain, _why(said) or "unknown"] for domain, said in _refused(value)]
    return Rec(out) if out else None


def services(value: str, _a: About) -> Want:
    got = _refused(value)
    for one in got:
        _need(all(isinstance(one[k], str) for k in ("t", "n", "h", "a")))
        _int(one["p"])
    return Rec(got)


def sent(value: str, _a: About) -> Want:
    got = _dict(value)
    as_moment(got["at"])
    return Rec({"at": got["at"], "due": _int(got.get("due")), "sum": _int(got.get("sum")),
                "month": got["month"] if got["month"] == "" else _month(got["month"])})


def said_by_server(keys: dict[str, str]) -> Want:
    """Одна запись из пяти ключей 4.2.0; ни одного — записи нет."""
    names = ("gwlink_role", "gwlink_standby", "gwlink_slot_name", "gwlink_server_version", "gwlink_lan_virtual")
    if not any(keys.get(n) for n in names):
        return None
    role, standby, name, version, nets = (keys.get(n, "") for n in names)
    good: list[str] = []
    for word in nets.split():
        try:
            net = str(ipaddress.IPv4Network(word))
        except ValueError:
            continue
        if 16 <= int(net.split("/")[1]) <= 30 and net not in good:
            good.append(net)
    return Rec({"role": role if role in ("active", "standby") else None, "standby": {"0": False, "1": True}.get(standby),
                "slot_name": name[:64], "version": version if re.fullmatch(r"\d{1,4}(\.\d{1,4}){2,3}", version, re.ASCII) else None,
                "lan_virtual": good[:64], "turn": 0})


def series(keys: dict[str, str]) -> dict[str, Want]:
    """Серии монитора по именам. Обвязка без своей поломки в последнем снимке считает заново; сказанное о ней из-за
    выхода наружу переходит к серии выхода."""
    out: dict[str, dict[str, Any]] = {}
    for name in ("egress", "plumbing", "lan", "kernels", "power", "temp"):
        hi, lo, armed = (keys.get(f"gwst_{what}_{name}", "") for what in ("hi", "lo", "armed"))
        if hi or lo or armed:
            out[name] = {"hi": int(hi or 0), "lo": int(lo or 0), "armed": armed == "1"}
    if "plumbing" in out:
        try:
            checks = _dict(keys["gw_status"])["checks"]
            broken = {str(c.get("name")) for c in checks if isinstance(c, dict) and c.get("ok") is False
                      and c.get("group") not in ("lan", "svc", "own", "rsv")} if isinstance(checks, list) else None
        except BAD:
            broken = None
        if broken is None or broken == {"выход наружу"}:
            if broken and out["plumbing"]["armed"]:
                out.setdefault("egress", {"hi": 0, "lo": 0, "armed": False})["armed"] = True
            out["plumbing"] = {"hi": 0, "lo": 0, "armed": False}
    return {f"series:{name}": Rec(rec) for name, rec in out.items()}
