"""Возврат на прежнюю версию со снимком данных при гостевой зоне резерва на хосте
(install/lib/prevzone.sh): `awg-bot rollback`, возврат сторожем, откат набора.

Гостевой экземпляр — процесс юнита awg-bot-guest, запущенный кодом этой
установки. Возврат меняет код под ним, а возвращённая база снята, когда гостей
не было: без снятия процесс живёт из памяти на подменённом коде, а запись
второго сервера ведёт его пользователей к «сироте». Поэтому до подмены кода
гость и зона снимаются целиком — службой хоста, пока она работает (тем же
вызовом, что у бота), иначе скриптом зоны; остаток — напрямую; после возврата
нет ни юнитов гостя, ни хранилища, ни пространства зоны.

Цена ошибки: снятие после подмены — уже нечем (код зоны другой версии) и
поздно (процесс успел поработать на чужом коде); снятие без службы хоста там,
где она жива, — два задания зоны разом; отказ снятия, отменивший возврат, —
хост на версии, от которой уходят; снятие у сервера без зоны — лишние строки и
вызовы у каждого отката.

Скрипт настоящий целиком (обвязка test_update_prev_data), `systemctl`, `ip`,
`mountpoint`, Python установки и скрипт зоны — подставные, пишут журнал вызовов;
пути зоны — под каталогом теста (tests/botscript.py, HOST_PATHS).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.botscript import flat, host_path
from tests.unit.test_update_guard import _exe
from tests.unit.test_update_prev_data import OLD, _Cross, _held

pytestmark = pytest.mark.unit

FACT = "гостевой экземпляр остановлен, зона резерва снята"

# is-active: таймер сторожа — TIMER_RC, служба хоста — CORE_RC, юнит гостя — GUEST_RC (по умолчанию не работает)
_SYSTEMCTL = '''#!/bin/sh
echo "systemctl $*" >> "$CALLS"
case "$1 $3" in
    "is-active "*.timer) exit "${TIMER_RC:-3}" ;;
    "is-active awg-core") exit "${CORE_RC:-3}" ;;
    "is-active awg-bot-guest.service") exit "${GUEST_RC:-3}" ;;
esac
exit 0
'''
# ip: пространство снимается (если KEEP_NS не задан), правил iif awggr-h нет
_IP = '''#!/bin/sh
echo "ip $*" >> "$CALLS"
if [ "$1 $2" = "netns del" ] && [ -z "${KEEP_NS:-}" ]; then rm -f "$ZONE_NS"; fi
[ "$1 $2" = "rule del" ] && exit 1
exit 0
'''
# Python установки: снятие службой хоста — журнал, чей код на месте, и то, что снимают режимы
_PYTHON = '''#!/bin/sh
[ "$1" = "-m" ] || exit 1
case "$2" in
    tools.rsvzonedrop)
        echo "rsvzonedrop whose=$(cat whose)" >> "$CALLS"
        [ "${TOOL_RC:-0}" = 0 ] || exit 1
        rm -rf "$GUEST_UNIT" "$GUEST_RUN"
        exit 0 ;;
esac
exit 1
'''
# скрипт зоны напрямую: режим, пути из окружения, чей код на месте
_ZONE = '''#!/bin/bash
echo "zone $1 RSV_ZONE=$RSV_ZONE RSV_RUN=$RSV_RUN RSV_VAR=$RSV_VAR RSV_STATE_DIR=$RSV_STATE_DIR RSV_LINKS_DIR=$RSV_LINKS_DIR whose=$(cat "$INSTALL_DIR/whose")" >> "$CALLS"
exit "${ZONE_RC:-0}"
'''


class _Zone:
    """Хост после обновления 4.2.0 → 5.0.0; `zone` — что лежит от гостевой зоны."""

    def __init__(self, host: _Cross, *, guest: bool = True, shell: bool = True):
        self.host, self.tmp = host, host.tmp
        self.ns = Path(host_path(self.tmp, "ZONE_NETNS"))
        self.unit = Path(host_path(self.tmp, "GUEST_UNIT_PATH"))
        self.dns = Path(host_path(self.tmp, "GUEST_DNS_UNIT_PATH"))
        self.journal = Path(host_path(self.tmp, "GUEST_JOURNAL_CONF"))
        self.run_dir = Path(host_path(self.tmp, "GUEST_RUN_DIR"))
        self.var_dir = Path(host_path(self.tmp, "GUEST_VAR_DIR"))
        self.state_dir = Path(host_path(self.tmp, "GUEST_STATE_DIR"))
        if shell:
            self._put(self.ns, "")
            self._put(self.state_dir / "state.json", '{"phase": "idle"}')
        if guest:
            self._put(self.unit, "[Unit]\nDescription=DUMMY guest\n")
            self._put(self.dns, "[Unit]\nDescription=DUMMY guest dns\n")
            self._put(self.journal, "[Journal]\n")
            self._put(self.run_dir / "k", "DUMMY")
            self._put(self.var_dir / "rep.bin", "DUMMY")
            self._put(self.state_dir / "state.json", '{"phase": "serving"}')
        _exe(host.bin / "systemctl", _SYSTEMCTL)
        _exe(host.bin / "ip", _IP)
        _exe(host.bin / "mountpoint", "#!/bin/sh\nexit 1\n")
        self.tools()
        host.calls.write_text("", encoding="utf-8")

    @staticmethod
    def _put(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tools(self) -> None:
        """Нынешний код — с инструментом снятия и скриптом зоны; Python окружения — подставной."""
        (self.host.inst / "tools").mkdir(exist_ok=True)
        (self.host.inst / "tools" / "rsvzonedrop.py").write_text("# DUMMY\n", encoding="utf-8")
        _exe(self.host.inst / "install" / "reserve-zone-setup.sh", _ZONE)
        _exe(self.host.env_new / "bin" / "python", _PYTHON)

    def env(self, **extra: str) -> dict:
        return {"ZONE_NS": str(self.ns), "GUEST_UNIT": str(self.unit), "GUEST_RUN": str(self.run_dir), **extra}

    def gone(self) -> bool:
        return not any(p.exists() for p in (self.ns, self.unit, self.dns, self.journal, self.run_dir,
                                            self.var_dir, self.state_dir))

    def calls(self) -> list[str]:
        return self.host.log()


def _rollback(z: _Zone, *args: str, typed: str = "rollback", **env: str):
    return z.host.run("rollback", *args, typed=typed, env=z.env(**env))


# ── awg-bot rollback ────────────────────────────────────────────────────────

def test_the_rollback_takes_the_guest_and_the_zone_down_through_the_host_service_before_the_code(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z, CORE_RC="0")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    assert "rsvzonedrop whose=new" in calls, f"снятие не службой хоста или после подмены кода: {calls}"
    assert not [c for c in calls if c.startswith("zone ")], "служба хоста жива — скрипт зоны напрямую не нужен"
    # снятие — после остановки бота и до остановки службы хоста (а значит, и до подмены кода)
    assert calls.index("systemctl stop awg-bot") < calls.index("rsvzonedrop whose=new") < calls.index("systemctl stop awg-core")
    assert "systemctl disable --now awg-bot-guest.service awg-bot-guest-dns.service" in calls
    assert "systemctl stop systemd-journald@awg-guest.service" in calls
    assert "ip netns del awg-guest" in calls
    assert z.gone(), "от зоны что-то осталось"
    assert FACT in r.stdout and f"готово: службы прежней версии v{OLD} запущены" in r.stdout
    assert z.host.state() == z.host.before


def test_without_the_host_service_the_zone_script_takes_the_zone_down_with_the_paths_of_this_install(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z)                                      # CORE_RC по умолчанию 3 — служба хоста не работает
    assert r.returncode == 0, r.stdout + r.stderr
    zone = [c for c in z.calls() if c.startswith("zone ")]
    assert [c.split()[1] for c in zone] == ["--teardown", "--wipe"], zone
    paths = (f"RSV_ZONE=awg-guest RSV_RUN={z.run_dir} RSV_VAR={z.var_dir} RSV_STATE_DIR={z.state_dir} "
             f"RSV_LINKS_DIR={z.host.data}/reserve/links whose=new")
    assert all(c.endswith(paths) for c in zone), zone
    assert not [c for c in z.calls() if c.startswith("rsvzonedrop")]
    assert z.gone() and FACT in r.stdout


def test_a_refusal_of_the_host_service_falls_back_to_the_zone_script(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z, CORE_RC="0", TOOL_RC="1")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    assert calls.index("rsvzonedrop whose=new") < calls.index(next(c for c in calls if c.startswith("zone --teardown")))
    assert any(c.startswith("zone --wipe") for c in calls) and z.gone()


def test_a_refused_teardown_still_wipes(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z, ZONE_RC="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c.split()[1] for c in z.calls() if c.startswith("zone ")] == ["--teardown", "--wipe"]
    assert z.gone() and FACT in r.stdout


def test_a_zone_that_did_not_go_says_what_to_remove_by_hand_and_the_rollback_goes_on(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z, KEEP_NS="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("гостевой экземпляр и зона резерва сняты не полностью — убери руками: systemctl disable --now "
            "awg-bot-guest.service awg-bot-guest-dns.service; ip netns del awg-guest") in r.stderr, r.stderr
    assert FACT not in r.stdout
    assert f"готово: службы прежней версии v{OLD} запущены" in r.stdout and z.host.state() == z.host.before


def test_a_guest_unit_still_running_is_a_failure_too(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    r = _rollback(z, GUEST_RC="0")
    assert r.returncode == 0 and "сняты не полностью" in r.stderr and FACT not in r.stdout, r.stdout + r.stderr


def test_the_shell_alone_is_taken_down_without_words_about_a_guest(tmp_path):
    """Оболочка зоны (стороны постоянных линков шлюзов второго сервера) есть, пока есть
    пара; прежняя версия поднимет её сама, как после перезагрузки."""
    z = _Zone(_Cross(tmp_path).sealed(), guest=False)
    r = _rollback(z)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ip netns del awg-guest" in z.calls() and z.gone()
    assert re.search(r" зона резерва снята$", r.stdout, re.M) and FACT not in r.stdout, r.stdout


def test_without_a_zone_nothing_of_it_is_touched(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed(), guest=False, shell=False)
    r = _rollback(z, CORE_RC="0")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    assert not [c for c in calls if "awg-guest" in c or c.startswith(("rsvzonedrop", "zone ", "ip "))], calls
    assert "зона резерва" not in r.stdout + r.stderr


def test_force_with_a_guest_says_the_fact_after_the_consequence(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    _exe(z.host.env_new / "bin" / "python", _PYTHON.replace(
        "    tools.rsvzonedrop)",
        '    tools.rsvbusy)\n        [ "${4:-}" = "--kind" ] && echo guest\n'
        '        echo "здесь сейчас пользователи и бот «Beta» — сначала их возврат к нему"\n        exit 3 ;;\n'
        "    tools.rsvzonedrop)"))
    r = _rollback(z, "--force", typed="rollback\nforce rollback", CORE_RC="0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("откат с --force пройдёт всё равно, и пользователи второго сервера, которых сейчас обслуживает этот "
            "сервер, потеряют связь") in r.stderr
    out = r.stdout
    assert "rollback: --force, root, сервер занят резервом (guest)" in out
    assert out.index("rollback: --force") < out.index(FACT) < out.index(f"готово: службы прежней версии v{OLD}"), out
    assert z.gone()


def test_without_the_force_a_busy_server_still_refuses_and_the_zone_stays(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    _exe(z.host.env_new / "bin" / "python", '#!/bin/sh\n[ "$2" = tools.rsvbusy ] || exit 1\n'
         '[ "${4:-}" = "--kind" ] && echo guest\necho "здесь сейчас пользователи и бот «Beta» — сначала их возврат к нему"\n'
         'exit 3\n')
    r = _rollback(z, CORE_RC="0")
    assert r.returncode == 1 and "откат сейчас невозможен" in r.stderr, r.stdout + r.stderr
    assert not z.gone() and z.unit.exists() and z.ns.exists()


def test_an_incomplete_old_code_leaves_the_zone_to_the_version_that_stays(tmp_path):
    z = _Zone(_Cross(tmp_path).sealed())
    (z.host.snap / "code" / "awgbot" / "__main__.py").unlink()
    r = _rollback(z, CORE_RC="0")
    assert r.returncode == 1 and "прежний код неполон — откат отменён" in r.stderr, r.stdout + r.stderr
    assert not [c for c in z.calls() if c.startswith(("rsvzonedrop", "zone "))] and z.unit.exists() and z.ns.exists()


def test_a_gateway_has_no_zone_to_take_down(tmp_path):
    host = _Cross(tmp_path).sealed()
    host.app.write_text('role: "gateway"\n', encoding="utf-8")
    z = _Zone(host)
    r = _rollback(z, CORE_RC="0")
    assert not [c for c in z.calls() if c.startswith(("rsvzonedrop", "zone ", "ip netns"))], r.stdout + r.stderr


# ── сторож и откат набора ───────────────────────────────────────────────────

def test_the_guard_takes_the_zone_down_through_the_host_service_before_the_code(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    z = _Zone(host)
    r = host.run("__update_guard", env=z.env(CORE_RC="0"))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    assert calls.index("systemctl stop awg-bot") < calls.index("rsvzonedrop whose=new") < calls.index("systemctl stop awg-core")
    assert z.gone() and FACT in r.stdout and host.state() == host.before


def test_the_guard_from_the_start_of_the_host_service_unit_uses_the_zone_script(tmp_path):
    """Из запуска юнита службы хоста она ещё не работает: снятие — скриптом зоны."""
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    z = _Zone(host)
    r = host.run("__update_guard", "--start", run_rc=1, env=z.env())   # таймер не взвёлся — решает сразу
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    assert [c.split()[1] for c in calls if c.startswith("zone ")] == ["--teardown", "--wipe"], calls
    assert all(c.endswith("whose=new") for c in calls if c.startswith("zone ")), "снятие — после подмены кода"
    assert z.gone() and FACT in r.stdout


def test_the_guard_without_a_snapshot_leaves_the_zone_alone(tmp_path):
    """Откат в той же линии без снимка: база остаётся нынешней и о госте знает."""
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update()
    z = _Zone(host)
    r = host.run("__update_guard", env=z.env(CORE_RC="0"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in z.calls() if c.startswith(("rsvzonedrop", "zone "))] and z.unit.exists()


def test_reverting_the_set_takes_the_zone_down_with_the_zone_script_before_the_code(tmp_path):
    host = _held(tmp_path)
    z = _Zone(host)
    r = host.run("__update_revert", env=z.env())
    assert r.returncode == 0, r.stdout + r.stderr
    calls = z.calls()
    zone = [c for c in calls if c.startswith("zone ")]
    assert [c.split()[1] for c in zone] == ["--teardown", "--wipe"] and all(c.endswith("whose=new") for c in zone), zone
    assert calls.index("systemctl stop awg-core") < calls.index(zone[0]), "служба хоста здесь уже стоит"
    assert z.gone() and FACT in r.stdout and host.state() == host.before


# ── порядок в путях возврата ────────────────────────────────────────────────

def _body(name: str) -> str:
    m = re.search(rf"^{name}\(\) \{{.*?^\}}$", flat(), re.S | re.M)
    assert m, name
    return m.group(0)


@pytest.mark.parametrize("name, code", [
    ("cmd_rollback", "restore_prev_code \"$code\""),
    ("update_guard_rollback", "restore_prev_code \"$AWG_UPDATE_PREV\""),
    ("cmd_update_revert", "restore_prev_code \"$src\""),
    ("post_update_rescue", "restore_prev_code \"$AWG_UPDATE_PREV\""),
])
def test_every_way_back_with_the_snapshot_takes_the_zone_down_before_the_code(name, code):
    body = _body(name)
    assert "prev_zone_drop" in body, f"{name} не снимает зону"
    assert body.index("prev_zone_drop") < body.index(code), f"{name}: зона снимается после подмены кода"
