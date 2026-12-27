"""change.py — смена порта sshd шлюза: приём действием (`port.py`), доведение тактом `gw.sshaccess.change`.

Задание sshd идёт до 400 с, вызов — не дольше класса «скрипт»: действие под замком модуля проверяет вход, пишет
запись намерения (ключ `port_change`), записывает порт в `firewall.env` и перевыставляет обвязку, запускает задание
и сразу отвечает состоянием. Исход доводит один владелец — такт: ждёт задание **без замка** (шаг монитора `follow`
и действия из чата и терминала в это время не стоят), судит под замком: удача — отметка `port_seen` (своя смена —
такт монитора о ней не скажет), запись снята и событие `done` одной транзакцией; отказ — файл и таблица к прежнему
порту, запись снята и `failed`. Замок такт берёт без ожидания: занят (идёт приём, шаг монитора или иное действие) —
ход позже. Так «запись → файл и таблица → запуск» приёма и «итог → возврат» такта не перемежаются: иначе возврат
таблицы тактом и постановка её приёмом легли бы в обратном порядке (таблица на новом, sshd на прежнем).

Запись пишется до файла и задания: перезапуск агента между запуском и записью оставил бы задание без владельца —
таблицу на новом порту, sshd, может быть, на прежнем, и исход не прозвучал бы никогда.

Итог не узнан (служба хоста перезапущена — номер задания ей неизвестен, либо ответ на запуск не пришёл) — судит факт:
задание вида ещё идёт — ждать; sshd слушает новый порт — удача; порты прочитаны, нового среди них нет (и sshd не
запущен) — отказ `interrupted`, файл и таблица назад, и конфиг sshd, если в нём остался новый порт. Sshd не слушает
ничего (задание убито между остановкой и запуском) — сначала поднять его на прежнем порту тем же заданием, исход —
после; попыток — `REVIVE_TRIES`, не поднялся — отказ `down`. Порты не прочитаны — не трогается ничего, ход повторит планировщик: возврат таблицы по незнанию — тот самый путь запереть администратора, если sshd уже перешёл. Отказ
задания — тоже не «sshd на прежнем» (откатный перезапуск мог не встать): sshd слушает новый порт — смена состоялась,
исход `done`, отказ задания — строкой журнала.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Final, Mapping

from awgbot.agent.gw.sshaccess.ctx import Ctx, reassert_refusal
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.kernel.sched import Timer
from awgbot.agent.sshaccess.model import KIND, PortChange, PutHow
from awgbot.common.timeouts import JOB_START_GRACE
from awgbot.core.fw.model import GwLocal
from awgbot.core.model import Why
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, Moment, Port, sys_text

log = logging.getLogger("awgbot.agent.gw.sshaccess")

JOB: Final = "gw.sshaccess.change"
RUNNING_RECHECK_S: Final = 5             # задание ещё идёт либо замок занят: следующий взгляд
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
    def __init__(self, ctx: Ctx, *, timer: Timer, clock: Clock) -> None:
        self._ctx: Final = ctx
        self._timer: Final = timer
        self._clock: Final = clock
        self._revived = 0                        # попыток поднять sshd у нынешней записи
        self._stood = ""                         # запись, для которой таблица уже возвращена на прежний порт

    # ── запись ───────────────────────────────────────────────────────────────
    def _record(self) -> tuple[str, _Rec | None]:
        """Сырое значение записи и она по форме (`None` — пусто или не по форме) — одним чтением."""
        raw = self._ctx.store.change()
        if not raw:
            return raw, None
        try:
            d: Any = json.loads(raw)
            return raw, _Rec(raw, int(d["from"]), int(d["to"]), str(d.get("job") or ""), str(d.get("at") or ""))
        except (ValueError, KeyError, TypeError):
            return raw, None                         # не по форме — судить нечем; снимает её такт (`tick`)

    def current(self) -> PortChange | None:
        _, rec = self._record()
        if rec is None:
            return None
        return PortChange(before=Port(rec.before), after=Port(rec.after), since=Moment(rec.at))

    def _swap(self, was: str, value: str) -> bool:
        """Запись — в новое значение, только если она всё ещё та, что написана приёмом: иначе исход уже сказан."""
        store = self._ctx.store
        with store.tx(immediate=True):
            if store.change() != was:
                return False
            store.change_put(value)
        return True

    @staticmethod
    def _dump(before: int, after: int, job: str, at: str) -> str:
        return json.dumps({"from": before, "to": after, "job": job, "at": at}, sort_keys=True)

    # ── приём (под замком модуля — его держит действие) ──────────────────────
    def refuse_if_running(self) -> None:
        if self._record()[1] is not None:
            self._timer.wake(JOB)                    # ход такта мог потеряться — «уже идёт» его и будит
            raise busy()

    def accept(self, old: int, port: int) -> None:
        """Записать намерение, файл и перевыставить обвязку, запустить задание. Отказ файла или перевыставления —
        файл назад, запись снята, отказ наверх; задание не начато — файл и таблица назад, запись снята; ответ на
        запуск не пришёл — запись стоит (рассудит такт по факту), отказ наверх."""
        first = self._dump(old, port, "", self._clock.moment())
        with self._ctx.store.tx(immediate=True):
            self._ctx.store.change_put(first)
        try:
            try:
                self._forward(old, port)
            except BaseException:
                self._drop(first)
                raise
            # срок записи без номера отсчитывается от запуска задания, а не от начала приёма: перевыставление
            # обвязки (класс «скрипт») съело бы его, и такт рассудил бы смену прерванной, пока задание ещё заводится
            starting = self._dump(old, port, "", self._clock.moment())
            if not self._swap(first, starting):
                log.warning("sshd шлюза: смена на %s рассужена до запуска — задание не запускается", port)
                return
            try:
                job = self._ctx.host.port_start(port)
            except HostRefused as e:
                if not unsure(e.refusal):
                    # не начато: sshd на прежнем — файл и таблицу назад, запись снять
                    self._back(old)
                    self._drop(starting)
                raise
            self._swap(starting, self._dump(old, port, job, self._clock.moment()))
        finally:
            # будит в любом исходе: своего расписания у такта нет, и запись без хода стояла бы до перезапуска агента
            self._timer.wake(JOB)

    def _forward(self, old: int, port: int) -> None:
        """Таблица открывает новый порт до перезапуска sshd: файл, затем перевыставление; не прошло — файл назад."""
        c = self._ctx
        c.host.local_put(GwLocal(ssh_port=Port(port)))
        try:
            got = c.reassert("ssh_port")
        except (HostRefused, ApiError):
            self._file_back(old)
            self._retry_soon()
            raise
        if got.state != "done":
            self._file_back(old)
            self._retry_soon()                       # `timeout`: скрипт доставит таблицу нового порта при файле прежнего
            raise reassert_refusal(got)

    def _drop(self, was: str) -> None:
        try:
            self._swap(was, "")
        except Exception as gone:                    # noqa: BLE001 — первичен отказ, который несём наверх
            log.warning("шлюз: запись смены порта не снята после отказа: %s", gone)

    def _file_back(self, old: int) -> bool:
        try:
            self._ctx.host.local_put(GwLocal(ssh_port=Port(old)))
            return True
        except HostRefused as e:
            log.warning("шлюз: порт в firewall.env не возвращён на %s: %s", old, e)
            return False

    def _retry_soon(self) -> None:
        """Таблица могла остаться не на порту sshd при файле, уже равном ему: ближайший шаг монитора повторяет
        перевыставление сразу, а не через срок повтора (`follow.RETRY_S`) — иначе новых входов нет до 10 минут."""
        self._ctx.last_reassert = float("-inf")

    def _back(self, old: int) -> bool:
        """sshd порт не принял — таблица к прежнему порту: файл и перевыставление. Ответ — встала ли; не встала —
        строка журнала, её доведёт ближайший шаг монитора (порт как факт, без срока повтора)."""
        filed = self._file_back(old)
        try:
            got = self._ctx.reassert("ssh_port")
            if got.state == "done":
                return filed
            log.warning("шлюз: таблица после отказа sshd не возвращена: %s %s", got.state, got.why)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: таблица после отказа sshd не возвращена: %s", e)
        self._retry_soon()
        return False

    def _back_once(self, rec: _Rec) -> bool:
        """То же для записи смены: вставшая таблица второй раз не перевыставляется — попыток поднять sshd бывает
        несколько, а каждое перевыставление — прогон скрипта обвязки."""
        if self._stood != rec.raw:
            self._stood = rec.raw if self._back(rec.before) else ""
        return self._stood == rec.raw

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> Moment | None:
        """Такт `gw.sshaccess.change`: довести принятую смену до одного исхода."""
        raw, rec = self._record()
        if rec is None:
            if raw and self._swap(raw, ""):
                # пишет её только этот модуль: не по форме — судить нечем; снимается один раз, строкой журнала
                log.warning("шлюз: запись смены порта не по форме — снята: %r", raw[:120])
            return None
        if not rec.job:
            if self._young(rec):
                return self._later()
            return self._by_fact(rec)
        try:
            ran, result = self._ctx.host.port_wait(rec.job)      # без замка: ожидание до срока задания
        except HostRefused as e:
            r = e.refusal
            if r.code == "invalid" and r.why == "unknown":
                return self._by_fact(rec)
            raise                                    # временно или исход не узнан — ход повторит планировщик
        if ran.end == "ok":
            return self._locked(rec, lambda: self._done(rec))
        how: PutHow = "slow" if ran.end == "timeout" else HOW.get(ran.why or "unknown", "program")
        path = None if result is None or result.path is None else str(result.path)
        os_ = " ".join(x for x in (path, " ".join((ran.text or "").split())) if x)
        return self._locked(rec, lambda: self._judge(rec, how, os_))

    def _young(self, rec: _Rec) -> bool:
        try:
            at = datetime.fromisoformat(rec.at)
        except ValueError:
            return False
        return (self._clock.now() - at).total_seconds() < START_GRACE_S

    def _later(self) -> Moment:
        return self._clock.moment(self._clock.now() + timedelta(seconds=RUNNING_RECHECK_S))

    def _by_fact(self, rec: _Rec) -> Moment | None:
        """Итог не узнан: задание вида идёт — ждать; иначе судит, где слушает sshd."""
        if self._ctx.host.changing():
            return self._later()
        return self._locked(rec, lambda: self._judge(rec, "interrupted", ""))

    def _locked(self, rec: _Rec, judge: Callable[[], Moment | None]) -> Moment | None:
        """Суд — под замком модуля, взятым без ожидания: занят — ход позже. Запись уже не та — судить нечего."""
        lock = self._ctx.lock
        if not lock.acquire(blocking=False):
            return self._later()
        try:
            if self._ctx.store.change() == rec.raw:
                return judge()
        finally:
            lock.release()
        return None

    def _judge(self, rec: _Rec, how: PutHow, os: str) -> Moment | None:
        """Таблица — туда, где sshd слушает по факту; порты не прочитаны — отказ наверх, не трогается ничего."""
        ports = {int(p) for p in self._ctx.host.listening()}
        if rec.after in ports:
            if how != "interrupted":
                # факт: порт сменён — исход тот же, что у потерянного итога на новом порту
                log.warning("sshd шлюза: задание смены порта кончилось отказом (%s %s), но sshd слушает новый "
                            "порт %s — смена состоялась", how, os, rec.after)
            self._done(rec)
        elif how != "interrupted" or ports:
            self._failed(rec, how, os)
        elif self._revive(rec):
            return self._later()
        else:
            self._failed(rec, "down", "")
        return None

    def _revive(self, rec: _Rec) -> bool:
        """Sshd не слушает ничего: задание убито между остановкой и запуском, и новых входов нет вовсе. Поднимает его
        на прежнем порту то же задание (конфиги, drop-in сокета, перезапуск); запись стоит, судит следующий ход. Ответ
        — запущено ли; попытки кончились или задание не принято — `False`. Отказ на время — наверх, запись стоит."""
        if self._revived >= REVIVE_TRIES:
            log.error("sshd шлюза: после прерванной смены порта не слушает ничего, поднять на %s не вышло", rec.before)
            return False
        self._back_once(rec)
        try:
            self._ctx.host.port_start(rec.before)
        except HostRefused as e:
            if later(e.refusal):
                raise
            log.error("sshd шлюза: после прерванной смены порта не слушает ничего, задание не принято: %s", e)
            return False
        self._revived += 1
        log.warning("sshd шлюза: смена порта на %s прервана, sshd не слушает ничего — поднимаю на порту %s", rec.after,
                    rec.before)
        return True

    def _done(self, rec: _Rec) -> None:
        c = self._ctx
        fields: dict[str, object] = {"before": rec.before, "after": rec.after}
        lan = self._lan_addr()
        if lan:
            fields["lan_addr"] = lan                 # его человек вписывает в проброс порта на роутере
        with c.store.tx(immediate=True):
            if c.store.change() != rec.raw:
                return
            c.store.port_seen_put(rec.after)         # сменили сами — такт монитора об этом не скажет
            c.store.change_put("")
            self._revived = 0
            c.events.emit(ev.evt_gateway_ssh_port_change, "done", fields)
        log.info("sshd шлюза: порт %s → %s", rec.before, rec.after)

    def _lan_addr(self) -> str | None:
        """Адрес шлюза в локальной сети по последнему обходу (`gw.host.plumbing`); не узнать — `None`."""
        try:
            addr = self._ctx.gwhost.plumbing().lan_addr
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: адрес в локальной сети не прочитан: %s", e)
            return None
        return str(addr) if addr else None

    def _conf_back(self, rec: _Rec) -> None:
        """Задание убито между записью конфига и перезапуском sshd: слушает прежний порт, а конфиг называет новый — и
        первый же перезапуск sshd (обновление пакета, загрузка) закрыл бы вход таблицей прежнего порта. Возвращает конфиг
        то же задание; исход его не судится: sshd и таблица уже на прежнем. Отказ на время — наверх, запись стоит."""
        try:
            conf = {int(p) for p in self._ctx.host.effective()}
            if rec.after not in conf or rec.before in conf:
                return
            self._ctx.host.port_start(rec.before)
        except HostRefused as e:
            if later(e.refusal):
                raise
            log.error("sshd шлюза: смена порта на %s прервана, конфиг на порт %s не возвращён: %s", rec.after, rec.before, e)
            return
        log.warning("sshd шлюза: смена порта на %s прервана после записи конфига — конфиг возвращается на порт %s", rec.after,
                    rec.before)

    def _failed(self, rec: _Rec, how: PutHow, os: str) -> None:
        stood = self._back_once(rec)
        if how == "interrupted":
            self._conf_back(rec)
        fields: dict[str, object] = {"before": rec.before, "after": rec.after, "reason": how}
        if os:
            fields["os"] = sys_text(os, OS_TEXT_MAX)
        c = self._ctx
        with c.store.tx(immediate=True):
            if c.store.change() != rec.raw:
                return
            c.store.change_put("")
            self._revived = 0
            c.events.emit(ev.evt_gateway_ssh_port_change, "failed", fields)
        if stood:
            log.warning("sshd шлюза: порт %s не принят (%s), таблица на %s", rec.after, how, rec.before)
        else:
            log.warning("sshd шлюза: порт %s не принят (%s), таблица к порту %s не вернулась — повторит шаг монитора",
                        rec.after, how, rec.before)


__all__ = ["Change", "HOW", "JOB", "REVIVE_TRIES", "RUNNING_RECHECK_S", "START_GRACE_S", "busy"]
