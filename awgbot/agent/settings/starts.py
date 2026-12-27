"""starts.py — шаги старта модуля settings и путь одного изменения настройки.

`settings.load` — первый шаг старта роли (до шагов модулей выше; порт `Owners` к нему уже привязан):
первая сверка каталога — принять значения, не прошедшее правила оставить на принятом раньше (не было —
на умолчании), замечания — событием `start`. До него `Conf.get` отдаёт умолчания. `settings.watch` — долгая
задача наблюдателя каталога (встаёт с планировщиком, после шагов старта; остановка процесса её
останавливает): правка руками → сверка → принятые изменившиеся ключи (с `hot`) → реакция
владельца, повод планировщику (пересчёт расписаний, «разбудить такт»), сигнал интерфейсам; не
принятые — прежнее значение и событие `edit`.

Событие о непринятом выпускается, только когда перечень непринятого изменился против последнего сказанного: сверку
зовёт и своя запись (событие файловой системы о ней не отличить от правки руками), и пересохранение файла без
изменений — повтор того же перечня был бы словом «правка не принята» там, где правки не было. Перечень опустел —
`fixed`: человек починил файл и должен это узнать; он же вытесняет ждущее. До первой сверки сказанное неизвестно —
`start` уходит всегда, а чинить нечего — ждущее прежнего процесса просто снимается.

Изменение записью (`settings.set`, `settings.fed_put`, своя запись владельца через `Conf.put`)
идёт через слушателя своей записи ядра (`heard`): сигнал интерфейсам и повод планировщику — от
самой записи, кто бы её ни сделал; реакцию владельца на `set` зовёт операция, на свою запись
владельца — никто.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import Task
from awgbot.agent.kernel.wiring import Start
from awgbot.agent.settings._sweep import Swept, Sweeper, hot_only
from awgbot.agent.settings._watch import Watch
from awgbot.agent.settings.needs import Owners
from awgbot.agent.settings.model import Key, Setting
from awgbot.proto.events import evt_service_settings_refused, sig_settings_changed

log = logging.getLogger("awgbot.agent.settings")

THREAD: Final = "settings_refused"            # нить события каталога: новая сверка вытесняет ждущее


class Steps:
    """Сверка при старте и после правки руками; слушатель своей записи."""

    def __init__(self, *, events: Emitter, decls: Mapping[str, Setting[object]], sweeper: Sweeper,
                 owners: Callable[[], Owners], dirs: Sequence[Path], busy: Callable[[], bool],
                 changed: Callable[[tuple[str, ...]], None] | None) -> None:
        self._events: Final = events
        self._decls: Final = decls
        self._sweeper: Final = sweeper
        self._owners: Final = owners
        self._dirs: Final = tuple(dirs)
        self._busy: Final = busy
        self._changed: Final = changed
        # перечень непринятого, сказанный последним (пусто — сказанное снято). До первой сверки — неизвестно: событие
        # прежнего процесса ждёт в очереди и после перезапуска, и первая сверка без замечаний его снимает
        self._told: tuple[tuple[str, str, str, str], ...] | None = None
        # сверку по правке руками и откат копии настроек зовут разные потоки: сравнение со сказанным, выпуск и запись
        # сказанного — одним шагом, иначе сказанное запомнилось бы от одной сверки, а выпущенным последним осталось бы
        # событие другой
        self._lock: Final = threading.Lock()

    def starts(self) -> tuple[Start, ...]:
        return (Start("settings.load", self.load),)

    def tasks(self) -> tuple[Task, ...]:
        return (Task("settings.watch", self.watch),)

    # ── шаги ─────────────────────────────────────────────────────────────────

    def load(self) -> None:
        self._tell("start", self._sweeper.sweep())

    def watch(self, stop: threading.Event) -> None:
        """Наблюдатель до остановки процесса. Не поднялся (каталог частей не назван, нет библиотеки или
        inotify) — задача всё равно ждёт остановки: вышедшую раньше раннер задач перезапускал бы с паузой и
        строкой журнала каждый раз."""
        if not self._dirs:
            log.info("настройки: каталог частей не назван — правка руками подхватится при перезапуске")
            stop.wait()
            return
        watch = Watch(self._dirs, self.edit, self._busy)
        watch.start()
        if self._sweeper.stale():
            # правка между первой сверкой (шаг старта) и постановкой наблюдателя (задача встаёт позже шагов старта)
            # событием не придёт уже никогда: без этой сверки она ждала бы следующей правки или перезапуска
            watch.nudge()
        try:
            stop.wait()
        finally:
            watch.stop()

    def edit(self) -> None:
        """Правка руками подхвачена наблюдателем: сверка и путь принятых изменений."""
        self.took(self._sweeper.sweep(), "правка руками")

    def took(self, swept: Swept, what: str = "откат копии настроек") -> None:
        """Итог сверки вне шага старта (правка руками, откат копии настроек): непринятое — событие `edit`,
        изменившиеся ключи с `hot` — реакция владельца, повод планировщику и сигнал интерфейсам."""
        self._tell("edit", swept)
        keys = hot_only(self._decls, swept.changed)
        if not keys:
            return
        log.info("настройки: %s принята, ключей: %d", what, len(keys))
        for key in keys:
            try:
                self._owners().changed(Key(key))
            except Exception as e:                       # noqa: BLE001 — реакция не отменяет принятое
                log.warning("реакция на правку %s: %s", key, e)
        self._said(keys)

    def heard(self, key: str) -> None:
        """Слушатель своей записи ядра (`Files.on_put`): ключ записан операцией или владельцем."""
        self._said((key,))

    # ── сказать ──────────────────────────────────────────────────────────────

    def _said(self, keys: tuple[str, ...]) -> None:
        if self._changed is not None:
            try:
                self._changed(keys)
            except Exception:                            # noqa: BLE001 — планировщик не отменяет принятое
                log.exception("планировщик не принял изменение настроек %s", ", ".join(keys))
        self._events.signal(sig_settings_changed, {"keys": list(keys)})

    def _tell(self, variant: str, swept: Swept) -> None:
        for flaw in swept.flaws:
            log.warning("настройки: %s %s — не принято (%s), действует %s", flaw.file, flaw.key or "(файл целиком)",
                        flaw.why, "принятое раньше" if flaw.kept else "умолчание")
        now = tuple(sorted((f.file, f.key, f.why, f.value) for f in swept.flaws))
        with self._lock:
            if now == self._told:
                return
            if now:
                self._events.emit(evt_service_settings_refused, variant, {"items": [f.item() for f in swept.flaws]})
            else:
                self._events.withdraw(THREAD)        # сказанное о непринятом больше не верно
                if self._told:
                    self._events.emit(evt_service_settings_refused, "fixed", {"items": []})
            self._told = now                         # после выпуска: не выпущенное скажет следующая сверка


__all__ = ["Steps", "THREAD"]
