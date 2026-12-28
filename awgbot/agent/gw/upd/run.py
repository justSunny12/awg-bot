"""run.py — долгая задача `gw.upd.run`: проверки и ступень команды, доведение команды новым процессом.

Когда: занят — ждём факта опросом `BUSY_POLL_S`, не дольше `BUSY_WAIT_S` от первого «занято» (`updates.model`: правило
ролей одно; срок копится через «свободно» до самой установки); по сроку отказ называет причину опроса, на котором срок
вышел (сначала смена ключей, затем установщик): переход ключей линка в переключении или поиске — `refused{rekey}`,
установщик занят или идут задания службы хоста — `refused{busy}`, занятость не прочитана (служба хоста или сосед
отказали; ждём как занятость, иначе обновимся вслепую) — `failed{host}` с кодом и текстом отказа; принято — пауза
`START_DELAY_S` (шлюзы одного сервера не стартуют разом), после неё свобода проверяется снова (за паузу могло встать
задание), затем установщик (`updates.apply`). Шаг установщика — последний шаг этого процесса: итог скажет новый. Итог
шага вперёд пишется только из состояния, в котором шаг его ждал: откат, принятый тем же номером, пока шли проверки или
загрузка архива, итог шага отменяет — свой ответ у отката будет.

Отказ установщика (`HostRefused` службы хоста как есть) судится по классу (`kernel.host`): «не начато, временно»
(`later`: занято — гонка с проверкой) — команда снова `accepted`, одна пауза `BUSY_POLL_S` в счёт срока и снова
проверка свободы; «исход не узнан» (`unsure`) — ни отказа, ни повтора: команда остаётся `applying`, задача сама
доводит её судом того же процесса (опрос `BUSY_POLL_S` до `APPLY_MAX_S`), а не ждёт открытия сессии; прочие —
`failed{host}`; отказ самой операции `updates.apply` (архив, подпись, понижение) — `failed` или `refused` с причиной.

Новый процесс доводит команду по первому слову сервера в сессии (`Part.opened`): ступень стоит и сторож её не
откатил — следующая ступень той же команды или `done`; иначе `rolled_back` (сторож вернул прежнюю — `silent`, просто
не встала — `not_applied`). `done` — только после снятия сторожа (новый процесс отметился): ждём этого опросом
`SETTLE_POLL_S`, не дольше окна сторожа (`SETTLE_MAX_S`) — иначе фиксация набора опередила бы удержание; ждём и
занятый установщик (новый процесс мог подняться посреди чужой установки — правило то же, что у сервера); сторож так
и не снялся — ответа нет (сторож откатит выпуск, итог скажет процесс после отката; иначе — следующее открытие
сессии ждёт снова). Тот же
процесс (сессия переподключилась, пока установщик скачивает и ставит) ничего не решает, пока установщик жив; не
довёл за `APPLY_MAX_S` — `failed{not_applied}` (откат — `revert_failed{revert}`).

Откат, который служба хоста не начала, ведёт эта же задача (`revert.wait`), начатый с неузнанным исходом — суд того же
процесса; новый процесс неначатый откат не судит «не вернулся»: версия уже та (вернул сторож) — `reverted`, иначе ждёт
свободы дальше, в прежнем сроке. Принятый откат прекращает и ожидание сторожа: возврат за ним не стоит.
"""
from __future__ import annotations

import threading
from typing import Final, Literal

from awgbot.agent.gw.upd import ack, revert
from awgbot.agent.gw.upd.ack import Why
from awgbot.agent.gw.upd.ctx import Ctx, log
from awgbot.agent.gw.upd.model import BUSY_POLL_S, START_DELAY_S
from awgbot.agent.gw.upd.plan import plan, refused_code, said
from awgbot.agent.gw.upd.store import Rec
from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.updates.model import BUSY_WAIT_S, ReleaseRef
from awgbot.common.version import numbers
from awgbot.proto.errors import ApiError

SETTLE_POLL_S: Final = 5
SETTLE_MAX_S: Final = 60 * 60 + 60      # окно сторожа (до 60 минут) и минута сверху — дольше ждать нечего
SPAWN_GRACE_S: Final = 90               # установщик успевает взять замок установки
APPLY_MAX_S: Final = 20 * 60            # ступень (с ядром) или откат дольше — не удались


def loop(ctx: Ctx, stop: threading.Event) -> None:
    """Тело долгой задачи: ждать побудки (новая команда, открытая сессия; остановка процесса будит тоже),
    исполнить. Побудку ждём событием, без срока: по часам здесь решать нечего."""
    def guard() -> None:
        stop.wait()
        ctx.wake.set()

    threading.Thread(target=guard, name="gw-upd-stop", daemon=True).start()
    while not stop.is_set():
        ctx.wake.wait()
        ctx.wake.clear()
        if stop.is_set():
            break
        try:
            once(ctx, stop)
        except Exception as e:                            # noqa: BLE001 — сбой хода не роняет задачу
            log.warning("набор: команда обновления не доведена: %s", e)


