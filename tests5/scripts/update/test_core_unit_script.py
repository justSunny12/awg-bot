"""awg-bot.sh и install/lib: юнит core и его жизненный цикл.

Core — часть, которая одна трогает хост; бот зовёт её через сокет. У неё свой
юнит со своей автозагрузкой, и жизненные циклы частей не связаны: бот core
только хочет (Wants и порядок After), ни одна из частей не тянет другую за
собой при остановке, перезапуске и падении. Останавливает core только
core_stop — там, где под ним меняется код: обновление, откат сторожем, откат
набора, восстановление с переходом на выпуск копии. Снятие установки снимает и
core целиком.

Цена ошибки: связанный жизненный цикл — перезапуск бота (каждое обновление
настроек) роняет core, и вместе с ним сверку блокировок и всё, что трогает
хост; падение core уносит бота. Core, не остановленный при смене кода, —
процесс старой версии против нового бота (привет не сойдётся, блокировки
встанут). Откат без возврата блокировок — заблокированные ходят свободно, или
наоборот: таблица core, о которой прежняя версия не знает, держит
разблокированного закрытым. Удаление, оставившее таблицу и принятое
состояние, — следующая установка блокирует чужие адреса.

Прогоняются настоящие функции и скрипт целиком; systemctl, nft, iptables и
python — заглушки с журналом вызовов.
"""
from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env
from tests5.scripts._parts import GATE_OFF

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
CORE = core_value("CORE_SERVICE")
AGENT = core_value("AGENT_SERVICE")
TABLE = core_value("CORE_DROP_TABLE")
ROUTE = core_value("CORE_ROUTE_TABLE")
# связи, которые переносят остановку/перезапуск/падение одного юнита на другой
LINKED = ("PartOf=", "BindsTo=", "Requires=", "Requisite=", "PropagatesStopTo=", "StopPropagatedFrom=",
          "PropagatesReloadTo=", "ReloadPropagatedFrom=", "Upholds=")


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _func(text: str, name: str) -> str:
    """Функция скрипта: многострочная (до `}` в первой колонке) или в строку
    (`cmd_admin()   { …; }`)."""
    import re
    m = re.search(rf"^{re.escape(name)}\(\)\s+\{{ [^\n]*\}}$", text, re.M)
    if m:
        return m.group(0)
    from tests5.scripts.update.test_cli_script import _extract_func
    return _extract_func(text, name)


def _exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


# ── юниты ────────────────────────────────────────────────────────────────────

class _Units:
    """Настоящая install_unit: оба юнита во временном каталоге, systemctl —
    журнал (enable можно уронить). Роль и пути хоста — в core.env установки:
    `core` — его текст как есть (None — файла нет), иначе роль `role`; `pre` —
    строки оболочки перед install_unit (смена core.env перенастройкой)."""

    def __init__(self, tmp: Path, script: str, *, role: str = "server", enable_fails: bool = False,
                 inst: Path | None = None, core: str | None | bool = False, state: Path | None = None,
                 pre: str = ""):
        self.tmp = tmp
        self.role = role
        self.etc = tmp / "etc"
        self.core_env = self.etc / "core" / "core.env"
        if core is False:
            put_core_env(self.etc, role)
        elif core is not None:
            self.core_env.parent.mkdir(parents=True, exist_ok=True)
            self.core_env.write_text(core, encoding="utf-8")
        self.bot = tmp / "awg-bot.service"
        self.log = tmp / "systemctl.log"
        self.inst = inst or Path("/opt/awg-bot")
        fail = 'case "$1" in enable) return 1 ;; esac; ' if enable_fails else ""
        harness = "\n".join([
            "set -euo pipefail",
            f'UNIT_PATH="{self.bot}"', core_globals(tmp), etc_globals(tmp, etc=self.etc),
            f'AWG_CONF_DEFAULT="{core_value("AWG_CONF_DEFAULT")}"; SELF_LINK="{core_value("SELF_LINK")}"',
            # каталог состояния install_unit только называет в юните — имя настоящее, на диск не пишется;
            # строке запуска, которую тест исполняет (она убирает пустой каталог), — каталог теста
            f'CORE_STATE_DIR="{state or core_value("CORE_STATE_DIR")}"',
            f'INSTALL_DIR="{self.inst}"; DATA_DIR="{core_value("DATA_DIR")}"',
            'log() { :; }; warn() { echo "WARN $*" >&2; }; die() { echo "DIE $*" >&2; exit 1; }',
            f'systemctl() {{ echo "systemctl $*" >> "{self.log}"; {fail}return 0; }}',
            core_funcs(script), _func(script, "install_role"),
            _func(script, "is_gateway_role"), _func(script, "agent_env"), _func(script, "agent_sandbox"), _func(script, "install_unit"),
            _func(script, "guard_unit"), _func(script, "guard_include_drop"), _func(script, "gw_guard_unit"), pre,
            "install_unit",
        ])
        self.run = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, errors="replace",
                                  timeout=30)
        self.core = tmp / core_value("CORE_UNIT_PATH").lstrip("/")
        self.agent = tmp / core_value("AGENT_UNIT_PATH").lstrip("/")
        self.target = tmp / core_value("TARGET_PATH").lstrip("/")

    @property
    def parts(self) -> tuple[str, ...]:
        """Части роли: своего бота у шлюза нет."""
        return ("core", "agent") if self.role == "gateway" else ("core", "agent", "bot")

    def path(self, which: str) -> Path:
        return {"core": self.core, "bot": self.bot, "agent": self.agent, "target": self.target}[which]

    def text(self, which: str) -> str:
        return self.path(which).read_text(encoding="utf-8")

    def lines(self, which: str) -> list[str]:
        return self.text(which).splitlines()

    def values(self, which: str, key: str) -> list[str]:
        return [ln.split("=", 1)[1] for ln in self.lines(which) if ln.startswith(key + "=")]

    def env(self, which: str = "core") -> list[tuple[str, str]]:
        """Присваивания строк `Environment=` так, как их разбирает systemd:
        значение делится на слова по пробелам с учётом кавычек, каждое слово —
        отдельное присваивание `ИМЯ=значение`."""
        out = []
        for value in self.values(which, "Environment"):
            for word in shlex.split(value):
                name, _, val = word.partition("=")
                out.append((name, val))
        return out

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


