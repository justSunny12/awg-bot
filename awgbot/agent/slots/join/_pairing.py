"""_pairing.py — сессия сопряжения и код.

hello{join, eph, host} → join_eph{eph, slot_name, until}: у обеих сторон
один код (`agent/kernel/joinsas`), он живёт, пока жива сессия. Сессий по
токену — не больше 10, живая — одна (новая вытесняет прежнюю, код меняется).
Ввод кода — только к заявке нажатой кнопки: формат не тот — переспрос, попытка
не сгорает; не совпал — попытка; третья — сопряжение закрыто сразу. Срок —
час от выпуска; вышел — интерфейс под токен падает сразу.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.kernel import joinsas
from awgbot.agent.slots.join import _accept, _say
from awgbot.agent.slots.join.live import (JOIN_TTL, MAX_ATTEMPTS, MAX_SESSIONS, OPEN, OPEN_OR_CLOSING, PAIRING, _LOCK,
                                          live, live_set, log)
from awgbot.common import gwlink, tokenwire
from awgbot.common.gwchan import id1

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join

Rec = dict[str, Any]

STALE_LINKED_S: Final = 24 * 3600     # линк на постоянных ключах, а конца сопряжения нет — запись снимается


def clean_host(value: object) -> str:
    """hostname из hello сопряжения: данные с чужой машины — не длиннее
    63 знаков, только A-Za-z0-9.-, иначе отброшено молча (правило хоста
    токенов, common/tokenwire)."""
    s = str(value or "")
    return s if tokenwire.host_ok(s) else ""


def _older(j: "Join", iso: object, seconds: int) -> bool:
    try:
        return j.age(str(iso or "")) > seconds
    except ValueError:
        return False


# ── для слушателя ────────────────────────────────────────────────────────────

def addresses(j: "Join") -> list[tuple[int, str]]:
    """[(слот, адрес ВПС в /30)] живых сопряжений — слушателю канала."""
    out = []
    for st in j.hook_all():
        if st.get("state") in PAIRING and not j.expired(st):
            vps = gwlink.link_hosts(st["cidr"])[0]
            if vps:
                out.append((int(st["slot"]), vps))
    return out


def for_addr(j: "Join", local_ip: str, peer_ip: str) -> Rec:
    """Сопряжение, чей линк принял коннект (адрес ВПС и адрес шлюза в /30)."""
    for st in j.hook_all():
        if st.get("state") not in PAIRING:
            continue
        vps, gw = gwlink.link_hosts(st["cidr"])
        if vps == local_ip and gw == peer_ip:
            return st
    return {}


def hello(j: "Join", slot_id: int, msg: Rec) -> Rec:
    """hello сессии сопряжения. {"ok", "kind": тело ответа ("join_eph" |
    "join_ok" повторно после верного кода) , "body", "why": отказ (gone |
    expired | sessions | bad | version), "sid", "event": для сообщения подключения
    (connected | reconnected | two), "st"}."""
    with _LOCK:
        st = j.get(slot_id)
        if not st or str(msg.get("join") or "") != st.get("id") \
                or st.get("state") not in PAIRING:
            return {"ok": False, "why": "gone"}
        if j.expired(st):
            # закрывает слушатель: сначала отказ шлюзу, затем возврат
            st.update(state="closing", why="expired")
            j.save(slot_id, st)
            return {"ok": False, "why": "expired", "st": st}
        caps = msg.get("caps")
        if id1.CAP not in (caps if isinstance(caps, list) else ()):
            # шлюз прежнего выпуска: ответ сопряжения называет администратора описателем,
            # а он ждёт номер — отказ до обмена ключами; заявка остаётся (шлюз обновят —
            # та же команда подключит его в свой срок)
            return {"ok": False, "why": id1.JOIN_REFUSED_VERSION, "st": st}
        if int(st.get("sessions") or 0) >= MAX_SESSIONS:
            return {"ok": False, "why": "sessions"}
        try:
            g_eph = base64.urlsafe_b64decode(str(msg.get("eph") or "") + "==")
        except (ValueError, TypeError):
            g_eph = b""
        if len(g_eph) != 32:
            return {"ok": False, "why": "bad"}
        if st.get("state") == "accepted" and not hmac.compare_digest(
                str(st.get("eph") or ""), hashlib.sha256(g_eph).hexdigest()):
            # после верного кода — только тот шлюз, чей код ввели: его
            # эфемерный ключ (агент держит пару до join_ok); чужой hello
            # с тем же токеном не получит ни секретов, ни постоянных ключей
            return {"ok": False, "why": "gone"}
        st["sessions"] = int(st.get("sessions") or 0) + 1
        try:
            addr = j.p.host.peer_endpoint(st["link_if"]) or ""
        except Exception:                                 # noqa: BLE001
            addr = ""
        host = clean_host(msg.get("host"))
        was = list(st.get("endpoints") or [])
        if addr and addr not in was:
            st["endpoints"] = (was + [addr])[-4:]
        if addr:
            hosts = dict(st.get("hosts") or {})
            if host:
                hosts[addr] = host
            st["hosts"] = hosts
        s_priv, s_pub = joinsas.new_pair()
        k = joinsas.shared(s_priv, g_eph)
        sid = secrets.token_hex(4)
        cur = {"sid": sid, "kp": joinsas.pair_key(st["id"], k), "addr": addr,
               "eph": hashlib.sha256(g_eph).hexdigest(),
               "code": joinsas.code(st["id"], slot_id, g_eph, s_pub, k)}
        live_set(slot_id, cur)
        event = "reconnected" if st.get("state") in ("connected", "accepted") or int(st["sessions"]) > 1 \
            else "connected"
        if len(st.get("endpoints") or []) > 1:
            event = "two"
        accepted = st.get("state") == "accepted"
        if not accepted:
            st["state"] = "connected"
        j.save(slot_id, st)
        body: Rec = {"eph": base64.urlsafe_b64encode(s_pub).decode().rstrip("="), "slot_name": st.get("name") or "",
                     "until": st.get("expires") or "", "slot": int(slot_id)}
        if accepted:
            body["accepted"] = True                       # код уже верный — шлюз ждёт join_ok
    log.info("сопряжение: слот %s — сессия %s (%s)", slot_id, st["sessions"], event)
    return {"ok": True, "kind": "join_eph", "body": body, "sid": sid, "event": event, "st": st,
            "accepted": accepted}


def session_closed(j: "Join", slot_id: int, sid: str) -> None:
    """Сессия сопряжения закрылась: её код больше ничего не значит."""
    with _LOCK:
        if live(slot_id).get("sid") == sid:
            live_set(slot_id, None)


# ── ввод кода ────────────────────────────────────────────────────────────────

def code(j: "Join", slot_id: int, join_id: str, text: str) -> Rec:
    """Код из чата к заявке нажатой кнопки. {"result": format |
    wait | gone | expired | wrong | refused | ok, "left": попыток, "st"}."""
    got = joinsas.normalize(text)
    if got is None:
        return {"result": "format"}
    with _LOCK:
        st = j.get(slot_id)
        if not st or st.get("id") != join_id or st.get("state") not in OPEN:
            return {"result": "gone", "st": st}
        if j.expired(st):
            # закрывает вызывающий, как такт срока: отказ шлюзу, затем возврат
            st.update(state="closing", why="expired")
            j.save(slot_id, st)
            return {"result": "expired", "st": st}
        cur = live(slot_id)
        if not cur.get("code"):
            return {"result": "wait", "st": st}
        if joinsas.same(got, cur["code"]):
            _accept.accept(j, slot_id)
            return {"result": "ok", "st": j.get(slot_id), "sid": cur.get("sid")}
        st["attempts"] = int(st.get("attempts") or 0) + 1
        left = MAX_ATTEMPTS - st["attempts"]
        if left <= 0:
            # закрыть — вызывающему: сначала join_refused шлюзу, затем
            # возврат (интерфейс под токен падает — отказ уже не дошёл бы)
            st.update(state="closing", why="code")
            j.save(slot_id, st)
            log.info("сопряжение: слот %s — код не подтверждён трижды, закрываю", slot_id)
            return {"result": "refused", "left": 0, "st": st, "sid": cur.get("sid")}
        j.save(slot_id, st)
        return {"result": "wrong", "left": left, "st": st, "sid": cur.get("sid")}


def wait(j: "Join", slot_id: int, join_id: str) -> str:
    """Нажатие «✏️ Ввести код»: ask — можно вводить; wait — шлюз ещё не
    подключился; gone — заявки нет."""
    st = j.get(slot_id)
    if not st or st.get("id") != join_id or st.get("state") not in OPEN:
        return "gone"
    if j.expired(st):
        return "gone"
    return "ask" if live(slot_id).get("code") else "wait"


def set_message(j: "Join", slot_id: int, chat_id: int, message_id: int) -> None:
    with _LOCK:
        st = j.get(slot_id)
        if st:
            st["msg"] = [int(chat_id), int(message_id)]
            j.save(slot_id, st)


# ── отмена и срок ───────────────────────────────────────────────────────────

def cancel(j: "Join", slot_id: int, join_id: str = "") -> Rec:
    """«⬅️ Отменить» / «↩️ Отменить замену»: можно ли (до верного кода).
    Возвращает запись, помеченную «closing», или пусто; закрывает —
    вызывающий (join_refused шлюзу, затем возврат — сразу)."""
    with _LOCK:
        st = j.get(slot_id)
        if not st or (join_id and st.get("id") != join_id) \
                or st.get("state") not in OPEN_OR_CLOSING:
            return {}
        st.update(state="closing", why="cancel")
        j.save(slot_id, st)
        return st


def revert_told(j: "Join", slot_id: int, join_id: str) -> bool:
    """Возврат по такту не удался: сказать человеку — один раз на запись
    (такт повторяет каждую минуту, сообщение — нет). True — сказать сейчас."""
    return _told(j, slot_id, join_id, None)


def revert_said(j: "Join", slot_id: int, join_id: str, err: str) -> bool:
    """То же, когда неудачу заметил слушатель канала или такт, а не человек в чате: отметка «сказано»
    и событие «возврат не удался» со словами отказа `err` — одной транзакцией. True — отметка
    поставлена этим вызовом (сообщение подключения — поправить)."""
    return _told(j, slot_id, join_id, str(err))


def _told(j: "Join", slot_id: int, join_id: str, err: str | None) -> bool:
    """Отметка «сказано» записи; `err` не `None` — с событием о неудаче возврата."""
    with _LOCK:
        st = j.get(slot_id)
        if not st or st.get("id") != join_id or st.get("err_told"):
            return False
        st["err_told"] = 1
        with j.store.tx():
            j.save(slot_id, st)
            if err is not None:
                _say.revert_failed(j, st, err)
        return True


def tick(j: "Join") -> list[Rec]:
    """Такт: сопряжения, у которых вышел срок, — помечены «closing» и
    возвращены (закрывает вызывающий: join_refused, затем возврат — сразу;
    уведомление «срок вышел» и правка сообщения)."""
    closed = []
    for st in j.hook_all():
        if st.get("state") in OPEN and j.expired(st):
            if _close_same(j, st, "expired"):
                closed.append({**st, "event": "expired"})
        elif st.get("state") == "closing":
            # прошлый такт пометил или возврат не удался — повтор; итог —
            # по причине закрытия (срок, отмена, код)
            closed.append({**st, "event": st.get("why") or "expired"})
        elif st.get("state") == "accepted" and _older(j, st.get("accepted_at") or st.get("expires"), JOIN_TTL):
            # код верный, а смена ключей так и не встала за час — откат, как
            # при отмене: штамп и .join-prev не остаются навсегда
            if _close_same(j, st, "stuck"):
                closed.append({**st, "event": "stuck"})
        elif st.get("state") == "linked" and _older(j, st.get("linked_at") or st.get("expires"), STALE_LINKED_S):
            # линк на постоянных ключах, а агент так и не доложил конец:
            # запись снимается, человеку — одно уведомление (событием вместе со снятием)
            if _close_same(j, st, None):
                closed.append({**st, "event": "stale"})
    return closed


def _close_same(j: "Join", st: Rec, why: str | None) -> bool:
    """Под замком: запись та же, что видел такт (id и состояние), — помечена
    «closing» с причиной why (None — снята вовсе, и администратору — «не
    доведено» событием). False — код ввели, отменили или итог агента пришёл,
    пока такт шёл."""
    slot = int(st["slot"])
    with _LOCK:
        cur = j.get(slot)
        if cur.get("id") != st.get("id") or cur.get("state") != st.get("state"):
            return False
        if why is None:
            with j.store.tx():
                j.save(slot, {})
                _say.stale(j, cur)
        else:
            cur.update(state="closing", why=why)
            j.save(slot, cur)
        return True
