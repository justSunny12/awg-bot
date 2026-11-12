"""_step.py — шаг сервера AWG над собой в ходе набора: ступень вперёд с
удержанием прежнего, фиксация и откат набора.

Шаг отмечается в ходе ДО того, как ушёл апдейтер (`run["server"]`: вид,
ожидаемая версия, процесс, время): иначе такт, пришедший, пока апдейтер ещё
собирает ядро (минуты, сторожа ещё нет), запустил бы второй. Ждём факта: тот же
процесс — пока апдейтер жив (его pid в `update-running`) или идут первые 90
секунд после запуска; новый процесс — сторож обновления снят. Факт — версия
установки: ожидаемая — шаг сделан; другая или 20 минут без конца — шаг не
удался (ступень — откат набора, откат — сервер не вернулся).

Причины шаг называет кодом (`Reason`) и пишет в ход кодом с данными; ступень —
договорным применением своей установки (отказ — `ApiError` с кодом, он и данные
отказа ложатся в причину `server_apply_failed`); фиксация и откат — телом
установки (отказ — `Refused` кодом, слова строит прежний слой).
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

from awgbot.agent.updates.fleet._common import ROLLING_BACK, RUNNING, Out, Rec, why_rec
from awgbot.agent.updates.github.release import parse_version
from awgbot.agent.updates.model import Reason
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.updates.self.server import ServerStep

# имя журнала — прежнее: по нему строки набора узнают в журнале службы
log = logging.getLogger("awgbot.fleet")

SPAWN_GRACE_S: Final = 90       # апдейтер успевает взять замок и записать pid
STEP_MAX_S: Final = 20 * 60     # ступень (с ядром) или откат дольше — не удались


def _since(s: ServerStep, iso: str) -> float:
    """Секунды от момента до «сейчас» по абсолютному времени; не разобран — 0."""
    try:
        return s.clock.now().timestamp() - s.clock.parse(iso).timestamp()
    except ValueError:
        return 0.0


def settled(s: ServerStep) -> bool:
    """Сервер не посреди своего шага: сторож не взведён и отметки шага нет."""
    return not s.p.marks.guard_armed() and not s.p.fleet.run().get("server")


def mark(s: ServerStep, run: Rec, kind: str, want: str) -> None:
    run["server"] = {"kind": kind, "want": str(want or ""), "proc": s.p.memory.proc(), "at": s.clock.moment()}


def wait(s: ServerStep, run: Rec, out: Out) -> bool:
    """True — сервер посреди шага (ждём факта) или шаг только что признан
    неудавшимся (out уже несёт откат); False — можно идти дальше."""
    if s.p.marks.guard_armed():
        return True                                       # новый процесс ещё не отметился
    got = run.get("server") or {}
    if not got:
        return False
    age = _since(s, str(got.get("at") or ""))
    same = got.get("proc") == s.p.memory.proc()
    if age < STEP_MAX_S and (s.p.marks.install_busy() or (same and age < SPAWN_GRACE_S)):
        return True
    want = parse_version(str(got.get("want") or ""))
    ok = want is not None and parse_version(s.p.host.installed()) == want
    run.pop("server", None)
    s.p.fleet.run_set(run)
    if ok:
        return False
    if got.get("kind") == "apply":
        steps = run.get("steps") or []
        if steps and steps[-1][0] == "main":
            steps.pop()
        run["undo"] = len(steps)
        why = Reason(why="server_step_late") if age >= STEP_MAX_S else Reason(why="server_step_not_applied")
        out.merge(s.p.fleet.rollback_begin(run, Out(), "main", why))
    else:
        out.merge(_revert_failed_run(s, run, Reason(why="server_not_back")))
    return True


def act(s: ServerStep, out: Out) -> Out:
    """Исполнить out.server (после того, как живое сообщение показало шаг):
    apply — ступень сервера с удержанием прежнего (id хода); commit —
    прежнее прочь; revert — прежнее на место. Отказ — следующий такт."""
    if out.server == "apply":
        run_id = str(s.p.fleet.run().get("id") or "") or "1"
        try:
            s.p.hooks.apply(out.step, run_id)             # паузу кворума шлёт сама ступень — после скачивания
        except Exception as e:                            # noqa: BLE001 — сеть, sha256, переезд
            log.warning("набор: ступень сервера %s не запустилась: %s", getattr(out.step, "tag", "?"),
                        e.__cause__ if isinstance(e, ApiError) and e.__cause__ is not None else e)
            code, data = _refusal(e)
            return failed(s, Reason(why="server_apply_failed", detail=code), data)
        return Out()
    if out.server == "commit":
        s.p.host.commit()                                 # `awg-bot __update_commit` — запускает служба хоста
        return Out()
    if out.server == "revert":
        held = reserve_held(s)
        if held is not None:
            return revert_failed(s, held)
        if s.p.marks.revert_check() != 0:
            return revert_failed(s, Reason(why="server_no_prev"))
        s.p.host.revert()                                 # `awg-bot __update_revert` — запускает служба хоста
    return Out()


def _refusal(e: Exception) -> tuple[str, Rec]:
    """Код отказа применения и его данные: `failed` — его `why`, прочий отказ
    договора — его имя; не отказ договора — `internal`, как его отдал бы провод."""
    if not isinstance(e, ApiError):
        return "internal", {}
    data = dict(e.data or {})
    if e.name == "failed":
        return str(data.pop("why", "") or "failed"), data
    return e.name, data


def reserve_held(s: ServerStep) -> Reason | None:
    """Сервер занят резервом — причина кодом; `None` — свободен.

    Откат набора вернул бы код, а со снимком данных и базу на момент
    обновления: гостевой экземпляр и зона сняты, пользователи второго
    сервера без связи; свои пользователи у второго сервера стали бы по
    возвращённой базе здешними. Человеку `awg-bot rollback` в этих случаях
    отказывает без `--force` и отдельной фразы — набор за него не решает:
    сервер остаётся на новой версии (сервер не вернулся, с причиной), шлюзы
    откатываются своим порядком. Установщик отказывает тем же правилом."""
    r = s.p.reserve
    if not r.present():
        return None
    if r.away():
        return Reason(why="server_held_away", peer=r.peer())
    if r.hosting():
        return Reason(why="server_held_guest", peer=r.peer())
    return None


def failed(s: ServerStep, reason: Reason, data: Rec | None = None) -> Out:
    """Ступень сервера не запустилась (сеть GitHub, sha256, место) — сервер
    на прежнем: шаг снимается, откат того, что успели. Плановая пауза кворума,
    попрошенная под эту ступень, — снять (`qpause{dur: 0}`): лидер жив и не
    останавливается, а голосующие держали бы её весь срок, и о его смерти в
    ближайшие минуты второй сервер узнал бы только по сроку паузы."""
    s.p.reserve.pause_cancel()
    with s.p.fleet.lock():
        run = s.p.fleet.run()
        if run.get("state") != RUNNING:
            return Out()
        run.pop("server", None)
        steps = run.get("steps") or []
        if steps and steps[-1][0] == "main":
            steps.pop()
        run["undo"] = len(steps)
        return s.p.fleet.rollback_begin(run, Out(), "main", reason, data)


def revert_failed(s: ServerStep, reason: Reason) -> Out:
    """Откатить сервер нечем (прежнего кода нет) — остальные откатываются дальше."""
    with s.p.fleet.lock():
        run = s.p.fleet.run()
        if run.get("state") != ROLLING_BACK:
            return Out()
        run.pop("server", None)
        return _revert_failed_run(s, run, reason)


def _revert_failed_run(s: ServerStep, run: Rec, reason: Reason) -> Out:
    if "main" not in run.setdefault("revert_failed", []):
        run["revert_failed"].append("main")
    run["reason_main"] = why_rec(reason)
    s.p.fleet.run_set(run)
    return s.p.fleet.backward(run, Out(live=True))