@pytest.fixture(params=["server", "gateway"])
def units(request, tmp_path, script) -> _Units:
    u = _Units(tmp_path, script, role=request.param)
    assert u.run.returncode == 0, u.run.stderr
    return u


def test_the_core_unit_is_self_standing_with_its_own_autostart(units):
    """Core стоит в автозагрузке сам, а не за ботом: [Install] с
    multi-user.target и enable в конце install_unit. Без этого перезагрузка
    поднимала бы core только при старте бота."""
    core = units.text("core")
    assert "\n[Install]\nWantedBy=multi-user.target\n" in core, core
    assert f"systemctl enable {CORE}" in units.calls(), units.calls()
    assert units.calls().index("systemctl daemon-reload") < units.calls().index(f"systemctl enable {CORE}"), \
        "enable до daemon-reload — systemd ещё не знает нового юнита"


def test_the_core_unit_restarts_always_and_has_its_runtime_and_state_dirs(units):
    """Restart=always — упавший core поднимается сам; каталоги сокета и
    состояния systemd создаёт с названными правами, а пути в окружении
    процесса указывают ровно в них: сокет — в /run/<RuntimeDirectory>,
    состояние — /var/lib/<StateDirectory>. Разойдись они — core не нашёл бы
    своего каталога или писал бы состояние мимо сохраняемого."""
    v = lambda key: units.values("core", key)   # noqa: E731
    assert v("Restart") == ["always"] and v("RestartSec"), units.text("core")
    assert v("RuntimeDirectory") == [CORE] and v("StateDirectory") == [CORE]
    assert v("RuntimeDirectoryMode") == ["0750"] and v("StateDirectoryMode") == ["0700"]
    assert v("LimitNOFILE") and int(v("LimitNOFILE")[0]) >= 1024, v("LimitNOFILE")
    env = dict(units.env())
    assert env["AWG_CORE_SOCK"] == f"/run/{CORE}/core.sock", env
    assert env["AWG_CORE_STATE"] == f"/var/lib/{CORE}" == core_value("CORE_STATE_DIR"), env
    assert env["AWG_CORE_SCRIPTS"] == "/opt/awg-bot/install/", env
    assert v("User") == ["root"] and v("WorkingDirectory") == ["/opt/awg-bot"]


def test_the_core_unit_reads_the_role_and_the_host_paths_from_core_env(units):
    """Роль и пути хоста юнит читает файлом окружения (`EnvironmentFile=` — core.env
    установки), в тексте юнита их нет: значение, сменённое перенастройкой, живёт в
    одном месте, и юнит с файлом не расходятся."""
    assert units.values("core", "EnvironmentFile") == [str(units.core_env)], units.text("core")
    names = [name for name, _ in units.env()]
    for key in ("AWG_CORE_ROLE", "AWG_CORE_AWG_DIR"):
        assert key not in names, f"{key} — строкой юнита, мимо core.env"


def test_the_core_unit_names_the_paths_of_the_install(units):
    """Постоянные пути установки — строками `Environment=`: установщик поставки, каталоги
    настроек агента и бота, данные агента. Пользователя агента и группы сокета юнит не
    называет — их служба хоста узнаёт сама."""
    env = dict(units.env())
    assert env["AWG_CORE_AWG_BOT"] == core_value("SELF_LINK"), env
    assert env["AWG_CORE_AGENT_CONF"] == f"{units.etc}/agent" and env["AWG_CORE_BOT_CONF"] == f"{units.etc}/bot", env
    assert env["AWG_CORE_AGENT_DATA"] == core_value("DATA_DIR"), env
    assert "AWG_CORE_AGENT_UID" not in env and "AWG_CORE_SOCK_GID" not in env, env


def test_the_paths_of_the_script_are_those_the_host_service_takes_by_default():
    """Пути установщика и умолчания путей хоста — те же, что у службы хоста без окружения
    (`Paths()`): каталог её файлов (`CORE_CONF`), каталоги частей, данные, скрипты, состояние
    и каталог конфигов AWG — ключ core.env, который юнит может не назвать."""
    from awgbot.core.os.base import Paths
    d = Paths()
    etc = core_value("ETC_DIR")
    assert core_value("CORE_CONF") == "$ETC_DIR/core" and f"{etc}/core" == d.core_conf
    assert (core_value("AGENT_CONF"), core_value("BOT_CONF")) == ("$ETC_DIR/agent", "$ETC_DIR/bot")
    assert (f"{etc}/agent", f"{etc}/bot") == (d.agent_conf, d.bot_conf)
    assert core_value("DATA_DIR") == d.agent_data and core_value("SELF_LINK") == d.awg_bot
    assert f'{core_value("INSTALL_DIR")}/install/' == d.scripts and core_value("CORE_STATE_DIR") == str(d.state)
    prog = "\n".join([f'AWG_CONF_DEFAULT="{core_value("AWG_CONF_DEFAULT")}"', _func(flat(), "core_default"),
                      *(f"core_default {k}; echo" for k in KEYS)])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.stdout.splitlines() == [d.awg_dir], r.stdout


