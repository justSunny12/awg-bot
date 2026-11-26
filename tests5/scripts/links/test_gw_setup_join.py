"""
`routing-gw-setup.sh --join <конфиг>` на шлюзе (п.8 шапки скрипта): линк по
команде подключения — только линк и
карантинная таблица inet awg_gw_join; ни аплинка, ни транзита, ни юнита.
Полное применение после сопряжения — обычным --apply: оно снимает карантин.

Конфиг линка строит `awg-bot join` (tools/join.py) из токена: ключи и
обфускация, AllowedIPs — только /30 линка. Проверка скрипта (wg_conf_check)
принимает его видом join: подсеть пользователей шлюз узнает из документа после
кода.

Цена ошибки: линк сопряжения, через который ходят пакеты в сеть шлюза или
из неё до верного кода; конфиг по токену, который проверка отвергает, —
подключение не встаёт никогда; аплинк, тронутый до кода.

Блок режима прогоняется под sh из настоящего скрипта; nft, awg-quick, ip —
подставные с журналом вызовов.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat

from awgbot.common import wgconf
from tests5.kit.shell import SH, fake_cmd
from tests5.scripts.links._gw_setup_common import _helpers

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh"


def test_the_rollback_takes_the_quarantine_away(tmp_path):
    """Снятие обвязки (--rollback) снимает и карантинную таблицу с её файлом:
    иначе линк на постоянных ключах после повторной установки остался бы без
    пересылки навсегда. Блок режима — под sh из настоящего скрипта; run пишет
    команды в журнал и исполняет только nft (подставной) и rm во временном
    каталоге — системных путей тест не трогает. Полное применение после
    сопряжения снимает карантин — test_the_quarantine_is_lifted_only_by_the_end_of_pairing."""
    script = SCRIPT.read_text(encoding="utf-8")
    bin_ = tmp_path / "bin"; bin_.mkdir()
    log = tmp_path / "calls.log"; log.write_text("", encoding="utf-8")
    fake_cmd(bin_ / "nft", f'echo "nft $*" >> {log}\nexit 0\n')
    etc = tmp_path / "awg-gw"; etc.mkdir()
    (etc / "join.nft").write_text("table inet awg_gw_join\n", encoding="utf-8")
    start = script.index('if [ "$MODE" = "rollback" ]; then')
    # шаблон имён оверрайдов awg-quick@ — явным кодом по месту, не через run: под каталог теста
    block = script[start:script.index("\nfi\n", start) + 4].replace("/etc/systemd/system/", f"{tmp_path}/systemd/")
    prog = (_helpers(script)
            + f'\nrun() {{ echo "run $*" >> {log}; case "$*" in "nft "*|"rm -f {etc}/"*) sh -c "$*" ;; esac; }}\n'
            + 'run_t() { shift; run "$@"; }\n'
            + "link_cidr_of() { :; }; legacy_cleanup() { :; }; lan_remove() { :; }\n"
            + f'MODE=rollback; GW_ETC="{etc}"; JOIN_TABLE="inet awg_gw_join"; GUARD_TABLE="inet awg_gw_guard"\n'
            + f'LINK_IF=awglink; AWG_QUICK=awg-quick; FW_ENV="{etc}/firewall.env"; GUARD_FILE="{etc}/guard.nft"\n'
            + f'GW_STATUS_FILE="{etc}/status"; HOST_CONF_DIR="{tmp_path}/amnezia"; UNIT="{tmp_path}/u.service"\n'
            + f'SYSCTL_CONF="{tmp_path}/sysctl.conf"; NETWORKD_UNMANAGED="{tmp_path}/unmanaged.conf"\n' + block)
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, env={"PATH": f"{bin_}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert "nft delete table inet awg_gw_join" in calls, calls
    assert not (etc / "join.nft").exists(), "файл карантина пережил снятие обвязки"
    assert calls.index("nft delete table inet awg_gw_join") < calls.index("nft delete table inet awg_gw_guard")


def _apply_quarantine_block(tmp_path, *, finish: bool) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    """Кусок --apply о карантине подключения — под sh, nft подставной."""
    script = SCRIPT.read_text(encoding="utf-8")
    bin_ = tmp_path / "bin"; bin_.mkdir(parents=True)
    log = tmp_path / "calls.log"; log.write_text("", encoding="utf-8")
    fake_cmd(bin_ / "nft", f'echo "nft $*" >> {log}\nexit 0\n')
    etc = tmp_path / "awg-gw"; etc.mkdir()
    (etc / "join.nft").write_text("table inet awg_gw_join\n", encoding="utf-8")
    start = script.index('if [ -f "$GW_ETC/join.nft" ] || nft list table $JOIN_TABLE')
    end = script.index("\nfi\n", script.index("    fi\n", start)) + 4
    prog = (_helpers(script) + f'\nGW_ETC="{etc}"\nJOIN_TABLE="inet awg_gw_join"\n'
            + ("JOIN_FINISH=1\n" if finish else "") + script[start:end])
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, env={"PATH": f"{bin_}:/usr/bin:/bin"})
    return r, log.read_text(encoding="utf-8").splitlines(), etc / "join.nft"


def test_the_quarantine_is_lifted_only_by_the_end_of_pairing(tmp_path):
    """Вне оси (агент уже стоял): прежний юнит установленного шлюза, перезапущенный
    посреди сопряжения (--apply без JOIN_FINISH), карантин не снимает — ставит
    заново; снимает только --apply агента после смены ключей по коду."""
    r, calls, f = _apply_quarantine_block(tmp_path / "a", finish=False)
    assert r.returncode == 0, r.stderr
    assert f.exists() and not any("delete table" in c for c in calls) and f"nft -f {f}" in calls
    r, calls, f = _apply_quarantine_block(tmp_path / "b", finish=True)
    assert r.returncode == 0, r.stderr
    assert not f.exists() and any("delete table inet awg_gw_join" in c for c in calls)


