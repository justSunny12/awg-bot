"""_peers.py — сервисы соседних сетей: обзор своей сети, записи соседей в dnsmasq, повтор, монитор.

Не настраивается. Обзор своей сети — при заданных своих подсетях
(LAN_SUBNETS в юните): имена нужны и соседним шлюзам (связь подсетей), и
устройствам администратора в туннеле («SMB в туннеле» на сервере AWG).
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.own import _nudge
from awgbot.agent.gw.svc._ports import Check, Rec
from awgbot.agent.gw.svc.keys import (_SVC_LOCAL_KEY, _SVC_NUDGE_KEY, _SVC_PEER_ERR_KEY, _SVC_PEER_KEY,
                                      _SVC_PENDING_KEY)
from awgbot.common import gwlink
from awgbot.common.gwchan import gwchecks as gc
from awgbot.common.gwchan import gwservices
from awgbot.common.gwchan.gwchecks import WRITE_ERROR, failure_detail

if TYPE_CHECKING:
    from awgbot.agent.gw.svc.ops import Svc

_SVC_MISSES: Final = 3                          # обзоров подряд без сервиса — снимаем


def services_active(s: "Svc") -> bool:
    return bool(s.p.guard.unit_env("LAN_SUBNETS").split())


def services_local(s: "Svc") -> list[Rec]:
    """SMB-серверы этой сети, найденные обзором (после чистки)."""
    return [r for r in s.p.db.get_state_json(_SVC_LOCAL_KEY, []) if isinstance(r, dict)]


def services_scan(s: "Svc") -> bool:
    """Обзор mDNS своей сети. True — свой список изменился, пора слать серверу.
    Гистерезис: появление — сразу, исчезновение — после _SVC_MISSES обзоров
    подряд (уснувший NAS не роняет кэш DNS соседей рестартами dnsmasq);
    обзор, не удавшийся вовсе, промахом не считается."""
    h, g, db, mem = s.p.hooks, s.p.guard, s.p.db, s.p.mem
    prev = h.services_local()
    if not h.services_active():
        mem.pop("_svc_misses", None)
        if prev:
            db.set_state(_SVC_LOCAL_KEY, "[]")
            return True
        return False
    out = g.avahi_browse()
    if out is None:
        return False
    nets = g.unit_env("LAN_SUBNETS").split()
    found = {(r["a"], r["p"]): r for r in gwservices.parse_avahi(out, nets)}
    misses: dict[Any, int] = mem.setdefault("_svc_misses", {})
    cur: list[Rec] = []
    for r in prev:
        key = (r.get("a"), r.get("p"))
        if key in found:
            misses.pop(key, None)
            cur.append(found.pop(key))
        else:
            misses[key] = misses.get(key, 0) + 1
            if misses[key] < _SVC_MISSES:
                cur.append(r)
            else:
                misses.pop(key, None)
    cur += list(found.values())
    cur = gwservices.clean(cur, nets, gwservices.MAX_OWN)
    if cur == gwservices.clean(prev, nets, gwservices.MAX_OWN):
        return False
    db.set_state(_SVC_LOCAL_KEY, json.dumps(cur, ensure_ascii=False))
    log.info("gateway: SMB-серверы этой сети: %s", len(cur))
    return True


def services_peer(s: "Svc") -> Rec:
    peer: Rec = s.p.db.get_state_json(_SVC_PEER_KEY, {})
    return peer


def services_applied_hash(s: "Svc") -> str:
    """Отпечаток применённых записей соседей — в hello канала."""
    return str(s.p.hooks.services_peer().get("hash") or "")


def apply_peer_services(s: "Svc", digest: str, items: Any) -> Rec:
    """Записи соседей от сервера → dnsmasq: {ok, error, n}. Данные с ВПС —
    недоверенные: чистка по подсетям соседей из ЮНИТА, сборка файла из
    шаблона, построчный белый список в помощнике. Тот же файл, что стоит,
    — без рестарта dnsmasq; пустой список — файл снимается."""
    h, g, db, files = s.p.hooks, s.p.guard, s.p.db, s.p.files
    digest = gwlink.clean_hex(digest)
    mode = g.unit_env_known("LAN_MODE")
    if mode is None:
        return svc_store(s, digest, items, False, "строки юнита обвязки не прочитаны — повторю")
    if mode != "1":
        return svc_store(s, digest, [], False, "VPN-транзит на шлюзе выключен")
    peers = g.unit_env("PEER_LAN_NETS").split()
    clean_items = gwservices.clean(items, peers, gwservices.MAX_PEER) if peers else []
    text = s.p.dnsmasq.render(clean_items, g.unit_env("LAN_SUBNETS").split(), digest)
    try:
        current = files.read_text(g.PEER_SERVICES_CONF)
    except OSError:
        current = ""
    if text == current:
        return svc_store(s, digest, clean_items, True, "")
    if not files.exists(g.LAN_SERVICES_SCRIPT):
        err = _nudge.defer_for_reassert(db, h._reassert_throttled, "помощника сервисов соседей нет",
                                        _SVC_PENDING_KEY, {"hash": digest, "items": clean_items},
                                        "отсутствует скрипт")
        if not files.exists(g.LAN_SERVICES_SCRIPT):
            return svc_store(s, digest, [], False, err)
        db.set_state(_SVC_PENDING_KEY, "")    # реассерт уже положил помощник
    if not text:
        ok, tail = g.run_lan_services("")
    else:
        # второй рубеж перед помощником: файл собран из шаблона, но данные — с ВПС
        if not gwservices.lines_ok(text):
            return svc_store(s, digest, [], False, "не пройдена проверка строк")
        try:
            # файл записей кладёт служба хоста из этого текста; не записался — OSError
            ok, tail = g.run_lan_services(text)
        except OSError as e:
            return svc_store(s, digest, [], False,
                             f"{WRITE_ERROR}: {g.os_error_text(e)}")
    return svc_store(s, digest, clean_items, ok,
                     "" if ok else (tail or "скрипт записей SMB отказал без объяснений"))


def svc_store(s: "Svc", digest: str, items: Any, ok: bool, err: str) -> Rec:
    db = s.p.db
    with db.transaction():
        if ok:
            db.set_state(_SVC_PEER_KEY,
                         json.dumps({"hash": digest, "items": items}, ensure_ascii=False))
            db.set_state(_SVC_PENDING_KEY, "")
        db.set_state(_SVC_PEER_ERR_KEY, err)
        _nudge.nudge_note(db, s.p.times, s.clock, _SVC_NUDGE_KEY, err)
    return {"ok": ok, "error": err, "n": len(items)}


def services_retry(s: "Svc") -> Rec | None:
    """Повтор отложенного применения (помощника не было): помощник появился
    — применить то, что прислал сервер; None — повторять нечего. Итог
    уходит серверу как peer_svc_ack, он его ждёт с тем же отпечатком."""
    h, g, db, files = s.p.hooks, s.p.guard, s.p.db, s.p.files
    raw = db.get_state(_SVC_PENDING_KEY) or ""
    if not raw:
        return None
    mode = g.unit_env_known("LAN_MODE")
    if mode is None:
        return None                               # не узнать — отложенное не трогаем, следующим тактом
    if mode != "1":
        # VPN-транзит выключили: помощника сервисов в выключенном режиме нет
        # и не будет — отложенное потеряло смысл (иначе перезапуск обвязки без конца)
        db.set_state(_SVC_PENDING_KEY, "")
        return None
    if not files.exists(g.LAN_SERVICES_SCRIPT):
        h._reassert_throttled("помощника сервисов соседей нет")
        if not files.exists(g.LAN_SERVICES_SCRIPT):
            return None
    pending: Any = db.get_state_json(_SVC_PENDING_KEY, {})
    if not pending:
        db.set_state(_SVC_PENDING_KEY, "")
        return None
    digest = str(pending.get("hash") or "")
    result = h.apply_peer_services(digest, pending.get("items") or [])
    if not result.get("ok") and (db.get_state(_SVC_PENDING_KEY) or "") == raw:
        # тот же отказ, не про помощника — второй раз не пробуем
        db.set_state(_SVC_PENDING_KEY, "")
    result["hash"] = digest
    return result


def services_status(s: "Svc") -> tuple[Rec, list[Check]]:
    """(блок панели, проверки группы «svc»): проверки видны в мониторе, но
    уведомлений не шлют — соседи, которых нет, не авария."""
    h, g, db, check = s.p.hooks, s.p.guard, s.p.db, s.p.kinds.check
    info: Rec = {"active": h.services_active()}
    checks: list[Check] = []
    if not info["active"]:
        return info, checks
    own = h.services_local()
    info["own"] = [r.get("n", "") for r in own]
    info["browse"] = g.avahi_browse_available()
    info["avahi"] = g.avahi_active()
    # сначала демон: без него обвязка avahi-utils не ставит, и совет про
    # мастер восстановления на шлюзе без NAS был бы пустым
    if info["avahi"] is False:
        # шлюз без NAS: avahi не нужен — функция выключена, в «🩺 Здоровье» строки нет (off)
        checks.append(check(gc.CHECK_SMB_OWN, None,
                            "avahi-daemon не запущен: SMB-серверы этой подсети по именам не видны ни в подсетях "
                            "других шлюзов, ни на устройствах администратора в туннеле", off=True))
    elif not info["browse"]:
        # функция включена, а инструмента нет — сам не появится: 🔴 и в счёт
        # проблем (не «не проверено» тихой группы); группа svc мягкая —
        # уведомлений не шлёт
        checks.append(check(gc.CHECK_SMB_OWN, False,
                            "нет avahi-browse, пакет avahi-utils (🚑 Восстановить)"))
    else:
        checks.append(check(gc.CHECK_SMB_OWN, True, f"{len(own)} SMB"))
    peer = h.services_peer()
    items = [r for r in (peer.get("items") or []) if isinstance(r, dict)]
    info["peer"] = [r.get("n", "") for r in items]
    # без подсетей соседей ждать от сервера нечего: «не найдены», а не «обновляю…»
    info["ever"] = bool(peer) or not g.unit_env("PEER_LAN_NETS").split()
    info["err"] = db.get_state(_SVC_PEER_ERR_KEY) or ""
    if info["err"]:
        checks.append(check(gc.CHECK_SMB_PEERS, False,
                            failure_detail("записи не применились", info["err"])))
    elif items:
        got = g.dns_local(f"_smb._tcp.{gwservices.BROWSE_DOMAIN}", "PTR")
        ok = None if got is None else bool(got)
        checks.append(check(gc.CHECK_SMB_PEERS, ok,
                            f"{len(items)} SMB доступны" if ok else
                            ("резолвер не отдаёт записи: journalctl -u dnsmasq -o short-iso -e"
                             if ok is False else "не проверено: dig не ответил")))
    for c in checks:
        c.group = "svc"
    return info, checks