KEYS = ("AWG_CORE_AWG_DIR",)


def test_the_own_resolver_paths_are_no_keys_of_core_env_anywhere():
    """Файл списков и служба своего резолвера пользователей — константы (как у резолвера администратора): ключ,
    который служба хоста читала бы, а скрипт резолвера нет, направил бы списки в чужой каталог и перезапуск — в чужую
    службу. Ключей нет ни в посеве и проверке установщика, ни в чтении службы хоста."""
    from awgbot.core import main
    from awgbot.core.os.base import Paths
    assert "AWG_CORE_DNSMASQ" not in flat(), "ключ резолвера в установщике"
    assert "AWG_CORE_DNSMASQ" not in Path(main.__file__).read_text(encoding="utf-8"), "служба хоста читает ключ"
    assert not [f for f in vars(Paths()) if f.startswith("dnsmasq")], "путь резолвера настраиваемый"



@pytest.mark.parametrize("core", [None, "# DUMMY\n", "AWG_CORE_ROLE=client\n", "AWG_CORE_ROLE=\n"],
                         ids=["no-file", "no-key", "other-word", "empty"])
def test_without_a_role_no_unit_is_written(tmp_path, script, core):
    """Роли нет или она не по форме: служба хоста без неё не поднимается и перезапускалась
    бы каждые 5 с — установка отказывает до записи юнитов, systemd не тронут."""
    u = _Units(tmp_path, script, core=core)
    assert u.run.returncode != 0 and "AWG_CORE_ROLE" in u.run.stderr and "core.env" in u.run.stderr, u.run.stderr
    assert not u.core.exists() and not u.bot.exists(), "юнит записан без роли"
    assert u.calls() == [], u.calls()


@pytest.mark.parametrize("key, value", [
    ("AWG_CORE_AWG_DIR", "/etc/amnezia/amneziawg AWG_CORE_SCRIPTS=/var/lib/awg-bot/x/"),
    ("AWG_CORE_AWG_DIR", "/srv/awg AWG_CORE_AGENT_UID=1000"),
    ("AWG_CORE_AWG_DIR", "relative/awg"), ("AWG_CORE_AWG_DIR", "/srv/../etc/awg"),
    ("AWG_CORE_AWG_DIR", "/srv/awg;id"), ("AWG_CORE_AWG_DIR", "/srv/$(id)"), ("AWG_CORE_AWG_DIR", '/srv/a"b'),
], ids=["dir-extra-scripts", "dir-extra-uid", "dir-relative", "dir-dotdot", "dir-semicolon", "dir-subshell",
        "dir-quote"])
def test_a_host_path_out_of_shape_is_refused_and_no_unit_is_written(tmp_path, script, key, value):
    """Пути хоста идут в службу хоста от root: с пробелом systemd прочёл бы в той же строке
    ещё одно присваивание (свой каталог скриптов, свой uid агента), имя службы с дефиса стало
    бы ключом `systemctl`. Не по форме — не исправляется, а отвергается: отказ с именем ключа
    и файла, юнитов нет, systemd не тронут."""
    u = _Units(tmp_path, script, core=f"AWG_CORE_ROLE=server\n{key}={value}\n")
    assert u.run.returncode != 0, f"{value!r} принят"
    assert key in u.run.stderr and "core.env" in u.run.stderr, u.run.stderr
    assert not u.core.exists() and not u.bot.exists(), "юнит записан с негодным значением"
    assert u.calls() == [], u.calls()


def test_a_host_path_out_of_shape_keeps_the_previous_unit_as_it_was(tmp_path, script):
    """Перенастройка с негодным значением: прежний юнит core остаётся как был, работающий
    core не перезапускается."""
    first = _Units(tmp_path, script, core="AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n")
    assert first.run.returncode == 0, first.run.stderr
    before, calls = first.text("core"), first.calls()
    bad = _Units(tmp_path, script, core="AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=relative/awg\n")
    assert bad.run.returncode != 0
    assert bad.text("core") == before, "негодное значение переписало юнит"
    assert bad.calls() == calls, f"systemd тронут при отказе: {bad.calls()[len(calls):]}"


@pytest.mark.parametrize("line", ['AWG_CORE_AWG_DIR="/srv/awg"', "AWG_CORE_AWG_DIR='/srv/awg'",
                                  "AWG_CORE_AWG_DIR=/srv/awg"],
                         ids=["double-quoted", "single-quoted", "bare"])
def test_a_host_path_in_any_writing_systemd_takes_is_accepted(tmp_path, script, line):
    """Строку, которую systemd и common.config читают как путь, проверка формы читает так же:
    кавычки по краям не делают годный путь негодным."""
    u = _Units(tmp_path, script, core=f"AWG_CORE_ROLE=server\n{line}\n")
    assert u.run.returncode == 0, u.run.stderr


def test_every_environment_line_is_one_quoted_assignment(units):
    """Каждая строка окружения юнита core — одно присваивание в кавычках:
    сколько бы ни было в значении, systemd прочтёт ровно его."""
    env = units.values("core", "Environment")
    assert env and all(v.startswith('"') and v.endswith('"') and v.count('"') == 2 for v in env), env
    names = [name for name, _ in units.env()]
    assert sorted(names) == ["AWG_CORE_AGENT_CONF", "AWG_CORE_AGENT_DATA", "AWG_CORE_AWG_BOT", "AWG_CORE_BOT_CONF",
                             "AWG_CORE_SCRIPTS", "AWG_CORE_SOCK", "AWG_CORE_STATE"], names


