"""_terms.py — смена ключей линка: сроки по такту, возврат на старте, снятие перехода
другим путём, кому смену можно предложить."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.link._ports import log
from awgbot.agent.slots.rekey._state import notes as _notes
from awgbot.agent.slots.rekey.live import _REKEY_LOCK, ASK_HOURS, DECLINED_HOURS, SWITCH_SECONDS
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.rekey.ops import Rekey


def _age(m: Rekey, now: datetime, iso: str, default: float) -> float:
    try:
        return now.timestamp() - m.clock.parse(iso).timestamp()
    except (ValueError, TypeError):
        return default


def tick(m: Rekey) -> tuple[list[tuple[int, str]], list[Notification]]:
    """Такт живости: ([(слот, id) для link_cancel], уведомления).
    Сутки без решения — снято; 180 с после link_go без hello новым ключом —
    прежние ключи (шлюз прежние найдёт сам — поиск); отказ шлюза — строка
    карточки сутки."""
    h = m.p.h
    cancel: list[tuple[int, str]] = []
    out: list[Notification] = []
    now = m.clock.now()
    for gw in m.p.rows.gateways():
        with _REKEY_LOCK:
            st = m.state(gw.id)
            state = st.get("state")
            if state in ("staged", "asked", "declined"):
                if _age(m, now, st.get("at", ""), 0) <= (DECLINED_HOURS if state == "declined" else ASK_HOURS) * 3600:
                    continue
                m.save(gw.id, {})
                if state == "declined":
                    continue
                h.rekey_run(gw, "--rekey-drop")
                cancel.append((gw.id, str(st.get("id") or "")))
                m.cancel_queue(gw.id, str(st.get("id") or ""))   # нет сессии — уйдёт при подключении
                out += _notes(st, [Notification(
                    m.p.setup.admin_id(),
                    f"🔑 {h.gw_link(gw)}: смена ключей линка отменена — за сутки её не подтвердили",
                    kind=ev.evt_gateway_rekey_expired)])
            elif state == "switched" and _age(m, now, st.get("go_at", ""), SWITCH_SECONDS + 1) > SWITCH_SECONDS:
                h.rekey_run(gw, "--rekey-revert")
                m.save(gw.id, {})
                m.cancel_queue(gw.id, str(st.get("id") or ""))
                m.restarted(gw.id)
                out += _notes(st, [Notification(
                    m.p.setup.admin_id(),
                    f"⚠️ {h.gw_link(gw)}: новые ключи линка не поднялись за 3 мин — вернул прежние",
                    kind=ev.evt_gateway_rekey_failed, variant="timeout")])
    return cancel, out


def startup(m: Rekey) -> list[Notification]:
    """Старт бота посреди переключения: что стало со шлюзом, сервер знать не
    может — прежние ключи на место (шлюз найдёт их поиском). Один раз за
    процесс: зовут и старт слушателя, и первый такт живости — кто раньше."""
    h = m.p.h
    out: list[Notification] = []
    with _REKEY_LOCK:
        if m.boot_done:
            return out
        m.boot_done = True
        for gw in m.p.rows.gateways():
            st = m.state(gw.id)
            if st.get("state") == "switched":
                h.rekey_run(gw, "--rekey-revert")
                m.save(gw.id, {})
                m.cancel_queue(gw.id, str(st.get("id") or ""))
                m.restarted(gw.id)
                out += _notes(st, [Notification(
                    m.p.setup.admin_id(),
                    f"⚠️ {h.gw_link(gw)}: перезапуск бота посреди смены ключей линка — вернул прежние",
                    kind=ev.evt_gateway_rekey_failed, variant="restart")])
    return out


def slots(m: Rekey) -> list[tuple[int, str]]:
    """Шлюзы, которым смену ключей можно предложить каналом (агент не ниже
    3.3.0): [(слот, «имя (подпись)»)] — для «🔧 Сервис → 🔑 Ключи линка»."""
    return [(gw.id, m.p.h.gw_display(gw)) for gw in m.p.rows.gateways()
            if gw.device_id and not m.p.nb.gwlink_agent_outdated(gw.id)]


def abort(m: Rekey, gw: Any) -> None:
    """Ключи линка слота меняются другим путём (замена устройства, файл):
    переход, если шёл, снимается вместе с .next/.prev — иначе возврат по
    сроку поставил бы прежние ключи поверх нового устройства."""
    with _REKEY_LOCK:
        st = m.state(gw.id)
        if not st:
            return
        m.p.h.rekey_run(gw, "--rekey-drop")
        m.save(gw.id, {})
    log.info("ключи линка: слот %s — переход снят заменой ключей", gw.id)
