"""apply.py — ступень обновления, отметка жизни, фиксация и откат, перезапуск, итог после перезапуска, метки.

Ступень: понижение — отказ до сети (обновление только вперёд, назад — откат по снимку); пара мешает; идёт переезд,
а выпуск несёт поколение дальше его цели; архив и подпись — сверка sha256 с выпуском; плановая пауза пары — после
скачивания, за секунды до остановки (пауза до скачивания тянулась бы всё время скачивания при живом процессе);
отметка ожидания итога — до установщика: следующий старт сверит фактическую версию. Установщик не запустился —
отметка прочь (иначе следующий перезапуск по любой причине принёс бы ложное «не обновился»), пауза снята, от
архива ничего не осталось.

Отметка жизни нового процесса — не раньше признака, что он работает (первый ответ Telegram интерфейсу, первое
подписанное слово сервера шлюзу; у сервера без адаптера Telegram — подъём сокета), одна на процесс; за ней сразу
фиксация (служба хоста запускает её вне группы процессов службы): живой код не ждёт окна сторожа.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import ACTIVE_RUN
from awgbot.agent.updates._self import cache
from awgbot.agent.updates._self.target import blocked_by
from awgbot.agent.updates.github import listing
from awgbot.agent.updates.github.release import UpdateError, parse_version, plain
from awgbot.agent.updates.model import (ARCHIVE, FETCH_FAILED, GENERATION, GUARD_MINUTES, NO_PREV, OLDER, REPO,
                                        ReleaseRef, Rolled)
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION

log = logging.getLogger("awgbot.agent.updates")

# коды проверки архива службой хоста (`core.model.DeniedWhy`, часть подписи выпуска)
ARCHIVE_CHECKS: Final = frozenset({"no_sig", "no_keys", "keys", "sig_shape", "unknown_key", "bad_signature",
                                   "sha_mismatch", "no_version", "archive", "version_mismatch"})
ABORTED_VARIANTS: Final = frozenset({"partial", "reverted", "reverted_with_data"})


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def hold(c: Ctx) -> None:
    """Пара мешает действию над хостом — отказ её кодом как есть (`why`, `peer`, `wait`, `busy`)."""
    held = c.hold.get().held()
    if held is None:
        return
    data: dict[str, object] = {"peer": held.peer}
    if held.wait:
        data["wait"] = held.wait
    if held.busy:
        data["busy"] = held.busy
    raise failed(held.why, **data)


def older(tag: str) -> ApiError | None:
    inst, want = cache.installed(), parse_version(tag)
    if inst is not None and want is not None and want < inst:
        return failed(OLDER, installed=plain(VERSION), target=plain(tag))
    return None


def _pending(step: str, goal: str) -> str:
    """Отметка ожидания: ступень и, если она не цель команды, цель — «ступень цель»."""
    return f"{step} {goal}" if goal and goal != step else step


def apply(c: Ctx, target: ReleaseRef, hold_id: str = "", goal: str = "") -> None:
    refused = older(target.tag)
    if refused is not None:
        raise refused
    hold(c)
    b = blocked_by(c, target.tag, int(target.generation))
    if b is not None:
        raise failed(GENERATION, tag=b.tag, generation=b.generation, release_generation=b.release_generation)
    try:
        got = listing.fetch(c.net, target.tag, target.asset_url, target.sha256, target.sig_url)
    except UpdateError as e:
        log.warning("обновление до %s: архив не получен: %s", target.tag, e)
        raise failed(FETCH_FAILED) from None
    sig = got.sig.decode("ascii", "replace")
    c.restarts.get().ahead()
    c.store.put(st.PENDING, _pending(target.tag, goal))
    try:
        c.host.apply(got.blob, sig, hold_id, str(target.sha256))
    except HostRefused as e:
        c.store.put(st.PENDING, "")
        c.restarts.get().cancelled()
        r = e.refusal
        if r.code == "denied" and r.why in ARCHIVE_CHECKS:
            raise failed(ARCHIVE, check=r.why, signed=bool(sig)) from None
        if r.code == "denied" and r.why == "older":
            raise failed(OLDER, installed=plain(VERSION), target=plain(target.tag)) from None
        raise
    except BaseException:
        c.store.put(st.PENDING, "")
        c.restarts.get().cancelled()
        raise


def alive(c: Ctx, reason: str) -> bool:
    with c.mem.alive_lock:
        if c.mem.alive_done:
            return False
        c.mem.alive_done = True
    if not c.host.guard_armed():
        return False                               # новый сторож бывает только с новым процессом
    if not c.host.ok_put(f"{VERSION} {c.clock.moment()}\n"):
        with c.mem.alive_lock:
            c.mem.alive_done = False               # следующий признак попробует снова
        return False
    log.info("обновление: v%s на связи (%s) — отметка для сторожа", VERSION, reason)
    try:
        c.host.alive()
    except HostRefused as e:
        log.warning("фиксация обновления не запущена — решит сторож по таймеру: %s", e)
    return True


def revert(c: Ctx) -> None:
    if not c.host.revert_ready():
        raise failed(NO_PREV)
    c.host.revert()


def restart(c: Ctx) -> None:
    c.restarts.get().ahead()
    try:
        c.host.restart()
    except HostRefused:
        c.restarts.get().cancelled()
        raise


def guard_minutes(c: Ctx, mark: dict[str, object]) -> int:
    """Окно сторожа из метки отката — то, по которому решал установщик; поля нет или не по правилу окна —
    своя настройка."""
    v = mark.get("minutes")
    if isinstance(v, int) and not isinstance(v, bool) and 2 <= v <= 60:
        return v
    return int(c.conf.get(GUARD_MINUTES))


def rolled_of(c: Ctx, mark: dict[str, object]) -> Rolled:
    at = str(mark.get("at") or "")
    try:
        moment = c.clock.moment(c.clock.parse(at)) if at else None
    except ValueError:
        moment = None
    v = mark.get("minutes")
    minutes = v if isinstance(v, int) and not isinstance(v, bool) and 2 <= v <= 60 else None
    return Rolled(version=plain(str(mark.get("version") or "")), prev=plain(str(mark.get("prev") or "")),
                  minutes=minutes, at=moment)


def rolled_take(c: Ctx) -> Rolled | None:
    mark = c.host.rolled()
    if not mark:
        return None
    c.host.rolled_drop(str(mark.get("at") or ""))
    return rolled_of(c, mark)


# ── шаг старта ───────────────────────────────────────────────────────────────

def confirm(c: Ctx) -> None:
    """Итог своего обновления после перезапуска — один раз (отметка ожидания стирается). Установщик отказал до
    остановки службы — отметка снимается без итога: его неудачу уже назвал тот, кто ждал ступень."""
    mark = c.store.get(st.PENDING)
    early = c.host.first_failed_take()
    if not mark:
        return
    pending, _, goal = mark.partition(" ")
    ok = parse_version(pending) is not None and parse_version(pending) == cache.installed()
    with c.store.tx():
        c.store.put(st.PENDING, "")
        if early is not None:
            log.info("обновление до %s не встало: установщик отказал до остановки службы (v%s)", pending,
                     early or "?")
            return
        if c.role == "gateway":
            # промежуточная ступень к цели команды идёт молча: «обновился» — о выпуске, который просили
            if ok and (not goal or parse_version(goal) == cache.installed()):
                c.events.emit(ev.evt_gateway_updated, "", {"version": plain(VERSION)})
            return
        if c.fleet and c.store.get_dict(st.RUN).get("state") in ACTIVE_RUN:
            # шаг сервера внутри хода набора: об итоге говорит ход (его сообщение и его откат), отдельного слова нет
            return
        if ok:
            fields: dict[str, object] = {"version": plain(VERSION), "repo": str(c.conf.get(REPO))}
            rel = cache.release_of(c, pending)
            if rel is not None and rel.body:
                fields["body"] = rel.body
            c.events.emit(ev.evt_softwareUpdate_applied, "", fields)
        else:
            c.events.emit(ev.evt_softwareUpdate_not_applied, "", {"version": plain(pending),
                                                                  "installed": plain(VERSION)})


def aborted(c: Ctx) -> None:
    """Метка обрыва установки (`update-aborted`): служба поднялась — сказать и снять метку."""
    mark = c.host.aborted_take()
    if mark is None:
        return
    variant = str(mark.get("variant") or "")
    if variant not in ABORTED_VARIANTS:
        log.warning("метка обрыва установки не по форме — снята: %s", mark)
        return
    c.events.emit(ev.evt_softwareUpdate_install_aborted, variant, {})


def prev_sweep(c: Ctx) -> None:
    """Такт уборки снимка данных прежней версии: убран этим вызовом — событие; не узнать — следующий такт."""
    try:
        got = c.host.prev_sweep()
    except HostRefused as e:
        log.warning("снимок данных прежней версии: уборка по сроку не прошла — повтор следующим тактом: %s", e)
        return
    if got.state != "dropped":
        return
    version = plain(str(got.version or ""))
    if parse_version(version) is None:
        version = ""
    log.info("снимок данных прежней версии %s убран по сроку", version or "(версия не записана)")
    c.events.emit(ev.evt_softwareUpdate_prev_data_dropped, "", {"version": version} if version else {})


__all__ = ["ARCHIVE_CHECKS", "aborted", "alive", "apply", "confirm", "failed", "guard_minutes", "hold", "older",
           "prev_sweep", "restart", "revert", "rolled_of", "rolled_take"]