def once(ctx: Ctx, stop: threading.Event) -> None:
    if ctx.resume:
        ctx.resume = False
        resume(ctx, stop)
    if ctx.store.cmd().get("state") == "checking":
        check(ctx, stop)
    revert.wait(ctx, stop)
    cmd = ctx.store.cmd()
    if revert.led(cmd) and not revert.waiting(cmd) and cmd.get("proc") == ctx.proc:
        _settle_same(ctx, stop, cmd)


# ── проверки и ступень ───────────────────────────────────────────────────────
def _busy(ctx: Ctx) -> Why | None:
    """Чем шлюз занят так, что ставить ступень нельзя: смена ключей линка (`rekey`), установщик (`busy`), занятость
    не прочитана (`host`: не узнать — не «свободен»); свободен — `None`."""
    try:
        if ctx.rekey.busy():
            return Why("rekey")
        got = ctx.updates.install()
        if got.busy or got.jobs:
            return Why("busy")
    except (HostRefused, ApiError) as e:
        log.info("набор: занятость не прочитана: %s", e)
        return Why("host", k=refused_code(e), detail=said(e))
    return None


def _same(ctx: Ctx, cmd: Rec, state: str) -> bool:
    cur = ctx.store.cmd()
    return cur.get("id") == cmd.get("id") and cur.get("state") == state


def _over(ctx: Ctx, cmd: Rec, state: str, why: Why) -> None:
    log.warning("набор: команда обновления не принята — шлюз занят (%s)", why.code)
    with ctx.lock:
        if _same(ctx, cmd, state):
            ack.record(ctx, ctx.store.cmd(), "failed" if why.code == "host" else "refused", why)


def _free(ctx: Ctx, stop: threading.Event, cmd: Rec, state: str, waited: int) -> int | None:
    """Ждать, пока шлюз свободен, в сроке `BUSY_WAIT_S` от первого «занято» (`waited` — уже прождано); ответ —
    прождано всего; `None` — срок вышел (отказ записан), остановка или команда сменилась."""
    while (why := _busy(ctx)) is not None:
        if waited >= BUSY_WAIT_S:
            _over(ctx, cmd, state, why)
            return None
        if ctx.wait(stop, BUSY_POLL_S):
            return None
        waited += BUSY_POLL_S
        if not _same(ctx, cmd, state):
            return None
    return waited


def check(ctx: Ctx, stop: threading.Event) -> None:
    cmd = ctx.store.cmd()
    waited = _free(ctx, stop, cmd, "checking", 0)
    if waited is None:
        return
    got = plan(ctx, cmd)
    with ctx.lock:
        if not _same(ctx, cmd, "checking"):
            return
        cmd = ctx.store.cmd()
        if got.outcome == "done":
            log.info("набор: уже на цели %s", cmd.get("target"))
        elif got.outcome != "step" or got.step is None:
            log.warning("набор: обновление не выполнено (%s): %s", got.outcome, got.why)
            ack.record(ctx, cmd, "failed" if got.outcome == "failed" else "refused", got.why)
            return
        else:
            cmd = ack.record(ctx, cmd, "accepted", step=got.step.tag)
    if got.outcome == "done":
        _done(ctx, stop, cmd)
        return
    assert got.step is not None
    if ctx.wait(stop, ctx.jitter(float(START_DELAY_S[0]), float(START_DELAY_S[1]))):
        return
    while True:
        nxt = _free(ctx, stop, cmd, "accepted", waited)   # за паузу могло встать задание: архив до свободы не качаем
        if nxt is None:
            return
        waited = nxt
        busy = apply(ctx, cmd, got.step)
        if busy is None:
            break
        # гонка с проверкой: установщик или задание встали между ними — то же ожидание в том же сроке; пауза
        # обязательна: «свободно по чтению, занято по ответу» иначе крутилось бы без неё
        if waited >= BUSY_WAIT_S:
            _over(ctx, cmd, "accepted", busy)
            return
        if ctx.wait(stop, BUSY_POLL_S):
            return
        waited += BUSY_POLL_S
        if not _same(ctx, cmd, "accepted"):
            return
    cur = ctx.store.cmd()
    if cur.get("id") == cmd.get("id") and cur.get("state") == "applying":
        _settle_same(ctx, stop, cur)


