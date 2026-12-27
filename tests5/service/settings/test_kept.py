"""Последние принятые значения живут и между процессами: на них работает хост, чей файл настроек сломан руками.

Цена ошибки: табуляция в `network.yaml` — и после перезапуска хост переправлен на умолчания: фильтр входа снят, порт
и интервалы не те; экран настроек показывает умолчание вместо действующего; убранный человеком ключ воскресает из
записи; отказ базы срывает сохранение настройки.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.firewall.model import ENABLED
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import Held
from awgbot.agent.settings.store import ACCEPTED
from awgbot.proto.errors import ApiError

from . import _make
from ._make import COLD, LIST, MODE, RATIO, REFUSED, STEP

MON = settings_model.MONITOR_MINUTES
BROKEN = "health: [step: 30\n"


def _break(st, decl=STEP):
    path = _make.path_of(st.root, decl)
    path.write_text(BROKEN, encoding="utf-8")
    return path


def _saved(st) -> dict[str, object]:
    row = st.kernel.conn().execute("SELECT value FROM st_settings WHERE key = ?", (ACCEPTED,)).fetchone()
    return {} if row is None else json.loads(row[0])


def _rows(st) -> dict[tuple[str, str], bool]:
    return {(str(r["file"]), str(r["key"])): bool(r["kept"]) for r in _make.items(st, "start")}


# ── старт ────────────────────────────────────────────────────────────────────

def test_a_file_broken_before_the_restart_works_on_the_last_accepted_values(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30, MODE: "slow", COLD: 7, LIST: [1, 2], MON: 7})
    path = _break(st)
    again = _make.restart(st)
    assert [again.files.get(d) for d in (STEP, MODE, COLD, LIST, MON)] == [30, "slow", 7, [1, 2], 7]
    assert again.files.get(RATIO) == RATIO.default, "ключ, которого не было и в целом файле, — не умолчание"
    assert _rows(again) == {("agent/health.yaml", ""): True}
    assert path.read_text(encoding="utf-8") == BROKEN, "сверка переписала файл"
    third = _make.restart(again)
    assert third.files.get(STEP) == 30, "второй запуск на сломанном файле запись потерял"
    assert third.events.of(REFUSED), "о сломанном файле на этом старте не сказано"


def test_the_inbound_filter_stays_on_when_its_file_is_broken(tmp_path):
    """Тот самый случай: умолчание фильтра — выключен."""
    decls = (*_make.declared(), ENABLED)
    st = _make.stand(tmp_path, values={ENABLED: True}, decls=decls)
    _break(st, ENABLED)
    again = _make.restart(st, decls=decls)
    assert ENABLED.default is False and again.files.get(ENABLED) is True


def test_a_value_out_of_its_rules_falls_back_to_its_own_last_one_and_the_rest_is_of_the_file(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30, RATIO: 10})
    _make.write(st.root, {STEP: 5000, RATIO: 20})
    again = _make.restart(st)
    assert (again.files.get(STEP), again.files.get(RATIO)) == (30, 20)
    assert _rows(again) == {("agent/health.yaml", STEP.key): True}


def test_a_value_the_owner_rejects_falls_back_to_the_last_one(tmp_path):
    def check(text: str) -> object | None:
        if text == "warp":
            raise ApiError("failed", {"why": "DUMMY"})
        return text
    checks = {_make.LABEL.key: check}
    st = _make.stand(tmp_path, values={_make.LABEL: "good"}, checks=checks)
    _make.write(st.root, {_make.LABEL: "warp"})
    again = _make.restart(st, checks=checks)
    assert again.files.get(_make.LABEL) == "good"
    assert _rows(again) == {("agent/health.yaml", _make.LABEL.key): True}
    broken = _make.restart(again, checks={_make.LABEL.key: lambda text: _reject()})
    assert broken.files.get(_make.LABEL) == _make.LABEL.default, "запись действует мимо проверки владельца"


def _reject() -> object:
    raise ApiError("failed", {"why": "DUMMY"})


def test_without_the_record_the_defaults_act_and_it_is_said(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30, MODE: "warp"}, load=False)
    st.load()
    assert _rows(st) == {("agent/health.yaml", MODE.key): False}
    other = _make.stand(tmp_path / "other", values={STEP: 30}, load=False)
    _break(other)
    other.load()
    assert other.files.get(STEP) == STEP.default and _rows(other) == {("agent/health.yaml", ""): False}
    again = _make.restart(other)
    assert _rows(again) == {("agent/health.yaml", ""): False}, "запись уже есть, но из этого файла в ней ничего нет"


def test_a_key_removed_from_a_whole_file_is_not_raised_from_the_record(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30, RATIO: 10})
    _make.write(st.root, {RATIO: 10})
    again = _make.restart(st)
    assert again.files.get(STEP) == STEP.default
    assert STEP.key not in _saved(again), "убранный ключ остался в записи"


def test_a_record_that_does_not_fit_the_declaration_of_the_new_version_is_not_taken(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30})
    _break(st)
    narrow = settings_model.Setting(STEP.key, 60, settings_model.Limits("int", 40, 600), STEP.file, settable=True)
    again = _make.restart(st, decls=[narrow if d is STEP else d for d in _make.declared()])
    assert again.files.get(narrow) == 60


def test_a_repaired_file_takes_over(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30, RATIO: 10})
    _break(st)
    again = _make.restart(st)
    _make.write(st.root, {STEP: 45})
    third = _make.restart(again)
    assert (third.files.get(STEP), third.files.get(RATIO)) == (45, RATIO.default)
    assert _saved(third) == {STEP.key: 45} and third.events.of(REFUSED) == []


# ── сохранение ───────────────────────────────────────────────────────────────

def test_a_value_set_from_the_chat_is_saved_at_once(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30})
    st.api.set(STEP.key, "50")
    _break(st)
    assert _make.restart(st).files.get(STEP) == 50


def test_values_of_the_server_are_saved_and_a_failed_batch_leaves_the_record(tmp_path):
    fed = (STEP.key, RATIO.key)
    st = _make.stand(tmp_path, values={STEP: 30, RATIO: 10}, fed=fed)
    before = _saved(st)
    assert st.api.fed_put([Held(STEP.key, "50"), Held(RATIO.key, "999")]).failed == RATIO.key
    assert _saved(st) == before, "запись держит откатившееся"
    assert not st.api.fed_put([Held(STEP.key, "50"), Held(RATIO.key, "20")]).failed
    assert _saved(st) == {STEP.key: 50, RATIO.key: 20}


def test_a_hand_edit_is_saved_when_taken_and_not_when_refused(tmp_path):
    from awgbot.agent.settings import _sweep
    st = _make.stand(tmp_path, values={STEP: 30, RATIO: 10})
    sweeper = st.api._sweeper
    assert isinstance(sweeper, _sweep.Sweeper)
    _make.write(st.root, {STEP: 40, RATIO: 999})
    sweeper.sweep()
    assert _saved(st) == {STEP.key: 40, RATIO.key: 10}
    _break(st)
    sweeper.sweep()
    assert _saved(st) == {STEP.key: 40, RATIO.key: 10} and st.files.get(STEP) == 40


def test_a_busy_base_does_not_refuse_the_setting_and_the_next_sweep_saves_it(tmp_path, monkeypatch):
    st = _make.stand(tmp_path, values={STEP: 30})
    store = st.api._sweeper._store

    def busy(*_a, **_kw):
        raise WriteBusy()
    with monkeypatch.context() as m:
        m.setattr(store._state, "put", busy)
        assert st.api.set(STEP.key, "50").text == "50"
        st.api._sweeper.sweep()
    assert st.files.get(STEP) == 50 and _saved(st) == {STEP.key: 30}
    st.api._sweeper.sweep()
    assert _saved(st) == {STEP.key: 50}


def test_the_older_of_two_snapshots_never_lands_last(tmp_path):
    """Снимок берётся заново под замком записи: пока сверка его ждала, принятое ушло дальше."""
    st = _make.stand(tmp_path, values={STEP: 30})
    states = [{STEP.key: 40}, {STEP.key: 50}]
    st.api._sweeper._store.accepted_put(lambda: states.pop(0) if len(states) > 1 else states[0])
    assert _saved(st) == {STEP.key: 50}


# ── показ и запись ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["broken", "refused"])
def test_the_reading_names_the_acting_value_and_marks_it(tmp_path, how):
    st = _make.stand(tmp_path, values={STEP: 30})
    if how == "broken":
        _break(st)
    else:
        _make.write(st.root, {STEP: 5000})
    again = _make.restart(st)
    step, mon = again.api.get([STEP.key, MON.key])
    assert (step.kind, step.text, step.refused) == ("int", "30", True)
    assert (mon.kind, mon.refused) == ("absent", False), "отмечен ключ целого файла"


def test_a_write_into_a_broken_file_is_refused_and_touches_nothing(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30})
    path = _break(st)
    again = _make.restart(st)
    with pytest.raises(ApiError) as e:
        again.api.set(STEP.key, "50")
    assert (e.value.data["why"], e.value.data["file"], e.value.data["line"]) == ("unwritable", "agent/health.yaml", 2)
    assert path.read_text(encoding="utf-8") == BROKEN and again.files.get(STEP) == 30 and _saved(again) == {STEP.key: 30}


def test_the_write_of_an_owner_into_a_broken_file_is_the_same_refusal(tmp_path):
    """Владелец пишет мимо `settings.set` (файервол, резолвер, ящик): граница провода отвечает тем же отказом, а не
    «внутренней ошибкой»."""
    from types import SimpleNamespace

    from awgbot.agent import serve
    from awgbot.agent.kernel.errors import ConfUnwritable
    st = _make.stand(tmp_path, values={STEP: 30})
    path = _break(st)
    with pytest.raises(ConfUnwritable) as e:
        st.files.put(STEP, 50)
    said = serve._refuse(SimpleNamespace())(e.value)            # type: ignore[arg-type]
    assert said is not None and said.pair() == ("failed", {"why": "unwritable", "file": "agent/health.yaml", "line": 2})
    assert path.read_text(encoding="utf-8") == BROKEN and st.files.get(STEP) == 30


def test_a_repaired_file_is_told_once(tmp_path):
    st = _make.stand(tmp_path, values={STEP: 30})
    steps = st.built.starts[0].run.__self__
    _break(st)
    steps.edit()
    _make.write(st.root, {STEP: 40})
    steps.edit()
    steps.edit()
    assert [e.variant for e in st.events.of(REFUSED)] == ["edit", "fixed"]
