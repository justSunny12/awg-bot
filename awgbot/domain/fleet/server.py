"""server.py — часть пакета fleet (см. __init__): шаг сервера AWG над собой —
ступень вперёд (`awg-bot update` с удержанием), фиксация и откат набора, откат
сторожем.

Шаг сервера отмечается в ходе ДО того, как ушёл апдейтер (`run["server"]`:
вид, ожидаемая версия, процесс, время): иначе такт, пришедший, пока апдейтер
ещё собирает ядро (минуты, сторожа ещё нет), запустил бы второй. Ждём факта:
тот же процесс — пока апдейтер жив (его pid в `update-running`) или идут
первые 90 секунд после запуска; новый процесс — сторож обновления снят. Факт —
версия установки: ожидаемая — шаг сделан; другая или 20 минут без конца —
шаг не удался (ступень — откат набора, откат — `revert_failed`).
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.notices import fleet as notes_
from awgbot.domain.selfupdate import marks
from awgbot.infra import updates
from awgbot.proto import events as ev

from .order import FleetOut, _LOCK, _now_iso, _since
from .state import ROLLING_BACK, RUNNING, new_id

PROC = new_id()                 # этот процесс бота: шаг, начатый им, ещё не мог дойти до конца
SPAWN_GRACE_S = 90              # апдейтер успевает взять замок и записать pid
STEP_MAX_S = 20 * 60            # ступень (с ядром) или откат дольше — не удались
def _mark(kind: str, want: str) -> dict:
    return {"kind": kind, "want": str(want or ""), "proc": PROC, "at": _now_iso()}


class FleetServerMixin:
    """Сервер AWG — шаг набора над собой."""

    def fleet_server_settled(self) -> bool:
        """Сервер не посреди своего шага: сторож не взведён и отметки шага нет."""
        return not marks.guard_armed() and not self.fleet_run().get("server")

    def _fleet_server_mark(self, run: dict, kind: str, want: str) -> None:
        run["server"] = _mark(kind, want)

    def _fleet_server_wait(self, run: dict, out: FleetOut) -> bool:
        """True — сервер посреди шага (ждём факта) или шаг только что признан
        неудавшимся (out уже несёт откат); False — можно идти дальше."""
        if marks.guard_armed():
            return True                                   # новый процесс ещё не отметился
        mark = run.get("server") or {}
        if not mark:
            return False
        age = _since(str(mark.get("at") or ""))
        same = mark.get("proc") == PROC
        if age < STEP_MAX_S and (marks.install_busy() or (same and age < SPAWN_GRACE_S)):
            return True
        want = updates.parse_version(str(mark.get("want") or ""))
        ok = want is not None and updates.parse_version(config.INSTALLED_VERSION) == want
        run.pop("server", None)
        self.fleet_run_set(run)
        if ok:
            return False
        if mark.get("kind") == "apply":
            steps = run.get("steps") or []
            if steps and steps[-1][0] == "main":
                steps.pop()
            run["undo"] = len(steps)
            reason = notes_.SERVER_STEP_LATE if age >= STEP_MAX_S else notes_.SERVER_STEP_NOT_APPLIED
            out.merge(self._fleet_rollback_begin(run, FleetOut(), "main", reason))
        else:
            out.merge(self._fleet_server_revert_failed_run(run, notes_.SERVER_NOT_BACK))
        return True

    def fleet_server_act(self, out: FleetOut) -> FleetOut:
        """Исполнить out.server (после того, как живое сообщение показало шаг):
        apply — ступень сервера с удержанием прежнего (id хода); commit —
        прежнее прочь; revert — прежнее на место. Отказ — следующий такт."""
        if out.server == "apply":
            run_id = str(self.fleet_run().get("id") or "") or "1"
            try:
                self.apply_update(out.step, hold=run_id)      # паузу кворума шлёт сам apply_update — после скачивания
            except Exception as e:                        # noqa: BLE001 — сеть, sha256, переезд
                import logging
                logging.getLogger("awgbot.fleet").warning(
                    "набор: ступень сервера %s не запустилась: %s", getattr(out.step, "tag", "?"), e)
                return self.fleet_server_failed(str(e))
            return FleetOut()
        if out.server == "commit":
            updates.commit()                              # `awg-bot __update_commit` — запускает служба хоста
            return FleetOut()
        if out.server == "revert":
            held = self._fleet_reserve_held()
            if held:
                return self.fleet_server_revert_failed(held)
            if marks.revert_check() != 0:
                return self.fleet_server_revert_failed("прежней версии сервера AWG нет — откатывать некуда")
            updates.revert()                              # `awg-bot __update_revert` — запускает служба хоста
        return FleetOut()

    def _fleet_reserve_held(self) -> str:
        """Сервер занят резервом — причина словами; пусто — свободен.

        Откат набора вернул бы код, а со снимком данных и базу на момент
        обновления: гостевой экземпляр и зона сняты, пользователи второго
        сервера без связи; свои пользователи у второго сервера стали бы по
        возвращённой базе здешними. Человеку `awg-bot rollback` в этих случаях
        отказывает без `--force` и отдельной фразы — набор за него не решает:
        сервер остаётся на новой версии (`revert_failed` с причиной), шлюзы
        откатываются своим порядком. Установщик отказывает тем же правилом."""
        if not hasattr(self, "reserve_hosting"):
            return ""
        if self.reserve_away():
            return notes_.SERVER_HELD_AWAY.format(name=self.reserve_peer_name())
        if self.reserve_hosting():
            return notes_.SERVER_HELD_GUEST.format(name=self.reserve_peer_name())
        return ""

    def fleet_server_failed(self, reason: str) -> FleetOut:
        """Ступень сервера не запустилась (сеть GitHub, sha256, место) — сервер
        на прежнем: шаг снимается, откат того, что успели. Плановая пауза кворума,
        попрошенная под эту ступень, — снять (`qpause{dur: 0}`): лидер жив и не
        останавливается, а голосующие держали бы её весь срок, и о его смерти в
        ближайшие минуты второй сервер узнал бы только по сроку паузы."""
        if hasattr(self, "reserve_quorum_pause_cancel_sync"):
            self.reserve_quorum_pause_cancel_sync()
        with _LOCK:
            run = self.fleet_run()
            if run.get("state") != RUNNING:
                return FleetOut()
            run.pop("server", None)
            steps = run.get("steps") or []
            if steps and steps[-1][0] == "main":
                steps.pop()
            run["undo"] = len(steps)
            return self._fleet_rollback_begin(run, FleetOut(), "main", reason)

    def fleet_server_revert_failed(self, reason: str) -> FleetOut:
        """Откатить сервер нечем (прежнего кода нет) — остальные откатываются дальше."""
        with _LOCK:
            run = self.fleet_run()
            if run.get("state") != ROLLING_BACK:
                return FleetOut()
            run.pop("server", None)
            return self._fleet_server_revert_failed_run(run, reason)

    def _fleet_server_revert_failed_run(self, run: dict, reason: str) -> FleetOut:
        if "main" not in run.setdefault("revert_failed", []):
            run["revert_failed"].append("main")
        run["reason_main"] = " ".join(str(reason or "").split())[:300]
        self.fleet_run_set(run)
        return self._fleet_backward(run, FleetOut(live=True))

    # ── старт процесса: откат сервера сторожем ──────────────────────────────

    def fleet_on_start(self) -> FleetOut:
        """Сторож вернул прежнюю версию сервера (метка awg-bot.sh): уведомление; в ходе
        — снимается только последний шаг сервера (сторож вернул одну ступень),
        остальное откатывается обратным ходом. Ход разбирается один раз (метка
        помечается `taken`), метка уходит, когда уведомление доставлено: не дошло
        (Telegram недоступен — частая причина самого отката) — повторит следующий
        старт или такт набора, тем же текстом."""
        with _LOCK:
            out = FleetOut()
            mark = marks.rolled_mark()
            if not mark:
                return out
            ver, prev = str(mark.get("version") or ""), str(mark.get("prev") or config.INSTALLED_VERSION)
            minutes = marks.rolled_minutes(mark)          # окно, по которому решал установщик; нет — своё
            from awgbot.domain.services import Notification
            if mark.get("taken"):
                tag = str(mark.get("tag") or "")
            else:
                run = self.fleet_run()
                tag = (run.get("tag") if run.get("state") == RUNNING else ver) or ver
                if not marks.rolled_mark_take(mark, tag):
                    marks.drop_rolled_mark(str(mark.get("at") or ""))   # как прежде: уведомление — одна попытка
                if run.get("state") == RUNNING:
                    steps = run.get("steps") or []
                    if steps and steps[-1][0] == "main":
                        steps.pop()                       # ступень, которую вернул сторож; прежние — в удержании
                    run.pop("server", None)
                    run["undo"] = len(steps)
                    out.merge(self._fleet_rollback_begin(run, FleetOut(), "main", notes_.server_silent(minutes)))
            at = str(mark.get("at") or "")
            out.notes.insert(0, Notification(config.ADMIN_ID, notes_.server_rolled_back(tag or ver, prev, minutes),
                                             silent=True,
                                             on_sent=lambda: marks.drop_rolled_mark(at),
                                             kind=ev.evt_softwareUpdate_rolled_back))
            return out

    def fleet_rolled_pending(self) -> bool:
        """Уведомление об откате сторожем ещё не доставлено (такт набора повторит)."""
        return marks.rolled_pending()
