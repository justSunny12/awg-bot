"""awg-bot.sh: окно сторожа обновления — настройка `agent/updates.yaml`.

`guard_minutes` — за сколько минут новая версия должна выйти на связь (2…60, по
умолчанию 10), `guard_boot_minutes` — не меньше стольких минут после
перезагрузки в окне (1…30 и не больше `guard_minutes`, по умолчанию 5). Читает их
одна функция там, где сторожа взводят или решают: вторая половина обновления и
`__update_guard` (таймер, проверка на старте сервиса). Значение не по форме,
пустое или ключа нет — умолчание и одна строка предупреждения; таймер, остаток
после загрузки и все тексты о сроке берут одно и то же значение.

Цена ошибки: окно, зашитое в код, — медленный канал или слабый шлюз откатываются
каждым обновлением; цифра человека, молча заменённая умолчанием, — он думает, что
у новой версии час, а у неё десять минут; текст «за 10 минут» при окне в 30 —
неправда в журнале и в чате. Скрипт настоящий целиком (обвязка —
tests/unit/test_update_guard.py, _Host).
"""
from __future__ import annotations

import re

import pytest

from tests5.kit.shell import flat
from tests5.scripts.update.test_update_guard import _Host, _age

pytestmark = pytest.mark.unit

WARN = "окно сторожа обновления: "


def _conf(host: _Host, text: str | None) -> None:
    """agent/updates.yaml установки: None — файла нет."""
    path = host.conf / "updates.yaml"
    if text is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text('repo: "justSunny12/awg-bot"\n' + text, encoding="utf-8")


def _armed_for(host: _Host) -> list[str]:
    return [m for c in host.log() if c.startswith("systemd-run") for m in re.findall(r"--on-active=(\d+)min", c)]


def _warns(r) -> list[str]:
    return [ln for ln in (r.stdout + r.stderr).splitlines() if WARN in ln]


# ── умолчания ────────────────────────────────────────────────────────────────

def test_without_the_keys_the_window_is_ten_minutes_and_nothing_is_said(tmp_path):
    """Файл настроек старше ключей — у каждого хоста, обновлённого с прежних версий: умолчание — обычное
    состояние, и предупреждение о нём на каждом обновлении и каждой загрузке было бы шумом."""
    host = _Host(tmp_path)
    _conf(host, None)
    r = host.post_update()
    assert _armed_for(host) == ["10"], host.log()
    assert "сторож посмотрит через 10 минут" in r.stdout
    assert _warns(r) == [], _warns(r)


@pytest.mark.parametrize("text", ["guard_minutes:\nguard_boot_minutes: 5\n", "guard_minutes: 10\nguard_boot_minutes:\n"],
                         ids=["window-empty", "boot-empty"])
def test_an_empty_key_reads_as_absent(tmp_path, text):
    host = _Host(tmp_path)
    _conf(host, text)
    r = host.post_update()
    assert _armed_for(host) == ["10"] and _warns(r) == [], r.stdout + r.stderr


def test_the_shipped_template_carries_the_defaults_and_reads_without_a_warning(tmp_path):
    from tests5.scripts.update.test_update_guard import ROOT
    host = _Host(tmp_path)
    (host.conf / "updates.yaml").write_text((ROOT / "conf" / "agent" / "updates.yaml").read_text(encoding="utf-8"),
                                            encoding="utf-8")
    r = host.post_update()
    assert _armed_for(host) == ["10"] and _warns(r) == [], r.stdout + r.stderr


# ── значение в пределах ─────────────────────────────────────────────────────

