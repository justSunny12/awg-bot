"""Событие о непринятом — только когда перечень непринятого изменился; сверка при постановке наблюдателя — только
когда файлы сменились; остановленный наблюдатель сверок не ставит.

Цена ошибки: своя запись агента (настройка из бота, переезд резолвера на старте) или пересохранение файла без
изменений приходит администратору словом «правка не принята — действуют прежние», хотя правки не было; ждущее
сообщение `start` («действуют умолчания») подменяется неверным `edit`; правка другого ключа при висящей ошибке
снова называет ту же ошибку; вторая неудачная починка сломанного файла в другом месте молчит.

Сверка — в потоке наблюдателя: тесты ждут конца сверки (шпион на `Steps.edit`) условной переменной, а не паузой.
"""
from __future__ import annotations

import threading

from awgbot.agent.settings import _sweep, _watch, model as settings_model, starts

from . import _make
from ._make import REFUSED

MON = settings_model.MONITOR_MINUTES


class Edits:
    """Сколько сверок наблюдателя закончилось (`Steps.edit` вернулся или упал)."""

    def __init__(self, monkeypatch) -> None:
        self.done = 0
        self.cond = threading.Condition()
        edit = starts.Steps.edit

        def counted(steps: starts.Steps) -> None:
            try:
                edit(steps)
            finally:
                with self.cond:
                    self.done += 1
                    self.cond.notify_all()

        monkeypatch.setattr(starts.Steps, "edit", counted)

    def wait(self, n: int, timeout: float = 10.0) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: self.done >= n, timeout=timeout)


def said(st: _make.SettingsStand) -> list[str]:
    return [e.variant for e in st.events.of(REFUSED)]


def test_unchanged_files_with_a_refused_value_get_no_sweep_when_the_watcher_comes_up(tmp_path, monkeypatch):
    nudged: list[int] = []
    monkeypatch.setattr(_watch.Watch, "nudge", lambda self: nudged.append(1))
    st = _make.stand(tmp_path, values={MON: 5000})
    st.watch()                                   # вернулся после решения о сверке (задача уже ждёт остановки)
    assert nudged == [], "сверка при постановке наблюдателя без смены файлов"
    assert said(st) == ["start"]


def test_an_own_write_before_the_watcher_is_up_does_not_repeat_the_refused_value(tmp_path, monkeypatch):
    edits = Edits(monkeypatch)
    st = _make.stand(tmp_path, values={MON: 5000})
    st.act_as("telegram:100200300")
    st.api.set(_make.STEP.key, "50")
    st.watch()
    assert edits.wait(1), "своя запись в окне старта не сверена при постановке наблюдателя"
    assert said(st) == ["start"], "своя запись повторила сказанное о непринятом"


def test_an_own_write_with_the_watcher_up_does_not_repeat_the_refused_value(tmp_path):
    """Событие файловой системы о своей записи зовёт ту же сверку, что правка руками (`Steps.edit`); здесь она
    зовётся прямо: доставку события проверяют тесты правки руками, а своя запись идёт временным файлом и
    переименованием, которое наблюдатель стенда на macOS (kqueue, сверка снимков каталога) под нагрузкой упускает."""
    st = _make.stand(tmp_path, values={MON: 5000})
    st.act_as("telegram:100200300")
    st.api.set(_make.STEP.key, "50")
    st.task(_make.WATCH).run.__self__.edit()                    # type: ignore[attr-defined]
    assert said(st) == ["start"], "своя запись повторила сказанное о непринятом"


def test_an_edit_of_another_key_does_not_repeat_the_pending_refusal(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5000, _make.STEP: 30})
    st.watch()
    _make.write(st.root, {MON: 5000, _make.STEP: 40})
    assert st.wait_changed(_make.STEP.key)
    assert said(st) == ["start"], "правка другого ключа снова назвала висящую ошибку"


def test_a_file_saved_again_unchanged_with_a_nan_is_not_said_again(tmp_path, monkeypatch):
    """Пересохранение без изменений — сверка, а `.nan` не равен себе: значения «сменились», перечень непринятого — тот
    же."""
    edits = Edits(monkeypatch)
    text = "health:\n  step: .nan\n"
    st = _make.stand(tmp_path, values={_make.STEP: 30}, load=False)
    path = _make.path_of(st.root, _make.STEP)
    path.write_text(text, encoding="utf-8")
    st.load()
    assert said(st) == ["start"]
    st.watch()
    path.write_text(text, encoding="utf-8")
    assert edits.wait(1), "пересохранённый файл не сверен"
    assert said(st) == ["start"], "тот же перечень сказан второй раз"


def test_a_refusal_that_failed_to_go_out_goes_out_on_the_next_sweep(tmp_path, monkeypatch):
    edits = Edits(monkeypatch)
    st = _make.stand(tmp_path, values={MON: 5})
    emit = st.events.emit
    failed: list[int] = []

    def once(*args, **kw):
        if not failed:
            failed.append(1)
            raise OSError("очередь событий недоступна")
        return emit(*args, **kw)

    st.events.emit = once                                    # type: ignore[method-assign]
    st.watch()
    _make.write(st.root, {MON: 5000})
    assert edits.wait(1) and failed, "сверка с непринятым не дошла до выпуска"
    _make.write(st.root, {MON: 5000, _make.STEP: 30})
    assert edits.wait(2)
    assert said(st) == ["edit"], "непринятое, не выпущенное в прошлый раз, не сказано и теперь"


