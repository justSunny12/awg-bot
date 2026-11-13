"""_state.py — смена ключей линка: запись слота, очередь отзыва, окружение и режимы
скрипта линка, события перехода, отметка копии по событию."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import _awaited
from awgbot.agent.slots.link._ports import Rec, log
from awgbot.agent.slots.token.ops import BOT_OFF_KEY

if TYPE_CHECKING:
    from awgbot.agent.slots.rekey.ops import Rekey

REKEY_KEY = "gwlink_rekey"
REKEY_CANCEL_KEY = "gwlink_rekey_cancel"


def state(m: Rekey, slot_id: int) -> Rec:
    raw = m.store.get(m.slot_key(REKEY_KEY, slot_id)) or ""
    try:
        data = json.loads(raw) if raw.startswith("{") else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def save(m: Rekey, slot_id: int, st: Rec) -> None:
    """Запись перехода; выход из «шлюз спросил человека» (ответили, сроки, возврат, снятие
    перехода другим путём) снимает ждущее событие о ключах у шлюза без бота той же записью."""
    raw = json.dumps(st, ensure_ascii=False) if st else ""
    if st.get("state") == "asked" or m.state(slot_id).get("state") != "asked":
        m.store.put(m.slot_key(REKEY_KEY, slot_id), raw)
        return
    with m.store.tx():
        m.store.put(m.slot_key(REKEY_KEY, slot_id), raw)
        _awaited.withdraw(m.events, _awaited.answer_thread(slot_id, "link"))


def asked(m: Rekey, slot_id: int, st: Rec, gw: Any) -> None:
    """Шлюз спросил человека о новых ключах: запись перехода и — шлюзу без бота — событие с
    отпечатком ключей, одной записью. Переход «спросил» бывает раз на смену (из «отправлено»):
    повтор ответа шлюза его не повторяет. Смена без вопроса (auto) человека не ждёт."""
    st["state"] = "asked"
    with m.store.tx():
        save(m, slot_id, st)
        if st.get("auto") or not no_bot(m, slot_id):
            return
        _awaited.say_answer(m.events, "link", {"id": int(gw.id), "name": str(m.p.h.gw_display(gw))},
                            str(st.get("fp") or ""))


def no_bot(m: Rekey, slot_id: int) -> bool:
    """У шлюза слота своего бота нет — по тому же правилу, что у карточки слота."""
    off = (m.store.get(m.slot_key(BOT_OFF_KEY, slot_id)) or "") == "1"
    return _awaited.no_bot(off, m.p.nb.gwlink_agent_caps(slot_id), m.p.nb.gwlink_snapshot(slot_id))


def active(m: Rekey, slot_id: int) -> bool:
    return m.state(slot_id).get("state") in ("staged", "asked", "switched")


def cancel_queue(m: Rekey, slot_id: int, rid: str) -> None:
    """link_cancel — в очередь на ближайшую сессию: сервер вернул прежние
    (срок, отказ commit, старт, сутки без решения), а шлюз, у которого
    link_go потерялся, иначе сутки держал бы «согласие дано»."""
    if rid:
        m.store.put(m.slot_key(REKEY_CANCEL_KEY, slot_id), rid)


def cancel_peek(m: Rekey, slot_id: int) -> str:
    """id отзыва, ждущий доставки, или пусто (очередь не трогается)."""
    return m.store.get(m.slot_key(REKEY_CANCEL_KEY, slot_id)) or ""


def cancel_take(m: Rekey, slot_id: int) -> str:
    """id отзыва из очереди — и снять его (для разовых проверок; доставка
    идёт через peek/done, чтобы неушедший отзыв не выпадал)."""
    rid = m.cancel_peek(slot_id)
    m.cancel_done(slot_id, rid)
    return rid


def cancel_done(m: Rekey, slot_id: int, rid: str) -> None:
    """Отзыв ушёл в сокет — снять из очереди, если там всё ещё он (новая
    стадия могла стереть или заменить)."""
    key = m.slot_key(REKEY_CANCEL_KEY, slot_id)
    if rid and (m.store.get(key) or "") == rid:
        m.store.put(key, "")


def restarted(m: Rekey, slot_id: int) -> None:
    """Линк ВПС переподнят (коммит, возврат): маршруты через интерфейс
    ушли вместе с ним — политику слота заново сразу, не тактом живости."""
    try:
        m.p.h.ensure_gateway_policy()
    except Exception as e:                            # noqa: BLE001
        log.warning("ключи линка: политика слота %s не доведена: %s", slot_id, e)


def env(m: Rekey, gw: Any, i1: str = "") -> Rec:
    out = {**m.p.h.slot_env(gw), **m.p.h.lan_env(gw), "LINK_KEEPALIVE": m.p.setup.keepalive()}
    if i1:
        out["LINK_I1"] = i1                           # только --rekey-stage его пишет, и только шлюзу
    return out


def run(m: Rekey, gw: Any, mode: str, i1: str = "") -> Optional[str]:
    """Режим скрипта линка; отказ — причина словами, успех — None."""
    try:
        m.p.h.run_link_script(mode, m.env(gw, i1))
        return None
    except ServiceError as e:
        log.warning("ключи линка: слот %s, %s: %s", gw.id, mode, e)
        return str(e)


def said(m: Rekey, st: Rec, gw: Any, *, reason: str = "", done: bool = False) -> tuple[Rec, bool] | None:
    """Поля события перехода о слоте `gw` и «без звука»: смена без вопроса (auto) — итог
    без звука (`done`), отказы молча (о них скажет строка карточки после трёх) — `None`."""
    auto = bool(st.get("auto"))
    if auto and not done:
        return None
    fields: Rec = {"slot": {"id": int(gw.id), "name": str(m.p.h.gw_display(gw))}}
    if reason:
        fields["reason"] = reason
    return fields, auto


def backup_event(m: Rekey, slot_id: int, kind: str) -> None:
    """Отметка «нужна свежая копия» (services/backups); отказ отметки
    событие не ломает."""
    if not m.p.nb.has("backup_event_mark"):
        return
    try:
        m.p.nb.backup_event_mark(kind, slot_id)
    except Exception as e:                            # noqa: BLE001
        log.warning("бэкап по событию %s не отмечен: %s", kind, e)
