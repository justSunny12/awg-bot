"""_answers.py — смена ключей линка: ответы шлюза, переключение сервера, фиксация по
hello новым ключом."""
from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.link._ports import Rec, log
from awgbot.agent.slots.rekey._state import notes as _notes
from awgbot.agent.slots.rekey.live import _REKEY_LOCK
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.rekey.ops import Rekey


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def ack_in(m: Rekey, slot_id: int, body: Rec) -> tuple[str, list[Notification]]:
    """link_ack: asked — шлюз спросил человека; ready — можно переключать
    (возвращает "go"); declined — снято, а если ВПС уже переключался
    (link_apply на шлюзе отказал) — сразу прежние ключи, не через 3 мин.
    (действие, уведомления)."""
    h = m.p.h
    admin = m.p.setup.admin_id
    with _REKEY_LOCK:
        st = m.state(slot_id)
        if not st or st.get("id") != str(body.get("id") or ""):
            return "", []
        state = str(body.get("state") or "")
        gw = h.gw_slot(slot_id)
        if state == "asked" and st.get("state") == "staged":
            st["state"] = "asked"
            m.save(slot_id, st)
            return "", []
        if state == "ready" and st.get("state") in ("staged", "asked"):
            return "go", []
        if state != "declined" or st.get("state") not in ("staged", "asked", "switched"):
            return "", []
        error = " ".join(str(body.get("error") or "").split())[:200]
        if st.get("state") == "switched":
            committed = bool(st.get("committed"))
            h.rekey_run(gw, "--rekey-revert" if committed else "--rekey-drop")
            m.save(slot_id, {"state": "declined", "at": m.clock.moment(), "error": error,
                             "auto": st.get("auto") or ""})
            if committed:
                m.restarted(slot_id)
            text = f"⚠️ {m.p.h.gw_link(gw)}: шлюз не поднял новые ключи линка" + (f": {_esc(error)}" if error else "")
            return "", _notes(st, [Notification(admin(), text + " — вернул прежние",
                                                kind=ev.evt_gateway_rekey_failed,
                                                variant="not_raised")])
        h.rekey_run(gw, "--rekey-drop")
        m.save(slot_id, {"state": "declined", "at": m.clock.moment(), "error": error,
                         "auto": st.get("auto") or ""})
        text = (f"🔑 {m.p.h.gw_link(gw)}: смену ключей линка отклонили на шлюзе" if not error else
                f"⚠️ {m.p.h.gw_link(gw)}: шлюз не принял новые ключи линка: {_esc(error)}")
        # отклонил человек на шлюзе (в чате его бота или командой) — решение; шлюз не принял ключи — сбой
        kind, variant = (ev.evt_gateway_rekey_failed, "refused") if error else (ev.evt_gateway_rekey_declined, "")
        return "", _notes(st, [Notification(admin(), text, kind=kind, variant=variant)])


def go(m: Rekey, slot_id: int) -> None:
    """link_go ушёл в сокет: дальше — переключение ВПС и срок 180 с."""
    with _REKEY_LOCK:
        st = m.state(slot_id)
        if st.get("state") not in ("staged", "asked"):
            return
        st.update(state="switched", go_at=m.clock.moment(), committed=False)
        m.save(slot_id, st)


def commit(m: Rekey, slot_id: int) -> tuple[bool, list[Notification]]:
    """Через секунды после link_go: живые конфиги → .prev, .next → живые,
    линк ВПС переподнят, политика слота заново. Не вышло — прежние ключи.
    (переключился ли, уведомления): переключился — сессию слота слушатель
    рвёт, чтобы шлюз пришёл новым hello."""
    h = m.p.h
    with _REKEY_LOCK:
        gw = h.gw_slot(slot_id)
        st = m.state(slot_id)
        if st.get("state") != "switched" or st.get("committed"):
            return False, []
        err = h.rekey_run(gw, "--rekey-commit")
        if err:
            h.rekey_run(gw, "--rekey-revert")        # .next прочь; скрипт уже вернул прежние, если подменял
            m.save(slot_id, {})
            m.cancel_queue(slot_id, str(st.get("id") or ""))
            m.restarted(slot_id)
            return False, _notes(st, [Notification(
                m.p.setup.admin_id(), f"⚠️ {m.p.h.gw_link(gw)}: новые ключи линка не поднялись — вернул прежние",
                kind=ev.evt_gateway_rekey_failed, variant="commit_failed")])
        st["committed"] = True
        m.save(slot_id, st)
        m.restarted(slot_id)
        return True, []


def hello(m: Rekey, slot_id: int, session_key: bytes | None = None) -> Rec:
    """Сессия слота открылась (hello подписан ключом session_key — тем, что
    слушатель вывел из /root/gw-<линк>.conf при приёме коннекта). Зовётся
    ПЕРВЫМ шагом hello, до любого слова сервера: шлюз закрепляет выбор по
    первому слову, и решение сервера к этому моменту обязано быть записано.
    {"notes", "hold": закрыть сессию молча (ВПС ещё не переключился, или
    hello подписан прежним ключом, или переход занят — шлюз придёт снова)}.
    Переход зафиксирован — состояние смены пусто (gateway_rekey)."""
    h = m.p.h
    none: Rec = {"notes": [], "hold": False}
    if m.state(slot_id).get("state") != "switched":
        return none                                   # быстрый путь: замок не нужен
    if not _REKEY_LOCK.acquire(timeout=5):
        return {**none, "hold": True}                 # commit или возврат идут — пусть шлюз придёт снова
    try:
        st = m.state(slot_id)
        if st.get("state") != "switched":
            return none
        if not st.get("committed"):
            return {**none, "hold": True}
        gw: Any = h.gw_slot(slot_id)
        if session_key is not None:
            try:
                current = m.p.host.channel_key(h.link_privkey(gw))
            except Exception:                         # noqa: BLE001
                current = None
            if current != session_key:
                # ключ сессии прочитан до подмены файла — это hello прежним ключом
                return {**none, "hold": True}
        h.rekey_run(gw, "--rekey-drop")
        m.save(slot_id, {})
    finally:
        _REKEY_LOCK.release()
    log.info("ключи линка: слот %s на новых ключах", slot_id)
    h.backup_event(gw.id, "rekey")                    # бэкап со старыми ключами больше не годится
    if st.get("auto") == "join" and m.p.nb.has("gwjoin_linked"):
        m.p.nb.gwjoin_linked(slot_id)                 # сопряжение: карантин снят, .join-prev прочь
        # итог — сообщением подключения («код верный» → «шлюз подключён»), не «ключи сменены»
        return {"notes": [], "hold": False}
    out = [Notification(m.p.setup.admin_id(), f"🔑 {m.p.h.gw_link(gw)}: ключи линка сменены",
                        kind=ev.evt_gateway_rekey_done)]
    return {"notes": _notes(st, out, done=True), "hold": False}


def done_in(slot_id: int, body: Rec) -> None:
    """link_done — подтверждение шлюза для журнала: фиксирует hello."""
    log.info("ключи линка: слот %s сообщил итог перехода: %s, ключи %s", slot_id,
             "ok" if body.get("ok") else "отказ", str(body.get("keys") or "")[:8])