def _restarts(u):
    return [c for c in u.calls() if c.startswith("systemctl try-restart")]


def test_a_changed_core_unit_restarts_a_running_core_once(tmp_path, script):
    """Перенастройка сменила юнит core (роль шлюза: порядок после обвязки) — работающий core
    перезапускается (`try-restart`: остановленный не поднимается — при обновлении под ним
    меняют код, поднимет запуск бота). Перезапуск — после того, как systemd перечитал юниты."""
    first = _Units(tmp_path, script, role="server")
    assert first.run.returncode == 0 and _restarts(first) == [], first.calls()
    n = len(first.calls())
    again = _Units(tmp_path, script, role="gateway")
    assert again.run.returncode == 0, again.run.stderr
    new = again.calls()[n:]
    # роль — и в юните агента: его перезапуск — test_parts_units.py
    assert [c for c in new if c.startswith("systemctl try-restart") and c.split()[-1] == CORE] \
        == [f"systemctl try-restart {CORE}"], new
    assert new.index("systemctl daemon-reload") < new.index(f"systemctl try-restart {CORE}"), new


def test_a_changed_core_env_under_the_same_unit_restarts_core_once(tmp_path, script):
    """Перенастройка сменила core.env (другой каталог конфигов AWG), текст юнита тот же:
    значения больше не в юните, и сравнение текста смены не видит — работающий core
    перезапускается по отметке записи, иначе он правил бы пиров в прежнем каталоге."""
    first = _Units(tmp_path, script, core="AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n")
    assert first.run.returncode == 0, first.run.stderr
    n, before = len(first.calls()), first.text("core")
    again = _Units(tmp_path, script, core=None, pre="core_set AWG_CORE_AWG_DIR /srv/awg2")
    assert again.run.returncode == 0, again.run.stderr
    assert again.text("core") == before
    new = again.calls()[n:]
    assert [c for c in new if c.startswith("systemctl try-restart")] == [f"systemctl try-restart {CORE}"], new
    assert new.index("systemctl daemon-reload") < new.index(f"systemctl try-restart {CORE}"), new
    assert "AWG_CORE_AWG_DIR=/srv/awg2" in again.core_env.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("pre", ["", "core_set AWG_CORE_AWG_DIR /srv/awg"], ids=["nothing", "same-value"])
def test_an_unchanged_core_unit_and_env_do_not_restart_core(tmp_path, script, pre):
    """Тот же текст юнита и то же содержимое core.env (обычное обновление, повтор
    перенастройки, запись того же значения) — core не перезапускается: иначе каждое
    обновление настроек роняло бы сверку блокировок и всё, что трогает хост."""
    _Units(tmp_path, script, core="AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n")
    again = _Units(tmp_path, script, core=None, pre=pre)
    assert again.run.returncode == 0 and _restarts(again) == [], again.calls()


def test_the_first_install_does_not_restart_core(units):
    """Юнита прежде не было (установка) — перезапускать нечего."""
    assert _restarts(units) == [], units.calls()


def test_the_core_unit_runs_the_update_guard_first_and_then_python_directly(units):
    """Сторож обновления — до запуска (с «-»: его отказ старт не срывает), а
    запуск — сам python окружения, без обёртки оболочки и без «тихих» кодов
    выхода: core есть в коде каждой версии, между которыми ходят обновление и
    откат, и любой его выход — повод для Restart=always."""
    lines = units.lines("core")
    pre = [ln for ln in lines if ln.startswith("ExecStartPre=")]
    assert pre == ["ExecStartPre=-/opt/awg-bot/awg-bot.sh __update_guard --start"], pre
    start = [i for i, ln in enumerate(lines) if ln.startswith("ExecStart=")]
    assert len(start) == 1 and lines.index(pre[0]) < start[0], lines
    assert lines[start[0]] == 'ExecStart="/opt/awg-bot/venv/bin/python" -m awgbot core', lines[start[0]]
    assert units.values("core", "SuccessExitStatus") == []
    assert units.values("core", "RestartPreventExitStatus") == []


def test_the_core_stop_waits_for_its_jobs_and_signals_only_the_main_process(units):
    """Остановка службы хоста ждёт идущие задания до конца: сигнал — только главному процессу
    (`KillMode=mixed`), срок — 45 минут. Порознь нельзя: `mixed` без срока добивает программы
    заданий сразу после выхода главного процесса, срок без `mixed` — их снимает сам сигнал."""
    v = lambda key: units.values("core", key)   # noqa: E731
    assert v("KillMode") == ["mixed"] and v("TimeoutStopSec") == ["45min"], units.text("core")


def test_the_core_unit_wants_the_gateway_plumbing_without_waiting_for_it_only_on_a_gateway(units):
    """На шлюзе core обвязку хочет, но не идёт после неё: попытка обвязки длится до четверти часа, и
    порядок за ней держал бы core и агента — а через них её и чинят (первая проверка ждёт обвязку
    у агента). Прочие части обвязку не называют; на сервере про неё ни один юнит не знает."""
    for which in units.parts:
        after, wants = units.values(which, "After"), units.values(which, "Wants")
        assert len(after) == 1 and len(wants) == 1, (which, after, wants)
        assert after[0].split()[0] == "network-online.target" and wants[0].split()[0] == "network-online.target"
        assert "awg-link-gw.service" not in after[0].split(), (which, after)
        if units.role == "gateway" and which == "core":
            assert "awg-link-gw.service" in wants[0].split(), (which, wants)
        else:
            assert "awg-link-gw" not in units.text(which), which