def test_a_window_in_range_drives_the_timer_and_every_text(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 3   # медленный канал\nguard_boot_minutes: 2\n")
    r = host.post_update()
    assert _armed_for(host) == ["3"] and _warns(r) == [], r.stdout + r.stderr
    assert "сторож посмотрит через 3 минуты" in r.stdout
    r = host.guard()                                     # отметки нет — откат таймером
    assert f"v{host.new} не вышла на связь за 3 минуты — возвращаю v{host.prev}" in r.stdout + r.stderr
    assert host.whose() == "old"


@pytest.mark.parametrize("minutes, words", [(21, "21 минуту"), (12, "12 минут"), (24, "24 минуты"), (60, "60 минут")])
def test_the_minutes_are_said_in_the_right_form(tmp_path, minutes, words):
    host = _Host(tmp_path)
    _conf(host, f'guard_minutes: "{minutes}"\nguard_boot_minutes: 5\n')
    r = host.post_update()
    assert _armed_for(host) == [str(minutes)] and f"сторож посмотрит через {words}" in r.stdout, r.stdout + r.stderr


def test_a_window_with_a_rollback_refused_names_the_same_minutes(tmp_path):
    """Отказ отката (прежнего кода нет) — та же цифра в строке."""
    import shutil
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 25\nguard_boot_minutes: 5\n")
    host.post_update()
    shutil.rmtree(host.inst / ".prev-code")
    r = host.run("__update_guard")
    assert f"v{host.new} не вышла на связь за 25 минут, но прежнего кода нет — откатывать некуда" in r.stderr, r.stderr


# ── негодные значения ───────────────────────────────────────────────────────

@pytest.mark.parametrize("value, said", [
    ("abc", "guard_minutes «abc» — не целое от 2 до 60"),
    ("1", "guard_minutes «1» — не целое от 2 до 60"),
    ("61", "guard_minutes «61» — не целое от 2 до 60"),
    ("5.5", "guard_minutes «5.5» — не целое от 2 до 60"),
    ("-5", "guard_minutes «-5» — не целое от 2 до 60"),
    ("1000", "guard_minutes «1000» — не целое от 2 до 60"),
], ids=["word", "below", "above", "fraction", "negative", "long"])
def test_a_bad_window_takes_the_default_and_says_it_once(tmp_path, value, said):
    host = _Host(tmp_path)
    _conf(host, f"guard_minutes: {value}\nguard_boot_minutes: 5\n")
    r = host.post_update()
    assert _armed_for(host) == ["10"] and "сторож посмотрит через 10 минут" in r.stdout, r.stdout + r.stderr
    warns = _warns(r)
    assert len(warns) == 1 and said in warns[0] and "беру 10 мин" in warns[0], warns


@pytest.mark.parametrize("value, said", [
    ("0", "guard_boot_minutes «0» — не целое от 1 до 30"),
    ("31", "guard_boot_minutes «31» — не целое от 1 до 30"),
    ("x", "guard_boot_minutes «x» — не целое от 1 до 30"),
], ids=["zero", "above", "word"])
def test_a_bad_boot_minimum_takes_the_default_and_says_it_once(tmp_path, value, said):
    host = _Host(tmp_path)
    _conf(host, f"guard_minutes: 20\nguard_boot_minutes: {value}\n")
    host.post_update()
    _age(host, 19)                                       # остаток — минута, после загрузки — умолчание 5
    r = host.guard("--start")
    assert _armed_for(host) == ["5"], host.log()
    warns = _warns(r)
    assert len(warns) == 1 and said in warns[0] and "не меньше 5 мин" in warns[0], warns


def test_a_boot_minimum_above_the_window_is_refused(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 8\nguard_boot_minutes: 9\n")
    r = host.post_update()
    warns = _warns(r)
    assert len(warns) == 1 and "guard_boot_minutes 9 больше guard_minutes 8" in warns[0] \
        and "не меньше 5 мин" in warns[0], warns
    assert _armed_for(host) == ["8"]


def test_the_default_boot_minimum_is_not_longer_than_a_short_window(tmp_path):
    """Окно короче умолчания остатка (3 < 5): после загрузки — не дольше самого окна."""
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 3\nguard_boot_minutes: 4\n")
    r = host.post_update()
    assert "не меньше 3 мин" in _warns(r)[0], _warns(r)
    _age(host, 30)
    host.guard("--start")
    assert _armed_for(host) == ["3"], host.log()


# ── перезагрузка в окне ─────────────────────────────────────────────────────

def test_a_reboot_inside_the_window_counts_what_is_left_of_the_set_minutes(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 30\nguard_boot_minutes: 8\n")
    host.post_update()
    _age(host, 4)
    r = host.guard("--start")
    assert _armed_for(host) == ["26"] and "сторож обновления потерян (перезагрузка) — взвожу заново на 26 мин" in r.stdout


def test_a_reboot_late_in_the_window_gives_the_set_boot_minimum(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 30\nguard_boot_minutes: 8\n")
    host.post_update()
    _age(host, 29)
    r = host.guard("--start")
    assert _armed_for(host) == ["8"] and "взвожу заново на 8 мин" in r.stdout, r.stdout


def test_a_rollback_at_start_names_the_set_window(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 15\nguard_boot_minutes: 5\n")
    host.post_update()
    _age(host, 40)
    r = host.guard("--start", run_rc=1)
    assert f"v{host.new} не вышла на связь за 15 минут — возвращаю v{host.prev}" in r.stdout + r.stderr
    assert host.whose() == "old"


def test_alive_does_not_read_the_window(tmp_path):
    """Бот поставил отметку: фиксации окно не нужно — строки о ключах нет."""
    host = _Host(tmp_path)
    host.post_update()
    _conf(host, "guard_minutes: oops\n")
    host.mark(host.new)
    r = host.guard("--alive")
    assert _warns(r) == [] and not (host.inst / ".prev-code").exists()


# ── одно место чтения ───────────────────────────────────────────────────────

def test_the_keys_are_read_in_one_function_only():
    text = flat()
    reads = [m.start() for m in re.finditer(r"yaml_get(?:_in)?\s+\"[^\"]*\"\s+(?:\w+\s+)?guard_(?:boot_)?minutes", text)]
    assert len(reads) == 2, "ключи окна читаются не в одном месте"
    func = re.search(r"^update_guard_window\(\) \{.*?^\}$", text, re.S | re.M)
    assert func and all(func.start() < at < func.end() for at in reads)
    assert not re.search(r"^UPDATE_GUARD_MIN=[0-9]", text, re.M), "окно снова зашито числом"


def test_no_text_of_the_script_names_the_window_by_a_literal():
    """Строки о сроке сторожа — только через прочитанное значение."""
    text = flat()
    for pat in (r"на связь за \d+ минут", r"сторож посмотрит через \d+ минут"):
        assert not re.search(pat, text), pat
