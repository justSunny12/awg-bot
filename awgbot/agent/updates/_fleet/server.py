"""server.py — шаг сервера AWG над собой в ходе набора: ступень с удержанием прежнего, фиксация, откат набора.

Шаг отмечается в ходе до того, как ушёл установщик (вид, ожидаемая версия, процесс, момент): иначе такт, пришедший,
пока установщик ещё собирает ядро (минуты, сторожа ещё нет), запустил бы второй. Ждём факта: тот же процесс — пока
установка идёт (`update.state().busy`) или идут первые `SPAWN_GRACE_S` после запуска; новый процесс — пока сторож
обновления взведён. Факт — установленная версия: ожидаемая — шаг сделан; другая — шаг не удался (ступень — откат набора,
откат — сервер не вернулся). Пока установщик держит замок, срок не судится: он конечен сам, а откат шлюзов при живом
установщике разорвал бы парк. Срок `STEP_MAX_S` — для занятости, которую не прочесть; сторож, пролежавший дольше своего
окна и `STEP_MAX_S`, — брошенный: судит версия.

Ступень начинается, только когда установщик свободен и заданий службы хоста нет (`update.state`, одно чтение такта):
иначе шаг не отмечается и архив не качается, ход ждёт; опрашивает такт набора по своему расписанию, а к концу срока
приходит сам (`tick._deadline`). Момент первого «занято» (`busy_at`) пишется в запись хода (переживает перезапуск) и
живёт до принятой ступени (у шага шлюза — до его команды): «свободно» между ними его не снимает, снимают только принятая ступень (и «исход не узнан»)
и откат набора. Через `BUSY_WAIT_S` от него — откат набора (`server_apply_failed` с кодом причины опроса, на котором
срок вышел: `busy`, или `host`, когда занятость не прочиталась). Отказ `apply` «не начато, временно»
(`kernel.host.later`: занято — гонка с проверкой) возвращает в то же ожидание с прежним первым «занято» и тем же
сроком (его судит и сам отказ: такт, видящий службу свободной, срока не судит); «исход не
узнан» (`kernel.host.unsure`) — только у самой установки `update.apply` — ничего не снимает: отметка шага остаётся,
судит факт, как после принятой ступени; отказ чтения перед ней (поколение при идущем переезде) — «не начато», как
«занято»; прочие
отказы — откат набора с кодом отказа. Ступень, признанную невставшей по факту, ход рассудил сам: отметку ожидания
итога снимает он (`_self.apply.judged`), второго слова на старте нет. Ступень, признанная невставшей в уже идущем
откате, его не держит и причины не меняет: откат идёт дальше тем же тактом, «на ком упало» и причина — те, с которых
он начался (в них настоящая причина; сервер и так на прежнем), о ступени — строка журнала службы. Так же — отказ
`apply` (любой, кроме «исход не узнан»), пришедший, когда откат уже начат слушателем: ступень не начата при любом
состоянии хода, отметка и шаг снимаются, откат идёт тем же тактом, а не ждёт срока отметки. Ступень (или откат
сервера), не состоявшаяся в том же процессе, перезапуска не было: запись ожидания переподключений снимается — откат
не ждёт шлюз, ушедший со связи за время ступени (он получит откат по приветствию, вне хода); новый процесс запись
не трогает.

Откат сервера в ходе: отказ `revert_ready` любого класса — не ответ («не узнал» — не «откатывать некуда»): шаг не
отмечается, повтор — следующим тактом; «некуда» (`server_no_prev`) — только ответ `False`. Отказ `revert` «не начато»
(временно или окончательно) — тоже повтор следующим тактом; «исход не узнан» — ждать факта, как у ступени. Повторы
запуска — не дольше `STEP_MAX_S` от первой попытки (`revert_at` в записи хода), затем `server_not_back`; принятый откат
и «исход не узнан» судятся своим сроком от принятия (отметка шага). Сервер не вернулся — откат на этом кончается: сервер возвращается раньше шлюзов, все они ещё на выпуске
хода под удержанием, и вернуть их — разорвать парк; «🔁 Повторить» его дофиксирует. Фиксация записана вместе с итогом хода — пометка
`commit_at`, снимает её принятие службой хоста: такт повторяет её до принятия (`commit_due` в такте вне хода, под его
замком и по его записи), не дольше `STEP_MAX_S` (затем строка журнала; удержанное снимет фиксация следующего хода — она
уходит серверу и из хода без его шага).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import rollback
from awgbot.agent.updates._fleet.common import SPAWN_GRACE_S, STEP_MAX_S, Out, Rec, now_iso, since, started, why_rec
from awgbot.agent.updates._fleet.plan import Rows
from awgbot.agent.updates._fleet.state import read, run, run_set
from awgbot.agent.updates._self import apply as own
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import BUSY_WAIT_S, ReleaseRef, Reason
from awgbot.agent.updates.store import DONE, ROLLBACK_FAILED, ROLLING_BACK, RUNNING
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.updates")

_LATE_REFUSAL = "набор: ступень сервера не применилась — откат хода уже идёт, причина прежняя"


def settled(c: Ctx) -> bool:
    """Сервер не посреди своего шага: сторож не взведён и отметки шага нет."""
    return not c.host.guard_armed() and not run(c).get("server")


def mark(c: Ctx, r: Rec, kind: str, want: str) -> None:
    r["server"] = {"kind": kind, "want": str(want or ""), "proc": c.mem.proc, "at": now_iso(c)}


def _no_restart(r: Rec) -> None:
    """Шаг сервера прошёл без перезапуска процесса: шлюзы, бывшие на связи, никуда не переподключаются — ждать
    некого (установщик до остановки служб работающих частей и интерфейсов не трогает)."""
    r["expect"], r["expect_at"] = [], ""


def drop_step(r: Rec) -> None:
    """Последняя ступень сервера — прочь из шагов хода: на сервере её нет."""
    steps = r.get("steps") or []
    mine = [i for i, s in enumerate(steps) if s[0] == "main"]
    if mine:
        steps.pop(mine[-1])
    r["undo"] = len(steps)


def _unstep(r: Rec) -> None:
    """Ступень сервера не встала: отметка шага и сам шаг прочь — на сервере откатывать нечего."""
    r.pop("server", None)
    drop_step(r)


APPLY_OP: Final = "update.apply"                          # операция службы хоста, отдающая архив установщику


def _apply_marked(r: Rec) -> bool:
    return isinstance(r.get("server"), dict) and r["server"].get("kind") == "apply"


def _late_refusal(c: Ctx, r: Rec, rows: Rows) -> Out:
    """Отказ `apply` пришёл, когда откат уже начат (слушатель, пока такт звал службу хоста): ступень не начата —
    отметка и шаг прочь, откат идёт тем же тактом; «на ком упало» и причина — те, с которых он начался."""
    _unstep(r)
    _no_restart(r)
    run_set(c, r)
    log.warning(_LATE_REFUSAL)
    return rollback.backward(c, r, Out(), rows)


def _guarded(c: Ctx, got: Rec) -> bool:
    """Сторож обновления взведён и ещё в силе: файл, переживший своё окно и `STEP_MAX_S`, снимать уже некому."""
    if not c.host.guard_armed():
        return False
    begun = str(got.get("at") or "") or c.clock.moment(started(c))
    return since(c, begun) < own.guard_minutes(c, {}) * 60 + STEP_MAX_S


def wait(c: Ctx, r: Rec, out: Out) -> bool:
    """`True` — сервер посреди шага (ждём факта) или шаг только что признан неудавшимся (`out` несёт откат); в уже
    идущем откате невставшая ступень — `False`: откат идёт дальше тем же тактом."""
    got = r.get("server") or {}
    if _guarded(c, got):
        return True
    if not got:
        return False
    age = since(c, str(got.get("at") or ""))
    same = got.get("proc") == c.mem.proc
    seen = read(c)
    if seen is not None and seen.busy:
        return True                                       # установщик жив: чем кончит — скажет версия
    if age < STEP_MAX_S and (seen is None or (same and age < SPAWN_GRACE_S)):
        return True
    want = parse_version(str(got.get("want") or ""))
    ok = want is not None and cache.installed() == want
    r.pop("server", None)
    if same or (ok and got.get("kind") == "apply"):
        _no_restart(r)                                    # перезапуска не было — или новый процесс ждёт шлюзы сам (`off`)
    run_set(c, r)
    if ok:
        return False
    if got.get("kind") == "apply":
        own.judged(c)                                     # итог ступени — откат хода, а не слово старта
        _unstep(r)
        if r.get("state") == ROLLING_BACK:                # откат уже шёл: сервер на прежнем — шаги шлюзов дальше
            run_set(c, r)
            log.warning(_LATE_REFUSAL)
            return False
        why = Reason(why="server_step_late") if age >= STEP_MAX_S else Reason(why="server_step_not_applied")
        out.merge(rollback.begin(c, r, Out(), "main", why))
        return True
    else:
        out.merge(_revert_failed_run(c, r, Reason(why="server_not_back")))
    return True


def held(c: Ctx, r: Rec, out: Out, why: str | None) -> bool:
    """Перед шагом хоста (команда шлюзу, ступень сервера): `why` — чем занято по чтению такта (`state.occupied`). `True` — занято (ход ждёт,
    ничего не отмечено и не качалось) или ждали `BUSY_WAIT_S` от первого «занято» (`out` несёт откат); `False` —
    свободно, шаг можно отмечать: срок при этом не снимается (снимают команда шлюзу, принятая ступень и откат). Замок — у
    вызывающего."""
    if why is None:
        return False
    first = str(r.get("busy_at") or "")
    if not first:
        r["busy_at"] = first = now_iso(c)
        run_set(c, r)
        log.info("набор: следующий шаг ждёт — служба хоста занята (%s)", why)
    if since(c, first) < BUSY_WAIT_S:
        return True
    log.warning("набор: следующий шаг не начат — служба хоста занята дольше %s с (%s)", BUSY_WAIT_S, why)
    out.merge(rollback.begin(c, r, Out(), "main", Reason(why="server_apply_failed", code=why)))
    return True


def _again(c: Ctx, rows: Rows, why: str) -> Out:
    """`apply` ступень не начал: `why` — `busy` (служба хоста занята — гонка с проверкой) или `host` (чтение перед
    установкой не ответило). Отметка и шаг прочь, ход снова ждёт с прежнего первого «не начато» (повторы срок не
    продлевают); через `BUSY_WAIT_S` от него — откат набора с кодом причины, как у `held`: такт, который видит
    службу хоста свободной, срока не судит, и отказ, повторяющийся каждый такт, держал бы ход без конца. Откат,
    уже начатый, идёт тем же тактом."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") == ROLLING_BACK and _apply_marked(r):
            return _late_refusal(c, r, rows)
        if r.get("state") != RUNNING:
            return Out()
        first = str(r.get("busy_at") or "")
        if first and since(c, first) >= BUSY_WAIT_S:
            log.warning("набор: ступень сервера не начата дольше %s с — служба хоста занята или не ответила (%s)",
                        BUSY_WAIT_S, why)
            return failed(c, Reason(why="server_apply_failed", code=why), rows)
        _unstep(r)
        _no_restart(r)
        if not first:
            r["busy_at"] = now_iso(c)
            if why == "busy":                             # у отказа чтения своя строка — у вызывающего
                log.info("набор: ступень сервера ждёт — служба хоста занята (гонка с проверкой)")
        run_set(c, r)
    return Out()