def test_no_unit_links_the_lifecycle_of_the_other(units):
    """Жизненные циклы частей между собой не связаны: ни у одной части нет
    PartOf/BindsTo/Requires и прочих связей, переносящих остановку или
    перезапуск, к другой части — только PartOf= к цели, которую перезапускает
    человек; у самой цели связей нет; core не называет ни агента, ни бота."""
    target = f"PartOf={core_value('TARGET_UNIT')}"
    for which in (*units.parts, "target"):
        linked = [ln for ln in units.lines(which) if ln.startswith(LINKED) and ln != target]
        assert linked == [], f"юнит {which} связан с чужим жизненным циклом: {linked}"
    for which in units.parts:
        assert units.values(which, "PartOf") == [core_value("TARGET_UNIT")], (which, units.text(which))
    assert "awg-bot.service" not in units.text("core") and "awg-agent" not in units.text("core"), units.text("core")


def test_the_agent_wants_core_and_the_bot_wants_the_agent(units):
    """Агент хочет core (его запуск поднимает core, если тот не запущен) и
    стартует после него, бот так же — после агента: первый же вызов каждой
    части находит сокет той, к которой она ходит. Бот к core не ходит."""
    agent = f"{core_value('AGENT_SERVICE')}.service"
    assert f"{CORE}.service" in units.values("agent", "Wants")[0].split(), units.text("agent")
    assert f"{CORE}.service" in units.values("agent", "After")[0].split(), units.text("agent")
    if "bot" not in units.parts:
        return
    assert agent in units.values("bot", "Wants")[0].split(), units.text("bot")
    assert agent in units.values("bot", "After")[0].split(), units.text("bot")
    assert f"{CORE}.service" not in units.text("bot"), units.text("bot")


def test_a_failed_enable_of_core_is_a_warning_not_a_failure(tmp_path, script):
    """systemctl enable отказал — установка не обрывается: оба юнита
    записаны, строка предупреждения названа по core."""
    u = _Units(tmp_path, script, enable_fails=True)
    assert u.run.returncode == 0, u.run.stderr
    assert u.core.is_file() and u.bot.is_file()
    assert f"не удалось включить {CORE} на автозагрузку" in u.run.stderr, u.run.stderr


def test_unit_files_are_world_readable_not_writable(units):
    for path in map(units.path, (*units.parts, "target")):
        assert path.stat().st_mode & 0o777 == 0o644, (path, oct(path.stat().st_mode))


# ── ExecStart: исполненный как есть ──────────────────────────────────────────

def _exec_start(tmp_path: Path, script: str) -> tuple[subprocess.CompletedProcess, Path]:
    inst = tmp_path / "opt" / "awg-bot"
    inst.mkdir(parents=True)
    seen = tmp_path / "python.log"
    _exe(inst / "venv" / "bin" / "python", f'#!/bin/sh\necho "python $*" >> "{seen}"\nexit 0\n')
    u = _Units(tmp_path, script, inst=inst, state=tmp_path / "state")
    assert u.run.returncode == 0, u.run.stderr
    line = u.values("core", "ExecStart")
    assert len(line) == 1, line
    # systemd подставляет $ПЕРЕМЕННЫЕ и %-спецификаторы в ExecStart сам — в
    # строке их быть не должно: проверка и путь python уехали бы в пустоту
    assert "$" not in line[0] and "%" not in line[0], line[0]
    argv = shlex.split(line[0])
    r = subprocess.run(argv, capture_output=True, text=True, timeout=30, cwd=str(tmp_path),
                       env={"PATH": "/usr/bin:/bin"})
    return r, seen


def test_exec_start_with_core_in_the_code_runs_python_m_awgbot_core(tmp_path, script):
    r, seen = _exec_start(tmp_path, script)
    assert r.returncode == 0, r.stderr
    assert seen.read_text(encoding="utf-8").splitlines() == ["python -m awgbot core"], seen.read_text(encoding="utf-8")


