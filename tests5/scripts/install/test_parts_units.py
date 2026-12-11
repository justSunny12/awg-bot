"""Юниты трёх частей и цели (install/lib/parts.sh `install_unit`): кто под каким пользователем,
с какой песочницей и окружением работает, в каком порядке встаёт.

Прогоняется настоящая install_unit (обвязка — `_Units` юнита core): четыре файла во временном
каталоге, systemctl — журнал. Окружение агента сверяется с окружением службы хоста строками двух
юнитов, а не литералами: разойдись они — агент искал бы сокет, данные и настройки не там, куда
служба хоста их кладёт.

Цена ошибки: агент от root или в основной группе бота — бот читал бы его базу; агент в своём
пространстве пользователей — все uid на сокете стали бы 65534, и бота он не узнал бы; путь на
запись сверх двух — песочница дырявая, меньше — агент не пишет базу; бот без своего входа
`-m awgbot bot` — прежний вход, отвечающий кодом 2, и перезапуск каждые 5 с.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve as agent_serve
from tests5.kit.shell import core_value
from tests5.scripts.update.test_core_unit_script import _Units

pytestmark = pytest.mark.unit

AGENT_USER = core_value("AGENT_USER")
BOT_USER = core_value("BOT_USER")
AGENT = core_value("AGENT_SERVICE")
CORE = core_value("CORE_SERVICE")
TARGET = core_value("TARGET_UNIT")
INST = "/opt/awg-bot"


@pytest.fixture(params=["server", "gateway"])
def units(request, tmp_path) -> _Units:
    from tests5.kit.shell import flat
    u = _Units(tmp_path, flat(), role=request.param)
    assert u.run.returncode == 0, u.run.stderr
    u.role = request.param
    return u


def _one(u: _Units, which: str, key: str) -> str:
    got = u.values(which, key)
    assert len(got) == 1, (which, key, u.text(which))
    return got[0]


def test_four_files_are_written_world_readable(units):
    for which in ("core", "agent", "bot", "target"):
        assert units.path(which).stat().st_mode & 0o777 == 0o644, which


def test_only_the_host_service_runs_as_root(units):
    assert units.values("core", "User") == ["root"]
    assert units.values("agent", "User") == [AGENT_USER]
    assert units.values("bot", "User") == [BOT_USER]


def test_the_agent_is_in_the_bot_group_by_the_unit_line_only(units):
    """Агент — в группе бота строкой юнита (каталог и файл сокета агента — в группе бота), но его
    основная группа своя: Group= не ставится, своего пространства пользователей нет."""
    assert units.values("agent", "SupplementaryGroups") == [BOT_USER]
    for which in ("core", "agent", "bot"):
        assert units.values(which, "Group") == [] and units.values(which, "PrivateUsers") == [], which
    assert units.values("bot", "SupplementaryGroups") == [], "бот в чужой группе — открыл бы себе её файлы"


@pytest.mark.parametrize("which", ["agent", "bot"])
def test_the_agent_and_the_bot_run_sandboxed_without_privileges(units, which):
    assert units.values(which, "NoNewPrivileges") == ["yes"]
    assert units.values(which, "ProtectSystem") == ["strict"]
    assert units.values(which, "PrivateTmp") == ["yes"]
    assert units.values(which, "CapabilityBoundingSet") == [""], "привилегии ядра не сняты"
    assert units.values(which, "AmbientCapabilities") == []


def test_the_agent_writes_only_its_data_and_its_settings(units):
    paths = _one(units, "agent", "ReadWritePaths").split()
    assert paths == [core_value("DATA_DIR"), f"{units.etc}/agent"], paths


def test_the_bot_writes_only_its_data_and_its_settings(units):
    paths = _one(units, "bot", "ReadWritePaths").split()
    bot_data = f"{units.tmp}{core_value('BOT_DATA_DIR')}"
    assert paths == [bot_data, f"{units.etc}/bot"], paths
    assert units.values("bot", "StateDirectory") == [bot_data.rsplit("/", 1)[1]]
    assert units.values("bot", "StateDirectoryMode") == ["0700"]
    data = core_value("DATA_DIR")
    words = units.text("bot").replace("=", " ").split()
    assert not [w for w in words if w == data or w.startswith(f"{data}/")], "бот получил путь к данным агента"


def test_the_agent_socket_folder_is_its_runtime_directory(units):
    env = dict(units.env("agent"))
    assert units.values("agent", "RuntimeDirectory") == [AGENT]
    assert units.values("agent", "RuntimeDirectoryMode") == ["0750"]
    assert env["AWG_AGENT_SOCK"] == f"/run/{AGENT}/agent.sock" == agent_serve.SOCK, env
    assert units.values("agent", "LimitNOFILE") == ["4096"]


def test_the_agent_environment_is_the_host_service_environment(units):
    """Каталог данных, каталог частей и сокет службы хоста — те же значения, что у её юнита;
    роль — та же, что в core.env; uid бота и группу сокета агент узнаёт сам."""
    agent, core = dict(units.env("agent")), dict(units.env("core"))
    assert agent["AWG_AGENT_DATA"] == core["AWG_CORE_AGENT_DATA"], (agent, core)
    assert agent["AWG_AGENT_ETC"] == core["AWG_CORE_AGENT_CONF"].rsplit("/", 1)[0], (agent, core)
    assert agent["AWG_AGENT_CORE_SOCK"] == core["AWG_CORE_SOCK"], (agent, core)
    assert agent["AWG_AGENT_ROLE"] == units.role
    assert sorted(agent) == ["AWG_AGENT_CORE_SOCK", "AWG_AGENT_DATA", "AWG_AGENT_ETC", "AWG_AGENT_ROLE",
                             "AWG_AGENT_SOCK"], agent
    env = units.values("agent", "Environment")
    assert all(v.startswith('"') and v.endswith('"') and v.count('"') == 2 for v in env), env


def test_the_bot_reads_its_token_from_the_host_service_folder_and_nothing_else(units):
    bot_env = f"{units.etc}/core/bot.env"
    assert units.values("bot", "ConditionPathExists") == [bot_env]
    assert units.values("bot", "EnvironmentFile") == [bot_env]
    assert units.values("bot", "Environment") == [], "у бота окружение прежнего слоя"
    assert "AWG_BOT_ETC_DIR" not in units.text("bot") and "AWG_BOT_DATA_DIR" not in units.text("bot")


@pytest.mark.parametrize("which, part", [("core", "core"), ("agent", "agent"), ("bot", "bot")])
def test_every_part_starts_by_its_own_name_and_restarts_always(units, which, part):
    assert units.values(which, "ExecStart") == [f'"{INST}/venv/bin/python" -m awgbot {part}']
    assert units.values(which, "Restart") == ["always"] and units.values(which, "RestartSec") == ["5"]
    assert units.values(which, "WantedBy") == ["multi-user.target"]


def test_only_the_bot_stays_down_on_its_code_2(units):
    """Код 2 — бот знает, что перезапуск не поможет (пустой токен, база чужого вида): юнит остаётся failed."""
    assert units.values("bot", "RestartPreventExitStatus") == ["2"]
    assert units.values("agent", "RestartPreventExitStatus") == []


def test_the_update_guard_runs_only_before_the_host_service(units):
    """Сторож обновления — только у службы хоста: агент и бот стартуют после неё."""
    assert units.values("core", "ExecStartPre") == [f"-{INST}/awg-bot.sh __update_guard --start"]
    assert units.values("agent", "ExecStartPre") == [] and units.values("bot", "ExecStartPre") == []


def test_no_unit_guards_the_code_of_a_part_by_a_file_condition(units):
    """Возврата на выпуск без частей нет: условия на файлы кода частей юниты не ставят."""
    for which in ("core", "agent"):
        assert units.values(which, "ConditionPathExists") == [], which
    assert "awgbot/" not in _one(units, "bot", "ConditionPathExists")


def test_the_target_wants_the_three_parts_and_nothing_more(units):
    assert units.values("target", "Wants") == [f"{CORE}.service {AGENT}.service awg-bot.service"]
    assert "[Install]" not in units.text("target"), "у цели своя автозагрузка — части её не ждут"
    assert sorted({ln.split("=", 1)[0] for ln in units.lines("target") if "=" in ln}) == ["Description", "Wants"]


def test_the_agent_orders_after_the_host_service_and_the_host_service_not_after_the_plumbing(units):
    core_after = _one(units, "core", "After").split()
    assert _one(units, "agent", "After").split() == ["network-online.target", f"{CORE}.service"]
    assert core_after == ["network-online.target"], core_after
    assert ("awg-link-gw.service" in _one(units, "core", "Wants").split()) is (units.role == "gateway")


def test_autostart_is_for_the_host_service_and_the_agent_only(units):
    calls = units.calls()
    enabled = [c for c in calls if c.startswith("systemctl enable")]
    # и юнит загрузки таблицы защиты своей роли (его текст пишется до общего перечитывания systemd)
    guard = [f"systemctl enable awg-{'bot' if units.role == 'server' else 'gw'}-guard.service"]
    assert enabled == [f"systemctl enable {CORE}", f"systemctl enable {AGENT}", *guard], calls
    assert calls.count("systemctl daemon-reload") == 1
    assert calls.index("systemctl daemon-reload") < calls.index(enabled[0])


def test_a_changed_agent_unit_restarts_a_running_agent_and_only_it(tmp_path):
    """Роль сменилась — текст юнита агента и службы хоста другой: работающие перезапускаются
    (try-restart), бот с прежним текстом — нет."""
    from tests5.kit.shell import flat
    first = _Units(tmp_path, flat(), role="server")
    n = len(first.calls())
    again = _Units(tmp_path, flat(), role="gateway")
    new = [c for c in again.calls()[n:] if c.startswith("systemctl try-restart")]
    assert new == [f"systemctl try-restart {CORE}", f"systemctl try-restart {AGENT}"], again.calls()[n:]


def test_without_a_role_none_of_the_four_files_is_written(tmp_path):
    from tests5.kit.shell import flat
    u = _Units(tmp_path, flat(), core="# DUMMY\n")
    assert u.run.returncode != 0
    assert not any(u.path(w).exists() for w in ("core", "agent", "bot", "target"))
    assert u.calls() == []


def test_no_unit_line_in_the_scripts_runs_as_root_but_the_host_service():
    """Поиск по тексту скриптов: `User=root` — одна строка (юнит службы хоста), каждый вход
    называет часть, ни одного Group= и пространства пользователей, строк окружения прежнего слоя
    в юнитах нет."""
    import re
    from tests5.kit.shell import flat
    text = flat()
    assert len(re.findall(r"^User=root$", text, re.M)) == 1
    assert re.findall(r'^ExecStart=.*-m awgbot"?$', text, re.M) == []
    assert re.findall(r"^Group=|PrivateUsers", text, re.M) == []
    assert re.findall(r"^Environment=.*AWG_BOT_(ETC|DATA)_DIR", text, re.M) == []
