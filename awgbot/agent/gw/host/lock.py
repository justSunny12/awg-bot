"""lock.py — замок применения и перевыставление обвязки (перезапуск её юнита).

Документ конфигурации (транзакции env + link и аплинка) применяется тем же скриптом через тот же юнит, что и
перевыставление: вперемешку прогоны переписывали бы юнит друг другу посреди прогона. Поэтому внутри процесса
все транзакции постановки и перевыставление идут под одним замком применения; между процессами (ручной запуск,
юнит, задания службы хоста) прогоны разводит замок обвязки у службы хоста.

Перевыставление — единственный путь к перезапуску юнита обвязки: под замком применения без ожидания (идёт
применение — включение VPN-транзита минуты стоит на apt, и перезапуск юнита посреди него убил бы dpkg), обвязка
запускается (запущена извне: прогон идёт или запуск ждёт очереди systemd) — тоже «занято». Отметка последнего
перевыставления — монотонными часами, общая с тактом (поводом такта — не чаще `REASSERT_GAP_S`) и с применением
документа; до первого перевыставления окно открыто (на свежезагруженном шлюзе ноль монотонных часов не откладывал бы первое).

Состояние юнита обвязки переводится в слово модуля здесь одним правилом (`unit_state`) — для замка, ожидания
транзакций, обхода и первого такта монитора: «запускается» — и `activating`, и `inactive` / `failed` с заданием
systemd. После загрузки запуск обвязки стоит в очереди за подъёмом аплинка, юнит при этом `inactive`; перевыставление
поверх такого запуска или замер до него судили бы о шлюзе, которого ещё нет. Упавший прогон, ждущий своего
перезапуска (`awaits_restart`), — `failed`, хотя systemd зовёт его `activating`: прогона нет, и перевыставление
(«🚑 Восстановить», документ с сервера) должно идти, а первый такт — замерять.

Прогон после отказа (`retrying`: `activating` с заданием, systemd уже перезапускал юнит сам — `NRestarts` > 0; сюда же
короткое `auto-restart-queued`, где задание уже стоит) — прогон идёт: замок и ожидание транзакций держат его так же, как
`activating` (`RUNNING`), перевыставление поверх него не идёт. Но обвязка уже падала: проверка и замечания зовут его
«не удался», а первый такт его не ждёт. В прогоне `Result` уже `success`, поэтому отличить его можно только по
счётчику. Ручной перезапуск посреди прогона счётчик обнуляет (`activating`); в паузе — по версии systemd: до 256
счётчик держится (`retrying`), с 257 обнуляется (`activating`). Оба слова — `RUNNING`, исход для замка один. Счётчик не
узнан — прежнее правило: `activating`.

Состояние юнита читается вызовом службы хоста — отдельного процесса с отказами «занято», сроком вызова и своим
перезапуском. «Не узнать» (`unknown`) — не «юнит закончил»: ожидание транзакции опрашивает дальше до срока, итог
«не узнать» после срока — как «запускается» (своё не откатывать), перевыставление при непрочитанном юните — «занято»
(`HOLD`) своим кодом `unit_unread`, не «запускается». Иначе один отказ опроса посреди apt — перезапуск юнита поверх
идущего прогона.

Поздний `active` после перезапуска значит «прошёл по новым строкам», только если есть свидетельство, что перезапуск
начат: служба хоста сама назвала срез своего вызова (`timeout{why: unit}` — она сняла `systemctl` по сроку, задание
systemd идёт) либо юнит после вызова прочитан запускающимся — `activating` или `retrying` (прогон под замком обвязки
идёт по строкам, стоящим в юните). Такой исход — `Reasserted("timeout")` без отметки: вызывающий может ждать юнит и
судить по нему. Прочий `timeout` (срок вызова у агента, иной источник) и обрыв — исход не узнан (`unsure`): задание
systemd переживает гибель клиента `systemctl`, и откат с новым перезапуском встал бы поверх идущего прогона. Поэтому
сначала ждём юнит: запускается — `timeout`; не узнать до срока — `timeout` с отметкой `UNSURE` («начат ли — не узнано»,
поздний `active` по нему не повышается); `failed` / `inactive` — отказ (юнит закончил, откат безопасен); `active` —
неизвестно, был ли перезапуск: один повтор (перезапуск неработающего oneshot безопасен), а после повтора — снова
`UNSURE`: неузнанное отказом не называем.

Вне транзакции («🚑», такт, соседи) юнит не ждём и не повторяем: одно чтение после неузнанного исхода. Повтор там —
следующий такт (повод или долг стоят) либо человек; ожидание и повтор внутри вызова держали бы замок применения
дольше срока вызывающего.

Замок применения считает свои взятия: обход такта идёт без него, и отпечатки стоящих конфигов, прочитанные
посреди транзакции или до неё, а записанные после, назвали бы то, что транзакция уже сменила или откатила. По
счётчику и занятости замка факты такта решают, чьему отпечатку верить (`facts.py`).

Долг перевыставления (`store.owed`) живёт здесь же и держится в памяти поверх базы: пишет его только этот объект, а
такт спрашивает о нём каждые несколько минут — база читается один раз за жизнь процесса. Снимает его любой
перевыставивший прогон (транзакция, откат, такт, «🚑»); снять не удалось (база занята) — одно лишнее
перевыставление тактом.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, TypeVar

from awgbot.agent.gw.host._host import Rig
from awgbot.agent.gw.host.model import (ACTIVATING, APPLYING, REASSERT_GAP_S, RETRYING, UNIT_UNREAD, UNSURE, ReassertWhy,
                                        Reasserted, UnitState)
from awgbot.agent.gw.host.store import Store, WriteFailed
from awgbot.agent.kernel.host import HostRefused, unsure
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState as CoreUnit
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, sys_text

log = logging.getLogger("awgbot.gateway")
H = TypeVar("H")

POLL_S: Final = 5                      # опрос юнита обвязки, пока обвязка запускается (`activating`)
_ACTIVE: Final[dict[str, UnitState]] = {"active": "active", "reloading": "active", "activating": "activating",
                                        "inactive": "inactive", "deactivating": "inactive", "failed": "failed"}
# прогон идёт: первый (`activating`) или после отказа (`retrying`) — поверх него не перезапускают, а поздний `active`
# после своего перезапуска — свидетельство, что прогон начат
RUNNING: Final[frozenset[UnitState]] = frozenset({"activating", "retrying"})
# прогон идёт или юнит не узнать — перезапуск не идёт, ожидание не кончается (упавший прогон в паузе перед
# перезапуском сюда не входит: `unit_state` зовёт его `failed`)
HOLD: Final[frozenset[UnitState]] = RUNNING | {"unknown"}


def awaits_restart(got: CoreUnit) -> bool:
    """Упавший прогон ждёт своего перезапуска. Юнит обвязки после отказа перезапускается сам (`Restart=on-failure`,
    пауза `RestartSec`), и в паузе systemd показывает не `failed`, а `activating` с итогом отказа. От идущего
    прогона его отличают задание и итог: прогон всегда идёт под заданием systemd (запуск, перезапуск по паузе — тоже
    задание), а новый запуск сбрасывает итог в `success`. При обвязке, падающей на каждом прогоне, юнит почти всё
    время именно здесь."""
    return got.active == "activating" and not got.job and got.result not in ("success", "")


def unit_state(got: CoreUnit | None) -> UnitState:
    """Слово модуля о юните обвязки: `None` — не узнать; остановленный юнит с заданием systemd — «запускается»
    (задание у работающего юнита — перезапуск или остановка — ничего не меняет); упавший прогон, ждущий
    перезапуска, — `failed`; прогон после отказа (с заданием, `restarts` > 0) — `retrying`."""
    if got is None:
        return "unknown"
    if awaits_restart(got):
        return "failed"
    if got.active == "activating" and got.job and got.restarts:
        return "retrying"
    word = _ACTIVE.get(str(got.active), "unknown")
    return "activating" if word in ("inactive", "failed") and got.job else word


def busy(why: str) -> ApiError:
    """«Ничего не тронуто»: идёт применение или юнит ещё запускается."""
    return ApiError("busy", {"why": why})


def held(state: UnitState) -> ApiError:
    """«Ничего не тронуто» при юните в `HOLD` — своим кодом на каждое слово: непрочитанный юнит — не «запускается»
    (не узнать ≠ запущено); прогон после отказа — свой код `retrying`: для вызывающего он значит то же, что
    `activating` («прогон идёт, подожди»), но человеку после тревоги о неудавшемся прогоне «ещё запускается»
    противоречило бы ей."""
    return busy(UNIT_UNREAD if state == "unknown" else RETRYING if state == "retrying" else ACTIVATING)


class ApplyLock:
    """Замок применения со счётчиком взятий. Счётчик растёт под самим замком, до его отпускания: читающий сначала
    счётчик, потом занятость не пропустит взятия между двумя своими взглядами."""

    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._taken = 0

    def acquire(self, blocking: bool = True) -> bool:
        got = self._lock.acquire(blocking)
        if got:
            self._taken += 1
        return got

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def mark(self) -> int | None:
        """Отметка начала обхода: число взятий; замок занят — `None` (обход идёт посреди транзакции)."""
        taken = self._taken
        return None if self._lock.locked() else taken

    def calm(self, mark: int | None) -> bool:
        """С отметки `mark` замок ни разу не брался и сейчас свободен."""
        taken = self._taken
        return mark is not None and taken == mark and not self._lock.locked()


class Reasserter:
    """Замок применения, отметка перевыставления и сам перезапуск юнита обвязки."""

    def __init__(self, *, rig: Rig, store: Store, monotonic: Callable[[], float],
                 sleep: Callable[[float], None]) -> None:
        self._rig: Final = rig
        self._store: Final = store
        self._monotonic: Final = monotonic
        self._sleep: Final = sleep
        self.lock: Final = ApplyLock()            # замок применения процесса
        self._last: float | None = None
        self._owed: bool = store.owed()           # долг в памяти поверх базы: база — при сборке, до потоков

    # ── отметка ─────────────────────────────────────────────────────────────
    def mark(self) -> None:
        """Перевыставление начато (своё или транзакцией документа): окно троттлинга — с этого момента."""
        self._last = self._monotonic()

    def due(self) -> bool:
        """Прошло ли окно с последнего перевыставления."""
        return self._last is None or self._monotonic() - self._last >= REASSERT_GAP_S

    # ── долг перевыставления ────────────────────────────────────────────────
    def owed(self) -> bool:
        """Стоит ли долг: память, прочитанная из базы в конструкторе (пишет долг только этот объект); первое чтение
        посреди работы могло бы затереть долг, поставленный транзакцией другого потока."""
        return self._owed

    def owe(self, at: Moment) -> None:
        """Поставить долг; не прошло в базу — `WriteFailed` (вызывающий хоста ещё не трогал)."""
        self._store.owed_put(at)
        self._owed = True

    def paid(self) -> None:
        """Обвязка перевыставлена — долг снят; не снялся — одно лишнее перевыставление тактом."""
        if not self.owed():
            return
        try:
            self._store.owed_drop()
        except WriteFailed as e:
            log.warning("gateway: долг перевыставления обвязки не снят: %s", e)
            return
        self._owed = False

    # ── юнит обвязки ────────────────────────────────────────────────────────
    def unit(self) -> CoreUnit | None:
        """Юнит обвязки со слов systemd — одно чтение; служба хоста или systemd не ответили — `None`."""
        try:
            got = self._rig.unit_state()
        except HostRefused:
            return None
        return got if (got.active or got.file_state or got.result) else None

    def unit_active(self) -> UnitState:
        """Юнит обвязки сейчас словом модуля (`unit_state`); не узнать — `unknown`."""
        return unit_state(self.unit())

    def settled(self, limit: float) -> UnitState:
        """Подождать, пока обвязка запускается (до `limit` секунд, опрос раз в `POLL_S`); «не узнать» ожидание не
        кончает — опрос идёт до срока. Ответ — итоговое состояние юнита (`activating` или `unknown` — не дождались;
        `retrying` — тоже). `HOLD` — не дождались; внутри него `RUNNING` — прогон идёт, `unknown` — не узнать:
        перезапуск и транзакции делят их по-разному."""
        deadline = self._monotonic() + limit
        state = self.unit_active()
        while state in HOLD and self._monotonic() < deadline:
            self._sleep(POLL_S)
            state = self.unit_active()
        return state

    # ── перевыставление ─────────────────────────────────────────────────────
    def run(self, limit: float, *, again: bool = True) -> Reasserted:
        """Перезапуск юнита обвязки без замка (его держит вызывающий). Служба хоста сняла его по сроку своего
        вызова (`timeout{why: unit}`) — `timeout`: юнит ещё работает, своё поверх не откатывать. Исход вызова не
        узнан — см. шапку: юнит ждём до `limit` секунд (`0` — одно чтение); запускается — `timeout`, не узнать —
        `timeout{UNSURE}`, закончил не `active` — `failed`, `active` — один повтор (`again`), без него —
        `timeout{UNSURE}`. Перевыставлено — долг снят."""
        deadline = self._monotonic() + limit
        try:
            got = outcome(self._rig.gw_reassert())
        except HostRefused as e:
            r = e.refusal
            if r.code == "timeout" and r.why == "unit":
                return Reasserted("timeout", detail=r.detail)
            failed = Reasserted("failed", why=(r.why or r.code)[:32], detail=r.detail)
            if not unsure(r):
                return failed
            state = self.settled(max(0.0, deadline - self._monotonic()))
            # прогон идёт: и `retrying` — systemd до 256 держит счётчик через «🚑» в паузе
            if state in RUNNING:
                return Reasserted("timeout", detail=r.detail)
            if state == "unknown" or (state == "active" and not again):
                return Reasserted("timeout", why=UNSURE, detail=r.detail)
            if state != "active":
                return failed
            log.warning("gateway: исход перезапуска обвязки не узнан (%s), юнит стоит — перезапускаю ещё раз", r.why)
            return self.run(max(0.0, deadline - self._monotonic()), again=False)
        if got.state == "done":
            self.paid()
        return got

    def reassert(self, why: ReassertWhy, throttled: bool = False) -> Reasserted:
        if throttled and not self.due():
            return Reasserted("throttled")
        if not self.lock.acquire(blocking=False):
            raise busy(APPLYING)
        try:
            state = self.unit_active()
            if state in HOLD:                          # не прочитан — тоже не перезапускать: поверх идущего прогона
                raise held(state)
            self.mark()
            got = self.run(0, again=False)
        finally:
            self.lock.release()
        if got.state in ("failed", "timeout"):
            log.warning("gateway: реассерт обвязки не удался (%s): %s %s %s", why, got.state, got.why, got.detail)
        elif got.state == "done" and throttled:
            log.warning("gateway: обвязка перевыставлена: %s", why)
        return got


def outcome(got: Ran[H]) -> Reasserted:
    """Исход скрипта обвязки → итог перевыставления: код причины — из `Ran.why`, текст системы — отдельно."""
    if got.end == "ok":
        return Reasserted("done")
    if got.end == "timeout":
        return Reasserted("timeout", detail=sys_text(got.text) if got.text else "")
    return Reasserted("failed", why=str(got.why or "unknown")[:32], detail=sys_text(got.text) if got.text else "")


__all__ = ["HOLD", "RUNNING", "ApplyLock", "POLL_S", "Reasserter",
           "awaits_restart", "busy", "held", "outcome", "unit_state"]