def test_core_is_stopped_only_by_core_stop_and_core_stop_only_where_code_changes(script):
    """Сторож по тексту всего скрипта: systemctl с именем core — только в
    core_stop (стоп), install_unit (enable), снятии установки (disable --now) и
    статусе (is-active); откат из ExecStartPre службы хоста её саму не трогает
    (останавливает и поднимает агента и бота); core_start — запуск перед инструментом, которому нужны руки
    на хосте (сопряжение шлюза: бот ещё не запускался и core не поднимал); первый прогон установки —
    запуск core и вопрос о нём для итоговой карты. core_stop зовут только пути смены кода. Новый
    `restart "$CORE_SERVICE"` где-то ещё — связанный жизненный цикл, который
    тесты выше по конкретным глаголам не увидят."""
    import re
    # install_unit: enable — и try-restart, если текст юнита сменился (перенастройка поменяла окружение
    # core); try-restart остановленный core не поднимает, а работающий core под ним код не меняет
    allowed = {"core_stop": ["stop"], "install_unit": ["enable", "try-restart"], "cmd_uninstall": ["disable"],
               "cmd_status": ["is-active"], "core_start": ["start"],
               # обновление: службе хоста и агенту — автозагрузка, если её нет (запуска здесь нет)
               "ensure_host_autostart": ["enable", "is-enabled"],
               # первый прогон установки запускает core сам (бота без токена нет, а без core на хосте не
               # работает ничего; restart — повтор поверх стоящего берёт новое окружение) и по нему судит
               # итоговая карта; перенастройка, сменившая core.env, — try-restart работающего
               # (core_first_up — общий запуск первой установки и перенастройки установки без токена бота)
               "core_first_up": ["is-active", "restart"], "cmd_reconfigure": ["try-restart"],
               # восстановление из резервной копии меняет файлы под службой хоста: стоит ли она после
               # core_stop, и в ловушке — поднята ли перед подъёмом частей
               "cmd_restore_yes": ["is-active"], "restore_settle_up": ["is-active"],
               # и её запуск после замены: отказ — откат из дублей, а не выход, как у core_start
               "restore_core_start": ["start"],
               # выход юнита установщика (ExecStopPost=): лежит план или отметка второй половины — перезапуск
               # (её запуск доводит возврат), иначе стоящая служба хоста — запуск, как после загрузки
               "cmd_update_settle": ["is-active", "restart", "start"],
               # план обновления остался (прежний код не встал): запуск службы хоста из её же ExecStartPre снимает
               # сам себя заданием останова, не дожидаясь, и ждёт, пока юнит в activating (останов снимет процесс)
               "prev_return_hold_start": ["show", "stop"]}
    funcs = list(re.finditer(r"^([a-z_]+)\(\) \{.*?^\}$", script, re.S | re.M))
    seen: dict[str, list[str]] = {}
    callers: set[str] = set()
    for m in funcs:
        body = m.group(0)
        for v in re.findall(r'systemctl\s+(?:--\S+\s+)*([a-z-]+)[^\n]*(?:\$CORE_SERVICE|\$\{CORE_SERVICE\}|awg-core)', body):
            seen.setdefault(m.group(1), []).append(v)
        if m.group(1) != "core_stop" and re.search(r"^\s*(?:\[\[[^\n]*\]\]\s*(?:&&|\|\|)\s*)*core_stop\b",
                                                   body, re.M):
            callers.add(m.group(1))
    assert {k: sorted(set(v)) for k, v in seen.items()} == allowed, seen
    # post_update_rescue — ловушка второй половины обновления: сбой мог случиться уже после запуска
    # сервиса, а прежний код возвращается и под core; restore_settle — возврат прерванной замены
    # восстановления: служба хоста могла подняться на новых файлах или ждать перезапуска;
    # prev_return_settle — доводка прерванного возврата из команды: под ней меняется код
    assert callers == {"cmd_update", "update_guard_rollback", "cmd_update_revert", "post_update_rescue",
                       "cmd_rollback", "cmd_restore_yes", "restore_settle", "prev_return_settle"}, callers


# ── core_stop в путях смены кода ─────────────────────────────────────────────

def _whose_systemctl(bin_dir: Path, inst: Path, calls_env: str = "$CALLS") -> None:
    """systemctl с журналом и отметкой, чей код лежит в каталоге установки в
    момент вызова (по файлу whose поставки): по ней видно, остановлен ли core
    до смены кода."""
    _exe(bin_dir / "systemctl",
         '#!/bin/sh\n'
         f'w=$(cat "{inst}/whose" 2>/dev/null || echo none)\n'
         f'echo "systemctl $* [$w]" >> "{calls_env}"\n'
         'case "$1 $3" in "is-active "*.timer) exit "${TIMER_RC:-3}" ;;\n'
         ' "is-active awg-core") exit "${CORE_RC:-3}" ;;\n'
         ' "is-active awg-agent"|"is-active awg-bot") exit "${AGENT_RC:-0}" ;; esac\nexit 0\n')


def _legacy_kernel(bin_dir: Path, state: Path, *, blocked: str = "", table: bool = True, route: bool = False,
                   present: tuple[str, ...] = (), refuse: tuple[str, ...] = ()) -> None:
    """nft и iptables хоста: таблица блокировок core (есть/нет) с набором `blocked`
    (текст `nft list set` как есть) и таблица VPN-транзита `route` (есть/нет) —
    каждая своим файлом, по имени таблицы в команде; правила FORWARD
    `-s адрес/32 -j DROP` — файлом; `present` — правила, что уже стоят,
    `refuse` — вставка отказывает."""
    state.mkdir(parents=True, exist_ok=True)
    (state / "set.txt").write_text(blocked, encoding="utf-8")
    (state / "rules").write_text("".join(f"{a}\n" for a in present), encoding="utf-8")
    (state / "refuse").write_text("".join(f"{a}\n" for a in refuse), encoding="utf-8")
    if table:
        (state / "table").write_text("", encoding="utf-8")
    if route:
        (state / "route").write_text("", encoding="utf-8")
    _exe(bin_dir / "nft",
         '#!/bin/sh\n'
         'echo "nft $*" >> "$CALLS"\n'
         f'S="{state}"\n'
         'case "$4" in awg_bot_route) T="$S/route" ;; awg_bot_drop) T="$S/table" ;; *) exit 1 ;; esac\n'
         'case "$1 $2" in\n'
         '  "list table") [ -f "$T" ] ;;\n'
         '  "list set") [ -f "$T" ] && cat "$S/set.txt" ;;\n'
         '  "delete table") [ -f "$T" ] && rm -f "$T" ;;\n'
         '  *) exit 1 ;;\n'
         'esac\n')
    _exe(bin_dir / "iptables",
         '#!/bin/sh\n'
         'echo "iptables $*" >> "$CALLS"\n'
         f'S="{state}"\n'
         'shift 2\n'                                       # -w 5
         'op="$1"; a="${4%/32}"\n'                         # -C|-I FORWARD [1] -s ADDR/32 -j DROP
         '[ "$op" = "-I" ] && a="${5%/32}"\n'
         'case "$op" in\n'
         '  -C) grep -qx "$a" "$S/rules" ;;\n'
         '  -I) grep -qx "$a" "$S/refuse" && exit 1; echo "$a" >> "$S/rules" ;;\n'
         '  *) exit 2 ;;\n'
         'esac\n')


