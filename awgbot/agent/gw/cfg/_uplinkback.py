"""_uplinkback.py — откат транзакции аплинка, восстановление после перезапуска, аварийное правило
на тике, его события и слова итогов документа.

Откат — одним вызовом core под его замком: прежний конфиг (если скрипт успел
поставить новый) и прежние строки юнита из журнала. Журнал есть, а транзакции
нет (агент перезапустился посреди) — тот же откат на ближайшем тике. Журнал
стирается, только когда откат исполнен или отказал по существу: core занят или
недоступен — журнал остаётся, откат повторяет такт.
"""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Final

from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.cfg import _decide
from awgbot.proto import events as ev
from awgbot.render.gateway import doc as _doc_words

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

EMERGENCY_RETRY_SECONDS: Final = 600   # аварийная попытка не удалась — следующая не раньше


class Busy(Exception):
    """Замок агента или обвязки занят — транзакция не начиналась."""


def back_state(back: str) -> str:
    """Исход отката → состояние итога транзакции: отложенный откат — тоже «прежний не
    вернулся» (пока): причина в `back_why` говорит, что его повторит такт."""
    return "reverted" if back == "ok" else "revert_failed"


def reason(out: str) -> str:
    """Причина отказа из вывода скрипта: последняя строка «ОШИБКА…», иначе
    последняя строка, кроме итога «uplink: …»."""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        if ln.startswith("ОШИБКА"):
            return ln
    rest = [ln for ln in lines if not ln.startswith("uplink: ")]
    return rest[-1] if rest else "скрипт отказал"


def back(c: "Cfg", iface: str, txn: str) -> str:
    """Откат одним вызовом core под его замком: прежний конфиг (если скрипт
    успел поставить новый) и прежние строки юнита из журнала. Исход: `ok` —
    прежнее на месте, файлы транзакции прочь; `failed` — отказ по существу
    (причина — в `back_why`), файлы прочь: повтор ничего не даст;
    `later` — core занят или недоступен: журнал остаётся, откат повторит такт."""
    from awgbot.agent.gw.cfg._uplinktxn import tidy
    up = c.uplink
    up.back_why = ""
    unit_before = c.p.host.read_dict(txn).get("unit")
    legacy = bool(unit_before) and not isinstance(unit_before, dict)   # журнал прежнего выпуска: текст юнита
    how, out = c.p.guard.uplink_end(iface, commit=False,
                                    restore=unit_before if isinstance(unit_before, dict) else None)
    if how == "later":
        up.back_why = f"откат отложен: {out}"
        mark_pending(c, txn)
        log.warning("gateway: откат конфига аплинка отложен: %s", out)
        return how
    if how != "ok":
        # настоящая причина — в итог для человека, а не только в журнал
        up.back_why = reason(out)
        log.warning("gateway: прежний конфиг аплинка не вернулся: %s", reason(out))
    elif legacy:
        # конфиг вернулся, а строки юнита (ключи признания) — нет: текстом юнит не откатывается
        how = "failed"
        up.back_why = "обвязка не переписана (журнал прежнего выпуска: строки юнита не возвращены)"
        log.warning("gateway: строки юнита обвязки по журналу прежнего выпуска не возвращены")
    tidy(c)
    return how


def mark_pending(c: "Cfg", txn: str) -> None:
    """Отметка в журнале: откат уже пробовали при живом агенте — такт скажет «отложенный
    откат», а не «прервал перезапуск»."""
    data = c.p.host.read_dict(txn)
    if not data or data.get("pending"):
        return
    data["pending"] = True
    try:
        c.p.svc.write_private(txn, json.dumps(data, ensure_ascii=False))
    except OSError as e:
        log.warning("gateway: отметка отложенного отката не записана: %s", e)


def probe(c: "Cfg", iface: str) -> bool:
    from awgbot.agent.gw.cfg._uplinktxn import UPLINK_FRESH_SECONDS, UPLINK_PROBE_SECONDS
    deadline = time.monotonic() + UPLINK_PROBE_SECONDS
    while time.monotonic() < deadline:
        state, age = c.p.guard.handshake_state(iface)
        if state == "ok" and age is not None and age <= UPLINK_FRESH_SECONDS:
            return True
        time.sleep(3)
    return False


# ── тик: восстановление и аварийное правило ──────────────────────────────────

Recovered = tuple[bool, bool]                 # (прежний на месте, откат был отложенным)


def recovered_locked(c: "Cfg") -> Recovered | None:
    """Под замками: журнал есть — транзакция прервана перезапуском; прежний
    конфиг и прежний юнит назад. Исход отката или None — журнала нет."""
    nxt, txn = c.p.svc.uplink_paths()
    if not c.p.host.exists(txn):
        return None
    journal = c.p.host.read_dict(txn)
    iface = str(journal.get("iface") or "")
    pending = bool(journal.get("pending"))
    got = c.uplink.back(iface or c.p.svc.uplink_if(), txn)
    if got == "later":
        raise Busy(c.uplink.back_why or "служба хоста занята")   # журнал цел — следующим тактом
    ok = got == "ok"
    log.warning("gateway: %s — прежний %s", "отложенный откат конфига аплинка" if pending
                else "применение конфига аплинка прервано перезапуском", "на месте" if ok else "не вернулся")
    return ok, pending


