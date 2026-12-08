"""awg-bot.sh: возврат на прежнюю версию, убитый посреди, доводится по журналу
(install/lib/prevreturn.sh).

Путь возврата до подмены кода пишет журнал `prev-return` в каталоге состояния службы
хоста; первый проход и доводка — один исполнитель, каждый шаг — если его строки в
журнале нет, раскладка данных в доводке — заново из снимка. Запуск службы хоста
(`__update_guard --start`) с журналом доводит возврат и поднимает части.

Цена ошибки: прежний код над наполовину возвращёнными данными навсегда; доводка без
новой раскладки — база и настройки без файлов снимка; конфиг AWG, вернувшийся другим,
— в ядре прежние значения; обвязка, остановленная первым проходом, — не запущена.
Скрипт настоящий целиком; обрыв — `kill -9` подставной функцией в названной точке.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests5.scripts.update.test_return_no_gaps import _left
from tests5.scripts.update.test_rollback_host_state import AWG0, AWG0_MORE, LINK, QUICK, _Net
from tests5.scripts.update.test_rollback_iface_kernel import _Kernel
from tests5.scripts.update.test_rollback_update_state import RUNNING, _get, _host, _live_new_database
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

LINK_U = "awg-link@awglink.service"


def _kill_at(host, func: str) -> str:
    """Следующий прогон умирает (`kill -9`) на входе в `func`; ответ — обвязка до этого."""
    hook = host.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    hook.write_text(was + f"{func}() {{ kill -9 $$; }}\n", encoding="utf-8")
    return was


def _cut(host, func: str, *args: str, journal: bool = True, **kw) -> None:
    was = _kill_at(host, func)
    r = host.run(*args, **kw)
    assert r.returncode == -9, r.stdout + r.stderr
    (host.tmp / "hook.sh").write_text(was, encoding="utf-8")
    assert (host.rootdir / "prev-return").exists() == journal, "журнал возврата не тот"


def _start(host, **env: str) -> subprocess.CompletedProcess:
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start", env=env or None)
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def _same(host) -> None:
    """Состояние равно снимку; юнит службы хоста, которого у прежней версии не было, из её же запуска
    только снят с автозагрузки — файл исполняющегося юнита не убирают."""
    now, before = host.state(), host.before
    assert {k: v for k, v in now.items() if k != "core_unit"} == {k: v for k, v in before.items() if k != "core_unit"}
    assert "systemctl disable awg-core.service" in host.log(), host.log()


def _settled(host) -> None:
    assert not (host.rootdir / "prev-return").exists(), "журнал пережил доводку"
    assert not host.snap.exists() and _left(host) == [], _left(host)
    assert not (host.inst / ".drop-code").exists() and not (host.inst / ".prev-code").exists()


def _no_wait_start(host) -> None:
    started = [c for c in host.log() if c.startswith("systemctl start") and "--no-block" in c]
    assert any("awg-agent" in c for c in started) and any("awg-bot" in c for c in started), host.log()


def test_the_guard_cut_on_the_host_files_is_settled_at_the_next_start(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    assert host.whose() == "old" and host.state() != host.before
    _start(host)
    _same(host)
    _settled(host)
    _no_wait_start(host)
    assert not (host.data / "update-guard").exists() and not (host.rootdir / "update-guard").exists()


def test_the_return_after_a_reboot_in_the_second_half_is_settled_too(tmp_path):
    host = _Cross(tmp_path)
    _cut(host, "ensure_host_autostart", "__post_update", "0", journal=False)   # возврата ещё нет — и журнала
    host.live()
    _cut(host, "prev_host_put", "__update_guard", "--start", env={"AGENT_RC": "3"})
    _start(host, AGENT_RC="3")
    _same(host)
    _settled(host)
    assert not (host.rootdir / "update-post").exists()


def test_a_rollback_cut_after_the_code_swap_is_settled_by_the_service_start(tmp_path):
    host = _Cross(tmp_path).sealed()
    _cut(host, "venv_rollback", "rollback", typed="rollback")
    assert host.whose() == "old", "обрыв пришёлся не после подмены кода"
    _start(host)
    _same(host)
    _settled(host)
    r = host.run("rollback", typed="rollback")
    assert r.returncode != 0 and not host.snap.exists() and host.whose() == "old"


def test_a_set_revert_cut_in_the_middle_carries_the_run_from_the_journal(tmp_path):
    host = _host(tmp_path, run=RUNNING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    live = {**RUNNING, "state": "rolling_back", "failed_on": 1, "reason": {"why": "gw_no_answer"}}
    _live_new_database(host, live)
    _cut(host, "prev_host_put", "__update_revert")
    _start(host)
    db = host.data / "bot.db"
    assert json.loads(_get(db, "st_updates", "fleet_target")) == live, "ход набора не взят из журнала"
    assert _get(db, "st_updates", "update_pending") == ""
    _settled(host)
    assert not (host.inst / ".hold-code").exists() and not (host.rootdir / "update-hold").exists()


def test_the_settle_brings_a_changed_config_to_the_kernel_and_starts_the_halted_link(tmp_path):
    host = _Kernel(tmp_path)
    # обвязка линка — юнит с постоянным именем; на момент снимка он включён, но не работал
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('iface_fixed_unit() { IFACE_FIXED_U=""; if [[ "$1" == awglink ]]; then IFACE_FIXED_U=awg-link@awglink.service; fi; }\n'
                'iface_unit_life() { IFACE_LIFE=""; if [[ -e "$SD/active/$1" ]]; then IFACE_LIFE=active; fi; }\n')
    host.unit_set(LINK_U, enabled=True, active=False)
    (host.sd / "links" / "awglink").unlink()
    host.post_update()
    host.live()
    # новая версия добавила пользователя и сменила линк, обвязка запущена
    host.conf_put("awg0", AWG0_MORE)
    host.conf_put("awglink", LINK.replace("51821", "51900"))
    host.unit_set(LINK_U, enabled=True, active=True)
    (host.sd / "links" / "awglink").write_text("", encoding="utf-8")
    _cut(host, "prev_host_put", "__update_guard")
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0, "конфиг не заменён первым проходом"
    assert not host.unit_state(LINK_U)[1], "обвязка не остановлена первым проходом"
    _start(host)
    did = host.did()
    assert "awg syncconf awg0" in did or f"systemctl restart {QUICK}" in did, did
    assert f"systemctl start {LINK_U}" in did and host.unit_state(LINK_U)[1], did
    _settled(host)


def test_the_journal_names_only_the_three_code_places(tmp_path):
    """Каталог кода пути — один из трёх названных; другой журнал не пишет и доводка не берёт."""
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    head = dict(ln.split("=", 1) for ln in (host.rootdir / "prev-return").read_text(encoding="utf-8").splitlines()
                if "=" in ln and ln[:1].isupper())
    assert head["WHO"] == "guard" and head["CODE"] == str(host.inst / ".prev-code") and head["DATA"] == "1"
    assert head["HOW"] == "pending" and head["MIN"].isdigit()
    assert Path(head["ENV"]) == host.env_old


# ── кто ещё доводит ─────────────────────────────────────────────────────────

def test_a_simple_command_failing_after_the_journal_lets_the_rollback_trap_settle(tmp_path):
    host = _Cross(tmp_path).sealed()
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write("venv_prune() { return 1; }\n")
    r = host.run("rollback", typed="rollback")
    assert r.returncode != 0, r.stdout + r.stderr
    now = host.state()
    assert (now["db"], now["etc"], now["unit"]) == (host.before["db"], host.before["etc"], host.before["unit"])
    _settled(host)


def _net_cut(tmp_path, how: str):
    """Сервер с прерванным возвратом пути `how`; ответ — хост и ход набора, который должен лечь."""
    if how == "revert":
        host = _host(tmp_path, run=RUNNING)
        host.post_update(hold=True)
        host.mark(host.new)
        host.guard("--alive")
        live = {**RUNNING, "state": "rolling_back", "reason": {"why": "gw_no_answer"}}
        _live_new_database(host, live)
        _cut(host, "prev_host_put", "__update_revert")
        return host, live
    host = _Net(tmp_path)
    if how == "rollback":
        host.updated()
        host.live()
        _cut(host, "venv_rollback", "rollback", typed="rollback")
    else:
        host.post_update()
        host.live()
        _cut(host, "prev_host_put", "__update_guard")
    return host, None


@pytest.mark.parametrize("how", ["guard", "revert", "rollback", "update"])
def test_commands_that_change_the_code_settle_a_lying_journal_first(tmp_path, how):
    host, live = _net_cut(tmp_path, "guard" if how == "update" else how)
    host.calls.write_text("", encoding="utf-8")
    if how == "guard":
        host.run("__update_guard")
    elif how == "revert":
        host.run("__update_revert")
    elif how == "rollback":
        host.run("rollback", typed="rollback")
    else:
        host.run("update")
    assert not (host.rootdir / "prev-return").exists(), "журнал пережил команду"
    assert not host.snap.exists() and host.whose() == "old"
    if live is not None:
        assert json.loads(_get(host.data / "bot.db", "st_updates", "fleet_target")) == live
    else:
        assert host.state()["db"] == host.before["db"] and host.state()["awg"] == host.before["awg"]
