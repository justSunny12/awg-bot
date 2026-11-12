"""_cmd.py — команда набора обновлений на агенте шлюза: состояние, приём, ход,
ответ серверу (`upd_ack`), строки панели и итог после перезапуска.

Сервер называет только тег; всё остальное агент проверяет сам (`_plan`).
Неудача проверки — refused, сети или скачивания — failed, обновлённый агент
не вышел на связь (метка отката сторожа) — rolled_back.

Команда и её ход лежат в базе агента (`gw_upd`) и переживают перезапуск:
новый процесс по первому слову сервера доводит её — `done`, следующая
ступень той же команды или `rolled_back`. Тот же процесс (сессия
переподключилась, пока апдейтер скачивает и собирает) ничего не решает,
пока апдейтер жив; умер, не доведя, или 20 минут — `failed`. Ответ, не ушедший по каналу, ждёт
следующей сессии (`gw_upd_ack`). Прежние код и окружение при `hold`
держатся до `upd_commit` / `upd_revert` (awg-bot.sh).
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw._kit import Rec

if TYPE_CHECKING:
    from awgbot.agent.gw.upd.ops import Upd

GW_UPD_KEY: Final = "gw_upd"
GW_UPD_ACK_KEY: Final = "gw_upd_ack"
BUSY_WAIT_S: Final = 600             # занят (смена ключей в переходе) — ждать факта не дольше
ACTIVE: Final = ("checking", "accepted", "applying", "reverting")
SPAWN_GRACE_S: Final = 90            # апдейтер успевает взять замок установки и записать pid
APPLY_MAX_S: Final = 20 * 60         # ступень (с ядром) или понижение дольше — не удались
FAILED: Final = ("failed", "rolled_back", "refused")

_ID_RE: Final = re.compile(r"[0-9a-f]{8}\Z")
TAG_RE: Final = re.compile(r"v?\d+\.\d+\.\d+(\.\d+)?\Z")


def v(ver: Any) -> str:
    ver = str(ver or "")
    return ver if not ver or ver.startswith("v") else f"v{ver}"


def _age(u: "Upd", iso: str) -> float:
    try:
        return u.clock.now().timestamp() - u.clock.parse(iso).timestamp()
    except ValueError:
        return float(APPLY_MAX_S)


# ── состояние ────────────────────────────────────────────────────────────────

def upd_cmd(u: "Upd") -> Rec:
    data = u.p.db().get_state_json(GW_UPD_KEY, {})
    return data if isinstance(data, dict) else {}


def upd_save(u: "Upd", cmd: Rec) -> None:
    u.p.db().set_state(GW_UPD_KEY, json.dumps(cmd, ensure_ascii=False) if cmd else "")


def upd_ack_pending(u: "Upd") -> Rec:
    data = u.p.db().get_state_json(GW_UPD_ACK_KEY, {})
    return data if isinstance(data, dict) else {}


def upd_ack_clear(u: "Upd") -> None:
    u.p.db().set_state(GW_UPD_ACK_KEY, "")


def upd_state(u: "Upd", state: str, *, error: str = "", **extra: Any) -> Rec:
    """Записать итог шага и ответ серверу (уйдёт первой же сессией)."""
    cmd = upd_cmd(u)
    cmd.update(extra, state=state, error=" ".join(str(error or "").split())[:300], at=u.clock.moment())
    upd_save(u, cmd)
    ack = {"id": cmd.get("id", ""), "state": state, "step": cmd.get("step") or "",
           "version": u.p.host.installed(), "error": cmd["error"]}
    u.p.db().set_state(GW_UPD_ACK_KEY, json.dumps(ack, ensure_ascii=False))
    return ack


# ── приём команды ────────────────────────────────────────────────────────────

def upd_in(u: "Upd", msg: Rec) -> str:
    """`upd` с сервера: «new» — принята к проверке; «same» — та же команда
    (сервер повторил после переподключения: ответ — текущий); «busy» —
    идёт другая команда (ответ refused записан); «bad» — мусор."""
    rid = str(msg.get("id") or "")
    target = str(msg.get("target") or "")
    if not _ID_RE.match(rid) or not TAG_RE.match(target):
        return "bad"
    cur = upd_cmd(u)
    if cur.get("id") == rid:
        return "same"
    if cur.get("state") in ACTIVE:
        # своя команда идёт дальше; новой — отказ
        ack = {"id": rid, "state": "refused", "step": "", "version": u.p.host.installed(),
               "error": f"занят: идёт обновление до {v(cur.get('target'))}"}
        u.p.db().set_state(GW_UPD_ACK_KEY, json.dumps(ack, ensure_ascii=False))
        return "busy"
    try:
        tries = min(max(int(msg.get("tries") or 0), 0), 9)       # прошлых неудач догона — для слов о повторе
    except (TypeError, ValueError):
        tries = 0
    upd_save(u, {"id": rid, "target": v(target), "digest": str(msg.get("digest") or "")[:80],
                 "why": str(msg.get("why") or "fleet")[:16], "hold": bool(msg.get("hold")), "tries": tries,
                 "prev": v(u.p.host.installed()), "step": "", "state": "checking",
                 "error": "", "at": u.clock.moment()})
    upd_ack_clear(u)
    return "new"


def upd_current_ack(u: "Upd") -> Rec:
    """Ответ на повтор той же команды: отложенный или по текущему состоянию."""
    pending = upd_ack_pending(u)
    if pending:
        return pending
    cmd = upd_cmd(u)
    state = cmd.get("state") or ""
    state = "accepted" if state in ("checking", "applying") else state
    return {"id": cmd.get("id", ""), "state": state, "step": cmd.get("step") or "",
            "version": u.p.host.installed(), "error": cmd.get("error") or ""}


def upd_busy(u: "Upd") -> str:
    """Чем агент занят так, что обновляться сейчас нельзя, или пусто."""
    try:
        st = u.p.svc.rekey_state()
    except Exception:                                 # noqa: BLE001
        st = {}
    if st.get("state") in ("ready", "switched", "back"):
        return "идёт смена ключей линка"
    return ""


def upd_apply(u: "Upd", step: Any) -> None:
    """Скачать и поставить ступень (апдейтер вне cgroup); отказ — отказ установки.
    Понижение при откате набора — без удержания, состояние «reverting»."""
    cmd = upd_cmd(u)
    reverting = cmd.get("state") == "reverting"
    if not reverting:
        cmd.update(state="applying", step=step.tag)
    cmd.update(proc=u.p.host.proc(), applied_at=u.clock.moment())
    upd_save(u, cmd)
    hold = str(cmd.get("id") or "1") if cmd.get("hold") and not reverting else ""
    u.p.svc.apply_update(step, hold=hold)


# ── новый процесс: довести команду ───────────────────────────────────────────

def upd_resume(u: "Upd") -> str:
    """Первое слово сервера в новом процессе: что с командой. «done» /
    «rolled_back» / «reverted» / «revert_failed» — ответ записан; «next» —
    следующая ступень той же команды (проверки заново); «check» — проверки
    не закончены; пусто — делать нечего."""
    h = u.p.host
    cmd = upd_cmd(u)
    state = cmd.get("state") or ""
    if state in ("applying", "reverting") and cmd.get("proc") == h.proc():
        # тот же процесс — апдейтер ещё не перезапустил агента
        age = _age(u, str(cmd.get("applied_at") or ""))
        if age < APPLY_MAX_S and (h.install_busy() or age < SPAWN_GRACE_S):
            return ""
        if state == "applying":
            upd_state(u, "failed", error="обновление не применилось — агент на прежней версии")
            return "failed"
        if cmd.get("revert_local"):
            upd_state(u, "revert_failed", error="прежняя версия не вернулась")
            return "revert_failed"
    rolled = h.pop_rolled_mark()
    inst = h.parse_version(h.installed())
    if state == "applying":
        step = h.parse_version(str(cmd.get("step") or ""))
        if inst is not None and inst == step and not rolled:
            if step == h.parse_version(str(cmd.get("target") or "")):
                upd_state(u, "done")
                return "done"
            cmd["state"] = "checking"
            upd_save(u, cmd)
            return "next"
        upd_state(u, "rolled_back", error=h.agent_silent() if rolled else "обновление не применилось")
        return "rolled_back"
    if state == "reverting":
        to = h.parse_version(str(cmd.get("revert_to") or ""))
        if inst is not None and inst == to:
            upd_state(u, "reverted")
            return "reverted"
        if cmd.get("revert_local"):
            upd_state(u, "revert_failed", error="прежняя версия не вернулась")
            return "revert_failed"
        return "check"                                # понижение с GitHub не закончено
    if state in ("checking", "accepted"):
        return "check"
    return ""


# ── строки панели и итог после перезапуска ───────────────────────────────────

def upd_panel(u: "Upd") -> Rec:
    """Для панели: {"state": "updating"|"failed", "target", "prev", "error"} или пусто."""
    cmd = upd_cmd(u)
    state = cmd.get("state") or ""
    if state in ("checking", "accepted", "applying"):
        return {"state": "updating", "target": cmd.get("target") or ""}
    if state in FAILED:
        return {"state": "failed", "target": cmd.get("target") or "", "prev": cmd.get("prev") or "",
                "error": cmd.get("error") or "", "how": state,
                "why": str(cmd.get("why") or ""), "tries": int(cmd.get("tries") or 0)}
    return {}


def update_applied_note(u: "Upd", pending: str, ok: bool) -> Any:
    """Итог своего обновления после перезапуска: по команде сервера — одна строка
    без звука на цели, промежуточная ступень и неудача — молча (неудачу скажет
    upd_resume); иначе — обычный итог."""
    cmd = upd_cmd(u)
    if cmd.get("state") not in ("applying", "reverting"):
        return u.p.host.default_note()
    if ok and cmd.get("state") == "applying" and v(pending) == v(cmd.get("target")):
        return u.p.host.updated_note(pending)
    return None
