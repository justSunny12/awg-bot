"""Правка файла руками на ходу (долгая задача `settings.watch`): подхват без перезапуска и прежнее значение при ошибке.

Цена ошибки: администратор поправил файл, а агент работает по-старому до перезапуска; опечатка в
правке посреди работы сбрасывает рабочую настройку на умолчание (монитор переходит на три минуты,
расписание копий — на первое число); о непринятой правке никто не узнаёт; своя запись агента
считается правкой руками и зовёт реакции дважды.

Наблюдатель — свой поток: тесты ждут факта (реакции владельца или события) условной переменной со
сроком, а не паузой.
"""
from __future__ import annotations

from awgbot.agent.settings import model as settings_model

from . import _make
from ._make import CHANGED, REFUSED

MON = settings_model.MONITOR_MINUTES


def test_a_hand_edit_is_picked_up_without_restart_and_the_owner_reacts(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5, _make.STEP: 30})
    st.watch()
    _make.write(st.root, {MON: 9})
    assert st.wait_changed(MON.key), "правка руками не подхвачена: реакции владельца нет"
    assert st.files.get(MON) == 9, "подхваченная правка не действует"
    assert st.api.get([MON.key])[0].text == "9"
    assert CHANGED in st.events.signals(), "интерфейсы не узнали о правке руками"
    assert any(MON.key in s.fields["keys"] for s in st.events.signalled if s.name == CHANGED)


def test_a_zone_edited_by_hand_is_in_force_without_restart(tmp_path):
    zone = settings_model.TIMEZONE
    st = _make.stand(tmp_path, values={zone: "Europe/Berlin"})
    st.watch()
    _make.write(st.root, {zone: "UTC+7"})
    assert st.wait_changed(zone.key)
    assert (st.files.tz(), st.api.zone().name) == ("UTC+7", "UTC+7"), "пояс из файла ждёт перезапуска"
    assert zone.key in st.planned, "планировщик не узнал о новом поясе"


def test_a_hand_edit_out_of_the_rules_keeps_the_previous_accepted_value_and_is_named(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5})
    st.watch()
    _make.write(st.root, {MON: 5000})
    assert st.wait_refused("edit"), "непринятая правка руками не названа администратору"
    assert st.files.get(MON) == 5, "непринятая правка сбросила рабочее значение (не прежнее принятое)"
    row, = [r for r in _make.items(st, "edit") if r["key"] == MON.key]
    assert row["why"] == "range" and row["file"] == MON.file
    assert MON.key not in st.changed, "реакция владельца на значение, которое не принято"
    assert st.api.get([MON.key])[0].refused is True


def test_a_file_broken_on_the_fly_keeps_the_previous_values_of_all_its_keys(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30, _make.MODE: "slow"})
    st.watch()
    _make.path_of(st.root, _make.STEP).write_text("health: [step: 30\n", encoding="utf-8")
    assert st.wait_refused("edit"), "сломанный на ходу файл не назван"
    assert (st.files.get(_make.STEP), st.files.get(_make.MODE)) == (30, "slow"), \
        "ключи сломанного файла ушли с прежних принятых значений"
    assert any(r["why"] == "file" and r["file"] == "agent/health.yaml" for r in _make.items(st, "edit"))


def test_a_cold_setting_edited_by_hand_keeps_the_start_value_until_restart(tmp_path):
    st = _make.stand(tmp_path, values={_make.COLD: 4, _make.STEP: 30})
    st.watch()
    _make.write(st.root, {_make.COLD: 6, _make.STEP: 40})
    assert st.wait_changed(_make.STEP.key)
    assert st.files.get(_make.COLD) == 4, "значение без hot сменилось без перезапуска"
    assert st.api.get([_make.COLD.key])[0].text == "6", "экран не видит того, что записано в файле"


def test_only_the_keys_that_changed_get_the_reaction(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30, _make.MODE: "slow"})
    st.watch()
    _make.write(st.root, {_make.STEP: 45, _make.MODE: "slow"})
    assert st.wait_changed(_make.STEP.key)
    assert _make.MODE.key not in st.changed, "реакция на ключ, значение которого не менялось"


def test_the_module_own_write_is_not_taken_for_a_hand_edit(tmp_path):
    """`settings.set` уже позвал реакцию; наблюдатель не должен позвать её второй раз своей записью."""
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    st.watch()
    st.act_as("telegram:100200300")
    st.api.set(_make.STEP.key, "50")
    _make.write(st.root, {_make.STEP: 50, _make.MODE: "slow"})          # следом — правка руками другого ключа
    assert st.wait_changed(_make.MODE.key), "правка руками после своей записи не подхвачена"
    assert st.changed.count(_make.STEP.key) == 1, "своя запись модуля засчитана правкой руками"


