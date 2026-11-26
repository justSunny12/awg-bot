"""awg-bot.sh: возврат сторожем прямо на старте службы (загрузка в окне, таймер
взвести нечем) и порядок шагов возврата данных.

- Откат из ExecStartPre ждёт конца запуска обвязки маршрутизации
  (awg-bot-routing.service, не дольше 30 с): её скрипт новой версии ставит
  таблицу перехвата DNS, и перевод состояния к прежнему виду раньше неё таблицы
  не застал бы. Предел вышел — перевод всё равно делается, строкой
  предупреждения.
- В том же пути юнит, которого у прежней версии не было, только снимается с
  автозагрузки: его файл, удалённый из-под исполняющегося ExecStartPre, systemd
  оставлял в `--failed` как «not-found».
- Юниты приложения и daemon-reload — последним шагом возврата данных (после
  юнитов интерфейсов, записи порта sshd и вычистки отметок пары), во всех путях:
  подменённый юнит бота прежней версии ждавший запуск исполнил бы сразу.
- Порт sshd: портов несколько и настроенного среди них нет — пишется
  наименьший, строка называет все.
- Базы нет, а у новой версии шаг схемы: снимок снимается (раздел базы пуст), и
  возврат убирает базу, созданную новой версией.

Цена ошибки: прежняя версия с таблицей перехвата новой — перехват, который она
не поправит и не снимет; юнит в `--failed` — ложная тревога мониторинга; бот
прежней версии, стартовавший посреди возврата, читает настройки до записи
фактического порта (фильтр SSH-доступа закроет вход) и базу до вычистки
отметок пары; прежний код на базе, созданной новой схемой, не стартует вовсе.
Скрипт настоящий целиком (обвязки — tests/unit/test_update_guard.py,
test_update_prev_data.py, test_rollback_host_state.py), ждать нечего — sleep
подставной, время ожидания считается его вызовами.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.scripts.update.test_rollback_host_state import LINK_UNIT, SETTINGS, _database, _Net
from tests5.scripts.update.test_update_guard import _age, _exe
from tests5.scripts.update.test_update_prev_data import OLD_UNIT, _Cross
from tests5.scripts.update.test_update_schema_step import NEW as S_NEW, OLD as S_OLD, _Step

pytestmark = pytest.mark.unit

ROUTING = "awg-bot-routing.service"
# systemctl: состояние обвязки — по счётчику вызовов (первые ACT_N — «запускается»),
# задание запуска в очереди — первые JOB_N вопросов list-jobs; остальное — как у обвязки сторожа
SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$CALLS"
case "$1" in
    show)
        n=$(cat "$SD/show" 2>/dev/null || echo 0); echo $((n + 1)) > "$SD/show"
        if [ "$n" -lt "${ACT_N:-0}" ]; then echo activating; else echo "${ROUTING_STATE:-active}"; fi
        exit 0 ;;
    list-jobs)
        m=$(cat "$SD/jobs" 2>/dev/null || echo 0); echo $((m + 1)) > "$SD/jobs"
        if [ "$m" -lt "${JOB_N:-0}" ]; then echo "17 awg-bot-routing.service start waiting"; fi
        exit 0 ;;
    is-active) case "$3" in *.timer) exit 3 ;; awg-core) exit 3 ;; esac ;;
esac
exit 0
'''
NFT = '#!/bin/sh\necho "nft $*" >> "$CALLS"\nexit 1\n'          # таблиц нет — перевод только спрашивает
SLEEP = '#!/bin/sh\necho "sleep $*" >> "$CALLS"\nexit 0\n'
WAITING = f"жду конца запуска обвязки маршрутизации ({ROUTING}): её таблицы возврат переводит к прежнему виду"
GAVE_UP = (f"обвязка маршрутизации ({ROUTING}) не закончила запуск за 30 с — возвращаю прежнюю версию, не "
           "дождавшись: после запуска проверь nft list table inet awg_bot_dns — у прежней версии этой таблицы быть "
           "не должно")
KEPT = "юнит awg-core.service снят с автозагрузки — у прежней версии его нет (файл оставлен: возврат идёт из запуска службы)"


def _line(tmp_path: Path) -> _Cross:
    """Обновление внутри линии: снимка данных нет, юниты — копией рядом с прежним кодом."""
    return _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")


def _at_boot(host: _Cross, *, routing: bool = True, **env) -> object:
    """Перезагрузка в окне, окно истекло, systemd-run отказал: откат в ExecStartPre."""
    sd = host.tmp / "sd-boot"; sd.mkdir(exist_ok=True)
    _exe(host.bin / "systemctl", SYSTEMCTL); _exe(host.bin / "nft", NFT); _exe(host.bin / "sleep", SLEEP)
    if routing:
        (host.unit.parent / ROUTING).write_text("[Unit]\nDescription=DUMMY routing\n", encoding="utf-8")
    _age(host, 11)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start", run_rc=1, env={"SD": str(sd), **{k: str(v) for k, v in env.items()}})
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def _first(log: list[str], prefix: str) -> int:
    return next(i for i, c in enumerate(log) if c.startswith(prefix))


def _last(log: list[str], prefix: str) -> int:
    return max(i for i, c in enumerate(log) if c.startswith(prefix))


# ── Н-10: обвязка маршрутизации — до перевода к прежнему виду ────────────────

@pytest.mark.parametrize("env", [{"ACT_N": 3}, {"JOB_N": 2, "ROUTING_STATE": "inactive"}], ids=["activating", "queued"])
def test_the_return_at_start_waits_for_the_routing_plumbing_first(tmp_path, env):
    host = _line(tmp_path)
    host.post_update()
    r = _at_boot(host, **env)
    log = host.log()
    assert host.whose() == "old"
    assert _last(log, f"systemctl show -p ActiveState --value {ROUTING}") < _first(log, "nft "), \
        "состояние переведено к прежнему виду, пока обвязка ещё запускалась"
    assert log.count("sleep 1") == sum(env.get(k, 0) for k in ("ACT_N", "JOB_N")), log
    assert r.stdout.count(WAITING) == 1 and GAVE_UP not in r.stderr


def test_a_routing_plumbing_that_never_ends_does_not_hold_the_return(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    r = _at_boot(host, ACT_N=1000)
    log = host.log()
    assert log.count("sleep 1") == 30, "ожидание — не дольше предела"
    assert GAVE_UP in r.stderr, r.stderr
    assert host.whose() == "old" and _last(log, "sleep") < _first(log, "nft "), "перевод не сделан после предела"
    assert (host.data / "update-rolled-back").exists()


def test_without_the_routing_plumbing_nothing_is_awaited(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    _at_boot(host, routing=False, ACT_N=5)
    assert not [c for c in host.log() if c.startswith(("systemctl show", "systemctl list-jobs", "sleep"))], host.log()
    assert host.whose() == "old"


def test_the_timer_does_not_wait_for_the_plumbing(tmp_path):
    """Таймер решает спустя окно после старта, загрузка давно прошла — ждать нечего."""
    host = _line(tmp_path)
    host.post_update()
    (host.unit.parent / ROUTING).write_text("[Unit]\n", encoding="utf-8")
    host.guard()
    assert host.whose() == "old" and not [c for c in host.log() if c.startswith("systemctl show")]


def test_the_core_unit_is_not_ordered_after_the_plumbing():
    """Юнит службы хоста к обвязке не привязан порядком: oneshot с Restart=on-failure
    держит задание запуска, пока перезапускается, — отказ обвязки держал бы
    службу хоста и бота без предела."""
    from tests5.kit.shell import flat
    from tests5.scripts.update.test_core_unit_script import _func
    assert ROUTING not in _func(flat(), "install_unit")


# ── Н-11: юнит, которого у прежней версии нет, — без удаления файла на старте ──

def test_at_start_a_unit_the_old_version_lacks_is_only_disabled(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    r = _at_boot(host, routing=False)
    assert host.unit.read_text(encoding="utf-8") == OLD_UNIT, "юнит бота не вернулся"
    assert host.core_unit.exists(), "файл юнита удалён из-под его же ExecStartPre"
    assert "systemctl disable awg-core.service" in host.log()
    assert KEPT in r.stdout, r.stdout


def test_at_start_with_a_snapshot_the_unit_file_stays_too(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    r = _at_boot(host, routing=False)
    now = host.state()
    assert now["core_unit"] is not None and "systemctl disable awg-core.service" in host.log()
    assert {k: v for k, v in now.items() if k != "core_unit"} == {k: v for k, v in host.before.items() if k != "core_unit"}
    assert KEPT in r.stdout


def test_the_timer_still_removes_the_unit_file(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    host.guard()
    assert not host.core_unit.exists() and "systemctl disable awg-core.service" in host.log()


# ── Н-12: юниты приложения — последним шагом возврата ───────────────────────

# модуль настроек и вход чистки возвращённого кода — отмечают, какой юнит бота стоял в этот момент
SETTINGS_SEEN = SETTINGS + '''
with open(os.environ["CALLS"], "a", encoding="utf-8") as _f:
    _f.write("unit-at-port " + Path(os.environ["UNITF"]).read_text(encoding="utf-8").splitlines()[0] + "\\n")
'''
STRIP_SEEN = '''import os
from pathlib import Path
def _strip_foreign_share(con):
    with open(os.environ["CALLS"], "a", encoding="utf-8") as f:
        f.write("strip unit=" + Path(os.environ["UNITF"]).read_text(encoding="utf-8").splitlines()[0] + "\\n")
    con.execute("DELETE FROM server_state WHERE key LIKE 'rsv_%'")
    con.commit()
'''


def _ordered(tmp_path: Path) -> _Net:
    """Сервер с парой; после обновления сняли линк шлюза (возврат его включит и
    запустит) и сменили порт sshd (возврат запишет фактический)."""
    host = _Net(tmp_path, port=22)
    old = host.inst / ".prev-code" / "awgbot"
    (old / "core" / "settings.py").write_text(SETTINGS_SEEN, encoding="utf-8")
    (old / "domain" / "backup" / "archive.py").write_text(STRIP_SEEN, encoding="utf-8")
    _database(host.data / "bot.db", pair=True)
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    return host


def _after(host: _Net) -> None:
    host.live()
    (host.awg / "awglink.conf").unlink(); (host.root / "gw-awglink.conf").unlink()
    host.unit_set(LINK_UNIT, enabled=False, active=False)
    (host.sd / "links" / "awglink").unlink()
    host.sshd_listens(2222)


def _check_order(host: _Net) -> None:
    did = host.did()
    start_link = did.index(f"systemctl start {LINK_UNIT}")
    port = next(i for i, c in enumerate(did) if c.startswith("settings.set_value app.network.ssh_port 2222"))
    strip = next(i for i, c in enumerate(did) if c.startswith("strip "))
    disable = did.index("systemctl disable awg-core.service")
    reload_ = did.index("systemctl daemon-reload")
    assert start_link < port < strip < disable < reload_, did
    assert "unit-at-port DUMMY new unit" in did and "strip unit=DUMMY new unit" in did, \
        "юнит бота прежней версии лёг раньше записи порта или вычистки пары"
    assert host.unit.read_text(encoding="utf-8") == OLD_UNIT


def test_rollback_puts_the_app_units_back_last(tmp_path):
    host = _ordered(tmp_path)
    host.updated()
    _after(host)
    r = host.rollback(env={"UNITF": str(host.unit)})
    assert r.returncode == 0, r.stdout + r.stderr
    _check_order(host)
    assert not host.core_unit.exists(), "ручной откат юнит, которого не было, убирает, как прежде"


def test_the_return_at_start_puts_the_app_units_back_last(tmp_path):
    host = _ordered(tmp_path)
    host.post_update()
    _after(host)
    _exe(host.bin / "sleep", SLEEP)
    _age(host, 11)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start", run_rc=1, env={"UNITF": str(host.unit)})
    assert r.returncode == 0, r.stdout + r.stderr
    _check_order(host)
    assert host.core_unit.exists()


def test_without_a_snapshot_the_units_follow_the_code(tmp_path):
    """Откат кода без снимка: юниты — после того, как прежний код и обвязка на месте."""
    host = _line(tmp_path)
    _exe(host.bin / "nft", NFT)
    host.post_update()
    host.guard()
    log = host.log()
    assert _last(log, "nft ") < log.index("systemctl disable awg-core.service") < log.index("systemctl daemon-reload")
    assert not (host.inst / ".prev-units").exists()


# ── порт sshd: несколько фактических ────────────────────────────────────────

def test_several_ports_without_the_set_one_write_the_least_and_name_them_all(tmp_path):
    host = _Net(tmp_path, port=2200).updated()
    host.live()
    host.sshd_listens(2222, 22)
    r = host.rollback()
    assert r.returncode == 0 and "settings.set_value app.network.ssh_port 22" in host.log(), r.stdout + r.stderr
    assert ("порт sshd после обновления сменили: в возвращённые настройки записан порт 22 — наименьший из портов, "
            "которые sshd слушает по факту (22, 2222); на момент снимка был 2200") in r.stderr, r.stderr


def test_several_ports_that_cannot_be_written_are_all_named(tmp_path):
    host = _Net(tmp_path, port=2200).updated()
    host.live()
    host.sshd_listens(2222, 22)
    r = host.rollback(env={"SET_FAIL": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert (f"sshd слушает порты 22, 2222, а в возвращённых настройках — 2200, и записать порт 22 не удалось: "
            f"исправь network.ssh_port в {host.conf}/app.yaml, иначе фильтр SSH-доступа закроет вход") in r.stderr, r.stderr


# ── базы нет, а шаг схемы есть ──────────────────────────────────────────────

NO_BASE_SAID = ("базы данных ещё нет, а v{new} создаст её такой, что v{old} её не прочтёт: сохраняю снимок данных в "
                "{snap} — откат только командой awg-bot rollback, база, созданная после обновления, при откате "
                "убирается")


def test_without_a_base_a_schema_step_still_takes_the_snapshot(tmp_path):
    host = _Step(tmp_path, db=False)
    r = host.post_update()
    assert (host.snap / "meta").exists() and host.meta()["PREV"] == S_OLD
    assert (host.snap / "db").is_dir() and not list((host.snap / "db").iterdir())
    assert NO_BASE_SAID.format(new=S_NEW, old=S_OLD, snap=host.snap) in r.stderr, r.stderr
    assert (host.data / "update-guard").exists()


def test_the_guard_takes_away_the_base_the_new_version_created(tmp_path):
    host = _Step(tmp_path, db=False)
    host.post_update()
    host.live()                                          # новая версия создала базу своей схемой
    assert (host.data / "bot.db").exists()
    host.guard()
    assert not list(host.data.glob("bot.db*")), "база новой схемы осталась под прежним кодом"
    assert host.whose() == "old" and host.state() == host.before


def test_rollback_takes_away_the_base_the_new_version_created(tmp_path):
    host = _Step(tmp_path, db=False).sealed()
    assert (host.data / "bot.db").exists()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not list(host.data.glob("bot.db*")) and host.whose() == "old"