def apply(ctx: Ctx, cmd: Rec, step: ReleaseRef) -> Why | None:
    """Отдать ступень установщику; отказ — `failed` с причиной кодом. Сбой установщика сверх его отказов (любое
    другое исключение) — тоже сразу `failed{install}` с текстом сбоя: ответ серверу. Ответ —
    причина отказа «не начато, временно» (команда снова `accepted`), иначе `None`; исход не узнан — команда
    остаётся `applying` с пометкой `unsure`."""
    with ctx.lock:
        if not _same(ctx, cmd, "accepted"):
            return None
        cmd = {**ctx.store.cmd(), "state": "applying", "step": step.tag, "proc": ctx.proc, "applied_at": ctx.now(),
               "unsure": False}
        with ctx.store.tx():
            ctx.store.put(cmd)
    log.info("набор: ступень %s — скачиваю и ставлю", step.tag)
    hold = str(cmd.get("id") or "") if cmd.get("hold") else ""
    try:
        ctx.updates.apply(step, hold=hold)
    except HostRefused as e:
        r = e.refusal
        if later(r) or unsure(r):
            return _undecided(ctx, cmd, e, unsure(r))
        _failed(ctx, cmd, Why("host", detail=r.detail or r.why or r.code))
        return None
    except ApiError as e:
        why = _apply_why(e)
        # цель старше установленного — отказ условия цели до сети, ничего не тронуто: `refused`, как у проверок
        _failed(ctx, cmd, why, "refused" if why.code == "older" else "failed")
        return None
    except Exception as e:                                # noqa: BLE001 — иначе команда висела бы в `applying`
        # до следующей сессии канала: неудача установки — сразу, ответом серверу
        _failed(ctx, cmd, Why("install", detail=str(e) or type(e).__name__))
        return None
    with ctx.lock:
        if _same(ctx, cmd, "applying"):                   # сроки — от отдачи установщику, загрузка архива в них не входит
            with ctx.store.tx():
                ctx.store.put({**ctx.store.cmd(), "applied_at": ctx.now()})
    log.info("набор: ступень %s отдана установщику — он перезапустит агента", step.tag)
    return None


def _undecided(ctx: Ctx, cmd: Rec, e: HostRefused, unknown: bool) -> Why | None:
    """Отказ «не начато, временно» — команда снова `accepted`, ответ — причина для ожидания; исход не узнан —
    пометка `unsure`, команда остаётся `applying`."""
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") != cmd.get("id") or cur.get("state") != "applying":
            return None
        if unknown:
            log.warning("набор: исход ступени %s не узнан — сужу по факту: %s", cmd.get("step"), e)
            with ctx.store.tx():
                ctx.store.put({**cur, "unsure": True})
            return None
        log.info("набор: ступень %s не начата — служба хоста занята, жду: %s", cmd.get("step"), e)
        with ctx.store.tx():
            ctx.store.put({**cur, "state": "accepted", "unsure": False})
    r = e.refusal
    if r.code != "busy":
        return Why("host", k=r.why or r.code, detail=said(e))
    return Why("busy")


def _settle_same(ctx: Ctx, stop: threading.Event, cmd: Rec) -> None:
    """Ступень отдана установщику или исход запуска (ступени, отката) не узнан: тот же суд, что у переподключившейся
    сессии того же процесса, — опросом, не дожидаясь сессии. Установщик пошёл — он остановит процесс, итог скажет
    новый; отказал до остановки служб — агент не перезапускается, и без опроса сервер ждал бы ответа весь свой срок."""
    while not _same_process(ctx, cmd):
        if ctx.wait(stop, BUSY_POLL_S):
            return


def _apply_why(e: ApiError) -> Why:
    why = str(e.data.get("why") or "")
    if e.name != "failed":
        return Why("host", k=refused_code(e), detail=said(e))
    if why == "older":
        return Why("older", k=str(e.data.get("installed") or ""))
    if why == "fetch_failed":
        return Why("fetch")
    if why == "archive":
        return Why("signature", k=str(e.data.get("check") or ""))
    if why == "migration_generation":
        # на шлюзе переезда профилей нет и ветка недостижима, но форма причины одна: числа — из данных отказа
        return Why("generation", n=_count(e.data.get("release_generation")),
                   generation=_count(e.data.get("generation")))
    return Why("install", k=why)


