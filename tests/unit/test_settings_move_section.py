"""Перенос раздела `reserve` из app.yaml в reserve.yaml снят: его сделал выпуск 4.2.0,
а минимум обновления и версия совместимости не ниже 4.2.0. `settings.init` прежний
раздел не читает и файлов не пишет; копию раздела, которую 4.2.0 оставил в живом
app.yaml для отката, снимает вторая половина обновления (`conf_drop_moved_copy` в
install/lib/update.sh) — после снимка данных, модулем настроек нового кода, вместе
с комментарием 4.2.0 над разделом.

Цена ошибки: init, переносящий раздел по-прежнему, затирал бы правки reserve.yaml
значениями копии; копия, оставшаяся в app.yaml, — мёртвые настройки, которые
администратор правит, а бот не читает; шаг, роняющий обновление на неразбираемом
app.yaml, — хост без обновления из-за ручной правки; шаг до снимка — откат по снимку
вернул бы app.yaml уже без копии."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.common import settings
from tests.botscript import flat
from tests.unit.test_cli_script import _extract_func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# app.yaml так, как его оставил перенос 4.2.0: копия раздела с меткой и отпечатками и
# комментарий над ней (текст — дословно из кода переноса тега v4.2.0)
APP_420 = ("# шапка\nrole: \"client\"\nnetwork:\n  server_host: 192.0.2.10   # адрес\n"
           "# Этот раздел перенесён в reserve.yaml — конфигурация считывается оттуда. Здесь оставлена копия "
           "для отката на прошлые версии.\n"
           "# Редактируй reserve.yaml: параметры, изменённые здесь, перезапишут целевой файл при следующем "
           "запуске бота.\n"
           "reserve:\n  ready: true\n  pair_port: 47200\n  quorum:\n    probe_seconds: 20\n    act: true\n"
           "  moved: reserve.yaml\n  moved_sum: {ready: b5bea41b, pair_port: 4f277a7f, quorum: ad71211e}\n"
           "routing:\n  x: 1   # икс\n")
APP_AFTER = ("# шапка\nrole: \"client\"\nnetwork:\n  server_host: 192.0.2.10   # адрес\n"
             "routing:\n  x: 1   # икс\n")
RSV = "# шаблон\nready: false                 # тумблер\npair_port: 47101\n"
DROPPED = "копия раздела reserve убрана из {app} — настройки резерва читаются из reserve.yaml"
KEPT = ("копия раздела reserve в {app} не убрана — она ни на что не влияет (настройки резерва читаются "
        "из reserve.yaml), убрать её можно руками")


def _conf(tmp_path: Path, app: str = APP_420, rsv: str = RSV) -> Path:
    d = tmp_path / "conf"; d.mkdir()
    (d / "app.yaml").write_text(app, encoding="utf-8")
    (d / "reserve.yaml").write_text(rsv, encoding="utf-8")
    return d


def test_init_reads_reserve_yaml_only_and_writes_nothing(tmp_path):
    from tests.conftest import restore_settings
    d = _conf(tmp_path)
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()}
    settings.init(d)
    try:
        assert settings.get("reserve.ready") is False and settings.get_int("reserve.pair_port") == 47101, \
            "значения копии в app.yaml легли поверх reserve.yaml"
        assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()} == before, "init пишет файлы"
        assert not hasattr(settings, "move_failures"), "замечание о сбое переноса пережило перенос"
    finally:
        restore_settings()


# ── шаг обновления: копия раздела — прочь ────────────────────────────────────

def _install(tmp_path: Path, python: str | None = None) -> Path:
    """Каталог установки: код — настоящий (ссылкой), Python окружения — интерпретатор тестов
    или подставной `python`."""
    inst = tmp_path / "opt"; (inst / "venv" / "bin").mkdir(parents=True)
    (inst / "awgbot").symlink_to(ROOT / "awgbot")
    py = inst / "venv" / "bin" / "python"
    # обёрткой, а не ссылкой: ссылка на Python окружения теряет его пакеты (ruamel, yaml)
    py.write_text(python if python is not None else f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    py.chmod(0o755)
    return inst


def _drop(tmp_path: Path, conf: Path, inst: Path) -> subprocess.CompletedProcess:
    script = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; CONF_DIR="{conf}"; DATA_DIR="{tmp_path}/data"; ENV_FILE="{tmp_path}/env"',
        'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }',
        _extract_func(script, "prev_code_py"), _extract_func(script, "conf_drop_moved_copy"),
        "conf_drop_moved_copy", "echo AFTER",
    ])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})


def test_the_update_step_drops_the_copy_left_by_420_with_its_comment(tmp_path):
    d = _conf(tmp_path)
    inst = _install(tmp_path)
    r = _drop(tmp_path, d, inst)
    assert r.returncode == 0 and "AFTER" in r.stdout, r.stdout + r.stderr
    assert (d / "app.yaml").read_text(encoding="utf-8") == APP_AFTER
    assert (d / "reserve.yaml").read_text(encoding="utf-8") == RSV, "reserve.yaml тронут"
    assert f"LOG {DROPPED.format(app=d / 'app.yaml')}" in r.stdout, r.stdout
    # второй прогон (следующее обновление) — ничего и ни слова
    r = _drop(tmp_path, d, inst)
    assert r.returncode == 0 and r.stdout == "AFTER\n" and r.stderr == "", r.stdout + r.stderr
    assert (d / "app.yaml").read_text(encoding="utf-8") == APP_AFTER


def test_a_broken_app_yaml_keeps_the_copy_and_the_update_goes_on(tmp_path):
    """Дубль ключа после ручной правки: ruamel файл не разбирает — копия остаётся,
    предупреждение, шаг не роняет вторую половину."""
    broken = APP_420.replace("  server_host: 192.0.2.10   # адрес\n",
                             "  server_host: 192.0.2.10   # адрес\n  server_host: 192.0.2.11\n")
    d = _conf(tmp_path, app=broken)
    r = _drop(tmp_path, d, _install(tmp_path))
    assert r.returncode == 0 and "AFTER" in r.stdout, r.stdout + r.stderr
    assert f"WARN {KEPT.format(app=d / 'app.yaml')}" in r.stderr, r.stderr
    assert (d / "app.yaml").read_text(encoding="utf-8") == broken


def test_without_the_section_the_step_does_not_even_start_python(tmp_path):
    d = _conf(tmp_path, app=APP_AFTER)
    mark = tmp_path / "python-called"
    r = _drop(tmp_path, d, _install(tmp_path, python=f'#!/bin/sh\ntouch "{mark}"\nexit 1\n'))
    assert r.returncode == 0 and r.stdout == "AFTER\n" and r.stderr == "", r.stdout + r.stderr
    assert not mark.exists()


def test_the_step_runs_after_the_snapshot_and_not_for_a_wipe():
    """Снимок данных снят раньше: откат по нему вернёт app.yaml вместе с копией. После
    ветки wipe: настройки, которые сейчас удалят, чистить незачем."""
    post = _extract_func(flat(), "cmd_post_update")
    calls = [ln.strip() for ln in post.splitlines()]
    at = next(i for i, ln in enumerate(calls) if ln.startswith("conf_drop_moved_copy"))
    assert next(i for i, ln in enumerate(calls) if ln.startswith("prev_data_begin")) < at
    assert next(i for i, ln in enumerate(calls) if ln.startswith('die "запусти: sudo awg-bot reconfigure"')) < at
    assert next(i for i, ln in enumerate(calls) if ln.startswith("systemctl start")) > at, "копия снимается после старта"


def test_the_move_shim_is_still_needed():
    """Сторож снятия: перенос раздела держат, пока UPDATE_FROM ниже 4.2.0 (хосты 4.0/4.1
    прыгали бы сюда напрямую), копию и повторный перенос — пока COMPAT_FLOOR ниже 4.2.0
    (откат, бэкапы). Переноса в коде нет — сторожить нечего; вернулся — снова красный,
    когда его границы пройдены."""
    from awgbot.common import compat
    moved = getattr(settings, "_MOVED_SECTIONS", ())
    if not moved:
        return
    v = lambda raw: tuple(int(x) for x in raw.split(".")[:3])      # noqa: E731
    assert v(compat.UPDATE_FROM) < (4, 2, 0) or v(compat.COMPAT_FLOOR) < (4, 2, 0), \
        ("шим переноса пора снять вместе с копией: UPDATE_FROM и COMPAT_FLOOR не ниже 4.2.0 — "
         "убрать _MOVED_SECTIONS и шагом снять раздел reserve из живых app.yaml (drop_keys app.reserve)")

