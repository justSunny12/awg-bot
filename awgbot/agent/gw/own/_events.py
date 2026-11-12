"""_events.py — свои правки списков: очередь событий, метка запуска, сверка файлов.

Не настраивается: действует при режиме без VPN и канале линка. Правки
(кнопка, `awg-bot lan`, файл руками) сверкой становятся событиями и уходят
серверу; его канон применяется скриптом `sync` — только когда все свои правки
в нём учтены, иначе правки уходят ещё раз.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from typing import TYPE_CHECKING, Any, Iterable

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.own._ports import Rec
from awgbot.agent.gw.own.keys import _OWN_BASE_KEY, _OWN_FP_KEY, _OWN_PENDING_KEY, _OWN_REJ_KEY
from awgbot.common.gwchan import gwownlists

if TYPE_CHECKING:
    from awgbot.agent.gw.own.ops import Own


def own_active(o: "Own") -> bool:
    return o.p.guard.lan_mode()


def own_base(o: "Own") -> Rec:
    base: Rec = o.p.db.get_state_json(_OWN_BASE_KEY, {})
    return base


def pending_raw(o: "Own") -> Rec:
    p: Rec = o.p.db.get_state_json(_OWN_PENDING_KEY, {})
    if not isinstance(p.get("ev"), list):
        p["ev"] = []
    return p


def run_id(o: "Own") -> str:
    if not o.p.run.get():
        o.p.run.set(secrets.token_hex(6))
    return o.p.run.get()


def pending_set(o: "Own", p: Rec) -> None:
    """Очередь правок. Пустая очередь хранит run и n: номера правок в
    пределах запуска только растут, иначе после применения канона следующая
    правка ушла бы с n=1 и сервер отбросил бы её как повтор."""
    keep: Rec = {"run": p.get("run") or "", "n": int(p.get("n") or 0), "ev": p.get("ev") or []}
    if p.get("sent_at") and keep["ev"]:
        keep["sent_at"] = p["sent_at"]
    o.p.db.set_state(_OWN_PENDING_KEY, json.dumps(keep, ensure_ascii=False)
                     if (keep["ev"] or keep["run"]) else "")


def files_fp(o: "Own") -> str:
    """sha256 обоих файлов своих списков: два чтения, без exec."""
    g = o.p.guard
    h = hashlib.sha256()
    for name in g.OWN_LIST_FILES:
        try:
            h.update(o.p.files.read_bytes(os.path.join(g.DNSMASQ_D, name)))
        except OSError:
            h.update(b"-")
        h.update(b"\0")
    return h.hexdigest()


def own_local(o: "Own") -> dict[str, str] | None:
    """{домен: вид} из файлов через скрипт; None — файлов нет (режим
    выключен, локальная сеть без VPN не применилась): отсутствие файла удалением не считается."""
    g = o.p.guard
    if not all(o.p.files.exists(os.path.join(g.DNSMASQ_D, n)) for n in g.OWN_LIST_FILES):
        return None
    ok, out = g.run_lan_domain("list", [])
    return gwownlists.parse_list(out) if ok else None


def add_events(o: "Own", changes: Iterable[Any], init: bool = False) -> list[list[Any]]:
    """Дописать правки в pending под текущей меткой запуска; вернуть их."""
    p = pending_raw(o)
    run = run_id(o)
    if p.get("run") != run:
        # неотправленные правки прошлого запуска — под новую метку, с единицы
        p = {"run": run, "n": 0, "ev": [[i + 1, e[1], e[2], e[3] if len(e) > 3 else False]
                                        for i, e in enumerate(p.get("ev") or []) if len(e) >= 3]}
        p["n"] = len(p["ev"])
    new = []
    for d, kind in changes:
        p["n"] = int(p.get("n") or 0) + 1
        ev = [p["n"], d, kind, bool(init)]
        p["ev"].append(ev)
        new.append(ev)
    if new:
        p.pop("sent_at", None)
    pending_set(o, p)
    return new


def own_unsent(o: "Own") -> bool:
    """Есть правки, которые ещё не уходили серверу в этой сессии: уже
    отправленные повторно на каждом тике не шлём — это был бы маячок;
    их повторит подключение (hello) или ответ сервера."""
    p = pending_raw(o)
    return bool(p.get("ev")) and not p.get("sent_at")


def own_reconcile(o: "Own") -> bool:
    """Сверка файлов с базой ⊕ pending (тик монитора, после кнопки): нашлась
    правка мимо канона — событием в pending. True — нашлись новые правки.
    Базы нет — не сверяем: первый список уйдёт целиком с init по канону."""
    h, db = o.p.hooks, o.p.db
    if not h.own_active():
        return False
    fp = files_fp(o)
    if fp == (db.get_state(_OWN_FP_KEY) or ""):
        return False
    base = h.own_base()
    local = h.own_local()
    if local is None:
        return False
    db.set_state(_OWN_FP_KEY, fp)
    if not base:
        return False
    expected = gwownlists.apply_events(base.get("items") or {}, pending_raw(o).get("ev"))
    changes = gwownlists.diff(local, expected)
    if changes:
        add_events(o, changes)
        log.info("свои списки: правок мимо канона — %s, уходят серверу", len(changes))
    return bool(changes)


def own_pending_events(o: "Own") -> tuple[str, list[Any]]:
    """(run, события) для отправки серверу; пусто — ("", []). Момент первой
    отправки запоминается: по нему считается «сервер не отвечает»."""
    p = pending_raw(o)
    if not p.get("ev"):
        return "", []
    if p.get("run") != run_id(o):
        add_events(o, [])          # перенумеровать под текущую метку
        p = pending_raw(o)
    if not p.get("sent_at"):
        p["sent_at"] = o.p.times.to_iso(o.clock.now())
        pending_set(o, p)
    return str(p.get("run") or ""), [list(e) for e in p["ev"]]


def own_applied_hash(o: "Own") -> str:
    return str(o.p.hooks.own_base().get("hash") or "")


def own_rejected_in(o: "Own", rej: Any) -> None:
    rows = [[str(r[0])[:64], str(r[1])[:64]] for r in (rej or [])
            if isinstance(r, (list, tuple)) and len(r) >= 2][:20]
    o.p.db.set_state(_OWN_REJ_KEY, json.dumps(rows, ensure_ascii=False) if rows else "")
