"""awg-bot.sh: перезагрузка посреди второй половины обновления, до сторожа.

Вторая половина до записи сторожа (снимок, сборка окружения, юниты) прежде не
оставляла следа, а старт службы без сторожа ничего не проверял: после
перезагрузки поднимался новый код на прежних окружении и юнитах, без сторожа, и
шаг набора счёл бы ступень сделанной. Теперь первой строкой вторая половина
пишет отметку «вторая половина идёт» (`update-post`), снимает её, когда за
возврат отвечает сторож (или его нет вовсе), а старт службы с отметкой и без
сторожа (`__update_guard --start`, ExecStartPre) возвращает прежнюю версию тем же
путём, что ловушка второй половины: данные снимка этого прогона — первыми.

Перезагрузка — `kill -9` процесса второй половины на шаге: ловушки не
срабатывают, на диске остаётся то, что успело лечь. Скрипт настоящий целиком
(обвязка — tests/unit/test_update_prev_data.py).
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import OLD_UNIT, _Cross

pytestmark = pytest.mark.unit


def _line(tmp_path) -> _Cross:
    return _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")


def _hook(host: _Cross, text: str) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(text)


def _reboot_at(host: _Cross, step: str) -> subprocess.CompletedProcess:
    """Вторая половина обрывается на шаге `step` так, как её обрывает пропавшее питание."""
    _hook(host, f'{step}() {{ kill -9 $$; }}\n')
    r = host.run("__post_update", "0")
    assert r.returncode == -9, r.stdout + r.stderr
    return r


def _boot(host: _Cross, **kw) -> subprocess.CompletedProcess:
    """Старт службы хоста после загрузки: агент и бот ещё не работают — их запуск ждёт её."""
    host.calls.write_text("", encoding="utf-8")
    kw["env"] = {"AGENT_RC": "3", **kw.get("env", {})}
    return host.run("__update_guard", "--start", **kw)


def test_the_mark_is_on_disk_before_the_first_step_of_the_second_half(tmp_path):
    host = _line(tmp_path)
    _hook(host, 'prev_data_why() { [ -f "$UPDATE_POST" ] && echo "post-mark" >> "$CALLS"; '
                'UPDATE_DATA_WHY=""; UPDATE_DATA_NODB=0; }\n')
    host.post_update()
    assert "post-mark" in host.log(), "снимок решался без отметки второй половины"
    assert not (host.rootdir / "update-post").exists(), "отметка пережила вторую половину"


def test_the_mark_is_gone_before_the_service_starts(tmp_path):
    host = _line(tmp_path)
    _exe(host.bin / "systemctl", '#!/bin/sh\necho "systemctl $*" >> "$CALLS"\n'
         'if [ "$1 $2" = "start awg-agent" ] && [ -f "$POST" ]; then echo "start-with-mark" >> "$CALLS"; fi\n'
         'case "$1 $3" in "is-active "*.timer) exit "${TIMER_RC:-3}" ;; "is-active awg-core") exit "${CORE_RC:-3}" ;; esac\n'
         'exit 0\n')
    r = host.run("__post_update", "0", env={"POST": str(host.rootdir / "update-post")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl start awg-agent" in host.log() and "start-with-mark" not in host.log()


def test_a_reboot_before_the_guard_brings_the_old_version_back_at_service_start(tmp_path):
    host = _line(tmp_path)
    _reboot_at(host, "ensure_host_autostart")            # юниты уже новые, окружение и конфиги досеяны
    assert (host.rootdir / "update-post").exists() and host.unit.read_bytes() == b"DUMMY new unit\n"
    (host.rootdir / "update-running").write_text("4242\n", encoding="utf-8")    # pid установщика до перезагрузки
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old" and host.venv() == host.env_old, "после загрузки осталась новая версия без сторожа"
    assert host.unit.read_text(encoding="utf-8") == OLD_UNIT
    assert "systemctl disable awg-core.service" in host.log(), "юнит службы хоста новой версии остался в автозагрузке"
    for name in ("update-post", "update-running"):
        assert not (host.rootdir / name).exists(), name
    assert not (host.data / "update-rolled-back").exists()
    # из ExecStartPre сама служба не запускается и не останавливается (её запуск ждал бы сам себя)
    assert not [c for c in host.log() if c in ("systemctl start awg-bot", "systemctl stop awg-bot",
                                                 "systemctl start awg-agent", "systemctl stop awg-agent")], host.log()
    assert not (host.inst / ".prev-code").exists()


def test_a_reboot_after_the_snapshot_brings_the_data_back_too(tmp_path):
    host = _Cross(tmp_path)
    _reboot_at(host, "ensure_host_autostart")
    assert (host.snap / "meta").exists()
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    # юнит службы хоста, которого у прежней версии не было, из ExecStartPre только снят
    # с автозагрузки — файл остаётся (его юнит может сейчас исполнять ExecStartPre)
    now, was = host.state(), dict(host.before)
    assert now.pop("core_unit") == b"DUMMY core unit\n" and was.pop("core_unit") is None
    assert now == was, "после загрузки вернулось не всё"
    assert "systemctl disable awg-core.service" in host.log()
    assert not host.snap.exists() and not (host.rootdir / "update-post").exists()


def test_a_half_taken_snapshot_is_not_a_snapshot(tmp_path):
    """Питание пропало посреди снимка: каталог без meta — не снимок, а секреты в нём лежат."""
    host = _Cross(tmp_path)
    _reboot_at(host, "prev_host_copy")
    assert host.snap.is_dir() and not (host.snap / "meta").exists()
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.snap.exists() and host.whose() == "old"


def test_a_mark_that_is_not_of_this_install_is_dropped_untouched(tmp_path):
    host = _line(tmp_path)
    _reboot_at(host, "ensure_host_autostart")
    (host.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.2"\n', encoding="utf-8")
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "new" and not (host.rootdir / "update-post").exists()
    assert host.log() == [], host.log()


def test_with_the_guard_written_the_guard_decides(tmp_path):
    """Перезагрузка между записью сторожа и снятием отметки: решает сторож, отметка прочь."""
    host = _line(tmp_path)
    host.post_update()
    (host.rootdir / "update-post").write_text(f"VERSION={host.new}\nPREV={host.prev}\nAT=1\n", encoding="utf-8")
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "new" and not (host.rootdir / "update-post").exists()
    assert any(c.startswith("systemd-run") for c in host.log()), "сторож не перевзведён"


@pytest.mark.skipif(shutil.which("flock") is None, reason="нет flock: замок установки без него не берётся")
def test_a_second_half_that_still_runs_is_left_alone(tmp_path):
    import fcntl
    host = _line(tmp_path)
    _reboot_at(host, "ensure_host_autostart")
    with open(host.rootdir / "update-guard.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        r = _boot(host)
    assert r.returncode == 0 and host.whose() == "new" and (host.rootdir / "update-post").exists()


def test_a_trap_of_the_second_half_takes_the_mark_with_it(tmp_path):
    host = _line(tmp_path)
    _hook(host, 'ensure_host_autostart() { die "DUMMY: шаг отказал"; }\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and host.whose() == "old"
    assert not (host.rootdir / "update-post").exists()