def _sys(log: list[str]) -> list[str]:
    return [c for c in log if c.startswith("systemctl ")]


def _at(log: list[str], prefix: str) -> int:
    for i, c in enumerate(log):
        if c.startswith(prefix):
            return i
    raise AssertionError(f"нет «{prefix}» в журнале: {log}")


def _stopped_in_order(log: list[str], code: str) -> int:
    """Стоп бота → стоп агента → стоп core, все — пока в каталоге код `code`; ответ — место стопа core."""
    bot, agent, core = (_at(log, "systemctl stop awg-bot ["), _at(log, f"systemctl stop {AGENT} ["),
                        _at(log, f"systemctl stop {CORE} ["))
    assert bot < agent < core, f"порядок останова не «бот → агент → служба хоста»: {_sys(log)}"
    assert all(log[i].endswith(f"[{code}]") for i in (bot, agent, core)), f"остановлены не до подмены кода: {_sys(log)}"
    return core


def _started_in_order(log: list[str], after: int, code: str) -> None:
    """Старт агента → старт бота, оба — после стопа core и уже на коде `code`."""
    agent, bot = _at(log, f"systemctl start {AGENT} [{code}]"), _at(log, f"systemctl start awg-bot [{code}]")
    assert after < agent < bot, f"порядок запуска не «агент → бот» после подмены кода: {_sys(log)}"


def test_update_stops_core_after_the_bot_and_before_the_code_moves(tmp_path):
    """Обновление: бот, агент, затем core — до подмены кода (в момент стопа
    в каталоге ещё прежний код): процесс прежней версии против нового не
    примет привет; запуск — агент, затем бот, на новом коде."""
    from tests5.scripts.update.test_review_fixes_update_run import _Box
    box = _Box(tmp_path)
    _whose_systemctl(box.bin, box.inst)
    box.update("3.4.1", "new")
    log = box.log()
    core = _stopped_in_order(log, "old")
    _started_in_order(log, core, "new")
    assert len([c for c in log if c.startswith(f"systemctl stop {CORE} ")]) == 1, _sys(log)


def _guarded(tmp_path: Path):
    """Установка сразу после обновления, systemctl с отметкой кода, ядро с
    набором core из двух адресов."""
    from tests5.scripts.update.test_update_guard import _Host
    host = _Host(tmp_path)
    host.post_update()
    _whose_systemctl(host.bin, host.inst)
    _legacy_kernel(host.bin, tmp_path / "kernel", blocked="elements = { 10.8.1.5, 10.8.1.7 }\n")
    (host.tmp / core_value("CORE_STATE_DIR").lstrip("/") / "desired").mkdir(parents=True)
    return host


def test_guard_rollback_stops_core_before_the_old_code_returns(tmp_path):
    """Сторож откатывает: стоп бота → стоп агента → стоп core (код ещё новый) →
    прежний код на месте → старт агента → старт бота; состояние core в ядре
    возврат не трогает."""
    host = _guarded(tmp_path)
    host.guard()
    log = host.log()
    assert host.whose() == "old", "откат не вернул прежний код"
    core = _stopped_in_order(log, "new")
    _started_in_order(log, core, "old")
    assert not [c for c in log if c.startswith(("nft delete table", "iptables "))], log


def test_guard_rollback_before_start_with_a_running_agent_stops_it_and_brings_it_back(tmp_path):
    """nostart из ExecStartPre службы хоста, когда агент и бот уже работают (служба
    упала и перезапускается, сторож потерян): код сменится и под ними — бот, затем
    агент останавливаются на новом коде до возврата прежнего, а после отката
    поднимаются заново, не дожидаясь (`--no-block` — агент идёт после службы хоста,
    из её запуска ждать нельзя), уже на прежнем коде; саму службу хоста не трогают,
    её состояние в ядре — тоже."""
    host = _guarded(tmp_path)
    host.guard("--start", run_rc=1)
    log = host.log()
    assert host.whose() == "old", "откат nostart не вернул прежний код"
    bot, agent = _at(log, "systemctl stop awg-bot ["), _at(log, f"systemctl stop {AGENT} [")
    up_agent = _at(log, f"systemctl start --no-block {AGENT} [")
    up_bot = _at(log, "systemctl start --no-block awg-bot [")
    assert bot < agent < up_agent < up_bot, _sys(log)
    assert log[bot].endswith("[new]") and log[agent].endswith("[new]"), _sys(log)
    assert log[up_agent].endswith("[old]") and log[up_bot].endswith("[old]"), _sys(log)
    assert [c for c in _sys(log) if CORE in c and not c.startswith("systemctl is-active")] == [], _sys(log)
    assert not [c for c in log if c.startswith(("nft delete table", "iptables "))], log


def test_guard_rollback_from_exec_start_pre_does_not_stop_core(tmp_path):
    """nostart — откат из ExecStartPre юнита службы хоста (сторож потерян
    перезагрузкой и не взводится): core ещё не работает (откат идёт из его же
    запуска), агент и бот — тоже (их запуск ждёт core): systemctl из запуска
    ждал бы сам себя — ни бот, ни агент, ни core не останавливаются и не
    запускаются, прежний код всё равно на месте."""
    host = _guarded(tmp_path)
    host.guard("--start", run_rc=1, agent_rc=3)
    log = host.log()
    assert host.whose() == "old", "откат nostart не вернул прежний код"
    touched = [c for c in _sys(log) if CORE in c and not c.startswith("systemctl is-active")]
    assert touched == [], f"nostart тронул core: {_sys(log)}"
    assert not [c for c in _sys(log) if c.startswith(("systemctl stop awg-bot ", "systemctl start awg-bot ",
                                                      f"systemctl stop {AGENT} ", f"systemctl start {AGENT} "))], \
        _sys(log)


