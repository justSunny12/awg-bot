"""awg-bot.sh: перевод состояния хоста к виду версии без службы хоста —
журнал транзакции аплинка шлюза и остатки самой службы
(core_state_to_legacy и uplink_txn_to_legacy в install/lib/update.sh).

Новая версия пишет в журнал транзакции аплинка прежние значения двух строк
юнита обвязки словарём; прежняя ждёт в том же поле текст юнита и на словаре
падает каждый такт — шлюз после отката остался бы с недоведённой транзакцией и
агентом, который не может её довести. Перевод кладёт в журнал текст юнита,
каким он был бы до транзакции, и прежняя версия откатывает её сама.

Цена ошибки: журнал, который прежняя версия прочла бы с чужими значениями
строк, — шлюз с ключами признания не того сервера; сломанный журнал, оставленный
на месте, — отказ каждого такта. Функции настоящие, под set -euo pipefail;
разбор результата — как в прежней версии (скопирован из v4.2.0).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.botscript import core_globals, core_value, flat, host_path
from tests.unit.test_core_unit_script import _func

pytestmark = pytest.mark.unit

OLD_KEY = "DUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYold="
NEW_KEY = "DUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYnew="
PREV_KEY = "DUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYDUMMYprv="
assert all(len(k) == 44 for k in (OLD_KEY, NEW_KEY, PREV_KEY))


def _unit(**env: str) -> str:
    """Юнит обвязки шлюза, как его пишет скрипт: строки окружения перед ExecStart."""
    lines = ["[Unit]", "Description=DUMMY gateway plumbing", "", "[Service]", "Type=oneshot",
             'Environment="CLIENT_SUBNET=192.0.2.0/24"', "Environment=LINK_IF=awglink"]
    lines += [f'Environment="{k}={v}"' for k, v in env.items()]
    lines += ["ExecStart=/usr/local/sbin/routing-gw-setup.sh --apply /etc/DUMMY/awglink.conf", "", "[Install]",
              "WantedBy=multi-user.target", ""]
    return "\n".join(lines)


# ── как читает журнал прежняя версия (v4.2.0: uplinktxn._cfg_uplink_back, gwguard.unit_env) ──

def _legacy_read(txn: Path) -> tuple[str, object]:
    """`jsonfile.read_dict(txn)`: не читается или не объект — пусто; затем поля iface и unit."""
    try:
        data = json.loads(txn.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return str(data.get("iface") or ""), data.get("unit")


def _legacy_restore(unit_path: Path, unit_before: object) -> None:
    """`if unit_before: gwguard.unit_restore(unit_before)` — текст юнита пишется целиком."""
    if unit_before:
        unit_path.write_text(unit_before, encoding="utf-8")       # словарь здесь — TypeError, как у прежней версии


def _legacy_env(text: str, key: str) -> str | None:
    m = re.search(rf'^Environment="?{re.escape(key)}=([^"\n]*)"?', text, re.M)
    return m.group(1) if m else None


class _Gw:
    """Шлюз в момент перевода: журнал транзакции, юнит обвязки, каталог состояния
    службы хоста, брошенные временные копии конфигов. nft на хосте нет — таблицы
    здесь ни при чём."""

    def __init__(self, tmp: Path, *, journal: object, unit: str | None, app: str = 'role: "gateway"\n',
                 name: str = "awg-link-gw.service"):
        self.tmp = tmp
        self.bin = tmp / "bin"; self.bin.mkdir()
        py = self.bin / "python3"
        py.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8"); py.chmod(0o755)
        self.etc = Path(host_path(tmp, "GW_ETC_DIR")); self.etc.mkdir(parents=True)
        self.txn = self.etc / "uplink.txn"
        if journal is not None:
            self.txn.write_text(journal if isinstance(journal, str) else json.dumps(journal), encoding="utf-8")
        for stray in (".conf-in.Ab12Cd", ".conf-in.Zz99Yy"):
            (self.etc / stray).write_text("PrivateKey = DUMMY\n", encoding="utf-8")
        (self.etc / "guard.nft").write_text("DUMMY table\n", encoding="utf-8")
        self.units = tmp / "systemd"; self.units.mkdir()
        self.unit = self.units / name
        if unit is not None:
            self.unit.write_text(unit, encoding="utf-8")
        conf = tmp / "conf"; conf.mkdir()
        (conf / "app.yaml").write_text(app, encoding="utf-8")
        self.state = tmp / core_value("CORE_STATE_DIR").lstrip("/")
        (self.state / "desired").mkdir(parents=True)
        (self.state / "jobs").mkdir()
        (self.state / "jobs" / "sshdport.json").write_text("{}", encoding="utf-8")
        (self.state / "route-learned.json").write_text("{}", encoding="utf-8")
        script = flat()
        prog = "\n".join(["set -euo pipefail", core_globals(tmp),
                          f'INSTALL_DIR="{tmp}/opt"; CONF_DIR="{conf}"; UNIT_PATH="{self.units}/awg-bot.service"',
                          'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }',
                          _func(script, "yaml_get_in"), _func(script, "uplink_txn_to_legacy"),
                          _func(script, "core_state_to_legacy"), "core_state_to_legacy", 'echo "rc=$?"'])
        self.r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                                env={"PATH": f"{self.bin}:/usr/bin:/bin"})
        assert self.r.returncode == 0 and "rc=0" in self.r.stdout, self.r.stdout + self.r.stderr


def _journal(**unit: str | None) -> dict:
    return {"iface": "awg0", "unit": unit, "at": 1762850000.5, "pending": True}


def test_the_journal_becomes_the_unit_text_as_it_was_before_the_transaction(tmp_path):
    """Транзакция сменила ключ признания и добавила прежний: в журнале — прежнее
    значение первой строки и «строки не было» у второй. Прежняя версия читает
    журнал и возвращает юнит ровно к виду до транзакции."""
    now = _unit(GATEWAY_PUBKEY=NEW_KEY, GATEWAY_PREV_PUBKEY=OLD_KEY)
    gw = _Gw(tmp_path, journal=_journal(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY=None), unit=now)
    iface, before = _legacy_read(gw.txn)
    assert iface == "awg0" and isinstance(before, str), "прежняя версия ждёт в поле unit текст"
    assert before == _unit(GATEWAY_PUBKEY=OLD_KEY), "текст юнита до транзакции собран не так"
    assert gw.unit.read_text(encoding="utf-8") == now, "перевод журнала сам переписал юнит"
    _legacy_restore(gw.unit, before)
    text = gw.unit.read_text(encoding="utf-8")
    assert _legacy_env(text, "GATEWAY_PUBKEY") == OLD_KEY and _legacy_env(text, "GATEWAY_PREV_PUBKEY") is None
    assert _legacy_env(text, "CLIENT_SUBNET") == "192.0.2.0/24" and _legacy_env(text, "LINK_IF") == "awglink"
    data = json.loads(gw.txn.read_text(encoding="utf-8"))
    assert set(data) == {"iface", "unit", "at"} and data["at"] == 1762850000.5, data
    assert gw.txn.stat().st_mode & 0o777 == 0o600 and not (gw.etc / "uplink.txn.legacy").exists()
    assert "LOG журнал транзакции аплинка переписан в вид прежней версии — она доведёт откат транзакции на старте" in gw.r.stdout


def test_a_line_the_unit_lost_is_put_back_where_the_script_puts_it(tmp_path):
    """Строки сейчас в юните нет, а до транзакции была (и была пустой у второй):
    она встаёт перед ExecStart — там, куда её ставит прежняя версия."""
    gw = _Gw(tmp_path, journal=_journal(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY=""), unit=_unit())
    _, before = _legacy_read(gw.txn)
    assert before == _unit(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY="")
    assert _legacy_env(before, "GATEWAY_PREV_PUBKEY") == ""


def test_the_unit_named_by_the_settings_is_the_one_that_is_read(tmp_path):
    """Имя юнита обвязки — из настроек шлюза (gateway.unit), а не только умолчание."""
    gw = _Gw(tmp_path, journal=_journal(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY=None),
             unit=_unit(GATEWAY_PUBKEY=NEW_KEY, GATEWAY_PREV_PUBKEY=OLD_KEY), name="awg-own-gw.service",
             app='role: "gateway"\ngateway:\n  unit: "awg-own-gw.service"\n')
    assert _legacy_read(gw.txn)[1] == _unit(GATEWAY_PUBKEY=OLD_KEY)


@pytest.mark.parametrize("journal, unit", [
    ("{not json", _unit(GATEWAY_PUBKEY=NEW_KEY)),
    (["list"], _unit(GATEWAY_PUBKEY=NEW_KEY)),
    ({"iface": "awg0", "at": 1}, _unit(GATEWAY_PUBKEY=NEW_KEY)),
    ({"iface": "awg0", "unit": 7, "at": 1}, _unit(GATEWAY_PUBKEY=NEW_KEY)),
    (_journal(GATEWAY_PUBKEY='x"\nExecStartPre=/bin/DUMMY', GATEWAY_PREV_PUBKEY=None), _unit(GATEWAY_PUBKEY=NEW_KEY)),
    (_journal(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY=None), None),
    (_journal(GATEWAY_PUBKEY=OLD_KEY, GATEWAY_PREV_PUBKEY=None), "[Unit]\nDescription=DUMMY without start\n"),
], ids=["not-json", "not-an-object", "no-unit", "unit-is-a-number", "value-breaks-the-line", "no-unit-file", "no-anchor"])
def test_a_journal_that_cannot_be_translated_is_removed_with_a_warning(tmp_path, journal, unit):
    """Сломанный журнал хуже отсутствующего: прежняя версия падала бы на нём каждый такт."""
    gw = _Gw(tmp_path, journal=journal, unit=unit)
    assert not gw.txn.exists() and not (gw.etc / "uplink.txn.legacy").exists()
    assert "WARN журнал транзакции аплинка не разобран — убран: проверь после запуска, что аплинк шлюза поднят" in gw.r.stderr
    if unit is not None:
        assert gw.unit.read_text(encoding="utf-8") == unit, "юнит тронут при неразобранном журнале"


def test_a_journal_already_in_the_old_form_is_left_as_it_is(tmp_path):
    """Журнал прежней версии (текст юнита) пережил обновление — он уже годится."""
    body = json.dumps({"iface": "awg0", "unit": _unit(GATEWAY_PUBKEY=PREV_KEY), "at": 3})
    gw = _Gw(tmp_path, journal=body, unit=_unit(GATEWAY_PUBKEY=NEW_KEY))
    assert gw.txn.read_text(encoding="utf-8") == body and "журнал" not in gw.r.stdout + gw.r.stderr


def test_without_a_journal_nothing_is_said_or_written(tmp_path):
    gw = _Gw(tmp_path, journal=None, unit=_unit(GATEWAY_PUBKEY=NEW_KEY))
    assert not gw.txn.exists() and "журнал" not in gw.r.stdout + gw.r.stderr


def test_the_state_dir_of_the_host_service_and_the_stray_config_copies_go(tmp_path):
    """Каталог состояния службы хоста — целиком, как при uninstall; временные копии
    конфигов обвязки с ключами — прочь; остальное в каталоге обвязки шлюза остаётся."""
    gw = _Gw(tmp_path, journal=None, unit=_unit())
    assert not gw.state.exists() and gw.state.parent.is_dir()
    assert sorted(p.name for p in gw.etc.iterdir()) == ["guard.nft"]


def test_uninstall_and_the_legacy_turn_remove_the_same_state_dir():
    script = flat()
    assert 'rm -rf "$CORE_STATE_DIR"\n' in _func(script, "core_state_to_legacy")
    assert 'rm -rf "$CORE_STATE_DIR"\n' in _func(script, "cmd_post_uninstall")