def test_an_edit_without_flaws_says_nothing_to_the_administrator(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5})
    st.watch()
    _make.write(st.root, {MON: 6})
    assert st.wait_changed(MON.key)
    assert st.events.of(REFUSED) == [], "правка без замечаний выпустила событие"


def test_a_key_taken_out_of_the_file_by_hand_goes_back_to_its_default(tmp_path):
    """Ключ, убранный из файла, работает на умолчании объявления (как в 4.2, где чтение без ключа давало умолчание)."""
    st = _make.stand(tmp_path, values={_make.STEP: 30, _make.MODE: "slow"})
    st.watch()
    _make.write(st.root, {_make.STEP: 30})
    assert st.wait_changed(_make.MODE.key), "ключ, убранный из файла, не вернулся к умолчанию"
    assert st.files.get(_make.MODE) == _make.MODE.default
    assert st.events.of(REFUSED) == []


def test_the_scheduler_hears_of_an_accepted_hand_edit(tmp_path):
    """Расписание перевешивается после правки руками: повод планировщику — принятые изменившиеся ключи."""
    st = _make.stand(tmp_path, values={MON: 5, _make.STEP: 30})
    st.watch()
    _make.write(st.root, {MON: 9, _make.STEP: 30})
    assert st.wait_changed(MON.key)
    assert MON.key in st.planned and _make.STEP.key not in st.planned, "планировщик не узнал о правке руками"


def test_a_fixed_hand_edit_takes_back_what_was_said_about_the_refused_value(tmp_path):
    """Сверка без замечаний после сверки с замечаниями снимает ждущее событие о непринятом (нить)."""
    st = _make.stand(tmp_path, values={MON: 5000})
    assert st.events.of(REFUSED), "непринятое при старте не названо"
    st.watch()
    _make.write(st.root, {MON: 6})
    assert st.wait_changed(MON.key)
    assert [t for t, _ in st.events.withdrawn] == ["settings_refused"], "сказанное о непринятом не снято"
    assert st.api.get([MON.key])[0].refused is False


def test_reading_a_settings_file_is_not_an_edit():
    """Наблюдатель ядра системы сообщает и об открытии файла на чтение, и о закрытии без записи. Сверка сама
    читает файлы настроек: приняв чтение за правку, она запускала бы себя снова и снова — разбор всех файлов
    раз в секунду без конца и повтор слова о непринятом значении администратору. Событий чтения на этой
    машине наблюдатель может не давать вовсе, поэтому получателю они подаются прямо."""
    from watchdog import events as wd

    from awgbot.agent.settings import _watch

    class Seen:
        def __init__(self) -> None:
            self.paths: list[str] = []

        def poke(self, path: str) -> None:
            self.paths.append(path)

    seen = Seen()
    handler = _watch._Handler(seen)   # type: ignore[arg-type]
    for event in (wd.FileOpenedEvent("/x/a.yaml"), wd.FileClosedNoWriteEvent("/x/a.yaml")):
        handler.dispatch(event)
    assert seen.paths == [], "чтение файла настроек принято за правку"
    for event in (wd.FileModifiedEvent("/x/a.yaml"), wd.FileClosedEvent("/x/a.yaml"), wd.FileCreatedEvent("/x/a.yaml"),
                  wd.FileDeletedEvent("/x/a.yaml"), wd.FileMovedEvent("/x/b.tmp", "/x/a.yaml")):
        handler.dispatch(event)
    assert seen.paths.count("/x/a.yaml") == 5, "правка файла настроек не дошла до сверки"


def test_a_hand_edit_during_an_own_write_is_swept_after_it(monkeypatch):
    """Событие посреди своей записи — сверка не теряется, а идёт после её конца (прежде повод бросался)."""
    import threading

    from awgbot.agent.settings import _watch
    monkeypatch.setattr(_watch, "DEBOUNCE_S", 0.01)
    writing = threading.Event()
    writing.set()
    swept = threading.Event()
    w = _watch.Watch((), lambda: swept.set(), writing.is_set)
    try:
        w.poke("/etc/awg-bot/agent/health.yaml")
        assert not swept.wait(0.1), "сверка пошла посреди своей записи"
        writing.clear()
        assert swept.wait(5), "правка руками во время своей записи потеряна"
    finally:
        w.stop()


