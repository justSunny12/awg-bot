"""apply.py — ступень обновления, отметка жизни, фиксация и откат, перезапуск, итог после перезапуска, метки.

Ступень: понижение — отказ до сети (обновление только вперёд, назад — откат по снимку); идёт переезд, а выпуск
несёт поколение дальше его цели; архив и подпись — сверка sha256 с выпуском; отметка ожидания итога — до
установщика: следующий старт сверит фактическую версию. Установщик не запустился — отметка прочь (иначе следующий
перезапуск по любой причине принёс бы ложное «не обновился»), от архива ничего не осталось. Исход вызова не узнан
(`kernel.host.unsure`: срок, обрыв после отправки) — отметка остаётся: установщик мог пойти, судит факт.

Отметка жизни нового процесса — не раньше признака, что он работает (первый ответ Telegram интерфейсу, первое
подписанное слово сервера шлюзу; у сервера без адаптера Telegram — подъём сокета), одна на процесс; за ней сразу
фиксация (служба хоста запускает её вне группы процессов службы): живой код не ждёт окна сторожа.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused, unsure
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._self.target import blocked_by
from awgbot.agent.updates.github import listing
from awgbot.agent.updates.github.release import UpdateError, parse_version, plain
from awgbot.agent.updates.model import (ARCHIVE, FETCH_FAILED, GENERATION, GUARD_MINUTES, NO_PREV, OLDER, REPO,
                                        ReleaseRef, Rolled)
from awgbot.agent.updates.store import ACTIVE_RUN
from awgbot.proto import events as ev
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.updates")

# коды проверки архива службой хоста (`core.model.DeniedWhy`, часть подписи выпуска)
ARCHIVE_CHECKS: Final = frozenset({"no_sig", "no_keys", "keys", "sig_shape", "unknown_key", "bad_signature",
                                   "sha_mismatch", "no_version", "archive", "version_mismatch"})
ABORTED_VARIANTS: Final = frozenset({"partial", "reverted", "reverted_with_data"})
_GATE_WORDS: Final = {"offline": "сессии с сервером AWG нет", "behind": "сервер AWG ниже этой версии",
                      "unknown": "связь с сервером AWG не узнать"}


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def busy(why: str) -> ApiError:
    """Занятость, которая пройдёт сама: диспетчер не хранит её под ключом идемпотентности, и тот же ключ после её
    конца исполняется заново. Без `retry` — тем словом диспетчер говорит «этот ключ ещё исполняется»."""
    return ApiError("busy", {"why": why})


def older(tag: str) -> ApiError | None:
    inst, want = cache.installed(), parse_version(tag)
    if inst is not None and want is not None and want < inst:
        return failed(OLDER, installed=plain(own_release.VERSION), target=plain(tag))
    return None


def _pending(step: str, goal: str) -> str:
    """Отметка ожидания: ступень и, если она не цель команды, цель — «ступень цель»."""
    return f"{step} {goal}" if goal and goal != step else step


def apply(c: Ctx, target: ReleaseRef, hold_id: str = "", goal: str = "") -> None:
    refused = older(target.tag)
    if refused is not None:
        raise refused
    b = blocked_by(c, target.tag, int(target.generation))
    if b is not None:
        raise failed(GENERATION, tag=b.tag, generation=b.generation, release_generation=b.release_generation)
    try:
        got = listing.fetch(c.net, target.tag, target.asset_url, target.sha256, target.sig_url)
    except UpdateError as e:
        log.warning("обновление до %s: архив не получен: %s", target.tag, e)
        raise failed(FETCH_FAILED) from None
    sig = got.sig.decode("ascii", "replace")
    c.store.put(st.PENDING, _pending(target.tag, goal))
    try:
        c.host.apply(got.blob, sig, hold_id, str(target.sha256))
    except HostRefused as e:
        r = e.refusal
        if unsure(r):
            raise
        c.store.put(st.PENDING, "")
        if r.code == "denied" and r.why in ARCHIVE_CHECKS:
            raise failed(ARCHIVE, check=r.why, signed=bool(sig)) from None
        if r.code == "denied" and r.why == "older":
            raise failed(OLDER, installed=plain(own_release.VERSION), target=plain(target.tag)) from None
        raise
    except BaseException:
        c.store.put(st.PENDING, "")
        raise


def judged(c: Ctx) -> None:
    """Ступень рассудил ход — второго слова о ней на старте не будет: ход признал её невставшей по факту, его
    откат и есть итог."""
    c.store.put(st.PENDING, "")


def alive(c: Ctx, reason: str) -> bool:
    with c.mem.alive_lock:
        if c.mem.alive_done:
            return False
        c.mem.alive_done = True
    if not c.host.guard_armed():
        return False                               # новый сторож бывает только с новым процессом
    if not c.host.ok_put(f"{own_release.VERSION} {c.clock.moment()}\n"):
        with c.mem.alive_lock:
            c.mem.alive_done = False               # следующий признак попробует снова
        return False
    log.info("обновление: v%s на связи (%s) — отметка для сторожа", own_release.VERSION, reason)
    try:
        c.host.alive()
    except HostRefused as e:
        log.warning("фиксация обновления не запущена — решит сторож по таймеру: %s", e)
    return True


def revert(c: Ctx, to: str = "") -> None:
    if not c.host.revert_ready(to):
        raise failed(NO_PREV)
    c.host.revert(to)


def restart(c: Ctx) -> None:
    c.host.restart()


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
                c.events.emit(ev.evt_gateway_updated, "", {"version": plain(own_release.VERSION)})
            return
        if c.fleet and c.store.get_dict(st.RUN).get("state") in ACTIVE_RUN:
            # шаг сервера внутри хода набора: об итоге говорит ход (его сообщение и его откат), отдельного слова нет
            return
        if ok:
            fields: dict[str, object] = {"version": plain(own_release.VERSION), "repo": str(c.conf.get(REPO))}
            rel = cache.release_of(c, pending)
            if rel is not None and rel.body:
                fields["body"] = rel.body
            c.events.emit(ev.evt_softwareUpdate_applied, "", fields)
        else:
            c.events.emit(ev.evt_softwareUpdate_not_applied, "", {"version": plain(pending),
                                                                  "installed": plain(own_release.VERSION)})


def aborted(c: Ctx) -> None:
    """Метка обрыва установки (`update-aborted`): служба поднялась — сказать и снять метку."""
    mark = c.host.aborted_take()
    if mark is None:
        return
    variant = str(mark.get("variant") or "")
    if variant not in ABORTED_VARIANTS:
        log.warning("метка обрыва установки не по форме — снята: %s", mark)
        return
    c.events.emit(ev.evt_softwareUpdate_install_aborted, variant, {"gateway": True} if c.role == "gateway" else {})


def prev_sweep(c: Ctx) -> None:
    """Такт уборки снимка данных прежней версии: убран этим вызовом — событие; не узнать — следующий такт. Шлюз
    убирает свой снимок по обычному сроку, только пока в открытой сессии сервер не ниже установленного: иначе шлюз,
    вернувшийся на связь после отката парка, пришёл бы без пути назад; «не узнать» — не по обычному сроку. Отложенный
    срок не бессрочен: снимок уходит по дальнему пределу установщика — отрезанный шлюз не держит копию базы и секретов
    вечно. Отсрочка — строкой журнала раз на состояние."""
    gate = c.sweep.get().gate() if c.sweep is not None else "yes"
    if gate != c.mem.sweep_gate:
        c.mem.sweep_gate = gate
        if gate != "yes":
            log.info("снимок данных прежней версии: уборка по обычному сроку отложена (%s) — уйдёт по дальнему "
                     "пределу", _GATE_WORDS[gate])
    try:
        got = c.host.prev_sweep(far=gate != "yes")
    except HostRefused as e:
        log.warning("снимок данных прежней версии: уборка по сроку не прошла — повтор следующим тактом: %s", e)
        return
    if got.state != "dropped":
        return
    version = plain(str(got.version or ""))
    if parse_version(version) is None:
        version = ""
    log.info("снимок данных прежней версии %s убран по сроку", version or "(версия не записана)")
    fields: dict[str, object] = {"version": version} if version else {}
    if c.role == "gateway":
        fields["gateway"] = True
    if gate != "yes":
        fields["far"] = True
    c.events.emit(ev.evt_softwareUpdate_prev_data_dropped, "", fields)


__all__ = ["ARCHIVE_CHECKS", "aborted", "alive", "apply", "busy", "confirm", "failed", "guard_minutes", "judged", "older",
           "prev_sweep", "restart", "revert", "rolled_of", "rolled_take"]
