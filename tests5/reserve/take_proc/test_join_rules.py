"""Правила процесса открытия сверх хода целиком: пакет того поколения, что видел агент; итог сборки по журналу — в
шагах `clone_up` и `done`; сборки над базой гостя — через `GuestDb` в своё время; лишние точки шлюзов, не сошедшиеся с
ключом, — диагностикой с номерами; хранилище — по раскладке `guest.layout`; вход — кодеком данных автоматов."""
from __future__ import annotations

import dataclasses
import json
import os
import stat
from pathlib import Path

import pytest

from awgbot.agent.reserve.fsm import codec
from awgbot.agent.reserve.guest import layout
from awgbot.agent.reserve.pair.keys.model import KeysError, RESERVE_X

from ._make import (GEN, NETS, SEALED, before, button_data, code_data, given_data, make, opened, parts, shares_data,
                    step_of)

J_FIELDS = ("jgap", "jlost", "jtail", "jbtail", "jggap")


# ── поколение пакета ─────────────────────────────────────────────────────────

def test_a_button_move_with_a_package_of_another_generation_fails_before_the_one_time_key(tmp_path: Path) -> None:
    """Цена ошибки: пакет сменился между решением агента и запуском, а процесс публикует разовый ключ — основа
    запечатывает ему `K` пакета, которого агент не видел; поколение возврата расходится с запомненным."""
    rig = make(tmp_path, header_gen=GEN + 1)
    assert rig.run(button_data(), line=SEALED) == 1
    assert rig.fail().fail == "pkg_form", f"пакет другого поколения: {rig.fail()!r}"
    assert "eph" not in rig.kinds(), f"разовый ключ сказан для чужого пакета: {rig.kinds()}"
    assert rig.seal.calls_of("open_sealed_k") == [] and rig.intake.calls_of("line") == []


def test_a_package_of_another_generation_on_the_code_path_is_before_m(tmp_path: Path) -> None:
    """Цена ошибки: отказ «не тот пакет» по коду идёт без `pre_m` — агент ставит отметку «ключ основы известен»,
    хотя код до ящика не дошёл."""
    rig = make(tmp_path, header_gen=GEN - 1)
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "pkg_form" and fail.pre_m is True, f"{fail!r}"
    assert rig.boxes.calls_of("by_code") == [], "код пошёл в ящик при чужом пакете"


# ── итог сборки по журналу ───────────────────────────────────────────────────

def test_the_journal_outcome_rides_in_clone_up_and_done(tmp_path: Path) -> None:
    """Цена ошибки: разрыв журнала при сборке базы гостя не доходит до агента — он молчит администратору, а решения
    гостя с места разрыва основа примет поверх своих; хвосты сторон не попадают даже в журнал."""
    got = dataclasses.replace(opened(None), gap_n=141, lost=3, guest_tail=4, base_tail=5, guest_gap_n=6)
    rig = make(tmp_path, opened_as=got)
    assert rig.run(code_data()) == 0, f"{rig.kinds()}"
    want = {"jgap": 141, "jlost": 3, "jtail": 4, "jbtail": 5, "jggap": 6}
    for kind in ("clone_up", "done"):
        step = step_of(rig, kind)
        assert {f: getattr(step, f) for f in J_FIELDS} == want, f"итог журнала в шаге {kind}: {step!r}"


def test_the_journal_outcome_reaches_done_without_a_record_too(tmp_path: Path) -> None:
    """Цена ошибки: при переезде кнопкой (запись не меняется) `done` приходит без итога журнала — агент, который
    узнаёт итог по `done`, теряет разрыв."""
    got = dataclasses.replace(opened(None), gap_n=7, lost=1)
    rig = make(tmp_path, opened_as=got)
    assert rig.run(button_data(), line=SEALED) == 0, f"{rig.kinds()}"
    done = step_of(rig, "done")
    assert done.record_skipped is True and (done.jgap, done.jlost) == (7, 1), f"{done!r}"


