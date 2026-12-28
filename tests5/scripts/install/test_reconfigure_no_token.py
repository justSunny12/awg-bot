"""Перенастройка сервера AWG без файла токена бота (awg-bot.sh `cmd_reconfigure`, `server_tail`): установка
не доведена — после обновления с удалением данных или оборванная на шаге токена, и перенастройка кончается
хвостом установки: запуск агента, шаг токена, код администратора — в этом порядке. С файлом токена — как
прежде: работающий агент перезапускается, остановленный человеком не поднимается.

Шаги исполняются настоящими функциями скрипта; мастер, части, карта и инструменты агента — журналом;
инструмент токена — подставной: принятый токен кладёт файл окружения бота, как служба хоста.

Цена ошибки: после `update` с удалением данных названная им команда `reconfigure` перезапускала только
работающего агента и токена не спрашивала — бот не запускался, а сервером без бота не управлять.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env, sh_func
from tests5.scripts._parts import GATE_OFF

pytestmark = pytest.mark.unit

SRC = flat()
CORE = core_value("CORE_SERVICE")
AGENT = core_value("AGENT_SERVICE")
LOGGED = ("require_root", "require_installed", "ensure_fw_tools", "ensure_time_sync", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
          "configure_topology", "print_map", "cleanup_delivery", "release_first_keep")
REAL = ("install_role", "is_gateway_role", "agent_up", "bot_step", "bot_step_why", "admin_first_code",
        "core_first_up", "server_tail", "tree_version", "cmd_reconfigure")


class _Host:
    """Установленный сервер AWG во временном каталоге; `token` — лежит ли файл токена бота."""

    def __init__(self, tmp_path: Path, *, token: bool) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        (self.inst / "awgbot").mkdir(parents=True)
        (self.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
        self.etc = tmp_path / "etc"
        put_core_env(self.etc, "server")
        self.bot_env = self.etc / "core" / "bot.env"
        if token:
            self.bot_env.write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
        self.log = tmp_path / "steps.log"

    def _head(self) -> list[str]:
        return ["set -euo pipefail", core_globals(self.tmp), etc_globals(self.tmp, etc=self.etc),
                f'INSTALL_DIR="{self.inst}"; DATA_DIR="{self.tmp / "data"}"; UPDATE_POST="{self.tmp / "post"}"',
                'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
                f'die() {{ echo "DIE $*" >> "{self.log}"; exit 1; }}; ok() {{ :; }}; log() {{ :; }}; sleep() {{ :; }}',
                f'warn() {{ echo "WARN $*" >> "{self.log}"; }}']

    def reconfigure(self, *, put_rc: int = 0, agent_rc: int = 0, rc: int = 0, extra: str = "") -> list[str]:
        """`put_rc` — исход инструмента токена (0 — принят: файл окружения бота лёг), `agent_rc` — работает ли
        агент (`systemctl is-active`), `rc` — ожидаемый код прогона; `extra` — замены поверх заглушек входа."""
        log = self.log
        steps = "".join(f'{n}() {{ echo "{n}" >> "{log}"; }}\n' for n in LOGGED)
        steps += f'agent_ready() {{ echo agent_ready >> "{log}"; }}\n'
        steps += "guard_wait() { :; }\n"                 # ожидание таблицы в ядре — test_gw_guard_unit
        steps += (f'systemctl() {{ echo "systemctl $*" >> "{log}"; '
                  f'[[ "$1 ${{3-}}" != "is-active {AGENT}" ]] || return {agent_rc}; }}\n')
        steps += (f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; [[ "$1 ${{2-}}" == "adapter put" ]] || return 0; '
                  f'[[ {put_rc} -ne 0 ]] || echo BOT_TOKEN=DUMMY > "{self.bot_env}"; return {put_rc}; }}\n')
        prog = "\n".join([*self._head(), core_funcs(SRC), steps, *(sh_func(SRC, n) for n in REAL), GATE_OFF,
                          extra, "cmd_reconfigure"])
        r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        assert r.returncode == rc, r.stdout + r.stderr
        return [ln for ln in log.read_text(encoding="utf-8").splitlines()
                if not ln.startswith(f"systemctl is-active --quiet {CORE}")]

    def post_update_wipe(self) -> subprocess.CompletedProcess:
        """Вторая половина обновления с удалением данных — настоящая ветка удаления `cmd_post_update`; шаги до
        неё (снимок, окружение, удержание) — пустые."""
        quiet = ("require_root", "rescue_arm", "post_update_rescue", "update_post_mark", "prev_units_save", "ensure_python",
                 "build_venv", "prev_data_begin",
                 "prev_release_save", "ui_store_drop", "update_env_steps", "link_unit_refresh", "update_hold_drop", "update_done",
                 "release_keep", "update_cleanup_drop", "update_work_drop")
        prog = "\n".join([*self._head(), *(f'{n}() {{ :; }}' for n in quiet),
                          'hold_id() { echo 1; }; update_crosses_floor() { return 1; }',
                          sh_func(SRC, "cmd_post_update"), "cmd_post_update 1"])
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/usr/bin:/bin"})


def _order(steps: list[str], want: list[str]) -> None:
    at = [steps.index(w) for w in want]
    assert at == sorted(at), f"порядок не тот: {steps}"


def test_a_server_reconfigure_without_the_token_file_starts_the_agent_then_asks_the_token_then_gives_the_code(tmp_path):
    host = _Host(tmp_path, token=False)
    steps = host.reconfigure()
    _order(steps, ["core_env_seed", f"systemctl restart {CORE}", "configure_topology", f"systemctl restart {AGENT}",
                   "agent_ready", "cli_tool adapter put", "print_map", "cli_tool admin code"])
    assert f"systemctl try-restart {AGENT}" not in steps, "агент перезапущен только работающим"
    assert "release_first_keep" not in steps, "перенастройка сняла бы пару выпуска, сохранённую обновлением"
    assert host.bot_env.exists()


def test_a_token_not_accepted_on_a_reconfigure_stops_before_the_map_and_the_code(tmp_path):
    host = _Host(tmp_path, token=False)
    steps = host.reconfigure(put_rc=1, rc=1)
    assert steps[-1].startswith("DIE") and "reconfigure --bot" in steps[-1], steps
    assert "print_map" not in steps and "cli_tool admin code" not in steps, steps


@pytest.mark.parametrize("agent_rc", [0, 3], ids=["agent-running", "agent-stopped"])
def test_with_the_token_file_a_reconfigure_restarts_only_a_running_agent_as_before(tmp_path, agent_rc):
    host = _Host(tmp_path, token=True)
    steps = host.reconfigure(agent_rc=agent_rc)
    assert f"systemctl restart {AGENT}" not in steps and f"systemctl restart {CORE}" not in steps, steps
    assert not [s for s in steps if s.startswith("cli_tool")], "перенастройка с токеном токен не спрашивает"
    assert (f"systemctl try-restart {AGENT}" in steps) is (agent_rc == 0), steps
    if agent_rc:
        assert [s for s in steps if s.startswith("WARN")], "об остановленном агенте не сказано"


def test_an_update_with_the_data_wiped_then_the_named_reconfigure_ends_with_an_accepted_token(tmp_path):
    host = _Host(tmp_path, token=True)
    r = host.post_update_wipe()
    assert r.returncode == 1 and not host.bot_env.exists(), r.stdout + r.stderr
    host.log.unlink(missing_ok=True)
    steps = host.reconfigure()
    assert host.bot_env.exists(), "токен не принят"
    _order(steps, ["configure_topology", f"systemctl restart {AGENT}", "cli_tool adapter put", "cli_tool admin code"])
    assert not [s for s in steps if s.startswith("DIE")], steps


def _gate_and_return(host: _Host, journal: Path) -> str:
    return (f'PREV_RETURN="{journal}"; install_gate() {{ echo install_gate >> "{host.log}"; }}; '
            f'prev_return_settle() {{ echo prev_return_settle >> "{host.log}"; }}; prev_return_left_refuse() {{ :; }}')


@pytest.mark.parametrize("token", [False, True], ids=["no-token", "token"])
def test_an_interrupted_return_is_settled_under_the_gate_before_any_step(tmp_path, token):
    """Иначе перезапуск службы хоста ждал бы того же замка в её запуске, а доводка в нём бы не прошла."""
    host = _Host(tmp_path, token=token)
    journal = tmp_path / "prev-return"
    journal.write_text("DUMMY\n", encoding="utf-8")
    steps = host.reconfigure(extra=_gate_and_return(host, journal))
    assert steps.count("prev_return_settle") == 1, steps
    _order(steps, ["install_gate", "prev_return_settle", "parts_users", "configure_topology"])
    if not token:
        _order(steps, ["prev_return_settle", f"systemctl restart {CORE}"])


def test_without_a_return_journal_nothing_is_settled(tmp_path):
    host = _Host(tmp_path, token=False)
    steps = host.reconfigure(extra=_gate_and_return(host, tmp_path / "none"))
    assert "install_gate" in steps and "prev_return_settle" not in steps, steps


def test_the_reconfigure_start_of_the_host_service_does_not_speak_for_the_agent(tmp_path):
    """У перенастройки агента запускает хвост после вопросов мастера: строка запуска службы хоста о нём
    молчит; у первой установки — прежняя."""
    def said(arg: str) -> str:
        prog = "\n".join(['log() { echo "LOG $*"; }; ok() { :; }; warn() { :; }; systemctl() { :; }; sleep() { :; }',
                          f'CORE_SERVICE="{CORE}"', sh_func(SRC, "core_first_up"), f"core_first_up {arg}"])
        r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, env={"PATH": "/usr/bin:/bin"})
        return r.stdout
    assert said("host") != said(""), "строка одна и та же"
    from tests5.scripts._parts import CLI, _func
    calls = [ln.strip() for ln in _func(CLI, "cmd_reconfigure").splitlines() if ln.strip().split()[:1] == ["core_first_up"]]
    assert calls == ["core_first_up", "core_first_up host"], calls


def _settle_to(host: _Host, journal: Path, version: str) -> str:
    """Доводка возврата кладёт в каталог кода версию `version`."""
    return (f'PREV_RETURN="{journal}"; prev_return_settle() {{ echo prev_return_settle >> "{host.log}"; '
            f"echo '__version__ = \"{version}\"' > \"{host.inst}/awgbot/__version__.py\"; }}; "
            "prev_return_left_refuse() { :; }")


def test_a_return_settled_to_another_version_stops_the_reconfigure_before_any_step(tmp_path):
    """Процесс исполняет код, разобранный до доводки: шаги легли бы кодом новой версии поверх прежней."""
    host = _Host(tmp_path, token=True)
    (host.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.1"\n', encoding="utf-8")
    journal = tmp_path / "prev-return"
    journal.write_text("DUMMY\n", encoding="utf-8")
    steps = host.reconfigure(extra=_settle_to(host, journal, "5.0.0"), rc=1)
    assert steps[-1].startswith("DIE") and "reconfigure" in steps[-1], steps
    assert "prev_return_settle" in steps and "parts_users" not in steps and "configure_topology" not in steps, steps


def test_a_return_settled_to_the_same_version_goes_on(tmp_path):
    host = _Host(tmp_path, token=True)
    (host.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.1"\n', encoding="utf-8")
    journal = tmp_path / "prev-return"
    journal.write_text("DUMMY\n", encoding="utf-8")
    steps = host.reconfigure(extra=_settle_to(host, journal, "5.0.1"))
    assert not [s for s in steps if s.startswith("DIE")], steps
    _order(steps, ["prev_return_settle", "parts_users", "configure_topology"])


def test_a_plan_that_did_not_bring_the_old_code_back_stops_the_reconfigure_before_any_step(tmp_path):
    """Доводка не вернула прежний код (план обновления остался): над смесью версий перенастройка не идёт."""
    host = _Host(tmp_path, token=True)
    (host.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.1"\n', encoding="utf-8")
    journal = tmp_path / "prev-return"
    journal.write_text("DUMMY\n", encoding="utf-8")
    extra = (f'PREV_RETURN="{journal}"; CORE_START_WORDS=DUMMY; prev_return_settle() {{ echo prev_return_settle >> '
             f'"{host.log}"; PR_LEFT=1; PR_VERSION=5.0.1; PR_PREV=5.0.0; }}\n'
             + sh_func(SRC, "prev_return_left_refuse"))
    steps = host.reconfigure(extra=extra, rc=1)
    assert steps[-1].startswith("DIE") and str(journal) in steps[-1], steps
    assert "parts_users" not in steps and "configure_topology" not in steps, steps
