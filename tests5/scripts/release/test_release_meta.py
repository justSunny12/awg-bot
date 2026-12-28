"""Метаданные релиза (awg-bot-release.json, форма `meta.SCHEMA`): что боты принимают и что
отвергают, и инструмент выпуска tools/release_meta.py — строит то же из
awgbot/__version__.py, install/awg.lock и линии совместимости кода. Адресата у выпуска нет:
минимум один на выпуск."""
from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from awgbot.agent.updates.github import meta as m
from tools import release_meta as tool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def _meta(version="3.3.1", requires="3.3.0", **over):
    data = {"schema": m.SCHEMA, "version": version, "awg_gen": 1, "compat_floor": "5.0.0", "requires": requires}
    data.update(over)
    return data


def test_a_valid_file_is_accepted_and_read():
    meta = m.parse(json.dumps(_meta()).encode(), "v3.3.1")
    assert m.requires(meta) == (3, 3, 0)
    assert m.requires(m.check(_meta(requires="3.3.0.2"), "v3.3.1")) == (3, 3, 0, 2), "минимум — и хотфикс"


def test_unknown_fields_are_skipped_new_fields_come_with_the_same_schema():
    meta = _meta(extra={"x": 1}, roles={"main": {"requires": "9.9.9"}}, parts={"bot": "sha256:00"})
    assert m.check(meta, "v3.3.1") is meta
    assert m.requires(meta) == (3, 3, 0), "минимум — только верхнее поле, не поле незнакомого раздела"


@pytest.mark.parametrize("bad", [None, "", "5.0", "v5.0.0", "5.0.0.1.2", 5, ["5.0.0"], {"main": "5.0.0"}])
def test_a_release_without_a_minimum_is_refused(bad):
    """Минимум обязателен: без него выпуск не рассматривается (новое обязательное условие позже ввести
    нельзя — стоящий читатель его пропустит, поэтому поле есть с первой формы)."""
    meta = _meta(requires=bad) if bad is not None else {k: v for k, v in _meta().items() if k != "requires"}
    with pytest.raises(m.MetaError) as e:
        m.check(meta, "v3.3.1")
    assert e.value.why == "no_requires"


@pytest.mark.parametrize("why, meta, tag", [
    ("версия не тег", _meta("3.3.2"), "v3.3.1"),
    ("неизвестная схема", _meta(schema=1), "v3.3.1"),
    ("нет поколения", _meta(awg_gen=None), "v3.3.1"),
    ("нет линии совместимости", _meta(compat_floor=None), "v3.3.1"),
    ("линия не версия в три цифры", _meta(compat_floor="5.0"), "v3.3.1"),
    ("не объект", [1, 2], "v3.3.1"),
])
def test_broken_metadata_is_refused(why, meta, tag):
    with pytest.raises(m.MetaError):
        m.check(meta, tag)


def test_the_description_of_release_4_2_0_is_refused():
    with pytest.raises(m.MetaError):
        m.parse((ROOT / "docs" / "releases" / "v4.2.0.json").read_bytes(), "v4.2.0")


@pytest.mark.parametrize("schema, ok", [(1, False), (2, True)])
def test_the_former_form_is_refused_by_its_number_alone(schema, ok):
    """То же описание 4.2.0 с линией, минимумом и версией под тег: решает только номер формы."""
    doc = json.loads((ROOT / "docs" / "releases" / "v4.2.0.json").read_text(encoding="utf-8"))
    doc.update(schema=schema, version="5.0.0", compat_floor="5.0.0", requires="5.0.0")
    if ok:
        assert m.check(doc, "v5.0.0") is doc
    else:
        with pytest.raises(m.MetaError):
            m.check(doc, "v5.0.0")