def recovered(c: "Cfg") -> Recovered | None:
    """Журнал транзакции есть, а замки свободны — агент перезапустился
    посреди: откат. Вопрос (если был) остаётся — человек ответит снова.
    Замки заняты — не сейчас (транзакция идёт или обвязка занята): None, как
    и без журнала."""
    from awgbot.agent.gw.cfg._uplinktxn import locks
    nxt, txn = c.p.svc.uplink_paths()
    if not c.p.host.exists(txn):
        return None
    try:
        with locks(c, 0):
            return recovered_locked(c)
    except (Busy, c.p.guard.error) as e:
        log.info("gateway: откат прерванного применения аплинка отложен: %s", e)
        return None


def recovered_note(got: Recovered | None) -> str:
    """Исход отката словами — строкой итога документа; пусто — отката не было."""
    if got is None:
        return ""
    ok, pending = got
    case = "deferred" if pending else "interrupted"
    return _doc_words.ROLLED_BACK[case] if ok else _doc_words.ROLLBACK_FAILED[case]


def recover_locked(c: "Cfg") -> str:
    """`recovered_locked` словами: текст строки итога или пусто."""
    return recovered_note(recovered_locked(c))


def recover(c: "Cfg") -> str:
    """`recovered` словами: текст строки итога документа или пусто."""
    return recovered_note(recovered(c))


def _say_recovered(c: "Cfg", got: Recovered | None) -> None:
    """Исход отката вне документа — событием: прежний на месте или нет, откат прерванный
    перезапуском или отложенный."""
    if got is None:
        return
    ok, pending = got
    if ok and pending:
        c.events.emit(ev.evt_gateway_uplink_rolled_back, "deferred")
    elif ok:
        c.events.emit(ev.evt_gateway_uplink_rolled_back, "interrupted")
    elif pending:
        c.events.emit(ev.evt_gateway_uplink_rollback_failed, "deferred")
    else:
        c.events.emit(ev.evt_gateway_uplink_rollback_failed, "interrupted")


def _say_failed(c: "Cfg", res: Rec) -> None:
    """Аварийная попытка не удалась — событием: скрипт не принял, не поднялся (прежний на
    месте) или прежний не вернулся."""
    state = res.get("state")
    if state == "reverted":
        c.events.emit(ev.evt_gateway_uplink_apply_failed, "reverted")
    elif state == "revert_failed":
        c.events.emit(ev.evt_gateway_uplink_apply_failed, "revert_failed",
                      {"back_why": str(res.get("back_why") or ""), "reason": str(res.get("error") or "")})
    else:
        c.events.emit(ev.evt_gateway_uplink_apply_failed, "refused", {"reason": str(res.get("error") or "")})


def unit_mark(c: "Cfg") -> None:
    """Строка AWG_GW_UNIT_RUN=1 в юните обвязки — по ней прогон юнита после
    замка сверяет свои строки с диском. Юнит старого образца получает её
    сразу, не дожидаясь первого полного прогона после обновления агента."""
    from awgbot.agent.gw.cfg._uplinktxn import busy_if_locked, locks
    g = c.p.guard
    text = g.unit_text()
    if not text or "AWG_GW_UNIT_RUN=" in text:
        return
    try:
        with locks(c, 0):
            try:
                g.unit_set_env({"AWG_GW_UNIT_RUN": "1"})
            except g.error as e:
                busy_if_locked(e)
                raise
    except (Busy, OSError, g.error) as e:
        log.info("gateway: метка прогона юнита не поставлена: %s", e)


def tick(c: "Cfg") -> Rec:
    """Такт агента: восстановление прерванной транзакции, замер аплинка и
    аварийное правило для висящего вопроса. {"answer": ответ серверу или
    None}; человеку — события итогов (откат, аварийное применение и его отказ)."""
    up = c.uplink
    unit_mark(c)
    _say_recovered(c, up.recovered())
    dead = up.observe()
    wait = _decide.wait(c).get("uplink")
    value = _decide.pending(c).get("uplink")
    if not dead or not wait or not value or not value.get("conf"):
        return {"answer": None}
    last = up.emergency_at
    if last is not None and time.monotonic() - last < EMERGENCY_RETRY_SECONDS:
        return {"answer": None}
    if _decide.keep(c).get("uplink") == wait.get("server"):
        return {"answer": None}                        # человек отказался — аварийно не ставим
    same = up.same_device(value)
    res = c.p.svc.uplink_apply(value, flock_wait=0)   # тик монитора не ждёт замков
    if res.get("state") == "busy":
        return {"answer": None}                        # заняты — попробуем следующим тактом
    up.emergency_at = time.monotonic()
    if not res["ok"]:
        _say_failed(c, res)
        return {"answer": None}                        # вопрос висит, попытка повторится
    _decide.release(c, "uplink")
    keep = _decide.keep(c)
    if keep.pop("uplink", None) is not None:
        c.p.svc.cfg_json_set(_decide.GWCFG_KEEP_KEY, keep)
    c.events.emit(ev.evt_gateway_uplink_emergency_applied, "", {"same_device": bool(same)})
    answer = {"ok": True, "section": "uplink", "accepted": True, "note": {"state": "ok"},
              "gen": int(wait.get("gen") or 0), "hash": str(wait.get("hash") or ""), "print": wait.get("server", "")}
    return {"answer": answer}


# ── тексты итогов ────────────────────────────────────────────────────────────

def emergency_note(same_device: bool) -> str:
    return _doc_words.emergency(same_device)


def fail_note(res: Rec) -> str:
    state = res.get("state")
    if state == "reverted":
        return _doc_words.UPLINK_REVERTED
    if state == "revert_failed":
        return _doc_words.uplink_revert_failed(res.get("back_why"), res.get("error"))
    return _doc_words.uplink_refused(res.get("error"))
