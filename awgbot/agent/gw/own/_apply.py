"""_apply.py — канон своих списков от сервера: применение скриптом `sync`, догрузка адресов, повтор отложенного."""
from __future__ import annotations

import errno
import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.own import _events, _nudge
from awgbot.agent.gw.own._ports import Rec
from awgbot.agent.gw.own.keys import _OWN_BASE_KEY, _OWN_DEFER_KEY, _OWN_ERR_KEY, _OWN_FP_KEY, _OWN_NUDGE_KEY
from awgbot.common import gwlink
from awgbot.common.gwchan import gwownlists
from awgbot.common.gwchan.gwchecks import WRITE_ERROR

# Начало отказа «файлов своих списков нет»: обвязка VPN-транзита ещё не встала (канон пришёл раньше
# перезапуска её юнита, подсети без адреса). Снимается событием — файлы легли; по нему шлюз просит канон снова
NO_FILES = "не найдены файлы своих списков"

if TYPE_CHECKING:
    from awgbot.agent.gw.own.ops import Own


def apply_own_lists(o: "Own", body: Rec) -> Rec:
    """Канон от сервера → файлы через `sync`: {ok, hash, n, error, skipped}.
    skipped — канон не применён по правилам сверки (правки не учтены, первая
    синхронизация, откат сервера): свои правки уходят ещё раз, ack не шлётся."""
    h, g, db = o.p.hooks, o.p.guard, o.p.db
    digest = gwlink.clean_hex(body.get("hash"))
    gen = str(body.get("gen") or "")[:32]
    try:
        ver = int(body.get("ver") or 0)
    except (TypeError, ValueError):
        ver = 0
    items = gwownlists.clean(body.get("items") if isinstance(body.get("items"), list) else [])
    upto: Any = body.get("upto") if isinstance(body.get("upto"), (list, tuple)) else ["", 0]
    h.own_rejected_in(body.get("rej"))
    if not g.lan_mode():
        return own_store(o, digest, None, False, "VPN-транзит на шлюзе выключен")
    base = h.own_base()
    local = h.own_local()
    if local is None:
        return own_store(o, digest, None, False, f"{NO_FILES} — VPN-транзит недоступен")
    # первая синхронизация или откат сервера: весь свой список — событиями
    # init, один раз; когда сервер их разберёт (upto покроет), канон применится.
    # Список пуст — отправлять нечего, канон применяется сразу: иначе такой
    # шлюз после переустановки сервера не применил бы его никогда
    p = _events.pending_raw(o)
    first = bool(local) and (not base or gen != base.get("gen") or ver < int(base.get("ver") or 0))
    if first and not any(len(e) > 3 and e[3] for e in p.get("ev") or []):
        _events.add_events(o, sorted(local.items()), init=True)
        log.info("свои списки: первая синхронизация — %s доменов уходят серверу", len(local))
        return {"ok": False, "skipped": "init", "hash": digest, "n": 0, "error": ""}
    # свои правки, которых в каноне ещё нет, — канон не применяем
    run, n_up = str(upto[0] or ""), int(upto[1] or 0)
    if any(e for e in p.get("ev") or [] if p.get("run") != run or int(e[0]) > n_up):
        return {"ok": False, "skipped": "pending", "hash": digest, "n": 0, "error": ""}
    if not g.lan_domain_has_sync():
        err = _nudge.defer_for_reassert(db, h._reassert_throttled, "скрипт своих списков без sync",
                                        _OWN_DEFER_KEY, body, "скрипт старого образца")
        if not g.lan_domain_has_sync():
            return own_store(o, digest, None, False, err)
        db.set_state(_OWN_DEFER_KEY, "")     # реассерт уже положил скрипт
    canon: Rec = {"gen": gen, "ver": ver, "hash": digest, "items": items}
    if items == local:
        return own_store(o, digest, canon, True, "")
    try:
        # файл для `sync` кладёт служба хоста из этого текста; не записался — OSError
        ok, tail = g.run_lan_domain("sync", [], text=gwownlists.render_sync(items))
    except OSError as e:
        return own_store(o, digest, None, False,
                         f"{WRITE_ERROR}: {g.os_error_text(e)}", os_word=errno.errorcode.get(e.errno or 0, ""))
    if ok:
        # база — то, что реально записано: скрипт мог отбросить хост Endpoint
        written = h.own_local()
        canon["items"] = items if written is None else written
    result = own_store(o, digest, canon if ok else None, ok,
                       "" if ok else (tail or "скрипт своих списков отказал без объяснений"))
    if ok:
        log.info("свои списки: применён канон сервера (%s)", len(canon["items"]))
        # адреса новых доменов «в туннель» — в набор фоном (клиент канала
        # зовёт `fill`): dig по каждому не должен держать ни блокировку, ни канал
        new_vpn = sorted(d for d, k in canon["items"].items() if k == "vpn" and local.get(d) != "vpn")
        if new_vpn:
            result["fill"] = new_vpn
    return result


def own_fill(o: "Own", domains: list[str]) -> tuple[bool, str]:
    """Адреса новых доменов «в туннель» — в набор lan_vpn4 (режим fill
    скрипта): долго (dig по каждому), поэтому зовётся фоном после own_ack.
    Файл доменов для скрипта кладёт служба хоста."""
    g = o.p.guard
    try:
        return g.run_lan_domain("fill", list(domains), timeout=g.OWN_FILL_TIMEOUT)
    except OSError as e:
        return False, f"файл для fill не записан: {g.os_error_text(e)}"


def own_store(o: "Own", digest: str, canon: Rec | None, ok: bool, err: str, os_word: str = "") -> Rec:
    db = o.p.db
    with db.transaction():
        if ok and canon is not None:
            db.set_state(_OWN_BASE_KEY, json.dumps(canon, ensure_ascii=False))
            p = _events.pending_raw(o)
            _events.pending_set(o, {"run": p.get("run"), "n": p.get("n"), "ev": []})
            db.set_state(_OWN_DEFER_KEY, "")
            db.set_state(_OWN_FP_KEY, _events.files_fp(o))
        db.set_state(_OWN_ERR_KEY, err)
        _nudge.nudge_note(db, o.p.times, o.clock, _OWN_NUDGE_KEY, err, os_word)
    return {"ok": ok, "hash": digest, "n": len((canon or {}).get("items") or {}), "error": err}


def own_retry(o: "Own") -> Rec | None:
    """Отложенный канон (обвязка была старого образца): скрипт обновился —
    применить; None — повторять нечего."""
    h, g, db = o.p.hooks, o.p.guard, o.p.db
    raw = db.get_state(_OWN_DEFER_KEY) or ""
    if not raw:
        return None
    if not g.lan_mode():
        # VPN-транзит выключили: скрипта списков в выключенном режиме нет и не
        # будет — отложенное потеряло смысл (иначе перезапуск обвязки без конца)
        db.set_state(_OWN_DEFER_KEY, "")
        return None
    if not g.lan_domain_has_sync():
        # первый реассерт мог не пройти (юнит был занят, троттлинг) —
        # пробуем снова, пока отложенное ждёт
        h._reassert_throttled("скрипт своих списков без sync")
        if not g.lan_domain_has_sync():
            return None
    body: Any = db.get_state_json(_OWN_DEFER_KEY, {})
    db.set_state(_OWN_DEFER_KEY, "")
    if not body.get("gen"):
        return None                               # мусор или пустая запись — применять нечего
    result = h.apply_own_lists(body)
    return None if result.get("skipped") else result
