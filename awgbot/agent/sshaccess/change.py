"""change.py — смена порта входа: приём действием, доведение тактом `sshaccess.change`.

Задание sshd идёт до 400 с, вызов — не дольше класса «скрипт»: действие проверяет вход (`ops.py`), пишет запись
намерения (ключ `port_change`), ставит таблицу на новый порт, запускает задание и сразу отвечает состоянием. Исход
доводит один владелец — такт: ждёт задание, судит его, ставит таблицу по исходу, снимает запись и выпускает ровно
одно событие исхода в той же транзакции. Запись пишется до таблицы и задания: перезапуск агента между запуском и
записью оставил бы задание без владельца — таблицу на новом порту, sshd, может быть, на прежнем, и исход не
прозвучал бы никогда.

Итог не узнан (служба хоста перезапущена — номер задания ей неизвестен, либо ответ на запуск не пришёл) — судит факт:
задание вида ещё идёт — ждать; sshd слушает новый порт — удача; порты прочитаны, нового среди них нет (и sshd не
запущен) — отказ `interrupted`, таблица назад, и конфиг sshd, если в нём остался новый порт. Sshd не слушает ничего
(задание убито между остановкой и запуском) — сначала поднять его на прежнем порту тем же заданием, исход — после;
попыток — `REVIVE_TRIES`, не поднялся — отказ `down`: сказать «порт прежний» было бы неправдой. Порты не прочитаны — не трогается ничего, ход повторит планировщик:
возврат таблицы по незнанию — тот самый путь запереть администратора, если sshd уже перешёл.

Таблица после исхода ставится с `settled`: sshd на этом порту по факту или по итогу задания, и настройка остаётся
им, даже если таблица не встала (её доведёт сверка `firewall`). Удача ставит таблицу второй раз, хотя настройка уже на
новом порту: первая постановка была при sshd на прежнем, и правило входа из туннеля держит оба порта; прежний уходит
из него до события исхода, а не ближайшей сверкой.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Mapping

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.model import KIND, PortChange, PutHow
from awgbot.agent.sshaccess.store import Store
from awgbot.common.timeouts import JOB_START_GRACE
from awgbot.core.model import Why
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, Moment, Port, sys_text

log = logging.getLogger("awgbot.agent.sshaccess")

JOB: Final = "sshaccess.change"
RUNNING_RECHECK_S: Final = 5             # задание вида ещё идёт, а номер его не узнан: следующий взгляд на факт
REVIVE_TRIES: Final = 3                  # сколько раз поднимать sshd, который после обрыва не слушает ничего
START_GRACE_S: Final = int(JOB_START_GRACE)   # запись без номера моложе этого не судится (`common.timeouts`)

# причина исполнителя задания `sshdport` → чем кончилась смена порта (без приставки `sshd_`)
HOW: Final[Mapping[Why, PutHow]] = {
    "sshd_read": "read", "sshd_listen": "listen", "sshd_write": "write", "sshd_check": "check",
    "sshd_effective": "effective", "sshd_restart": "restart", "sshd_silent": "silent", "sshd_slow": "slow",
    "sshd_program": "program", "tool_missing": "program", "spawn": "program",
}


@dataclass(frozen=True)
class _Rec:
    raw: str
    before: int
    after: int
    job: str
    at: str


def busy() -> ApiError:
    return ApiError("busy", {"why": "job", "kind": KIND})


class Change:
    def __init__(self, *, host: Host, firewall: firewall_api.Api, store: Store, events: Emitter, timer: Timer,
                 clock: Clock) -> None:
        self._host: Final = host
        self._fw: Final = firewall
        self._store: Final = store
        self._events: Final = events
        self._timer: Final = timer
        self._clock: Final = clock
        # «запись → таблица → запуск» приёма и «забрать запись → таблица» суда такта не перемежаются: иначе возврат
        # таблицы тактом и постановка её приёмом легли бы в обратном порядке (таблица на новом, sshd на прежнем)
        self._lock: Final = threading.Lock()
        self._revived = 0                        # попыток поднять sshd у нынешней записи

    # ── запись ───────────────────────────────────────────────────────────────
    def _record(self) -> _Rec | None:
        raw = self._store.change()
        if not raw:
            return None
        try:
            d: Any = json.loads(raw)
            return _Rec(raw, int(d["from"]), int(d["to"]), str(d.get("job") or ""), str(d.get("at") or ""))
        except (ValueError, KeyError, TypeError):
            return None                              # не по форме — судить нечем; снимает её такт (`tick`)

    def current(self) -> PortChange | None:
        rec = self._record()
        if rec is None:
            return None
        return PortChange(before=Port(rec.before), after=Port(rec.after), since=Moment(rec.at))

    def _swap(self, was: str, value: str) -> bool:
        """Запись — в новое значение, только если она всё ещё та, что написана приёмом: иначе исход уже сказан."""
        with self._store.tx(immediate=True):
            if self._store.change() != was:
                return False
            self._store.change_put(value)
        return True

    @staticmethod
    def _dump(before: int, after: int, job: str, at: str) -> str:
        return json.dumps({"from": before, "to": after, "job": job, "at": at}, sort_keys=True)

    # ── приём ────────────────────────────────────────────────────────────────
    def refuse_if_running(self) -> None:
        if self._record() is not None:
            self._timer.wake(JOB)                    # ход такта мог потеряться — «уже идёт» его и будит
            raise busy()

    def accept(self, old: Port, port: Port) -> None:
        """Записать намерение, поставить таблицу, запустить задание. Отказ таблицы или незапущенное задание —
        запись снята, таблица на прежнем, отказ наверх; ответ на запуск не пришёл — запись стоит, отказ наверх."""
        with self._lock:
            self._accept(old, port)

    def _accept(self, old: Port, port: Port) -> None:
        first = self._dump(int(old), int(port), "", self._clock.moment())
        with self._store.tx(immediate=True):
            self.refuse_if_running()                 # второе нажатие успело между проверкой и записью
            self._store.change_put(first)
        try:
            try:
                self._fw.ssh_port_put(port)          # таблица открывает новый порт до перезапуска sshd
            except BaseException:
                self._drop(first)
                raise
            # задание — только по той же записи, и она молодеет: приём мог затянуться дольше срока молодой записи, и
            # такт уже признал смену прерванной (таблица назад) — тогда sshd на новом порту был бы за закрытой
            # таблицей. Обновлённую запись такт не судит до конца вызова запуска (класс «скрипт» короче срока)
            starting = self._dump(int(old), int(port), "", self._clock.moment())
            if not self._swap(first, starting):
                log.warning("sshd: смена на %s рассужена тактом до запуска — задание не запускается", int(port))
                return
            try:
                job = self._host.port_start(int(port))
            except HostRefused as e:
                if not unsure(e.refusal):
                    # не начато: sshd на прежнем — таблицу назад, запись снять
                    self._table(old, "задание не начато")
                    self._drop(starting)
                raise
            self._swap(starting, self._dump(int(old), int(port), job, self._clock.moment()))
        finally:
            # будит в любом исходе: своего расписания у такта нет, и запись без хода стояла бы до перезапуска агента
            self._timer.wake(JOB)

    def _drop(self, was: str) -> None:
        try:
            self._swap(was, "")
        except Exception as gone:                    # noqa: BLE001 — первичен отказ, который несём наверх
            log.warning("sshd: запись смены порта не снята после отказа: %s", gone)

    def _table(self, port: Port, why: str) -> None:
        try:
            self._fw.ssh_port_put(port, settled=True)
        except (HostRefused, ApiError) as e:
            log.warning("sshd: таблица на %s не встала (%s; доведёт сверка): %s", int(port), why, e)

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> Moment | None:
        """Такт `sshaccess.change`: довести принятую смену до одного исхода."""
        rec = self._record()
        if rec is None:
            raw = self._store.change()
            if raw and self._swap(raw, ""):
                # пишет её только этот модуль: не по форме — судить нечем; снимается один раз, строкой журнала
                log.warning("sshd: запись смены порта не по форме — снята: %r", raw[:120])
            return None
        if not rec.job:
            if self._young(rec):
                return self._later(RUNNING_RECHECK_S)
            return self._by_fact(rec)
        try:
            ran, result = self._host.port_wait(rec.job)
        except HostRefused as e:
            r = e.refusal
            if r.code == "invalid" and r.why == "unknown":
                return self._by_fact(rec)
            raise                                    # временно или исход не узнан — ход повторит планировщик
        if ran.end == "ok":
            self._done(rec)
            return None
        how: PutHow = "slow" if ran.end == "timeout" else HOW.get(ran.why or "unknown", "program")
        path = None if result is None or result.path is None else str(result.path)
        os_ = " ".join(x for x in (path, " ".join((ran.text or "").split())) if x)
        # отказ задания — не «sshd на прежнем»: откатный перезапуск мог не встать. Таблица — туда, где sshd слушает
        # по факту; порты не прочитаны — отказ наверх, не трогается ничего (ход повторит планировщик)
        ports = {int(p) for p in self._host.listening()}
        if rec.after in ports:
            # факт: порт сменён — исход тот же, что у потерянного итога на новом порту; отказ задания — строкой журнала
            log.warning("sshd: задание смены порта кончилось отказом (%s %s), но sshd слушает новый порт %s — смена "
                        "состоялась, таблица на нём", how, os_, rec.after)
            self._done(rec)
        else:
            self._failed(rec, how, os_)
        return None

    def _young(self, rec: _Rec) -> bool:
        try:
            at = datetime.fromisoformat(rec.at)
        except ValueError:
            return False
        return (self._clock.now() - at).total_seconds() < START_GRACE_S

    def _later(self, seconds: int) -> Moment:
        return self._clock.moment(self._clock.now() + timedelta(seconds=seconds))

    def _by_fact(self, rec: _Rec) -> Moment | None:
        """Итог не узнан: судит, где слушает sshd. Не прочитать — отказ наверх, не трогается ничего."""
        if self._host.changing():
            return self._later(RUNNING_RECHECK_S)
        ports = {int(p) for p in self._host.listening()}
        if rec.job:
            return self._judge(rec, ports)
        # запись без номера: приём, может быть, ещё идёт — суд не ждёт его, а приходит следующим ходом
        if not self._lock.acquire(blocking=False):
            return self._later(RUNNING_RECHECK_S)
        try:
            # запись забирается до таблицы: приём, обновив её, задание уже не запустит
            claimed = json.dumps({**json.loads(rec.raw), "judged": self._clock.moment()}, sort_keys=True)
            if not self._swap(rec.raw, claimed):
                return None
            return self._judge(_Rec(claimed, rec.before, rec.after, rec.job, rec.at), ports)
        finally:
            self._lock.release()

    def _judge(self, rec: _Rec, ports: set[int]) -> Moment | None:
        if rec.after in ports:
            self._done(rec)
        elif ports:
            self._failed(rec, "interrupted", "")
        elif self._revive(rec):
            return self._later(RUNNING_RECHECK_S)
        else:
            self._failed(rec, "down", "")
        return None

    def _revive(self, rec: _Rec) -> bool:
        """Sshd не слушает ничего: задание убито между остановкой и запуском, и новых входов нет вовсе. Поднимает его
        на прежнем порту то же задание (конфиги, drop-in сокета, перезапуск); запись стоит, судит следующий ход. Ответ
        — запущено ли; попытки кончились или задание не принято — `False`. Отказ на время — наверх, запись стоит."""
        if self._revived >= REVIVE_TRIES:
            log.error("sshd: после прерванной смены порта не слушает ничего, поднять на %s не вышло", rec.before)
            return False
        self._table(Port(rec.before), "sshd не слушает")
        try:
            self._host.port_start(rec.before)
        except HostRefused as e:
            if later(e.refusal):
                raise
            log.error("sshd: после прерванной смены порта не слушает ничего, задание не принято: %s", e)
            return False
        self._revived += 1
        log.warning("sshd: смена порта на %s прервана, sshd не слушает ничего — поднимаю на порту %s", rec.after,
                    rec.before)
        return True

    def _done(self, rec: _Rec) -> None:
        self._table(Port(rec.after), "смена удалась")
        if self._settle(rec, "done", {"before": rec.before, "after": rec.after}):
            log.info("sshd: порт %s → %s", rec.before, rec.after)

    def _failed(self, rec: _Rec, how: PutHow, os: str) -> None:
        self._table(Port(rec.before), "sshd порт не принял")
        if how == "interrupted":
            self._conf_back(rec)
        fields: dict[str, object] = {"before": rec.before, "after": rec.after, "reason": how}
        if os:
            fields["os"] = sys_text(os, OS_TEXT_MAX)
        if self._settle(rec, "failed", fields):
            log.warning("sshd: порт %s не принят (%s), таблица на %s", rec.after, how, rec.before)

    def _conf_back(self, rec: _Rec) -> None:
        """Задание убито между записью конфига и перезапуском sshd: слушает прежний порт, а конфиг называет новый — и
        первый же перезапуск sshd (обновление пакета, загрузка) закрыл бы вход таблицей прежнего порта. Возвращает конфиг
        то же задание; исход его не судится: sshd и таблица уже на прежнем. Отказ на время — наверх, запись стоит."""
        try:
            conf = {int(p) for p in self._host.effective()}
            if rec.after not in conf or rec.before in conf:
                return
            self._host.port_start(rec.before)
        except HostRefused as e:
            if later(e.refusal):
                raise
            log.error("sshd: смена порта на %s прервана, конфиг на порт %s не возвращён: %s", rec.after, rec.before, e)
            return
        log.warning("sshd: смена порта на %s прервана после записи конфига — конфиг возвращается на порт %s", rec.after,
                    rec.before)

    def _settle(self, rec: _Rec, variant: str, fields: dict[str, object]) -> bool:
        """Запись снять и событие исхода — одной транзакцией; запись уже не та — ни того, ни другого."""
        with self._store.tx(immediate=True):
            if self._store.change() != rec.raw:
                return False
            self._store.change_put("")
            self._revived = 0
            self._events.emit(ev.evt_firewall_ssh_port_change, variant, fields)
        return True


__all__ = ["Change", "HOW", "JOB", "REVIVE_TRIES", "START_GRACE_S", "busy"]