def test_a_second_failed_fix_of_a_broken_file_is_said_only_when_the_error_moved(tmp_path, monkeypatch):
    edits = Edits(monkeypatch)
    st = _make.stand(tmp_path, values={_make.STEP: 30, _make.MODE: "slow"})
    path = _make.path_of(st.root, _make.STEP)
    st.watch()
    path.write_text("health: [step: 30\n", encoding="utf-8")
    assert edits.wait(1) and said(st) == ["edit"]
    path.write_text("health:\n  step: [30\n", encoding="utf-8")          # ошибка в другом месте
    assert edits.wait(2)
    assert said(st) == ["edit", "edit"], "неудачная починка с ошибкой в другом месте не названа"
    row, = [r for r in _make.items(st, "edit") if r["why"] == "file"]
    assert row["value"], "у неразобранного файла нет места ошибки"
    path.write_text("health:\n  step: [31\n", encoding="utf-8")          # то же место
    assert edits.wait(3)
    assert said(st) == ["edit", "edit"], "та же ошибка в том же месте названа второй раз"


def test_a_stopped_watch_sets_up_no_sweep():
    """Сверка, идущая во время остановки, или опоздавшее событие не ставят новую после `stop`."""
    w = _watch.Watch((), lambda: None, lambda: False)
    w.stop()
    w.poke("/etc/awg-bot/agent/health.yaml")
    w.nudge()
    assert w._timer is None, "остановленный наблюдатель поставил сверку"


def test_the_place_of_a_parse_error_comes_from_the_parser_marks_not_from_text_in_the_file(tmp_path):
    """Текст ошибки разборщика несёт кусок файла: «line 9, column 9», написанное в файле, — не место ошибки."""
    st = _make.stand(tmp_path, values={_make.STEP: 30}, load=False)
    _make.path_of(st.root, _make.STEP).write_text('health:\n  step: [30\n  note: "line 9, column 9"\n',
                                                  encoding="utf-8")
    st.load()
    row, = [r for r in _make.items(st, "start") if r["why"] == "file"]
    assert row["value"] == "2:9,3:7", "место ошибки разбора взято не из отметок разборщика"


def test_a_parse_error_without_marks_has_an_empty_place(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30}, load=False)
    _make.path_of(st.root, _make.STEP).write_bytes(b"health:\n  step: \xff\xfe line 9, column 9\n")
    st.load()
    row, = [r for r in _make.items(st, "start") if r["why"] == "file"]
    assert row["value"] == "", "у ошибки без отметок названо место"


class Gate:
    """Замок `Steps`, который отмечает попытку второго потока его взять — до того, как тот на нём встанет."""

    def __init__(self, second: list[threading.Thread], trying: threading.Event) -> None:
        self._lock = threading.Lock()
        self._second = second
        self._trying = trying

    def __enter__(self) -> None:
        if threading.current_thread() in self._second:
            self._trying.set()
        self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


def test_concurrent_sweeps_remember_the_list_of_the_last_event_put_out(tmp_path):
    """Сверка по правке руками и откат копии настроек идут из разных потоков. Первая встаёт между выпуском события и
    записью сказанного, пока вторая не дошла до сказанного: без одного шага «сравнить — выпустить — запомнить» вторая
    выпускает своё, а первая потом запоминает свой перечень — следующая сверка с перечнем второй молчала бы."""
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    steps = st.task(_make.WATCH).run.__self__                   # type: ignore[attr-defined]
    first = _sweep.Swept((), (_sweep.Flaw("agent/health.yaml", _make.STEP.key, "range", "5000"),))
    second = _sweep.Swept((), (_sweep.Flaw("agent/health.yaml", _make.STEP.key, "range", "7000"),))
    inside, trying = threading.Event(), threading.Event()
    others: list[threading.Thread] = []
    out: list[list[object]] = []
    emit = st.events.emit

    def gated(evt, variant, fields, *a, **kw):
        got = emit(evt, variant, fields, *a, **kw)
        out.append(fields["items"])
        if threading.current_thread() in others:
            trying.set()                                     # без замка второй поток доходит сюда сам
        else:
            inside.set()                                     # первая выпустила и ещё не запомнила
            assert trying.wait(10), "вторая сверка не дошла до сказанного"
        return got

    st.events.emit = gated                                   # type: ignore[method-assign]
    steps._lock = Gate(others, trying)
    a = threading.Thread(target=steps.took, args=(first,))
    b = threading.Thread(target=steps.took, args=(second,))
    others.append(b)
    a.start()
    assert inside.wait(10), "первая сверка не дошла до выпуска"
    b.start()
    a.join(10)
    b.join(10)
    assert not a.is_alive() and not b.is_alive()
    told = tuple(sorted((r["file"], r["key"], r["why"], r["value"]) for r in out[-1]))   # type: ignore[index]
    assert steps._told == told, "сказанное запомнено не от последнего выпущенного события"


def test_one_place_named_by_both_marks_is_told_once():
    from types import SimpleNamespace

    from awgbot.agent.kernel.conf import _marks_of
    mark, other = SimpleNamespace(line=6, column=0), SimpleNamespace(line=2, column=4)
    twice, apart = Exception(), Exception()
    twice.context_mark = twice.problem_mark = mark              # type: ignore[attr-defined]
    apart.context_mark, apart.problem_mark = other, mark        # type: ignore[attr-defined]
    assert _marks_of(twice) == ((7, 1),) and _marks_of(apart) == ((3, 5), (7, 1))