def _taken(c: Ctx) -> None:
    """Ступень принята (или исход не узнан — судит факт): ожидание свободы кончилось, срок прочь."""
    with c.mem.lock:
        r = run(c)
        if "busy_at" in r:
            r.pop("busy_at")
            run_set(c, r)


def act(c: Ctx, out: Out, rows: Rows) -> Out:
    """Исполнить `out.server` (после того, как слово хода показало шаг). Отказ — следующий такт; отказ ступени —
    откат тем же тактом; `rows` — сборщик строк, собираемых после действия (не раньше, чем понадобились)."""
    if out.server == "apply":
        hold_id = str(run(c).get("id") or "") or "1"
        rel: Release = out.step
        step = ReleaseRef(tag=rel.tag, asset_url=rel.asset_url, sha256=rel.sha256, sig_url=rel.sig_url,
                          generation=rel.awg_generation())
        try:
            own.apply(c, step, hold_id)
        except HostRefused as e:
            if e.refusal.op != APPLY_OP:
                # исход не узнан бывает только у самой установки: отказ чтения до неё (поколение при идущем переезде) —
                # ступень не начата, ход ждёт, как при «занято»; иначе такт судил бы невставшую ступень и откатывал набор
                log.info("набор: ступень сервера %s не начата — чтение перед установкой не ответило: %s", step.tag, e)
                return _again(c, rows, "host")
            if later(e.refusal):
                # «занято» — только ответ «занято»; служба хоста, которой нет на связи, — `host`, как у `held`
                why = "busy" if e.refusal.code == "busy" else "host"
                log.info("набор: ступень сервера %s не начата — служба хоста занята или недоступна: %s", step.tag, e)
                return _again(c, rows, why)
            if unsure(e.refusal):
                log.warning("набор: исход ступени сервера %s не узнан — сужу по факту: %s", step.tag, e)
                _taken(c)
                return Out()
            code, data = _refusal(e)
            return failed(c, Reason(why="server_apply_failed", code=code[:32]), rows, data)
        except ApiError as e:
            log.warning("набор: ступень сервера %s не запустилась: %s", step.tag, e)
            code, data = _refusal(e)
            return failed(c, Reason(why="server_apply_failed", code=code[:32]), rows, data)
        _taken(c)
        return Out()
    if out.server == "commit":
        try:
            c.host.commit()
        except HostRefused as e:
            log.warning("набор: фиксация сервера не принята — повторю тактом: %s", e)
            return Out()                                  # `commit_at` стоит с итога хода — повторит такт
        _commit_sent(c)
        return Out()
    if out.server == "revert":
        try:
            ready = c.host.revert_ready()
        except HostRefused as e:
            log.warning("набор: есть ли куда откатить сервер — не узнать, повторю тактом: %s", e)
            return _revert_again(c)
        if not ready:
            return revert_failed(c, Reason(why="server_no_prev"))
        try:
            c.host.revert()
        except HostRefused as e:
            if unsure(e.refusal):
                log.warning("набор: исход отката сервера не узнан — сужу по факту: %s", e)
                return Out()
            log.warning("набор: откат сервера не запущен — повторю тактом: %s", e)
            return _revert_again(c)
    return Out()