def test_without_a_journal_the_outcome_fields_are_zero(tmp_path: Path) -> None:
    rig = make(tmp_path, pkg_parts=parts(jrn=False))
    assert rig.run(code_data()) == 0
    for kind in ("clone_up", "done"):
        step = step_of(rig, kind)
        assert all(getattr(step, f) == 0 for f in J_FIELDS), f"итог журнала без журнала: {step!r}"


# ── сборки над базой гостя ───────────────────────────────────────────────────

def test_the_journal_store_is_built_over_the_guest_base_once_it_lies_in_the_store(tmp_path: Path) -> None:
    """Цена ошибки: хранилище журнала собирается до того, как база легла в хранилище, или над чужим файлом — сборка
    базы гостя идёт по пустому месту, гость стартует без событий основы."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    db_file = f"{rig.paths.store}/{layout.DB}"
    assert rig.guest.calls_of("opener") == [{"db": db_file, "guest_dir": rig.paths.guest_jrn}]
    build = rig.opener.calls_of("build")[0]
    assert (build["db"], build["keep_dir"], build["guest_dir"]) == (db_file, rig.paths.keep_jrn, rig.paths.guest_jrn)
    assert before(rig.order(), "host:store_mount", "guest:opener"), f"сборщик раньше хранилища: {rig.order()}"


def test_the_administrator_is_read_from_the_guest_base_after_the_journal(tmp_path: Path) -> None:
    """Цена ошибки: администратор читается до журнала — привязка, назначенная основой после снимка, не видна, и
    гость поднимается «без администратора» или с прежним."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    assert rig.guest.calls_of("admin") == [{"db": f"{rig.paths.store}/{layout.DB}"}]
    assert before(rig.order(), "opener:build", "guest:admin"), f"администратор раньше журнала: {rig.order()}"
    assert before(rig.order(), "guest:admin", "step:store") and before(rig.order(), "guest:admin", "host:take")


