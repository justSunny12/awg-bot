"""Первая сверка каталога настроек при старте (шаг `settings.load`): что из файлов начинает действовать.

Цена ошибки: значение вне пределов, вписанное руками, начинает работать (`monitor_minutes: 5000` —
монитор раз в три дня); опечатка в имени ключа молча лежит в файле, а администратор думает, что
настройка включена; сломанный руками файл роняет запуск агента; сверка переписывает файл, и
комментарии человека пропадают.
"""
from __future__ import annotations

import pytest

from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.settings import model as settings_model
from awgbot.proto.errors import ApiError

from . import _make
from ._make import REFUSED

MON = settings_model.MONITOR_MINUTES


def _by_key(rows):
    return {r["key"]: r for r in rows}


def test_values_that_pass_the_declaration_are_in_force_after_the_load(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5, eventq_model.QUIET_START: 21, _make.MODE: "slow"})
    assert st.files.get(MON) == 5, "принятое значение файла не действует"
    assert st.files.get(eventq_model.QUIET_START) == 21
    assert st.files.get(_make.MODE) == "slow"
    assert st.events.of(REFUSED) == [], "сверка без замечаний выпустила событие"


def test_before_the_load_the_owners_read_the_declared_defaults(tmp_path):
    """Конструкторы модулей и планировщик настроек до сверки не читают; кто прочтёт — получит умолчание."""
    st = _make.stand(tmp_path, values={MON: 5}, load=False)
    assert st.files.get(MON) == 3, "значение файла подействовало до первой сверки"
    st.load()
    assert st.files.get(MON) == 5


@pytest.mark.parametrize("decl, bad, why", [
    (MON, 5000, "range"),                          # 1…1440
    (MON, "часто", "format"),                      # не число
    (_make.MODE, "warp", "choice"),                # не из ряда
    (_make.LABEL, "длинное-имя", "long"),          # ≤ 8 знаков
    (_make.PEER, "10.8.1.300", "form"),            # опечатка адреса, а не имя
])
def test_a_value_out_of_its_rules_at_start_works_on_the_default_and_is_named(tmp_path, decl, bad, why):
    st = _make.stand(tmp_path, values={decl: bad})
    assert st.files.get(decl) == decl.default, "значение вне правил подействовало при старте"
    (event,) = st.events.of(REFUSED)
    assert event.variant == "start", "замечание сверки при старте — не вариантом start"
    row = _by_key(_make.items(st))[decl.key]
    assert (row["file"], row["why"]) == (decl.file, why), f"строка замечания не та: {row}"
    assert str(bad) in str(row["value"]), "в замечании нет того, что записано в файле"


def test_an_unknown_key_in_a_layout_file_does_not_work_and_is_named(tmp_path):
    st = _make.stand(tmp_path, values={MON: 4}, extra={"agent/schedule.yaml": {"scheduler.monitor_minutez": 7}})
    assert st.files.get(MON) == 4, "соседний верный ключ того же файла не принят"
    (row,) = [r for r in _make.items(st, "start") if r["why"] == "unknown"]
    assert row["file"] == "agent/schedule.yaml" and "monitor_minutez" in str(row["key"]), \
        "незнакомый ключ не назван администратору с файлом и ключом"


def test_all_flaws_of_one_load_come_as_one_event(tmp_path):
    st = _make.stand(tmp_path, values={MON: 0, _make.MODE: "warp"},
                     extra={"agent/health.yaml": {"health.nosuch": 1}})
    assert len(st.events.of(REFUSED)) == 1, "замечания одной сверки пришли россыпью"
    whys = sorted(r["why"] for r in _make.items(st))
    assert whys == ["choice", "range", "unknown"]


def test_a_broken_file_leaves_all_its_keys_on_defaults_and_does_not_stop_the_start(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30, MON: 7}, load=False)
    path = _make.path_of(st.root, _make.STEP)
    path.write_text("health: [step: 30\n", encoding="utf-8")
    st.load()                                                      # не поднимает
    assert st.files.get(_make.STEP) == 60, "ключ сломанного файла взял значение не умолчания"
    assert st.files.get(MON) == 7, "сломанный файл помешал принять соседний файл"
    rows = [r for r in _make.items(st, "start") if r["why"] == "file"]
    assert rows and rows[0]["file"] == "agent/health.yaml" and rows[0]["key"] == "", \
        "сломанный файл не назван строкой why=file с пустым ключом"


def test_the_load_does_not_rewrite_the_files(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5000, _make.STEP: 30}, comment="правил человек",
                     extra={"agent/health.yaml": {"health.nosuch": 1}}, load=False)
    before = {p: p.read_text(encoding="utf-8") for p in (st.root / "agent").iterdir()}
    st.load()
    after = {p: p.read_text(encoding="utf-8") for p in (st.root / "agent").iterdir()}
    assert after == before, "сверка переписала файл, который правил человек"


def test_a_file_outside_the_layout_is_neither_read_nor_named(tmp_path):
    st = _make.stand(tmp_path, load=False)
    (st.root / "agent" / "unknown-4.2.yaml").write_text("old:\n  key: [broken\n", encoding="utf-8")
    st.load()
    assert st.events.of(REFUSED) == [], "файл вне раскладки прочитан или назван"


def test_a_check_of_the_key_owner_refuses_a_value_that_fits_the_declaration(tmp_path):
    """`notifications.email_fallback: true` без ящика — вид верный, но владелец ключа (`notify.mail`) против."""
    def no_box(text: str) -> object:
        raise ApiError("failed", {"why": mail_model.NO_MAILBOX})

    st = _make.stand(tmp_path, values={mail_model.FALLBACK: True}, checks={mail_model.FALLBACK.key: no_box})
    assert st.files.get(mail_model.FALLBACK) is False, "значение, отвергнутое владельцем, подействовало"
    row = _by_key(_make.items(st, "start"))[mail_model.FALLBACK.key]
    assert row["why"] == "owner"


def test_get_of_a_refused_value_answers_the_acting_one_with_the_mark(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5000, _make.STEP: 30})
    mon, step = st.api.get([MON.key, _make.STEP.key])
    assert (mon.kind, mon.text, mon.refused) == ("int", str(MON.default), True), "экран назвал бы не то, что действует"
    assert (step.text, step.refused) == ("30", False)



@pytest.mark.parametrize("decl, held, value", [
    (_make.FLAG, "yes", True),                     # тумблер словом, вписанный руками
    (_make.FLAG, "off", False),
    (_make.STEP, "45", 45),                        # число словом
    (_make.STEP, 45.0, 45),                        # целое число с точкой
])
def test_a_hand_written_value_is_taken_with_the_old_tolerance_of_its_kind(tmp_path, decl, held, value):
    st = _make.stand(tmp_path, values={decl: held})
    assert st.files.get(decl) == value, "значение, которое прежние выпуски принимали, не подействовало"
    assert st.events.of(REFUSED) == []


def test_an_empty_value_in_the_file_works_as_if_the_key_were_absent(tmp_path):
    st = _make.stand(tmp_path, values={MON: None})
    assert st.files.get(MON) == MON.default and st.events.of(REFUSED) == []
