"""_send.py — копия настроек шлюза для резервной копии сервера AWG, сторона агента:
сбор, чистота установки, отправка и подтверждение.

Агент — источник правды: его блок уезжает серверу сообщением `keep`, когда
настройки разошлись с подтверждёнными сервером (тик монитора ловит и правки
мимо чата — `awg-bot ssh`, `awg-bot firewall`), и раз в 6 часов с джиттером,
когда вырос месячный счёт линка. Своё агент не шлёт, пока сервер в этой
сессии не ответил на hello (keep_back / keep_none / keep_ok): иначе
умолчания новой установки перетёрли бы блок слота.

Чистая установка — агент поставлен файлом первого применения (отметка
первой установки), блок ни разу не уходил и не применялся, и человек не
правил ни одного ключа из списка.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec
from awgbot.common.gwchan import gwkeep

if TYPE_CHECKING:
    from awgbot.agent.gw.keep.ops import Keep

TRAFFIC_EVERY_S: Final = 6 * 3600          # счёт линка — не чаще, ×uniform(0.6, 1.4)

GW_KEEP_BASE_KEY: Final = "gw_keep_base"            # отпечаток настроек при первой установке
GW_KEEP_SYNCED_KEY: Final = "gw_keep_synced"        # «1» — блок хоть раз ушёл или применён
GW_KEEP_ACKED_KEY: Final = "gw_keep_acked"          # отпечаток, который сервер подтвердил
GW_KEEP_ASK_KEY: Final = "gw_keep_ask"              # висящий вопрос: {why, from, at, other, hash, items}
GW_KEEP_ANSWERED_KEY: Final = "gw_keep_answered"    # отпечаток серверного блока, на который ответили
GW_KEEP_TRAFFIC_KEY: Final = "gw_keep_traffic"      # {"at": iso, "due": сек, "sum": rx+tx} — последний ушедший счёт
GW_KEEP_TRAFFIC_GOT_KEY: Final = "gw_keep_traffic_got"   # месяц, чей счёт с сервера уже перенесён
GW_KEEP_FW_PENDING_KEY: Final = "gw_keep_fw_pending"     # «1» — файервол с сервера записан, юнит не перезапущен
GW_KEEP_MSG_KEY: Final = "gw_keep_msg"              # [chat, message] — сообщение с вопросом: снятый вопрос правится в итог


# ── сбор ─────────────────────────────────────────────────────────────────────

def keep_collect(k: "Keep") -> Rec:
    """Что знает только шлюз — закрытым списком."""
    h, s = k.p.host, k.p.svc
    conf = {}
    for key in gwkeep.CONF_KEYS:
        v = h.setting(key)
        if v is not None:
            conf[key] = v
    env = h.fw_env()
    fw = {key: env[key] for key in gwkeep.FW_KEYS if key in env}
    mail = None
    memo = (s.cfg_keep() or {}).get("mail") if s.has_cfg_keep() else ""
    acc = s.email_account() if memo else None
    if acc is not None:
        mail = {"login": acc.login, "password": acc.password, "imap_host": acc.imap_host,
                "imap_port": int(acc.imap_port), "smtp_host": acc.smtp_host, "smtp_port": int(acc.smtp_port),
                "keep": str(memo)}
    return gwkeep.clean({"conf": conf, "fw": fw, "mail": mail})


def keep_print(k: "Keep") -> str:
    return gwkeep.print_(k.p.svc.keep_collect())


def keep_base_note(k: "Keep") -> None:
    """Первая установка: запомнить настройки по умолчанию — по ним видно,
    правил ли человек что-то до первой сессии."""
    db = k.p.db()
    if not db.get_state(GW_KEEP_BASE_KEY):
        db.set_state(GW_KEEP_BASE_KEY, keep_print(k))


def keep_new(k: "Keep") -> bool:
    """Новая установка, ни разу не синхронизированная с сервером."""
    db = k.p.db()
    return bool(db.get_state("agent_first_start_at")) and not db.get_state(GW_KEEP_SYNCED_KEY)


def keep_fresh(k: "Keep") -> bool:
    """Новая установка, в которой человек ничего из списка не правил."""
    return keep_new(k) and k.p.db().get_state(GW_KEEP_BASE_KEY) == keep_print(k)


def keep_hello(k: "Keep") -> Rec:
    return {"keep_hash": keep_print(k), "keep_new": keep_new(k), "keep_fresh": keep_fresh(k)}


# ── отправка ─────────────────────────────────────────────────────────────────

def traffic_now(k: "Keep") -> Rec | None:
    acc = k.p.db().get_state_json("gw_traffic", {})
    return gwkeep.traffic_clean(acc) if isinstance(acc, dict) else None


def keep_block(k: "Keep") -> Rec:
    return gwkeep.block(k.p.svc.keep_collect(), at=k.clock.moment(), traffic=traffic_now(k))


def keep_due(k: "Keep") -> bool:
    """Блок пора отправить: настройки разошлись с подтверждёнными, или
    счёт линка вырос и прошло ~6 часов."""
    db = k.p.db()
    if keep_print(k) != (db.get_state(GW_KEEP_ACKED_KEY) or ""):
        return True
    t = traffic_now(k)
    if t is None:
        return False
    last = db.get_state_json(GW_KEEP_TRAFFIC_KEY, {})
    if not isinstance(last, dict) or not last.get("at"):
        return True
    if last.get("month") and last["month"] != t["month"]:
        return True                                   # счёт нового месяца — как впервые (сумма с нуля)
    if t["rx"] + t["tx"] <= int(last.get("sum") or 0):
        return False
    try:
        age = k.clock.now().timestamp() - k.clock.parse(str(last["at"])).timestamp()
    except ValueError:
        return True
    return age >= float(last.get("due") or TRAFFIC_EVERY_S)


def keep_sent(k: "Keep", block: Rec) -> None:
    t = block.get("traffic") or {}
    db = k.p.db()
    db.set_state(GW_KEEP_SYNCED_KEY, "1")
    db.set_state(GW_KEEP_TRAFFIC_KEY, json.dumps(
        {"at": k.clock.moment(), "due": int(k.p.host.jitter(TRAFFIC_EVERY_S)),
         "sum": int(t.get("rx") or 0) + int(t.get("tx") or 0), "month": str(t.get("month") or "")}))


def keep_acked(k: "Keep", digest: str) -> None:
    """keep_ok: сервер подтвердил отпечаток — установка синхронизирована."""
    db = k.p.db()
    db.set_state(GW_KEEP_ACKED_KEY, str(digest or "")[:16])
    db.set_state(GW_KEEP_SYNCED_KEY, "1")


def keep_ask(k: "Keep") -> Rec:
    data = k.p.db().get_state_json(GW_KEEP_ASK_KEY, {})
    return data if isinstance(data, dict) and data.get("why") else {}


def keep_ask_drop(k: "Keep") -> bool:
    """keep_ok / keep_none: серверу предлагать нечего — висящий вопрос
    снимается (иначе «вернуть» применило бы снятое предложение). True —
    вопрос был."""
    if not keep_ask(k):
        return False
    db = k.p.db()
    with db.transaction():                     # вопрос и событие о нём — одним шагом
        db.set_state(GW_KEEP_ASK_KEY, "")
        _question.withdraw_keep(k.events)
    return True


def keep_mark_msg(k: "Keep", chat_id: int, message_id: int, text: str = "") -> None:
    """Вопрос показан этим сообщением (text — его текст): снятие вопроса
    свернёт его под кат с пометкой «не актуально»."""
    if keep_ask(k):
        k.p.db().set_state(GW_KEEP_MSG_KEY, json.dumps([int(chat_id), int(message_id), str(text)], ensure_ascii=False))


def keep_msg_pop(k: "Keep") -> list[Any] | None:
    """[chat, message, text] сообщения с вопросом; нет — None."""
    db = k.p.db()
    raw = db.get_state_json(GW_KEEP_MSG_KEY, [])
    db.set_state(GW_KEEP_MSG_KEY, "")
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    return [raw[0], raw[1], str(raw[2]) if len(raw) > 2 else ""]
