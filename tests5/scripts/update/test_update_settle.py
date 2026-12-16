"""awg-bot.sh: `__update_settle` — ExecStopPost= юнитов обновления, отката набора и сторожа (install/lib/updguard.sh).

Установщик, убитый посреди дела без перезагрузки (нехватка памяти, kill -9, KILL по сроку останова), своей
ловушки не исполняет: план возврата или отметка второй половины лежат, службы стоят. Выход юнита при любом
исходе делает то же, что загрузка: лежит план или отметка — перезапуск службы хоста (её запуск доводит возврат
и поднимает агента и бота), иначе стоящее — запуск; замок установки держит другой — ничего.

Цена ошибки: шлюз после убитого установщика молчит, пока к нему не придут или не передёрнут питание; сервер —
пока администратор не заметит и не перезагрузит. Перезапуск службы хоста при отпущенном замке — иначе её
запуск не берёт замок и доводку отдаёт следующему; запуск поверх идущей чужой установки — службы под кодом,
который как раз меняется. Хост — настоящее обновление целиком (стенд test_update_plan), обрыв — `kill -9`
установщика; запуск службы хоста — её ExecStartPre (`__update_guard --start`), как в стенде.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.scripts.update.test_review_fixes_update_run import _exe
from tests5.scripts.update.test_update_plan import HOLD, _back, _Plan, _stacked

pytestmark = pytest.mark.unit

# состояние частей: DOWN — юниты, которые стоят (is-active и ActiveState); таймеры сторожа — не взведены
_SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$CALLS"
case "$1" in
  is-active) case "$3" in *.timer) exit 3 ;; esac
             case " $DOWN " in *" $3 "*) exit 3 ;; esac; exit 0 ;;
  show) case " $DOWN " in *" $5 "*) echo inactive ;; *) echo active ;; esac; exit 0 ;;
esac
exit 0
'''

# снятие замка установки — строкой в журнал вызовов, затем настоящее
_UNLOCK_SEEN = ('eval "$(declare -f update_unlock | sed \'1s/update_unlock/_unlock_real/\')"\n'
                'update_unlock() { echo "unlock" >> "$CALLS"; _unlock_real; }')

ALL = "awg-core awg-agent awg-bot"


def _settle(box: _Plan, *, down: str = "", hook: str = "") -> subprocess.CompletedProcess:
    """Выход юнита установщика: `__update_settle` с частями в состоянии `down`; ответ — его вывод, журнал
    вызовов — только его."""
    _exe(box.bin / "systemctl", _SYSTEMCTL)
    path = box.tmp / "hook.sh"
    was = path.read_text(encoding="utf-8")
    if hook:
        box.hook(hook)
    box.calls.write_text("", encoding="utf-8")
    try:
        r = box.run("__update_settle", env={"DOWN": down, "SERVICE_RESULT": "signal"})
    finally:
        path.write_text(was, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def _acts(box: _Plan) -> list[str]:
    """Запуски, перезапуски и остановки из журнала вызовов (проверки состояния — мимо)."""
    return [c for c in box.log() if c.split()[:2] in (["systemctl", "start"], ["systemctl", "restart"],
                                                         ["systemctl", "stop"])]


# ── убит установщик: перезапуск службы хоста, её запуск доводит ──────────────

@pytest.mark.parametrize("point", [{"at": "parts_stop"}, {"env": {"CUT_MV": "awgbot"}},
                                   {"env": {"CUT_CP": "mid"}}, {"at": "update_post_mark"}],
                         ids=["plan-laid", "moving", "copying", "renamed"])
def test_a_killed_first_half_ends_in_the_old_version_without_a_reboot(tmp_path, point):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", **point)
    assert box.journal().is_file()
    r = _settle(box, down=ALL)
    assert _acts(box) == ["systemctl restart --no-block awg-core"], box.log()
    assert "(signal)" in r.stderr, r.stderr                 # строка о выходе называет исход юнита
    # доводит запуск службы хоста, а не выход юнита: план цел, отметка мёртвого установщика снята
    assert box.journal().is_file()
    assert not (box.root / "update-running").exists()
    box.start()
    _back(box, before)


def test_a_killed_second_half_ends_in_the_old_version_without_a_reboot(tmp_path):
    box, before = _stacked(tmp_path)
    box.hook('if [ "${1:-}" = "__post_update" ] && [ -n "${CUT_POST:-}" ]; then ensure_host_autostart() { kill -9 $$; }; fi')
    box.cut("3.4.3", "fourth", env={"CUT_POST": "1"})
    assert (box.root / "update-post").is_file() and not box.journal().exists()
    _settle(box, down="awg-agent awg-bot")
    assert _acts(box) == ["systemctl restart --no-block awg-core"], box.log()
    _exe(box.bin / "systemctl", '#!/bin/sh\necho "systemctl $*" >> "$CALLS"\n'
         'case "$1 $3" in "is-active "*.timer) exit 3 ;; "is-active awg-agent"|"is-active awg-bot") exit 3 ;; esac\nexit 0\n')
    box.start()
    assert "systemctl start --no-block awg-agent" in box.log(), box.log()
    assert box.whose() == "third"


def test_the_lock_is_let_go_before_the_service_restarts(tmp_path):
    """Запуск службы хоста берёт замок установки сам: выход юнита отпускает его раньше перезапуска."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="parts_stop")
    _settle(box, down=ALL, hook=_UNLOCK_SEEN)
    log = box.log()
    assert log.index("unlock") < log.index("systemctl restart --no-block awg-core"), log