def test_an_unreadable_guest_base_for_the_administrator_is_no_admin(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.guest.reset("admin").raises("admin", OSError("DUMMY base unreadable"))
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "no_admin" and "DUMMY" not in fail.detail, f"{fail!r}"
    assert "take" not in rig.host_ops()


# ── точки шлюзов, не сошедшиеся с ключом ─────────────────────────────────────

def test_points_that_do_not_fit_the_key_are_named_by_number_and_the_opening_goes_on(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Цена ошибки: точка шлюза испорчена, ключ собран без неё, а процесс молчит — администратор не знает, какой
    шлюз чинить, и следующий переезд без этого шлюза может не набрать кворума."""
    rig = make(tmp_path)
    rig.boxes.reset("odd_shares").answer("odd_shares", (4, RESERVE_X))
    assert rig.run(shares_data()) == 0, f"{rig.kinds()}"
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.strip()]
    assert len(lines) == 2, f"не по строке на несошедшуюся точку: {lines}"
    assert "3" in lines[0], f"точка шлюза слота 3 (x = 4) не названа номером: {lines[0]!r}"
    assert not any(s in "\n".join(lines) for s in rig.secrets()), "секрет в диагностике точек"
    call = rig.boxes.calls_of("odd_shares")[0]
    assert call["points"] == rig.boxes.calls_of("by_shares")[0]["points"], "сверены не те точки, что собрали ключ"


def test_a_failing_check_of_extra_points_does_not_stop_the_opening(tmp_path: Path,
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    rig = make(tmp_path)
    rig.boxes.reset("odd_shares").raises("odd_shares", KeysError("seal"))
    assert rig.run(shares_data()) == 0, f"{rig.kinds()}"
    assert capsys.readouterr().err.strip() == ""


# ── раскладка хранилища ──────────────────────────────────────────────────────

def test_the_store_is_laid_out_by_the_guest_layout(tmp_path: Path) -> None:
    """Цена ошибки: процесс кладёт файлы не под теми именами, что читает гостевой экземпляр, — гость стартует без
    ключа, токена или вебхука, хотя открытие сказало `done`."""
    rig = make(tmp_path)
    data = given_data(ttl=90)
    assert rig.run(data) == 0, f"{rig.kinds()}"
    store = Path(rig.paths.store)
    for name in (layout.DB, layout.K, layout.PKG_META, layout.WEBHOOK, layout.TG_POOL, layout.ENV):
        path = store / name
        assert path.is_file(), f"нет файла {name} в хранилище"
        if name != layout.TG_POOL:
            assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, f"{name} доступен не только владельцу"
    assert (store / layout.DB).read_bytes() == rig.db
    meta = json.loads((store / layout.PKG_META).read_text())
    assert (meta["pkg_gen"], meta["ttl"]) == (GEN, 90), f"{meta!r}"
    assert set(json.loads((store / layout.WEBHOOK).read_text())) >= {"port", "path", "secret", "key", "cert"}


def test_stale_marks_of_a_previous_service_are_removed(tmp_path: Path) -> None:
    """Цена ошибки: отметка «ставить вебхук» прошлого обслуживания остаётся в хранилище — гость забирает бота основы
    до факта записи."""
    rig = make(tmp_path)
    store = Path(rig.paths.store)
    for mark in layout.STALE_MARKS:
        (store / mark).write_text("1")
    assert rig.run(code_data()) == 0
    assert not any((store / mark).exists() for mark in layout.STALE_MARKS), "отметки прошлого обслуживания остались"


# ── форма входа ──────────────────────────────────────────────────────────────

def _intake(tmp_path: Path, text: str, line: str | None = None):
    from awgbot.agent.reserve.take.proc.seams import FileIntake
    src = tmp_path / "in"
    src.write_text(text)
    side = None
    if line is not None:
        side = tmp_path / "line"
        side.write_text(line)
    t = [0.0]
    return src, FileIntake(str(src), None if side is None else str(side), store=str(tmp_path),
                           mono=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))


@pytest.mark.parametrize("make_data", [code_data, shares_data, button_data, given_data],
                         ids=["code", "quorum", "button", "given"])
def test_the_input_line_is_the_automata_codec_of_open_data(tmp_path: Path, make_data) -> None:
    """Цена ошибки: процесс читает вход не той формой, что пишет агент, — точки кворума (вложенные пары) теряются,
    и открытие по голосам всегда срывается на `input`."""
    data = make_data()
    src, intake = _intake(tmp_path, codec.dump(data) + "\n")
    assert intake.data() == data
    assert not src.exists(), "файл входа с секретами не удалён после чтения"


@pytest.mark.parametrize("text", ["not a codec line", json.dumps({"oid": "x"}), codec.dump(NETS)])
def test_an_input_not_of_the_form_is_an_input_failure(tmp_path: Path, text: str) -> None:
    _src, intake = _intake(tmp_path, text)
    with pytest.raises(Exception) as e:
        intake.data()
    assert getattr(e.value, "code", None) == "input", f"вход не по форме — не `input`: {e.value!r}"


@pytest.mark.parametrize("line", [SEALED, json.dumps({"sealed": SEALED})], ids=["hex", "object"])
def test_the_second_line_is_hex_or_a_sealed_object(tmp_path: Path, line: str) -> None:
    _src, intake = _intake(tmp_path, codec.dump(button_data()), line + "\n")
    assert intake.line(5.0) == SEALED


@pytest.mark.parametrize("make_data", [code_data, shares_data], ids=["code", "quorum"])
def test_no_dns_setting_at_all_on_the_emergency_path_is_dns_manual(tmp_path: Path, make_data) -> None:
    """Цена ошибки: в пакете нет конверта DNS (запись основы ведётся руками), а аварийное открытие доходит до `done` —
    пользователи остаются на мёртвой основе, а гость забирает её бота."""
    rig = make(tmp_path, dns_in_pkg=None)
    assert rig.run(make_data()) == 1
    fail = rig.fail()
    assert fail.fail == "dns_manual" and fail.record_changed is False, f"{fail!r}"
    assert rig.dns.calls_of("put") == []
    assert all(c["name"] != "tg_take" for c in rig.host.calls_of("guest_put"))