def test_a_hand_edit_made_before_the_watcher_is_up_is_picked_up_once_it_is(tmp_path):
    """Наблюдатель встаёт позже первой сверки (долгая задача — после шагов старта); правка в этом окне события не
    даст уже никогда — её подхватывает сверка при постановке наблюдателя, а не следующая правка или перезапуск."""
    st = _make.stand(tmp_path, values={MON: 5, _make.STEP: 30})
    _make.write(st.root, {MON: 9, _make.STEP: 30})
    st.watch()
    assert st.wait_changed(MON.key), "правка между первой сверкой и постановкой наблюдателя потеряна"
    assert st.files.get(MON) == 9
    assert MON.key in st.planned and _make.STEP.key not in st.changed


def test_the_files_are_stale_only_when_they_differ_from_what_the_last_sweep_read(tmp_path):
    """Сверка при постановке наблюдателя идёт, только если файлы сменились: иначе непринятое при старте было бы
    названо администратору второй раз без всякой правки."""
    from awgbot.agent.settings import _sweep
    from awgbot.agent.settings.store import Store
    st = _make.stand(tmp_path, values={MON: 5000}, load=False)
    sweeper = _sweep.Sweeper({d.key: d for d in _make.declared()}, st.files, lambda: st.owners, Store(st.kernel))
    assert sweeper.stale() is False, "до первой сверки файлы названы сменившимися"
    sweeper.sweep()
    assert sweeper.stale() is False, "файлы, которые сверка только что прочла, названы сменившимися"
    _make.write(st.root, {MON: 6})
    assert sweeper.stale() is True, "правка после сверки не замечена"
    sweeper.sweep()
    assert sweeper.stale() is False
    _make.path_of(st.root, MON).write_text("scheduler: [monitor_minutes: 6\n", encoding="utf-8")
    assert sweeper.stale() is True, "файл, сломанный после сверки, не замечен"


class _Timers:
    """Таймеры паузы наблюдателя по слову теста: заведённый ждёт, пока тест не скажет «пауза вышла» (`expire`)."""

    def __init__(self) -> None:
        self.made: list[_Timers.Timer] = []

    class Timer:
        def __init__(self, interval: float, function) -> None:
            self.interval, self.function = interval, function
            self.daemon = False
            self.started = self.cancelled = False

        def start(self) -> None:
            self.started = True

        def cancel(self) -> None:
            self.cancelled = True

    def __call__(self, interval: float, function) -> "_Timers.Timer":
        t = _Timers.Timer(interval, function)
        self.made.append(t)
        return t

    def expire(self) -> None:
        """Паузы всех заведённых и не отменённых таймеров вышли — их сверки идут (по одной, как поток таймера)."""
        for t in list(self.made):
            if t.started and not t.cancelled:
                t.cancelled = True                       # отработавший таймер второй раз не идёт
                t.function()


def test_a_series_of_events_of_one_edit_is_one_sweep_and_an_edit_after_it_is_another(monkeypatch):
    """Редактор сохраняет файл в несколько шагов (временный файл, запись, переименование, атрибуты) — наблюдатель
    получает серию событий. Серия до конца паузы — одна сверка: иначе каждое сохранение — столько разборов всех
    файлов настроек и чтений каталога, сколько событий, а непринятая правка называлась бы по разу на событие.
    Событие после сверки — новая сверка: схлопывается только серия. Время — таймерами по слову теста."""
    import threading
    import types

    from awgbot.agent.settings import _watch
    timers = _Timers()
    monkeypatch.setattr(_watch, "threading", types.SimpleNamespace(Timer=timers, Lock=threading.Lock))
    swept: list[int] = []
    w = _watch.Watch((), lambda: swept.append(1), lambda: False)
    for path in ("/etc/awg-bot/agent/.health.yaml.swp", "/etc/awg-bot/agent/health.yaml~",
                 "/etc/awg-bot/agent/health.yaml", "/etc/awg-bot/agent/health.yaml",
                 "/etc/awg-bot/agent/health.yaml"):
        w.poke(path)
    assert swept == [], "сверка пошла до конца паузы"
    timers.expire()
    assert swept == [1], f"серия событий одной правки дала {len(swept)} сверок вместо одной"
    w.poke("/etc/awg-bot/agent/health.yaml")
    timers.expire()
    assert swept == [1, 1], "правка после сверки не дала своей сверки"
    w.stop()
