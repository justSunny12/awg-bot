"""_rekey.py — смена ключей линка на шлюзе: приглашение, отказ, переключение, фиксация по ответу сервера.

Переход ключей — два генерала: подтверждение может потеряться ровно в
момент переключения. Таймеры этого не решают, поэтому решает сервер, а
шлюз держит оба конфига и ищет рабочий (`_rksearch`): после переключения без
ответа сервера (90 с) — назад на прежние и поиск. Первый же подписанный ответ
сервера закрепляет выбор, а какие ключи работают, решает живой конфиг линка,
не запись состояния.

Из ready (согласие дано, link_go не пришёл) поиска нет: сервер на новых
ключах может оказаться только в 180 с после link_go и сам вернётся на
прежние раньше, чем шлюз заметит мёртвый линк (порог монитора — 5 мин);
поиск отсюда уводил бы шлюз на ключи, которых у ВПС уже нет. Вернувшись,
сервер шлёт link_cancel — ready снимается.

Состояния (`/etc/awg-gw/link.txn`, переживает перезапуск): asked —
новый конфиг в rekey.next, ждёт человека; declined — человек отказал
(метка: сервер, не получивший отказа при лежащем канале, повторит тот
же id — ответ «отказ» без вопроса); ready — согласие дано, ждём link_go;
switched — переключились (пишется ДО применения), ждём ответа сервера
90 с; back — поиск (current: prev | next). msg — сообщение приглашения
в чате: итог и отзыв правят его.

link.txn переписывают такт цикла, такт монитора, link_go, ответ сервера,
ответ человека — из разных потоков. Один замок на всё (`RK_LOCK`); такт его не ждёт.
"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.cfg._apply import ack_pending_drop
from awgbot.agent.kernel.keys import pubkey_or_empty
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

AUTO: Final = ("i1", "join")           # link_next без вопроса человеку (возможность rekey2)
# Состояния прошлой смены, которые новое подключение командой вытесняет: переход
# дошёл до переключения, а его сервера на тех ключах для нового подключения нет —
# ответ, снимающий запись, не придёт никогда, а поиск на мёртвом линке не кончается.
# Висящий вопрос (asked) и согласие (ready) сюда не входят: их вытесняет любой
# более новый запрос с правкой сообщения приглашения, как прежде.
JOIN_DISPLACES: Final = ("switched", "back")

RK_LOCK: Final = threading.RLock()


def decline_mark(c: "Cfg", rid: str, msg: Any = None) -> None:
    """Отказ — метка без конфигов: повтор того же id получит «отказ»."""
    c.p.svc.rk_drop_files()
    st: Rec = {"id": rid, "state": "declined", "at": time.time()}
    if msg:
        st["msg"] = msg
    c.p.svc.rk_save(st)


# ── приглашение ──────────────────────────────────────────────────────────────

def next_in(c: "Cfg", msg: Rec) -> Rec:
    """link_next с сервера. Возвращает {"reply": тело link_ack, "ask": bool,
    "replaced": сообщение прежнего приглашения или None, "replaced_fp": его отпечаток}. Тот же id, что
    уже ждёт (сессия упала между asked и ready), — второй раз не
    спрашиваем, отвечаем своим состоянием; тот же id после отказа — отказ.
    `auto` (возможность rekey2): «i1» — переход линка на I1 пользователей
    сервера, «join» — согласие дано кодом сопряжения; человека не
    спрашиваем — сразу ready (проверки ключей те же). Другая смена посреди
    переключения или поиска — отказ; кроме ключей подключения командой: они
    вытесняют её (`JOIN_DISPLACES`) и снимают очередь ответов прошлому серверу."""
    s = c.p.svc
    rid = "".join(ch for ch in str(msg.get("id") or "") if ch.isalnum())[:32]
    out: Rec = {"reply": None, "ask": False, "replaced": None}
    if not rid:
        return out
    if msg.get("box") and not msg.get("conf"):
        msg = s.join_next_open(msg)                   # сессия сопряжения: conf под ключом сопряжения
        if not msg.get("conf"):
            return {**out, "reply": {"id": rid, "state": "declined",
                                     "error": "новые ключи линка не расшифровались ключом сопряжения"}}
    st = s.rekey_state()
    if st.get("id") == rid:
        state = st.get("state")
        if state == "declined":
            return {**out, "reply": {"id": rid, "state": "declined", "error": ""}}
        if state in ("asked", "ready", "switched"):
            return {**out, "reply": {"id": rid, "state": "asked" if state == "asked" else "ready", "error": ""}}
    auto = str(msg.get("auto") or "")
    displace = auto == "join" and st.get("state") in JOIN_DISPLACES
    if st.get("state") in ("switched", "back") and not displace:
        return {**out, "reply": {"id": rid, "state": "declined", "error": "идёт другая смена ключей"}}
    try:
        conf = c.p.host.check_link_rekey(str(msg.get("conf") or ""), s.link_text())
    except gwcfg.CfgError as e:
        log.warning("gateway: новые ключи линка не прошли проверку: %s", e)
        return {**out, "reply": {"id": rid, "state": "declined", "error": str(e)[:300]}}
    if st.get("state") in ("asked", "ready"):
        # прежнее приглашение — «заменён более новым»: его сообщение (отпечатком — у бота)
        out["replaced"] = st.get("msg") or None
        out["replaced_fp"] = str(st.get("fp") or "")
    if displace:
        s.rk_drop_files()                              # конфиги прошлой смены — не о новом подключении
    fp = gwcfg.key_fp(pubkey_or_empty(conf.get("Interface", "PrivateKey")), conf.get("Peer", "PublicKey"))
    s.write_private(s.rk_path("rekey.next"), wgconf.render(conf, "link", stamp=conf.stamp or gwcfg.LINK_CONTRACT))
    if auto in AUTO:
        s.rk_save({"id": rid, "state": "ready", "fp": fp, "at": time.time(), "ready_at": time.time(), "auto": auto})
        _question.withdraw(c.events, "link")          # прежнее приглашение (если висело) сменено без вопроса
        log.info("gateway: новые ключи линка без вопроса (%s)", auto)
        if auto == "join":
            # первые ключи нового подключения: ответы на документы, не ушедшие
            # прошлому серверу, новому не о чем — иначе первая обычная сессия
            # отдала бы их ему первыми словами
            ack_pending_drop(c)
        return {**out, "reply": {"id": rid, "state": "ready", "error": ""}}
    s.rk_save({"id": rid, "state": "asked", "fp": fp, "at": time.time()})
    return {**out, "reply": {"id": rid, "state": "asked", "error": ""}, "ask": True}


def question(c: "Cfg") -> Rec | None:
    st = c.p.svc.rekey_state()
    if st.get("state") != "asked":
        return None
    return {"section": "link", "fp": st.get("fp", ""), "carries": c.p.svc.carries_traffic()}


def mark_msg(c: "Cfg", chat_id: int, message_id: int) -> None:
    """Приглашение показано этим сообщением — итог и отзыв поправят его."""
    st = c.p.svc.rekey_state()
    if st.get("state") == "asked":
        st["msg"] = [int(chat_id), int(message_id)]
        c.p.svc.rk_save(st)


def answer(c: "Cfg", accept: bool) -> Rec | None:
    """Ответ человека: «Применить» — ready, «Отмена» — метка отказа. Тело link_ack или None."""
    st = c.p.svc.rekey_state()
    if st.get("state") != "asked":
        return None
    if accept:
        st.update(state="ready", ready_at=time.time())
        c.p.svc.rk_save(st)
        _question.withdraw(c.events, "link")
        return {"id": st["id"], "state": "ready", "error": ""}
    decline_mark(c, st["id"])
    _question.withdraw(c.events, "link")
    return {"id": st["id"], "state": "declined", "error": ""}


def cancel(c: "Cfg", msg: Rec) -> Rec | None:
    """link_cancel: сервер отозвал (срок вышел, отменили на ВПС). Было что
    снимать — {"msg": сообщение приглашения или None}, иначе None."""
    st = c.p.svc.rekey_state()
    if not st.get("id") or st.get("id") != str(msg.get("id") or ""):
        return None
    if st.get("state") == "declined":
        c.p.svc.rk_save({})
        return None
    if st.get("state") in ("asked", "ready"):
        c.p.svc.rk_save({})
        if st.get("state") == "asked":
            _question.withdraw(c.events, "link")       # приглашение отозвано сервером — вопроса больше нет
        return {"msg": st.get("msg"), "fp": str(st.get("fp") or ""), **({"auto": str(st["auto"])} if st.get("auto") else {})}
    return None


# ── переключение ─────────────────────────────────────────────────────────────

def go(c: "Cfg", msg: Rec) -> Rec:
    """link_go: переключиться на новые ключи. Новый конфиг — стоящий с
    ключами, PSK и обфускацией из приглашения; прежний — в rekey.prev;
    состояние switched пишется ДО применения (перезапуск посреди — тот же
    отсчёт и поиск). Ответ сервер получит в новой сессии. {"ok", "error", "msg"}."""
    from awgbot.agent.gw.cfg._rksearch import link_apply
    s = c.p.svc
    st = s.rekey_state()
    if st.get("state") != "ready" or st.get("id") != str(msg.get("id") or ""):
        # ничего не трогали — человеку говорить не о чем, серверу — отказ
        return {"ok": False, "error": "смена ключей не готова", "msg": None, "quiet": True}
    with c.p.host.apply_lock():
        try:
            new = wgconf.parse(c.p.host.read(s.rk_path("rekey.next")))
            merged = gwcfg.merge_link_keys(s.link_text(), new, peer_from_new=st.get("auto") == "join")
            prev = c.link_conf()
            if prev is None:
                raise gwcfg.CfgError("текущий конфиг линка не прочитан")
            s.write_private(s.rk_path("rekey.prev"), wgconf.render(prev, "link", stamp=prev.stamp or gwcfg.LINK_CONTRACT))
            s.write_private(s.rk_path("rekey.next"),
                            wgconf.render(merged, "link", stamp=merged.stamp or gwcfg.LINK_CONTRACT))
        except (OSError, wgconf.WgConfError, gwcfg.CfgError) as e:
            decline_mark(c, st["id"], st.get("msg"))
            return {"ok": False, "error": str(e)[:300], "msg": st.get("msg"), "fp": str(st.get("fp") or ""), "auto": str(st.get("auto") or "")}
        st.update(state="switched", switched_at=time.time())
        s.rk_save(st)
        ok, out = link_apply(c, s.rk_path("rekey.next"))
    if not ok:
        # скрипт вернул прежний конфиг сам — переходу конец, серверу отказ
        log.warning("gateway: новые ключи линка не встали: %s", out[-200:])
        decline_mark(c, st["id"], st.get("msg"))
        return {"ok": False, "error": out.splitlines()[-1] if out else "скрипт отказал", "msg": st.get("msg"), "fp": str(st.get("fp") or ""),
                "auto": str(st.get("auto") or "")}
    # срок 90 с — от конца применения: скрипт мог ждать замка обвязки минуты
    st["switched_at"] = time.time()
    s.rk_save(st)
    log.info("gateway: линк переключён на новые ключи, ждём ответа сервера")
    return {"ok": True, "error": "", "msg": st.get("msg"), "fp": str(st.get("fp") or "")}


# ── ответ сервера ────────────────────────────────────────────────────────────

def server_answered(c: "Cfg") -> Rec:
    """Первый подписанный ответ сервера в новой сессии: выбор закреплён.
    {"done": тело link_done или None, "say": итог человеку («switched») или "",
    "msg": сообщение приглашения или None}. Итог говорит клиент канала: сначала
    правкой приглашения, не вышло — событием."""
    from awgbot.agent.gw.cfg._rksearch import live_is_next
    s = c.p.svc
    st = s.rekey_state()
    state = st.get("state")
    msg = st.get("msg")
    if state not in ("switched", "back"):
        return {"done": None, "say": "", "msg": None}
    on_new = live_is_next(c)
    if on_new is None:                                 # файлы перехода не читаются — по записи состояния
        on_new = state == "switched" or st.get("current") == "next"
    if on_new:
        s.rk_save({})                                  # сервер ответил на новых ключах — прежний не нужен
        s.bundle_issued_raise(int(time.time()))        # файлы до смены несут прежние ключи — им отказ
        # без вопроса (auto) человек ничего не начинал — и итог ему без строки
        say = "" if st.get("auto") else "switched"
        if st.get("auto") == "join":
            s.join_linked()                            # сопряжение: обвязка полным прогоном
        return {"done": {"id": st["id"], "ok": True, "keys": "new"}, "say": say, "msg": msg,
                "fp": str(st.get("fp") or "")}
    if state in ("back", "switched"):
        s.rk_save({})
        # на прежних: о возврате человек уже знает (сказано на сроке переключения)
        return {"done": {"id": st["id"], "ok": False, "keys": "old"}, "say": "", "msg": None}
    return {"done": None, "say": "", "msg": None}
