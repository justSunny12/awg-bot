"""watch.py — долгая задача `peers.watch`: ручная правка конфига интерфейса сервера.

Задача ждёт правку длинным чтением `iface.conf_wait` по `WATCH_S` подряд по каждому интерфейсу
сервера (основной и окно переезда, пока оно есть) — по интерфейсу свой поток, ожидания идут разом:
ожидание одного интерфейса не задерживает правку другого до своего срока. Служба хоста отвечает после
тишины `QUIET_S` за последней записью (правка в редакторе идёт не одним `write`) и сама сверяет
отпечаток файла, если событий каталога нет. Свою запись служба хоста знает: она сверку не будит. Ответ
по интерфейсу, который за время ожидания перестал обслуживаться (окно погашено), не разбирается — поток
кончается.

Ответ `foreign` с `known` — правка руками: сверка, событие `noted` (если сверка пиров не вернула —
тогда `restored`) и сброс памяти параметров. `foreign` без `known` (первый вызов процесса, служба
хоста перезапускалась) — правкой не считается: сверка и сброс, событие — только `restored`. Прошлая
сверка не довела дело — сверка и без правки: первый повтор на следующем ответе, дальше с растущей паузой
в ответах (`RETRY_ANSWERS_MAX`); правка руками сверяется сразу, пауза ей не мешает; события сделанного на хосте, чья
транзакция не прошла, паузы тоже не ждут — сверка на следующем ответе их выпускает. Ответы разных интерфейсов
разбираются по одному: сверка охватывает все интерфейсы сразу. Отметки ответов — память задачи:
после перезапуска агента первый вызов идёт без отметки и даёт одну сверку. Служба хоста пропала (отказ
транспорта: перезапуск, падение) — поток интерфейса пережидает её сам, с паузой до `stop`, как прочие долгие
задачи агента: задача не падает, о пропаже — одна строка, о первом ответе после неё — строка «на связи».
Отказ «интерфейса не знаю» (`invalid{unknown}`: ни конфига, ни модели, ни выданной отметки — конфиг заменяют
удалением и записью, а служба хоста его ещё не видела, или его нет) — состояние хоста, не сбой: та же пауза
и снова чтение; строка — со второго отказа подряд (одиночный — миг замены), после неё первый ответ — строка
«конфиг на месте». Иной отказ — и отказ живой службы хоста тоже — уходит планировщику (строка с трассой и
перезапуск задачи).
Отказ, пришедший после `stop`, — след остановки, не сбой: задача его не отдаёт.

Ответ несёт и запись последнего приёма модели интерфейса из файла (`left`): строки, которых модель не взяла, —
событие `left` администратору, одно на приём. Отметку сказанного приёма задача держит в состоянии той же
транзакцией, что событие: ни следующий ответ, ни перезапуск агента его не повторяют.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host.errors import HostRefused, gone
from awgbot.agent.kernel.sched import TASK_PAUSE_S
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lanes, no_conf
from awgbot.agent.peers.store import Store
from awgbot.agent.peers.sweep import Sweeper
from awgbot.common.backoff import jitter
from awgbot.core.iface.model import WATCH_MAX, ConfChange, Left
from awgbot.proto import events as ev
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.peers")

WATCH_S: Final = WATCH_MAX
RETRY_ANSWERS_MAX: Final = 64            # наибольшая пауза повтора сверки в ответах: при тишине ≈ 10 мин


class Watcher:
    def __init__(self, *, lanes: Lanes, host: Host, sweeper: Sweeper, store: Store, events: Emitter) -> None:
        self._lanes: Final = lanes
        self._host: Final = host
        self._sweeper: Final = sweeper
        self._store: Final = store
        self._events: Final = events
        self._seen: dict[str, str] = {}
        # отметка сказанного приёма по интерфейсу — в памяти: запись приёма приходит в каждом ответе (раз в
        # `WATCH_S`), и база читается, только когда отметка ответа с этой разошлась (новый приём, старт агента)
        self._told: dict[str, str] = {}
        self._lock: Final = threading.Lock()              # разбор ответа и сверка — по одному
        self._cond: Final = threading.Condition()          # поток интерфейса кончился — повод задаче
        self._threads: dict[str, threading.Thread] = {}
        self._failed: list[BaseException] = []
        self._away = False                                 # служба хоста не ответила
        self._gap = 0                                      # пауза повтора недоведённой сверки, в ответах
        self._skip = 0                                     # сколько ответов ещё пропустить до повтора

    def run(self, stop: threading.Event) -> None:
        """Цикл до `stop`: поток на интерфейс, интерфейсы перечитываются по ходу. Поток интерфейса
        проверяет `stop` перед каждым длинным чтением и кончается, когда интерфейса не стало.
        Пропажу службы хоста и отказ «интерфейса не знаю» поток интерфейса пережидает сам; иной отказ — наружу
        задачи: планировщик перезапустит её с паузой, отметки останутся, потоки прочих интерфейсов ждут
        дальше. Остановка планировщика будит ожидание сразу (`poke` — побудка задачи)."""
        while not stop.is_set():
            names = self._names()
            with self._lock:
                for left in set(self._seen) - set(names):
                    self._seen.pop(left, None)
            with self._cond:
                for name in names:
                    thread = self._threads.get(name)
                    if thread is None or not thread.is_alive():
                        thread = threading.Thread(target=self._lane, args=(name, stop),
                                                  name=f"peers.watch:{name}", daemon=True)
                        self._threads[name] = thread
                        thread.start()
                if not self._failed and not stop.is_set():
                    self._cond.wait(timeout=WATCH_S)
                failed, self._failed = self._failed, []
            if failed:
                raise failed[0]

    def _names(self) -> list[IfName]:
        return [lane.name for lane in self._lanes.served()]

    def _lane(self, name: IfName, stop: threading.Event) -> None:
        """Поток интерфейса: длинные чтения подряд, пока интерфейс обслуживается и задача идёт. Пропажа службы
        хоста и отказ «интерфейса не знаю» — пауза на `stop` (та же череда, что у перезапуска задачи
        планировщиком: от нижней вдвое до верхней, сдвиг 30 %) и снова чтение; ответ возвращает паузу к нижней.
        Обслуживается ли интерфейс — после ответа или паузы: ответ по выбывшему не разбирается."""
        pause = float(TASK_PAUSE_S[0])
        missed = 0                                        # отказов «интерфейса не знаю» подряд
        try:
            while not stop.is_set():
                with self._lock:
                    seen = self._seen.get(name)
                try:
                    got: ConfChange | None = self._host.conf_wait(name, seen, WATCH_S)
                except HostRefused as e:
                    if stop.is_set() or not (gone(e.refusal) or no_conf(e.refusal)):
                        raise
                    if gone(e.refusal):
                        self._gone()
                    else:
                        missed += 1
                        if missed == 2:                   # одиночный отказ — миг замены файла: молча
                            log.warning("интерфейс %s: служба хоста не находит ни конфига, ни модели — жду конфиг",
                                        name)
                    stop.wait(jitter(pause, 0.3))
                    pause = min(float(TASK_PAUSE_S[1]), pause * 2)
                    got = None
                else:
                    self._back()
                    if missed >= 2:
                        log.info("интерфейс %s: конфиг на месте", name)
                    pause, missed = float(TASK_PAUSE_S[0]), 0
                if name not in self._names():
                    return
                if got is not None:
                    self._take(name, got)
        except BaseException as e:                        # noqa: BLE001 — отказ отдаётся задаче
            if not stop.is_set():                         # после остановки отказ — её след, не сбой задачи
                with self._cond:
                    self._failed.append(e)
        finally:
            with self._cond:
                self._cond.notify_all()

    def _gone(self) -> None:
        """Пропажа сказана одной строкой на все интерфейсы: до первого ответа службы хоста — молча."""
        with self._cond:
            if not self._away:
                self._away = True
                log.warning("служба хоста не отвечает — жду")

    def _back(self) -> None:
        with self._cond:
            if self._away:
                self._away = False
                log.info("служба хоста на связи")

    def poke(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _take(self, name: IfName, got: ConfChange) -> None:
        """Разбор ответа длинного чтения: запись приёма, отметка, сверка при правке или недоведённой прошлой."""
        if got.left is not None:
            self._left(name, got.left)
        with self._lock:
            self._seen[name] = got.rev
            if got.foreign:
                self._lanes.forget(name)
                self._sweeper.sweep(noted=name if got.known else None)
                self._after_sweep()
            elif self._sweeper.pending():
                if self._skip > 0 and not self._sweeper.unsaid():
                    self._skip -= 1
                    return
                self._sweeper.sweep()
                self._after_sweep()

    def _left(self, name: IfName, left: Left) -> None:
        """Приём модели из файла не взял строки — событие с именами ключей, числом комментариев и путём прежнего
        файла, если об этом приёме (его отметке) ещё не сказано; событие и отметка — одной транзакцией. Отметка
        сказанного — сначала из памяти: база не читается на каждом ответе."""
        if self._told.get(name) == left.stamp or not (left.keys or left.comments or left.peer_keys or left.peers):
            return
        if self._store.left_told(name) != left.stamp:
            with self._store.tx():
                self._events.emit(ev.evt_interface_config_edited, "left", {
                    "iface": str(name), "keys": list(left.keys), "comments": left.comments, "path": left.path,
                    "peer_keys": list(left.peer_keys), "peers": left.peers})
                self._store.left_told_put(name, left.stamp, self._names())
        self._told[name] = left.stamp

    def _after_sweep(self) -> None:
        """Пауза повтора недоведённой сверки — в ответах длинного чтения (тишина — ответ раз в `WATCH_S`):
        первый повтор — на следующем ответе, дальше пропусков вдвое больше, до `RETRY_ANSWERS_MAX`. Стойкий
        отказ службы хоста без паузы — сверка с полным чтением устройств каждые `WATCH_S` круглые сутки.
        Доведённая сверка паузу сбрасывает. Зовётся под `_lock`."""
        if not self._sweeper.pending():
            self._gap = self._skip = 0
            return
        self._gap = min(RETRY_ANSWERS_MAX, self._gap * 2) if self._gap else 1
        self._skip = self._gap - 1


__all__ = ["RETRY_ANSWERS_MAX", "WATCH_S", "Watcher"]