def _reader_of_4_2_0() -> types.ModuleType:
    """Разбор метаданных выпуска 4.2.0 — его же кодом из тега."""
    done = subprocess.run(["git", "show", "v4.2.0:awgbot/infra/updates/meta.py"], cwd=ROOT, capture_output=True,
                          text=True, timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip("нет исходника тега v4.2.0")
    mod = types.ModuleType("meta_4_2_0")
    exec(compile(done.stdout, "v4.2.0:awgbot/infra/updates/meta.py", "exec"), mod.__dict__)
    return mod


@pytest.mark.parametrize("extra", [{}, {"roles": {"main": {"requires": "4.2.0"}, "gw": {"requires": "4.2.0"}}}],
                         ids=["form_2", "form_2_with_roles"])
def test_the_reader_of_4_2_0_refuses_the_new_form_whatever_it_carries(extra):
    """4.2.x описание формы 2 не разбирает при любом её составе: выпуск линии 5 для него — барьер, свои
    патчи ниже ставятся, как прежде. Ступень к форме не нужна."""
    old = _reader_of_4_2_0()
    with pytest.raises(old.MetaError):
        old.check(_meta("5.0.1", "5.0.0", **extra), "v5.0.1")


def test_garbage_and_oversize_are_refused():
    assert m.META_MAX == 16 * 1024, \
        "предел описания заморожен с формой: поднятый, он пропустит описание, которое стоящий 5.0.0 отвергнет"
    with pytest.raises(m.MetaError):
        m.parse(b"\xff not json", "v3.3.1")
    big = json.dumps(_meta(pad="x" * (m.META_MAX + 1))).encode()
    with pytest.raises(m.MetaError):
        m.parse(big, "v3.3.1")


def test_the_tool_builds_the_same_from_version_lock_and_line():
    ver, gen = tool.installed_version(), tool.awg_generation()
    floor = tool.compat_floor()                                # линия и минимум — из кода сборки
    assert tool.build(ver, gen) == {"schema": m.SCHEMA, "version": ver, "awg_gen": gen, "compat_floor": floor,
                                    "requires": floor}
    assert tool.build("3.3.1", 1) == _meta(compat_floor=floor, requires=floor)


def _run(*args):
    return subprocess.run([sys.executable, "-m", "tools.release_meta", *args], cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_the_tool_checks_files(tmp_path):
    good = tmp_path / "v3.3.1.json"
    good.write_text(json.dumps(_meta()), encoding="utf-8")
    assert _run("--check", str(good), "--expect-version", "3.3.1").returncode == 0
    wrong = _run("--check", str(good), "--expect-version", "3.3.2")
    assert wrong.returncode == 1 and "3.3.2" in wrong.stderr
    named = tmp_path / "v3.3.0.json"
    named.write_text(json.dumps(_meta()), encoding="utf-8")
    assert _run("--check", str(named)).returncode == 1, "версия в файле не равна имени файла"
    assert _run("--check").returncode == 2
    huge = tmp_path / "v3.3.3.json"
    huge.write_text(json.dumps(_meta("3.3.3", pad="x" * m.META_MAX)), encoding="utf-8")
    assert _run("--check", str(huge)).returncode == 1, "предел — как у бота"


def test_the_check_compares_the_generation_with_the_lock(tmp_path):
    ver, gen, floor = tool.installed_version(), tool.awg_generation(), tool.compat_floor()
    path = tmp_path / f"v{ver}.json"
    path.write_text(json.dumps(_meta(ver, floor, awg_gen=gen)), encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 0
    path.write_text(json.dumps(_meta(ver, awg_gen=gen + 1)), encoding="utf-8")
    bad = _run("--check", str(path), "--expect-version", ver)
    assert bad.returncode == 1 and "awg.lock" in bad.stderr


def test_the_compat_line_is_required_and_read_from_the_metadata():
    """`compat_floor` — линия совместимости поставки: без неё или не версией в три
    цифры выпуск не рассматривается; линия кода сборки — линия выпуска."""
    from awgbot.proto import release as line
    from awgbot.agent.updates.github import release as ghrel
    assert m.compat_floor(m.check(_meta(compat_floor="5.0.0"), "v3.3.1")) == "5.0.0"
    for bad in ("5.0", "5.0.0.1", "v5.0.0", 5, None, ["5.0.0"]):
        with pytest.raises(m.MetaError):
            m.check(_meta(compat_floor=bad), "v3.3.1")
    assert tool.compat_floor() == line.LINE
    release = ghrel.Release(tag="v3.3.1", version=(3, 3, 1), body="", asset_url="u", sha256="b" * 64,
                              meta=_meta(compat_floor="5.0.0"))
    assert release.line() == "5.0.0"
    assert dataclasses.replace(release, meta=None).line() == "", "без метаданных линия неизвестна"


def test_the_check_compares_the_compat_line_with_the_code(tmp_path):
    """Сборка: линия в файле обязана равняться COMPAT_FLOOR кода; файл без неё или
    не версией в поле — отказ выпуска."""
    ver, gen, floor = tool.installed_version(), tool.awg_generation(), tool.compat_floor()
    path = tmp_path / f"v{ver}.json"
    path.write_text(json.dumps(_meta(ver, floor, awg_gen=gen, compat_floor=floor)), encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 0
    path.write_text(json.dumps({k: v for k, v in _meta(ver, awg_gen=gen).items() if k != "compat_floor"}),
                    encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 1, "файл без линии прошёл сборку"
    path.write_text(json.dumps(_meta(ver, awg_gen=gen, compat_floor="99.0.0")), encoding="utf-8")
    bad = _run("--check", str(path), "--expect-version", ver)
    assert bad.returncode == 1 and "линия совместимости" in bad.stderr and floor in bad.stderr, bad.stderr
    path.write_text(json.dumps(_meta(ver, awg_gen=gen, compat_floor="5.0")), encoding="utf-8")
    bad = _run("--check", str(path))
    assert bad.returncode == 1 and "линии совместимости" in bad.stderr, bad.stderr


# ── минимум = COMPAT_FLOOR, адресатов нет ─────────────────────────────────────

def test_the_tool_writes_the_minimum_equal_to_the_compat_floor():
    """Ниже линии совместимости поставка не встаёт: минимум выпуска — сама линия, руками его не задают."""
    proc = _run()
    assert proc.returncode == 0, proc.stderr
    meta = json.loads(proc.stdout)
    assert (meta["requires"], meta["compat_floor"]) == (tool.compat_floor(), tool.compat_floor()), meta
    assert "roles" not in meta, "адресат выпуска вернулся"


@pytest.mark.parametrize("args", [("--main", "5.0.0"), ("--gw", "5.0.0"), ("--hashtags", "x.json"),
                                  ("--needs-gw", "5.0.0")])
def test_addressees_journal_lines_and_conditions_on_the_other_role_are_gone(args):
    proc = _run(*args)
    assert proc.returncode == 2 and proc.stdout == "", args


def test_the_check_of_a_ready_file_does_not_compare_its_minimum_with_the_floor(tmp_path):
    """--check проверяет выпущенный файл (в том числе с другим минимумом) — сверка минимума
    с нынешней линией ему не нужна."""
    floor = tool.compat_floor()
    old = "3.3.0" if floor != "3.3.0" else "3.2.0"
    path = tmp_path / "v3.3.1.json"
    path.write_text(json.dumps(_meta(requires=old)), encoding="utf-8")
    proc = _run("--check", str(path))
    assert proc.returncode == 0 and "COMPAT_FLOOR" not in proc.stderr, proc.stderr
