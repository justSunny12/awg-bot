"""awg-bot.sh: возврат со снимком данных — сначала данные рядом, потом код.

Все пути возврата со снимком (`awg-bot rollback`, сторож обновления — по таймеру
и из запуска службы, откат набора, ловушка второй половины) раскладывают данные
снимка рядом с нынешними ДО остановки служб и подмены кода. Раскладка отказала
(кончилось место — снимку нужен ещё один полный экземпляр базы и настроек) —
отказ всего возврата: код и окружение — новой версии, её база на месте, снимок и
прежний код целы, возврат повторяется, когда место освободят.

Цена ошибки: прежний код, поднятый над базой новой версии, — ровно то, от чего
снимок и снимается: он её не прочтёт, а повторить возврат уже нечем (прежний код
израсходован, снимок без кода убирает следующее обновление). Скрипт настоящий
целиком (обвязка — tests/unit/test_update_prev_data.py), копирование из снимка —
подставным cp: отмечает раскладку в журнале вызовов и по CP_FULL отказывает,
как на полном диске.
"""
from __future__ import annotations

import pytest

from tests5.scripts.update.test_update_guard import _exe, _guard_state
from tests5.scripts.update.test_update_prev_data import _Cross, _held

pytestmark = pytest.mark.unit

MIGRATED = b"DUMMY migrated database"
_CP = ('#!/bin/sh\nfor a in "$@"; do case "$a" in */.prev-data/db/.|*/.prev-data/etc/.)\n'
       '  echo "cp-stage" >> "$CALLS"\n'
       '  if [ -n "${CP_FULL:-}" ]; then echo "cp: No space left on device" >&2; exit 1; fi ;; esac; done\n'
       'exec /bin/cp "$@"\n')
FULL = {"CP_FULL": "1"}


def _disk(host: _Cross) -> _Cross:
    _exe(host.bin / "cp", _CP)
    host.calls.write_text("", encoding="utf-8")
    return host


def _new_stays(host: _Cross) -> None:
    """Возврат отменён целиком: код, окружение и база — новой версии; снимок и прежний код целы."""
    assert host.whose() == "new", "прежний код поставлен, а его данные не легли"
    assert host.venv() == host.env_new, "окружение сменено, а код — нет"
    assert (host.data / "bot.db").read_bytes() == MIGRATED, "база новой версии тронута"
    assert (host.snap / "meta").exists(), "снимок потерян — возврат не повторить"
    assert not list(host.data.parent.glob(".*prev-data-in*")) and not list(host.etc.parent.glob(".*prev-data-in*")), \
        "раскладка рядом осталась после отказа"


# ── awg-bot rollback ─────────────────────────────────────────────────────────

def test_rollback_with_a_full_disk_refuses_before_the_service_is_touched(tmp_path):
    host = _disk(_Cross(tmp_path).sealed())
    r = host.run("rollback", typed="rollback", env=FULL)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "данные снимка не легли рядом с нынешними" in r.stderr and "откат отменён, ничего не менялось" in r.stderr
    _new_stays(host)
    assert (host.snap / "code" / "whose").read_text(encoding="utf-8") == "old", "прежний код израсходован"
    assert not [c for c in host.log() if c.startswith(("systemctl stop", "systemctl start"))], host.log()
    # место освободили — тот же возврат проходит
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before


def test_rollback_lays_the_data_beside_before_it_stops_the_service(tmp_path):
    host = _disk(_Cross(tmp_path).sealed())
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert log.index("cp-stage") < log.index("systemctl stop awg-bot") < log.index("systemctl daemon-reload"), log


# ── сторож ───────────────────────────────────────────────────────────────────

def test_the_guard_with_a_full_disk_leaves_the_new_version_and_the_way_back(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _disk(host)
    r = host.run("__update_guard", env=FULL)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "данные снимка не легли рядом с нынешними" in r.stderr and "откат невозможен, новая версия оставлена" in r.stderr
    _new_stays(host)
    assert (host.inst / ".prev-code" / "whose").read_text(encoding="utf-8") == "old"
    assert not (host.data / "update-rolled-back").exists(), "метка отката без отката"
    assert not [c for c in host.log() if c.startswith(("systemctl stop", "systemctl start"))], host.log()
    # прежнюю версию возвращает человек, освободив место
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before


def test_the_guard_at_service_start_with_a_full_disk_leaves_the_new_version(tmp_path):
    """Окно вышло за перезагрузку, таймер взвести нечем — решение в ExecStartPre."""
    import time
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    st = _guard_state(host)
    st["AT"] = str(int(time.time()) - 11 * 60)
    (host.rootdir / "update-guard").write_text("".join(f"{k}={v}\n" for k, v in st.items()), encoding="utf-8")
    _disk(host)
    r = host.run("__update_guard", "--start", run_rc=1, env=FULL)
    assert "откат невозможен, новая версия оставлена" in r.stderr, r.stdout + r.stderr
    _new_stays(host)
    assert not (host.data / "update-rolled-back").exists()


def test_the_guard_lays_the_data_beside_before_it_stops_the_service(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _disk(host)
    r = host.run("__update_guard")
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert log.index("cp-stage") < log.index("systemctl stop awg-bot"), log
    assert host.state() == host.before


# ── откат набора ─────────────────────────────────────────────────────────────

def test_the_revert_of_the_set_with_a_full_disk_is_not_a_return(tmp_path):
    host = _disk(_held(tmp_path))
    r = host.run("__update_revert", env=FULL)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "данные снимка не легли рядом с нынешними" in r.stderr and "откат набора не выполнен" in r.stderr
    _new_stays(host)
    assert (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"
    assert (host.rootdir / "update-hold").exists(), "удержание набора снято без отката"
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"], "новая версия не поднята обратно"
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before


# ── ловушка второй половины ──────────────────────────────────────────────────

def _broken_config(host: _Cross) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('ensure_host_autostart() { echo "DUMMY: broken" >> "$AGENT_CONF/network.yaml"; die "DUMMY: шаг отказал"; }\n')


def test_the_trap_of_the_second_half_with_a_full_disk_keeps_the_new_code(tmp_path):
    host = _Cross(tmp_path)
    _broken_config(host)
    _disk(host)
    r = host.run("__post_update", "0", env=FULL)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "прежняя версия не возвращена" in r.stderr, r.stderr
    assert host.whose() == "new" and host.venv() == host.env_new
    assert (host.snap / "meta").exists() and (host.inst / ".prev-code" / "whose").read_text(encoding="utf-8") == "old"
    assert not list(host.data.parent.glob(".*prev-data-in*"))
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"]


def test_the_trap_of_the_second_half_lays_the_data_beside_before_the_code(tmp_path):
    host = _Cross(tmp_path)
    _broken_config(host)
    _disk(host)
    r = host.run("__post_update", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert host.state() == host.before and not host.snap.exists()