def _count(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _failed(ctx: Ctx, cmd: Rec, why: Why, state: Literal["failed", "refused"] = "failed") -> None:
    log.warning("набор: ступень не запустилась: %s %s", why.code, why.k)
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") == cmd.get("id") and cur.get("state") == "applying":
            ack.record(ctx, cur, state, why)


# ── новый процесс: довести команду ───────────────────────────────────────────
def _settle(ctx: Ctx, stop: threading.Event, cmd: Rec, state: str) -> bool:
    """Сторож обновления снят и установщик свободен? Ждём факта (см. шапку), пока команда `cmd` в состоянии `state`;
    `False` — остановка процесса, команда уже не та или не дождались за окно."""
    waited = 0
    while waited < SETTLE_MAX_S:
        if not _same(ctx, cmd, state):
            return False
        try:
            got = ctx.updates.install()
            if not got.guard and not got.busy:
                return True
        except (HostRefused, ApiError) as e:
            log.info("набор: сторож обновления не прочитан: %s", e)
        if ctx.wait(stop, SETTLE_POLL_S):
            return False
        waited += SETTLE_POLL_S
    log.warning("набор: сторож обновления не снялся за окно — «готово» серверу не отвечаю")
    return False


def _done(ctx: Ctx, stop: threading.Event, cmd: Rec) -> None:
    if not _settle(ctx, stop, cmd, "checking"):
        return
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") == cmd.get("id") and cur.get("state") == "checking":
            ack.record(ctx, cur, "done")


def resume(ctx: Ctx, stop: threading.Event) -> None:
    cmd = ctx.store.cmd()
    state = cmd.get("state")
    if revert.waiting(cmd):
        if numbers(ack.installed(ctx)) == numbers(cmd.get("revert_to")):
            revert.end(ctx, cmd, None)                    # вернул сторож — начинать нечего
        return
    if state in ("applying", "reverting") and cmd.get("proc") == ctx.proc:
        _same_process(ctx, cmd)
        return
    if state == "applying":
        if not _settle(ctx, stop, cmd, "applying"):
            return
        _applied(ctx, cmd)
    elif state == "reverting":
        with ctx.lock:
            cur = ctx.store.cmd()
            if cur.get("id") != cmd.get("id") or cur.get("state") != "reverting":
                return
            have, want = numbers(ack.installed(ctx)), numbers(cur.get("revert_to"))
            if have == want:
                ack.record(ctx, cur, "reverted")
            elif cur.get("why") == "back" and have and want and have < want:
                # источник — снимок старше цели: шлюз вернулся ниже сервера, до цели его доведёт следующий ход набора
                ack.record(ctx, cur, "reverted", landed=ack.installed(ctx))
            else:
                ack.record(ctx, cur, "revert_failed", Why("revert"))
    elif state == "accepted":
        with ctx.lock:
            if _same(ctx, cmd, "accepted"):
                with ctx.store.tx():
                    ctx.store.put({**ctx.store.cmd(), "state": "checking"})   # проверки — заново


def _same_process(ctx: Ctx, cmd: Rec) -> bool:
    """Тот же процесс видит свою ступень в работе: пока установщик жив — ничего (`False`); иначе не встала.
    `True` — решено или команда уже другая."""
    at = cmd.get("applied_at")
    age = ctx.now() - float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else float(APPLY_MAX_S)
    try:
        busy = ctx.updates.install().busy
    except (HostRefused, ApiError):
        busy = True                                       # не узнать — не «свободен»
    if age < APPLY_MAX_S and (busy or age < SPAWN_GRACE_S):
        return False
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") != cmd.get("id") or cur.get("state") != cmd.get("state"):
            return True
        if cur.get("state") == "applying":
            ack.record(ctx, cur, "failed", Why("not_applied"))
        else:
            ack.record(ctx, cur, "revert_failed", Why("revert"))
    return True


def _applied(ctx: Ctx, cmd: Rec) -> None:
    try:
        rolled = ctx.updates.rolled_take() is not None
    except (HostRefused, ApiError) as e:
        log.info("набор: метка отката сторожем не прочитана: %s", e)
        rolled = False
    inst, step = numbers(ack.installed(ctx)), numbers(cmd.get("step"))
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") != cmd.get("id") or cur.get("state") != "applying":
            return
        if inst and inst == step:
            if rolled:
                # сторож снят, а ступень стоит: метка — от прежнего отката, который эта запись не застала
                log.info("набор: метка отката — не этой ступени %s, снята", cur.get("step"))
            if step == numbers(cur.get("target")):
                ack.record(ctx, cur, "done")
                return
            log.info("набор: ступень %s стоит — следующая ступень к %s", cur.get("step"), cur.get("target"))
            with ctx.store.tx():
                ctx.store.put({**cur, "state": "checking"})
            return
        ack.record(ctx, cur, "rolled_back", Why("silent" if rolled else "not_applied"))


__all__ = ["APPLY_MAX_S", "SETTLE_MAX_S", "SETTLE_POLL_S", "SPAWN_GRACE_S", "apply", "check", "loop",
           "once", "resume"]
