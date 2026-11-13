"""_apply.py — копия настроек шлюза, сторона агента: блок с сервера, вопрос человеку и ответ.

Сервер возвращает блок того же устройства — применяется молча; другого
устройства, после восстановления сервера или поправленной руками новой
установке — вопросом в чате бота шлюза.

Сбой применения ничего не теряет: своё серверу не уходит (единственная копия
блока — на сервере), вопрос остаётся, записанное в conf откатывается.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.keep._send import (GW_KEEP_ANSWERED_KEY, GW_KEEP_ASK_KEY, GW_KEEP_FW_PENDING_KEY,
                                        GW_KEEP_MSG_KEY, GW_KEEP_SYNCED_KEY, GW_KEEP_TRAFFIC_GOT_KEY, keep_ask,
                                        keep_ask_drop, keep_fresh, keep_print)
from awgbot.common.gwchan import gwkeep
from awgbot.proto import events as ev
from awgbot.render.moment import STORE_TZ

if TYPE_CHECKING:
    from awgbot.agent.gw.keep.ops import Keep

KINDS: Final = ("restore", "device", "same")       # вопрос: после восстановления, новое устройство, та же машина заново


def keep_traffic_apply(k: "Keep", traffic: Any) -> bool:
    """Счёт линка того же месяца продолжает цифры блока — один раз."""
    t = gwkeep.traffic_clean(traffic)
    month = k.clock.now().strftime("%Y-%m")
    db = k.p.db()
    if t is None or t["month"] != month or db.get_state(GW_KEEP_TRAFFIC_GOT_KEY) == month:
        return False
    acc = db.get_state_json("gw_traffic", {})
    db.set_state("gw_traffic", json.dumps(gwkeep.traffic_merge(acc if isinstance(acc, dict) else {}, t, month)))
    db.set_state(GW_KEEP_TRAFFIC_GOT_KEY, month)
    return True


def keep_apply(k: "Keep", items: Any) -> Rec:
    """Применить блок: conf, firewall.env без SSH_PORT и реассерт под замком
    применения, своя почта с памяткой. Сначала проверка значений
    файервола, потом запись; сбой посреди — записанное откатывается.
    {"ok", "error", "groups"}."""
    h, s = k.p.host, k.p.svc
    items = gwkeep.clean(items)
    groups = gwkeep.differs(s.keep_collect(), items)
    conf_was: list[tuple[str, object]] = []
    fw_was: dict[str, str] | None = None
    try:
        fw_now = h.fw_env()
        fw = {key: v for key, v in items["fw"].items() if fw_now.get(key, "") != v}
        for key, v in fw.items():
            h.fw_check(key, v)                        # до первой записи: отказ — ничего не тронуто
        for key, v in items["conf"].items():
            if h.setting(key) != v:
                conf_was.append((key, h.setting(key)))
                h.setting_put(key, v)
        if fw:
            fw_was = {key: fw_now.get(key, "") for key in fw}
            h.fw_write(fw)
        mail = items.get("mail")
        if mail:
            s.email_save(mail["login"], mail["password"], mail["imap_host"], int(mail.get("imap_port") or 993),
                         mail["smtp_host"], int(mail.get("smtp_port") or 587))
            keep = s.cfg_keep()
            keep["mail"] = str(mail.get("keep") or "")
            s.cfg_keep_put(keep)
    except (ValueError, OSError, h.settings_error) as e:
        log.warning("gateway: копия настроек с сервера не применена: %s", e)
        keep_undo(k, conf_was, fw_was)
        return {"ok": False, "error": str(e), "groups": groups}
    db = k.p.db()
    if fw:
        db.set_state(GW_KEEP_FW_PENDING_KEY, "1")
        keep_fw_finish(k, throttled=False)
    db.set_state(GW_KEEP_SYNCED_KEY, "1")
    return {"ok": True, "error": "", "groups": groups}


def keep_undo(k: "Keep", conf_was: list[tuple[str, object]], fw_was: dict[str, str] | None) -> None:
    """Откат частично применённого блока: conf — к прежним значениям
    (ключа не было — снимается), firewall.env — к прежним."""
    h = k.p.host
    for key, v in reversed(conf_was):
        try:
            if v is None:
                h.settings_drop([key])
            else:
                h.setting_put(key, v)
        except Exception as e:                        # noqa: BLE001
            log.warning("gateway: откат %s не удался: %s", key, e)
    if fw_was:
        try:
            h.fw_write(fw_was)
        except (ValueError, OSError) as e:
            log.warning("gateway: откат firewall.env не удался: %s", e)


def keep_fw_finish(k: "Keep", *, throttled: bool = True) -> bool:
    """Файервол с сервера записан, а юнит обвязки не перезапущен (занят
    применением или запускается): перезапуск — сразу после записи, иначе
    тактом монитора (троттлинг общий). True — перезапущен."""
    s, db = k.p.svc, k.p.db()
    if not db.get_state(GW_KEEP_FW_PENDING_KEY) or not s.can_reassert():
        return False
    why = "настройки файервола с сервера AWG"
    if throttled:
        ok = s.reassert_throttled(why)
    else:
        ok, err = s.reassert_guarded(why)
        if not ok:
            log.info("gateway: файервол с сервера ждёт перезапуска обвязки — добью тактом: %s", err)
    if ok:
        db.set_state(GW_KEEP_FW_PENDING_KEY, "")
    return ok


def keep_back_in(k: "Keep", body: Rec) -> Rec:
    """keep_back с сервера. {"action": "send" — отправить своё (после
    применения или без него) | "ask" — вопрос человеку (`section` — его раздел
    очереди) | "wait" — вопрос уже висит по тому же блоку или применение не
    удалось: своё не шлётся}.
    Блок того же устройства, применённый молча, — событием: встал или нет."""
    db = k.p.db()
    why = str(body.get("why") or "")
    why = why if why in KINDS else "device"
    items = gwkeep.clean(body.get("items"))
    digest = str(body.get("hash") or "")[:16]
    if why in ("same", "device") and body.get("traffic") is not None:
        keep_traffic_apply(k, body.get("traffic"))      # расход места: переносится сразу
    if gwkeep.print_(items) == keep_print(k):
        db.set_state(GW_KEEP_SYNCED_KEY, "1")
        keep_ask_drop(k)
        return {"action": "send"}
    if why == "same" and keep_fresh(k):
        res = keep_apply(k, items)
        if not res["ok"]:
            # своё не уходит: единственная копия блока — на сервере; повтор — со следующей сессией
            k.events.emit(ev.evt_backup_gateway_settings_not_returned, "", {"reason": str(res["error"])})
            return {"action": "wait"}
        k.events.emit(ev.evt_backup_gateway_settings_returned, "",
                      {"groups": list(res["groups"]), **_moment(body.get("at"))})
        return {"action": "send"}
    if db.get_state(GW_KEEP_ANSWERED_KEY) == digest:
        return {"action": "send"}                      # на этот блок уже ответили — своё серверу
    held = keep_ask(k)
    ask = {"why": why, "from": str(body.get("from") or "")[:40], "at": str(body.get("at") or "")[:40],
           "other": bool(body.get("other")), "hash": digest, "items": items}
    db.set_state(GW_KEEP_ASK_KEY, json.dumps(ask, ensure_ascii=False))
    if held and held.get("hash") == digest and held.get("why") == why:
        return {"action": "wait"}                      # тот же вопрос уже в чате — молча обновлён
    return {"action": "ask", "section": keep_section(k)}


def _moment(at: Any) -> Rec:
    """Дата копии полем события: момент с поясом. Без пояса — пояс хранения (так такие строки
    и писались, так их читали и слова); не разобрать или пусто — поля нет (слова скажут «?»)."""
    try:
        moment = datetime.fromisoformat(str(at or ""))
    except ValueError:
        return {}
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=STORE_TZ)
    return {"at": moment.isoformat()}


# ── вопрос и ответ ───────────────────────────────────────────────────────────

def keep_section(k: "Keep") -> str:
    """Раздел очереди вопросов: keep — из резервной копии, keep_dev — прежнего
    устройства, keep_same — этого же шлюза до новой установки; вопроса
    нет — пусто."""
    ask = keep_ask(k)
    if not ask:
        return ""
    return {"restore": "keep", "same": "keep_same"}.get(ask["why"], "keep_dev")


def keep_question(k: "Keep") -> Rec | None:
    ask = keep_ask(k)
    if not ask:
        return None
    return {"section": keep_section(k), "why": ask["why"], "other": bool(ask.get("other")),
            "from": ask.get("from", ""), "at": ask.get("at", ""),
            "groups": gwkeep.differs(k.p.svc.keep_collect(), ask.get("items"))}


def keep_answer(k: "Keep", accept: bool) -> Rec:
    """«Вернуть / перенести» — применить блок; «оставить» — своё остаётся,
    сервер сохранит его. Не применилось — вопрос остаётся, ответа нет:
    своё серверу не уходит. {"ok", "accepted", "why", "from", "at", "error"}."""
    ask = keep_ask(k)
    if not ask:
        return {"ok": False, "accepted": accept, "why": "", "from": "", "at": "", "error": ""}
    out = {"ok": True, "accepted": accept, "why": ask["why"], "from": ask.get("from", ""),
           "at": ask.get("at", ""), "error": ""}
    if accept:
        res = keep_apply(k, ask.get("items"))
        if not res["ok"]:
            out["error"] = res["error"]
            return out
    db = k.p.db()
    with db.transaction():                 # ответ, снятый вопрос и событие о нём — одним шагом
        db.set_state(GW_KEEP_ANSWERED_KEY, str(ask.get("hash") or ""))
        db.set_state(GW_KEEP_SYNCED_KEY, "1")
        db.set_state(GW_KEEP_ASK_KEY, "")
        db.set_state(GW_KEEP_MSG_KEY, "")      # ответ правит это сообщение сам
        _question.withdraw_keep(k.events)
    return out