# ── дошедший до конца: ничего; стоящее — запуск ─────────────────────────────

def test_after_a_whole_update_nothing_is_touched(tmp_path):
    box, _ = _stacked(tmp_path)
    box.update("3.4.3", "fourth", hold=HOLD)
    _settle(box)
    assert _acts(box) == [], box.log()
    assert (box.root / "update-guard").is_file()


@pytest.mark.parametrize("down", [ALL, "awg-agent awg-bot"])
def test_parts_that_stand_with_nothing_left_on_disk_are_started(tmp_path, down):
    """Плана и отметки нет, а агент и бот стоят: запуск, не дожидаясь (агент поднимает и службу хоста)."""
    box, _ = _stacked(tmp_path)
    r = _settle(box, down=down)
    assert _acts(box) == ["systemctl start --no-block awg-agent", "systemctl start --no-block awg-bot"], box.log()
    assert "(signal)" in r.stderr, r.stderr


def test_a_host_service_that_stands_under_working_parts_is_started(tmp_path):
    box, _ = _stacked(tmp_path)
    _settle(box, down="awg-core")
    assert _acts(box) == ["systemctl start --no-block awg-core"], box.log()


def test_a_lock_held_by_another_install_leaves_everything_to_it(tmp_path):
    """Замок не взят: установку ведёт другой — ни перезапуска поверх неё, ни запуска частей, план цел."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="parts_stop")
    r = _settle(box, down=ALL, hook="update_lock() { return 1; }")
    assert _acts(box) == [], box.log()
    assert r.stderr.strip(), "замок не взят молча"
    assert box.journal().is_file()


# ── сторож: его таймер тоже кончается выходом юнита ─────────────────────────

def test_the_guard_timer_settles_the_host_when_its_service_ends(tmp_path):
    box, _ = _stacked(tmp_path)
    box.calls.write_text("", encoding="utf-8")
    box.update("3.4.3", "fourth", hold=HOLD)
    [arm] = [c for c in box.log() if c.startswith("systemd-run ") and "__update_guard" in c]
    assert f"--property=ExecStopPost=-{box.inst}/awg-bot.sh __update_settle" in arm, arm
    assert arm.index("ExecStopPost=") < arm.index(f"{box.inst}/awg-bot.sh __update_guard"), arm



# ── код, который ловушка не вернула: над смесью версий — ничего ─────────────

def test_parts_left_down_over_a_torn_code_stay_down(tmp_path):
    """Ловушка первой половины не вернула прежний код и части намеренно не подняла: выход юнита их не поднимает."""
    box, _ = _stacked(tmp_path)
    box.hook("restore_prev_code() { return 1; }")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")), env={"CUT_CP": "mid", "CUT_HOW": "fail"})
    assert r.returncode != 0
    assert (box.root / "code-torn").is_file()
    r = _settle(box, down=ALL)
    assert _acts(box) == [], box.log()
    assert r.stderr.strip(), "службы оставлены стоять молча"


def test_a_cut_right_after_the_plan_goes_is_not_taken_for_a_torn_code(tmp_path):
    """Выход сразу после снятия плана: новый код цел, лежит отметка второй половины — смесью это не считается,
    выход юнита перезапускает службу хоста (её запуск возвращает по отметке)."""
    box, _ = _stacked(tmp_path)
    box.hook('if [ "${1:-}" = "update" ]; then\n'
             'eval "$(declare -f prev_return_gone | sed \'1s/prev_return_gone/_gone_real/\')"\n'
             'prev_return_gone() { _gone_real; exit 5; }\nfi')
    r = box.run("update", str(box.tgz("3.4.3", "fourth")))
    assert r.returncode == 5, r.stdout + r.stderr
    assert not (box.root / "code-torn").exists() and (box.root / "update-post").is_file()
    _settle(box, down=ALL)
    assert _acts(box) == ["systemctl restart --no-block awg-core"], box.log()


@pytest.mark.parametrize("how", ["update", "return"])
def test_whole_code_in_place_takes_the_torn_mark_away(tmp_path, how):
    """Отметку снимает целый код на месте: новый, легший первой половиной, или прежний, вернувшийся по журналу."""
    box, _ = _stacked(tmp_path)
    torn = box.root / "code-torn"
    if how == "update":
        torn.write_text("VERSION=3.4.2\n", encoding="utf-8")
        box.update("3.4.3", "fourth", hold=HOLD)
    else:
        box.cut("3.4.3", "fourth", at="parts_stop")
        torn.write_text("VERSION=3.4.3\n", encoding="utf-8")
        box.start()
    assert not torn.exists()