def _revert_again(c: Ctx) -> Out:
    """Откат сервера не начат: отметка шага и «сервер откачен» прочь, шаг сервера снова впереди — его отметит
    следующий такт. Повторы запуска — не дольше `STEP_MAX_S` от первой попытки, затем сервер не вернулся; принятый
    откат и «исход не узнан» судятся своим сроком от принятия."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") != ROLLING_BACK:
            return Out()
        r.pop("server", None)
        if since(c, str(r.get("revert_at") or "")) >= STEP_MAX_S:
            return _revert_failed_run(c, r, Reason(why="server_not_back"))
        r["main_undone"] = False
        r["undo"] = int(r.get("undo") or 0) + 1
        _no_restart(r)
        run_set(c, r)
    return Out()


def _commit_sent(c: Ctx) -> None:
    with c.mem.lock:
        r = run(c)
        if "commit_at" in r:
            r.pop("commit_at")
            run_set(c, r)


def commit_due(c: Ctx, r: Rec, out: Out) -> Out:
    """Фиксация сервера не сдана — повторить её этим тактом; срок вышел — бросить (удержанное снимет фиксация
    следующего хода). Запись хода — прочитанная тактом, замок — его."""
    at = str(r.get("commit_at") or "")
    if not at or r.get("state") != DONE:
        return out
    if since(c, at) < STEP_MAX_S:
        out.server = "commit"
        return out
    r.pop("commit_at")
    run_set(c, r)
    log.warning("набор: фиксация сервера не принята за %s с — удержанное прежнее снимет фиксация следующего хода",
                STEP_MAX_S)
    return out


def _refusal(e: Exception) -> tuple[str, Rec]:
    if isinstance(e, HostRefused):
        r = e.refusal
        return r.code, {"op": r.op, "why": r.why} if r.why else {"op": r.op}
    assert isinstance(e, ApiError)
    data = dict(e.data or {})
    if e.name == "failed":
        return str(data.pop("why", "") or "failed"), data
    return e.name, data


def failed(c: Ctx, reason: Reason, rows: Rows, data: Rec | None = None) -> Out:
    """Ступень сервера не запустилась — сервер на прежнем: шаг снимается, откат того, что успели; откат, уже
    начатый, идёт тем же тактом без нового."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") == ROLLING_BACK and _apply_marked(r):
            return _late_refusal(c, r, rows)
        if r.get("state") != RUNNING:
            return Out()
        _unstep(r)
        _no_restart(r)
        return rollback.backward(c, r, rollback.begin(c, r, Out(), "main", reason, data), rows)   # тем же тактом


def revert_failed(c: Ctx, reason: Reason) -> Out:
    """Откатить сервер нечем или нельзя."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") != ROLLING_BACK:
            return Out()
        r.pop("server", None)
        return _revert_failed_run(c, r, reason)


def _revert_failed_run(c: Ctx, r: Rec, reason: Reason) -> Out:
    """Сервер не вернулся — итог хода; шлюзы остаются на его выпуске под удержанием."""
    r["revert_failed"], r["reason_main"] = ["main"], why_rec(reason)
    r["state"], r["at"] = ROLLBACK_FAILED, now_iso(c)
    run_set(c, r)
    log.warning("набор: откат хода до %s не удался — сервер не вернулся (%s), шлюзы остаются на выпуске хода",
                r.get("tag"), reason.why)
    return Out(live=True, final=True)


__all__ = ["act", "commit_due", "drop_step", "failed", "held", "mark", "revert_failed", "settled", "wait"]