def test_fleet_revert_stops_core_before_the_code_returns(tmp_path):
    """Откат набора: стоп бота → стоп агента → стоп core (код ещё шага набора) →
    прежний код → старт агента → старт бота."""
    from tests5.scripts.update.test_review_fixes_update_run import _Box
    box = _Box(tmp_path)
    box.update("3.4.1", "mid", hold="a1b2c3d4")
    box.alive("3.4.1")
    _whose_systemctl(box.bin, box.inst)
    box.calls.write_text("", encoding="utf-8")
    r = box.run("__update_revert", "--check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c for c in box.log() if CORE in c] == [], f"--check тронул core: {box.log()}"
    r = box.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log()
    assert box.whose() == "old"
    core = _stopped_in_order(log, "mid")
    _started_in_order(log, core, "old")


# ── удаление ─────────────────────────────────────────────────────────────────

def test_uninstall_disables_core_and_removes_both_unit_files(tmp_path):
    """`awg-bot uninstall`: core снят с автозагрузки и остановлен, файлы
    юнитов частей и цели удалены — иначе core поднимался бы при загрузке над пустым каталогом."""
    from tests5.scripts._parts import CLI, _func as rfunc
    inst = tmp_path / "opt"; (inst / "install").mkdir(parents=True)
    (tmp_path / "install" / "lib").mkdir(parents=True)
    (tmp_path / "install" / "lib" / "update.sh").write_text("# DUMMY lib\n", encoding="utf-8")
    self_path = _exe(tmp_path / "awg-bot.sh", '#!/bin/bash\nrm -f "$0"\n')
    put_core_env(tmp_path / "etc", "server")
    bot_unit = tmp_path / "unit"; bot_unit.write_text("[Unit]\n", encoding="utf-8")
    log = tmp_path / "calls"
    globs = core_globals(tmp_path)
    core_unit = tmp_path / core_value("CORE_UNIT_PATH").lstrip("/")
    core_unit.write_text("[Unit]\n", encoding="utf-8")
    others = [tmp_path / core_value(n).lstrip("/") for n in ("AGENT_UNIT_PATH", "TARGET_PATH")]
    for p in others:
        p.write_text("[Unit]\n", encoding="utf-8")
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; SELF_PATH="{self_path}"; SELF_DIR="{tmp_path}"; DATA_DIR="{tmp_path / "data"}"',
        etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'SERVICE=awg-bot; UNIT_PATH="{bot_unit}"; SELF_LINK="{tmp_path / "link"}"', globs,
        "require_root() { :; }; confirm() { return 0; }; update_guard_disarm() { :; }; prev_data_gone() { :; }",
        f'userdel() {{ echo "userdel $*" >> "{log}"; }}',
        'warn() { :; }; ok() { :; }; log() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; }}',
        rfunc(CLI, "engine_copy"), rfunc(CLI, "cmd_uninstall"), GATE_OFF, "cmd_uninstall"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert f"systemctl disable --now {CORE}" in calls, calls
    assert not bot_unit.exists() and not core_unit.exists(), "файл юнита пережил снятие"
    assert not any(p.exists() for p in others), "файл юнита агента или цели пережил снятие"
    assert calls.index(f"systemctl disable --now {CORE}") < calls.index("systemctl daemon-reload"), calls


def test_uninstall_tail_takes_the_drop_table_and_the_core_state_down(tmp_path):
    """Хвост снятия: таблица блокировок core и его принятое состояние — без
    вопроса: список в следующей установке был бы чужим."""
    from tests5.scripts._parts import _Host, _post
    h = _Host(tmp_path)
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert f"nft delete table {TABLE}" in calls, calls
    # таблица VPN-транзита core: без бота метить некого, а оставшись, она метила бы трафик
    # устройств следующей установки по чужим наборам
    assert f"nft delete table {ROUTE}" in calls, calls
    assert f"rm -rf {core_value('CORE_STATE_DIR')}" in calls, calls


def test_the_wiping_installer_takes_core_down_too(tmp_path):
    """Установщик со сносом прошлой установки обещает то же, что uninstall с
    ответами «да»: core, его юнит, таблица блокировок и принятое состояние —
    тоже. Оставь их — снесённый core поднимется при загрузке (юнит включён),
    а новая установка с теми же адресами устройств получит чужие блокировки
    из принятого списка прошлой."""
    from tests5.scripts._parts import _Host, _wipe
    h = _Host(tmp_path)
    for role in ("main", "gateway"):
        h.log.write_text("", encoding="utf-8")
        r = _wipe(h, role=role)
        assert r.returncode == 0, r.stdout + r.stderr
        calls = h.calls()
        assert any(c.startswith("systemctl disable --now") and CORE in c for c in calls), (role, calls)
        assert f"nft delete table {TABLE}" in calls, (role, calls)
        assert f"nft delete table {ROUTE}" in calls, (role, calls)
        rms = " ".join(c for c in calls if c.startswith("rm "))
        assert core_value("CORE_UNIT_PATH") in rms and core_value("CORE_STATE_DIR") in rms, (role, rms)
