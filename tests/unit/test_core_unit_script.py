"""awg-bot.sh и install/lib: юнит core и его жизненный цикл.

Core — часть, которая одна трогает хост; бот зовёт её через сокет. У неё свой
юнит со своей автозагрузкой, и жизненные циклы частей не связаны: бот core
только хочет (Wants и порядок After), ни одна из частей не тянет другую за
собой при остановке, перезапуске и падении. Останавливает core только
core_stop — там, где под ним меняется код: обновление, откат сторожем, откат
набора, восстановление с переходом на выпуск копии. Откат на версию без core
возвращает её блокировки правилами iptables (core_state_to_legacy); снятие
установки снимает и core целиком.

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

from tests.botscript import core_globals, core_value, flat

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CORE = core_value("CORE_SERVICE")
TABLE = core_value("CORE_DROP_TABLE")
# связи, которые переносят остановку/перезапуск/падение одного юнита на другой
LINKED = ("PartOf=", "BindsTo=", "Requires=", "Requisite=", "PropagatesStopTo=", "StopPropagatedFrom=",
          "PropagatesReloadTo=", "ReloadPropagatedFrom=", "Upholds=")


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _func(text: str, name: str) -> str:
    """Функция скрипта: многострочная (до `}` в первой колонке) или в строку
    (`cmd_stop()    { …; }`)."""
    import re
    m = re.search(rf"^{re.escape(name)}\(\)\s+\{{ [^\n]*\}}$", text, re.M)
    if m:
        return m.group(0)
    from tests.unit.test_cli_script import _extract_func
    return _extract_func(text, name)


def _exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


# ── юниты ────────────────────────────────────────────────────────────────────

class _Units:
    """Настоящая install_unit: оба юнита во временном каталоге, systemctl —
    журнал (enable можно уронить)."""

    def __init__(self, tmp: Path, script: str, *, role: str = "client", enable_fails: bool = False,
                 inst: Path | None = None, app: str | None = None, state: Path | None = None):
        self.tmp = tmp
        conf = tmp / "conf"; conf.mkdir(exist_ok=True)
        (conf / "app.yaml").write_text(app if app is not None else f'role: "{role}"\nawg:\n  interface: "awg0"\n',
                                       encoding="utf-8")
        self.bot = tmp / "awg-bot.service"
        self.log = tmp / "systemctl.log"
        self.inst = inst or Path("/opt/awg-bot")
        fail = 'case "$1" in enable) return 1 ;; esac; ' if enable_fails else ""
        harness = "\n".join([
            "set -euo pipefail",
            f'CONF_DIR="{conf}"; UNIT_PATH="{self.bot}"', core_globals(tmp),
            # каталог состояния install_unit только называет в юните — имя настоящее, на диск не пишется;
            # строке запуска, которую тест исполняет (она убирает пустой каталог), — каталог теста
            f'CORE_STATE_DIR="{state or core_value("CORE_STATE_DIR")}"',
            f'INSTALL_DIR="{self.inst}"; ENV_FILE="/etc/awg-bot/env"; DATA_DIR="/var/lib/awg-bot"',
            'log() { :; }; warn() { echo "WARN $*" >&2; }; die() { echo "DIE $*" >&2; exit 1; }',
            f'systemctl() {{ echo "systemctl $*" >> "{self.log}"; {fail}return 0; }}',
            _func(script, "yaml_get"), _func(script, "yaml_get_in"), _func(script, "install_role"),
            _func(script, "is_gateway_role"), _func(script, "install_unit"), "install_unit",
        ])
        self.run = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, errors="replace",
                                  timeout=30)
        self.core = tmp / core_value("CORE_UNIT_PATH").lstrip("/")

    def text(self, which: str) -> str:
        return (self.core if which == "core" else self.bot).read_text(encoding="utf-8")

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


@pytest.fixture(params=["client", "gateway"])
def units(request, tmp_path, script) -> _Units:
    u = _Units(tmp_path, script, role=request.param)
    assert u.run.returncode == 0, u.run.stderr
    u.role = request.param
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


def _awg_dir(units):
    return [val for name, val in units.env() if name == "AWG_CORE_AWG_DIR"]


def test_the_core_unit_names_the_default_awg_dir_without_the_key(units):
    """Каталога конфигов AWG в app.yaml нет — у core умолчание, то же, что у бота."""
    assert _awg_dir(units) == ["/etc/amnezia/amneziawg"], units.text("core")


@pytest.mark.parametrize("line", ['  conf_dir: "/srv/awg"   # каталог awg-quick', "  conf_dir: /srv/awg",
                                  "  conf_dir: '/srv/awg'"])
def test_the_core_unit_takes_the_awg_dir_from_app_yaml(tmp_path, script, line):
    """Core правит конфиги в том же каталоге, что читает бот (`awg.conf_dir`):
    разойдись они — core менял бы пиров в файле, которого бот не видит. Любая
    запись строки, которую yaml бота понимает как путь, — тот же путь у core
    (значение не путём core отвергает и не стартует вовсе)."""
    app = f'role: "client"\nawg:\n  interface: "awg0"\n{line}\n'
    u = _Units(tmp_path, script, app=app)
    assert u.run.returncode == 0, u.run.stderr
    assert _awg_dir(u) == ["/srv/awg"], f"{line!r}: {_awg_dir(u)} — бот прочтёт /srv/awg"


def test_the_awg_dir_of_the_gateway_section_is_not_taken_for_the_awg_one(tmp_path, script):
    """Каталог core — `awg.conf_dir`, как у бота (config.AWG_DIR). Ключ с тем же
    именем в разделе `gateway` (каталог линка шлюза) — не он: при
    `awg.conf_dir` по умолчанию бот читает /etc/amnezia/amneziawg, и core обязан
    читать там же."""
    app = ('role: "gateway"\nawg:\n  interface: "awg0"\n'
           'gateway:\n  link_interface: "awglink"\n  conf_dir: "/srv/gw"\n')
    u = _Units(tmp_path, script, app=app)
    assert u.run.returncode == 0, u.run.stderr
    assert _awg_dir(u) == ["/etc/amnezia/amneziawg"], f"core взял каталог раздела gateway: {_awg_dir(u)}"


def _app(conf_dir: str) -> str:
    return f'role: "client"\nawg:\n  interface: "awg0"\n  conf_dir: {conf_dir}\n'


@pytest.mark.parametrize("line", [
    '"/etc/amnezia/amneziawg AWG_CORE_SCRIPTS=/var/lib/awg-bot/x/"',
    '"/srv/awg AWG_CORE_AGENT_UID=1000"',
    "relative/awg", '"/srv/../etc/awg"', '"/srv/awg;id"', "'/srv/$(id)'", "'/srv/a\"b'", '"/srv/a b"',
    '"/srv/awg\\nAWG_CORE_SOCK=/tmp/s"',
], ids=["extra-scripts", "extra-uid", "relative", "dotdot", "semicolon", "subshell", "quote", "space", "backslash"])
def test_an_awg_dir_out_of_shape_is_refused_and_no_unit_is_written(tmp_path, script, line):
    """Каталог конфигов AWG идёт из настроек бота в юнит core, который
    работает от root. С пробелом systemd прочёл бы в той же строке ещё одно
    присваивание — свой каталог скриптов, свой uid агента, свой сокет: core от
    root исполнял бы скрипты из каталога бота. Значение не по форме не
    исправляется и не экранируется, а отвергается: отказ с именем ключа, файла
    юнита нет, systemd не трогается."""
    u = _Units(tmp_path, script, app=_app(line))
    assert u.run.returncode != 0, f"{line!r} принят: {u.text('core') if u.core.exists() else ''}"
    assert "awg.conf_dir" in u.run.stderr, u.run.stderr
    assert not u.core.exists() and not u.bot.exists(), "юнит записан с негодным каталогом"
    assert u.calls() == [], u.calls()


def test_an_awg_dir_out_of_shape_keeps_the_previous_unit_as_it_was(tmp_path, script):
    """Перенастройка с негодным значением: прежний юнит core остаётся как был,
    работающий core не перезапускается."""
    first = _Units(tmp_path, script, app=_app('"/srv/awg"'))
    assert first.run.returncode == 0, first.run.stderr
    before = first.text("core")
    calls = first.calls()
    bad = _Units(tmp_path, script, app=_app('"/srv/awg AWG_CORE_SCRIPTS=/tmp/x/"'))
    assert bad.run.returncode != 0
    assert bad.text("core") == before, "негодное значение переписало юнит"
    assert bad.calls() == calls, f"systemd тронут при отказе: {bad.calls()[len(calls):]}"


def test_every_environment_line_is_one_quoted_assignment(units):
    """Каждая строка окружения юнита core — одно присваивание в кавычках:
    сколько бы ни было в значении, systemd прочтёт ровно его."""
    env = units.values("core", "Environment")
    assert env and all(v.startswith('"') and v.endswith('"') and v.count('"') == 2 for v in env), env
    names = [name for name, _ in units.env()]
    assert sorted(names) == ["AWG_CORE_AWG_DIR", "AWG_CORE_DNSMASQ_CONF", "AWG_CORE_DNSMASQ_UNIT",
                             "AWG_CORE_SCRIPTS", "AWG_CORE_SOCK", "AWG_CORE_STATE"], names


# ── файл списков резолвера и его служба ──────────────────────────────────────
# Core пишет конфиг списков доменов резолвера и перезапускает его службу — те
# же, что называют настройки бота (`routing.dnsmasq_conf`,
# `routing.dnsmasq_service`). Разойдись они — core писал бы файл, которого
# резолвер не читает, и перезапускал бы не ту службу: списки молча не
# действовали бы.
def _dns(units):
    env = dict(units.env())
    return env.get("AWG_CORE_DNSMASQ_CONF"), env.get("AWG_CORE_DNSMASQ_UNIT")


def test_the_core_unit_names_the_default_resolver_file_and_unit(units):
    """Раздела `routing` в app.yaml нет — умолчания те же, что у бота."""
    assert _dns(units) == ("/etc/dnsmasq.d/awgbot-routing.conf", "dnsmasq"), units.text("core")


def _routing_app(conf: str | None = None, service: str | None = None, extra: str = "") -> str:
    out = 'role: "client"\nawg:\n  interface: "awg0"\n' + extra + "routing:\n  gw_interface: \"\"\n"
    if conf is not None:
        out += f"  dnsmasq_conf: {conf}\n"
    if service is not None:
        out += f"  dnsmasq_service: {service}\n"
    return out


@pytest.mark.parametrize("conf, service", [('"/srv/dns/lists.conf"', '"dnsmasq-users"'),
                                           ("/srv/dns/lists.conf   # файл списков", "dnsmasq-users"),
                                           ("'/srv/dns/lists.conf'", "'dnsmasq-users'")],
                         ids=["double-quoted", "bare-with-comment", "single-quoted"])
def test_the_core_unit_takes_the_resolver_file_and_unit_from_the_routing_section(tmp_path, script, conf, service):
    u = _Units(tmp_path, script, app=_routing_app(conf, service))
    assert u.run.returncode == 0, u.run.stderr
    assert _dns(u) == ("/srv/dns/lists.conf", "dnsmasq-users"), u.text("core")


def test_the_same_keys_of_another_section_are_not_taken(tmp_path, script):
    """Одноимённый ключ в другом разделе — не настройка резолвера: core обязан
    писать туда же, куда смотрит бот (`routing.*`), а без раздела `routing` —
    в умолчание."""
    other = 'gateway:\n  dnsmasq_conf: "/srv/gw/lan.conf"\n  dnsmasq_service: "dnsmasq-lan"\n'
    u = _Units(tmp_path, script, app=_routing_app(extra=other))
    assert u.run.returncode == 0, u.run.stderr
    assert _dns(u) == ("/etc/dnsmasq.d/awgbot-routing.conf", "dnsmasq"), \
        f"core взял значения чужого раздела: {_dns(u)}"


@pytest.mark.parametrize("conf, service, key", [
    ('"relative/lists.conf"', None, "routing.dnsmasq_conf"),
    ('"/etc/dnsmasq.d/../lists.conf"', None, "routing.dnsmasq_conf"),
    ('"/srv/lists.conf AWG_CORE_SCRIPTS=/tmp/x/"', None, "routing.dnsmasq_conf"),
    ("'/srv/$(id).conf'", None, "routing.dnsmasq_conf"),
    (None, '"--no-block"', "routing.dnsmasq_service"),
    (None, '"dnsmasq AWG_CORE_AGENT_UID=1000"', "routing.dnsmasq_service"),
    (None, '"dnsmasq;reboot"', "routing.dnsmasq_service"),
    (None, '"dns/masq"', "routing.dnsmasq_service"),
], ids=["conf-relative", "conf-dotdot", "conf-extra", "conf-subshell",
        "unit-dash", "unit-extra", "unit-semicolon", "unit-slash"])
def test_a_resolver_value_out_of_shape_is_refused_and_no_unit_is_written(tmp_path, script, conf, service, key):
    """Путь и имя службы идут в юнит core, который работает от root: с пробелом
    systemd прочёл бы ещё одно присваивание, имя службы с дефиса стало бы
    ключом `systemctl`. Не по форме — отказ с именем ключа, юнита нет, systemd
    не тронут."""
    u = _Units(tmp_path, script, app=_routing_app(conf, service))
    assert u.run.returncode != 0, f"принято: {u.text('core') if u.core.exists() else ''}"
    assert key in u.run.stderr, u.run.stderr
    assert not u.core.exists() and not u.bot.exists(), "юнит записан с негодным значением"
    assert u.calls() == [], u.calls()


def test_a_resolver_value_out_of_shape_keeps_the_previous_unit_as_it_was(tmp_path, script):
    first = _Units(tmp_path, script, app=_routing_app('"/srv/dns/lists.conf"', '"dnsmasq"'))
    assert first.run.returncode == 0, first.run.stderr
    before, calls = first.text("core"), first.calls()
    bad = _Units(tmp_path, script, app=_routing_app('"/srv/dns/lists.conf"', '"-x"'))
    assert bad.run.returncode != 0
    assert bad.text("core") == before, "негодное значение переписало юнит"
    assert bad.calls() == calls, f"systemd тронут при отказе: {bad.calls()[len(calls):]}"


def _restarts(u):
    return [c for c in u.calls() if c.startswith("systemctl try-restart")]


def test_a_changed_core_unit_restarts_a_running_core_once(tmp_path, script):
    """Перенастройка сменила каталог конфигов AWG — юнит core другой, и
    работающий core перезапускается (`try-restart`: остановленный не
    поднимается — при обновлении под ним меняют код, поднимет запуск бота).
    Иначе core правил бы пиров в прежнем каталоге, а бот читал бы новый.
    Перезапуск — после того, как systemd перечитал юниты."""
    first = _Units(tmp_path, script, app=_app('"/srv/awg"'))
    assert first.run.returncode == 0 and _restarts(first) == [], first.calls()
    n = len(first.calls())
    again = _Units(tmp_path, script, app=_app('"/srv/awg2"'))
    assert again.run.returncode == 0, again.run.stderr
    new = again.calls()[n:]
    assert [c for c in new if c.startswith("systemctl try-restart")] == [f"systemctl try-restart {CORE}"], new
    assert new.index("systemctl daemon-reload") < new.index(f"systemctl try-restart {CORE}"), new
    assert _awg_dir(again) == ["/srv/awg2"]


def test_an_unchanged_core_unit_does_not_restart_core(tmp_path, script):
    """Тот же текст юнита (обычное обновление, повтор перенастройки) — core не
    перезапускается: иначе каждое обновление настроек роняло бы сверку
    блокировок и всё, что трогает хост."""
    _Units(tmp_path, script, app=_app('"/srv/awg"'))
    again = _Units(tmp_path, script, app=_app('"/srv/awg"'))
    assert again.run.returncode == 0 and _restarts(again) == [], again.calls()


def test_the_first_install_does_not_restart_core(units):
    """Юнита прежде не было (установка) — перезапускать нечего."""
    assert _restarts(units) == [], units.calls()


def test_the_core_unit_runs_the_update_guard_first_and_78_is_a_quiet_stop(units):
    """Сторож обновления — до запуска (с «-»: его отказ старт не срывает), а
    код 78 (core в коде нет — откат на версию без него) — успешная остановка
    без повторов: иначе Restart=always крутил бы его каждые 5 секунд."""
    lines = units.lines("core")
    pre = [ln for ln in lines if ln.startswith("ExecStartPre=")]
    assert pre == ["ExecStartPre=-/opt/awg-bot/awg-bot.sh __update_guard --start"], pre
    start = [i for i, ln in enumerate(lines) if ln.startswith("ExecStart=")]
    assert len(start) == 1 and lines.index(pre[0]) < start[0], lines
    assert units.values("core", "SuccessExitStatus") == ["78"]
    assert units.values("core", "RestartPreventExitStatus") == ["78"]


def test_the_core_unit_orders_after_the_gateway_plumbing_only_on_a_gateway(units):
    """На шлюзе core, как и бот, — после юнита обвязки; на сервере про
    обвязку шлюза ни один юнит не знает."""
    for which in ("core", "bot"):
        after, wants = units.values(which, "After"), units.values(which, "Wants")
        assert len(after) == 1 and len(wants) == 1, (which, after, wants)
        assert after[0].split()[0] == "network-online.target" and wants[0].split()[0] == "network-online.target"
        if units.role == "gateway":
            assert "awg-link-gw.service" in after[0].split() and "awg-link-gw.service" in wants[0].split(), \
                (which, after, wants)
        else:
            assert "awg-link-gw" not in units.text(which), which


def test_no_unit_links_the_lifecycle_of_the_other(units):
    """Жизненные циклы частей не связаны: ни у бота, ни у core нет
    PartOf/BindsTo/Requires и прочих связей, переносящих остановку или
    перезапуск, и core не называет бота вовсе."""
    for which in ("core", "bot"):
        linked = [ln for ln in units.lines(which) if ln.startswith(LINKED)]
        assert linked == [], f"юнит {which} связан с чужим жизненным циклом: {linked}"
    assert "awg-bot.service" not in units.text("core"), units.text("core")


def test_the_bot_wants_core_and_starts_after_it(units):
    """Бот хочет core (его запуск поднимает core, если тот не запущен) и
    стартует после него — первый же вызов бота находит сокет."""
    assert f"{CORE}.service" in units.values("bot", "Wants")[0].split(), units.text("bot")
    assert f"{CORE}.service" in units.values("bot", "After")[0].split(), units.text("bot")


def test_a_failed_enable_of_core_is_a_warning_not_a_failure(tmp_path, script):
    """systemctl enable отказал — установка не обрывается: оба юнита
    записаны, строка предупреждения названа по core."""
    u = _Units(tmp_path, script, enable_fails=True)
    assert u.run.returncode == 0, u.run.stderr
    assert u.core.is_file() and u.bot.is_file()
    assert f"не удалось включить {CORE} на автозагрузку" in u.run.stderr, u.run.stderr


def test_unit_files_are_world_readable_not_writable(units):
    for path in (units.core, units.bot):
        assert path.stat().st_mode & 0o777 == 0o644, (path, oct(path.stat().st_mode))


# ── ExecStart: исполненный как есть ──────────────────────────────────────────

def _exec_start(tmp_path: Path, script: str, *, mark: bool) -> tuple[subprocess.CompletedProcess, Path]:
    inst = tmp_path / "opt" / "awg-bot"
    inst.mkdir(parents=True)
    seen = tmp_path / "python.log"
    _exe(inst / "venv" / "bin" / "python", f'#!/bin/sh\necho "python $*" >> "{seen}"\nexit 0\n')
    if mark:
        (inst / core_value("CORE_MARK")).parent.mkdir(parents=True)
        (inst / core_value("CORE_MARK")).write_text("# core\n", encoding="utf-8")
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


def test_exec_start_without_core_in_the_code_exits_78_and_runs_no_python(tmp_path, script):
    """Откат на версию без core оставляет его юнит на диске: та версия на
    `python -m awgbot core` подняла бы второго бота. Без файла core в коде
    строка запуска выходит кодом 78 и python не зовёт."""
    r, seen = _exec_start(tmp_path, script, mark=False)
    assert r.returncode == 78, (r.returncode, r.stderr)
    assert not seen.exists(), f"python запущен без core в коде: {seen.read_text(encoding='utf-8')}"


def test_exec_start_with_core_in_the_code_runs_python_m_awgbot_core(tmp_path, script):
    r, seen = _exec_start(tmp_path, script, mark=True)
    assert r.returncode == 0, r.stderr
    assert seen.read_text(encoding="utf-8").splitlines() == ["python -m awgbot core"], seen.read_text(encoding="utf-8")


# ── start / stop / restart бота core не трогают ──────────────────────────────

@pytest.mark.parametrize("verb, want", [("cmd_start", "systemctl start awg-bot"),
                                        ("cmd_stop", "systemctl stop awg-bot"),
                                        ("cmd_restart", "systemctl restart awg-bot")])
def test_bot_start_stop_restart_do_not_touch_core(tmp_path, script, verb, want):
    """`awg-bot start|stop|restart` — про бота: core живёт сам по себе, иначе
    перезапуск бота ронял бы и сверку блокировок, и всё, что трогает хост."""
    log = tmp_path / "calls"
    prog = "\n".join([
        "set -euo pipefail", "SERVICE=awg-bot", core_globals(tmp_path),
        "require_root() { :; }; sleep() { :; }", 'ok() { :; }; warn() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}',
        _func(script, "_svc_feedback"), _func(script, verb), verb])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert want in calls, calls
    assert [c for c in calls if CORE in c] == [], f"{verb} тронул core: {calls}"


def test_core_is_stopped_only_by_core_stop_and_core_stop_only_where_code_changes(script):
    """Сторож по тексту всего скрипта: systemctl с именем core — только в
    core_stop (стоп), install_unit (enable), снятии установки (disable --now),
    статусе (is-active) и откате до старта бота: там сторож спрашивает,
    работает ли core (is-active), а core_back поднимает остановленный им core
    заново (start); core_start — запуск перед инструментом, которому нужны руки
    на хосте (сопряжение шлюза: бот ещё не запускался и core не поднимал). core_stop зовут только пути смены кода. Новый
    `restart "$CORE_SERVICE"` где-то ещё — связанный жизненный цикл, который
    тесты выше по конкретным глаголам не увидят."""
    import re
    # install_unit: enable — и try-restart, если текст юнита сменился (перенастройка поменяла окружение
    # core); try-restart остановленный core не поднимает, а работающий core под ним код не меняет
    allowed = {"core_stop": ["stop"], "install_unit": ["enable", "try-restart"], "cmd_uninstall": ["disable"],
               "cmd_status": ["is-active"], "update_guard_rollback": ["is-active"], "core_back": ["start"],
               "core_start": ["start"],
               # возврат после перезагрузки посреди второй половины обновления — из ExecStartPre, как
               # сторож на старте: спрашивает, работает ли core, и останавливает его только через core_stop
               "update_post_return": ["is-active"],
               # возврат со снимком снимает гостевую зону до подмены кода — службой хоста, если она
               # работает (спрашивает is-active), иначе скриптом зоны; сам core не трогает
               "prev_zone_drop": ["is-active"],
               # восстановление после перехода на выпуск копии: блокировки бот накладывает через core,
               # а он остановлен вместе со сменой кода — поднимается перед наложением (если он в коде есть)
               "restore_blocks": ["start"]}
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
    # сервиса, а прежний код возвращается и под core
    assert callers == {"cmd_update", "update_guard_rollback", "cmd_update_revert", "cmd_restore",
                       "post_update_rescue", "cmd_rollback"}, callers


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
         ' "is-active awg-core") exit "${CORE_RC:-3}" ;; esac\nexit 0\n')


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


def test_update_stops_core_after_the_bot_and_before_the_code_moves(tmp_path):
    """Обновление: core — сразу после бота и до подмены кода (в момент стопа
    в каталоге ещё прежний код): процесс прежней версии против нового бота не
    примет привет."""
    from tests.unit.test_review_fixes_update_run import _Box
    box = _Box(tmp_path)
    _whose_systemctl(box.bin, box.inst)
    box.update("3.4.1", "new")
    log = box.log()
    bot, core = _at(log, "systemctl stop awg-bot ["), _at(log, f"systemctl stop {CORE} [")
    assert bot < core, f"core остановлен раньше бота — бот остался без core: {_sys(log)}"
    assert log[core].endswith("[old]"), f"core остановлен уже после подмены кода: {log[core]}"
    assert _at(log, "systemctl start awg-bot [new]") > core, _sys(log)
    assert len([c for c in log if c.startswith(f"systemctl stop {CORE} ")]) == 1, _sys(log)


def _guarded(tmp_path: Path):
    """Установка сразу после обновления (прежняя версия — без core в коде),
    systemctl с отметкой кода, ядро с набором core из двух адресов."""
    from tests.unit.test_update_guard import _Host
    host = _Host(tmp_path)
    host.post_update()
    _whose_systemctl(host.bin, host.inst)
    _legacy_kernel(host.bin, tmp_path / "kernel", blocked="elements = { 10.8.1.5, 10.8.1.7 }\n")
    (host.tmp / core_value("CORE_STATE_DIR").lstrip("/") / "desired").mkdir(parents=True)
    return host


def test_guard_rollback_stops_core_before_the_old_code_returns(tmp_path):
    """Сторож откатывает: стоп бота → стоп core (код ещё новый) → прежний код
    на месте → его блокировки правилами → таблица core снята → старт бота."""
    host = _guarded(tmp_path)
    host.guard()
    log = host.log()
    assert host.whose() == "old", "откат не вернул прежний код"
    bot, core = _at(log, "systemctl stop awg-bot ["), _at(log, f"systemctl stop {CORE} [")
    assert bot < core and log[core].endswith("[new]"), _sys(log)
    ins = [i for i, c in enumerate(log) if c.startswith("iptables -w 5 -I")]
    drop = _at(log, f"nft delete table {TABLE}")
    start = _at(log, "systemctl start awg-bot [old]")
    assert len(ins) == 2 and core < min(ins) and max(ins) < drop < start, log


def test_guard_rollback_before_start_with_a_running_core_stops_it_first(tmp_path):
    """nostart из ExecStartPre бота, когда core уже работает (бот перезапущен
    сам, сторож потерян): код сменится и под core — он останавливается на
    новом коде до возврата прежнего, и только потом его таблица уходит в
    правила. В прежнем коде core нет — заново его не поднимают; бота не
    трогают (он запускается сам)."""
    host = _guarded(tmp_path)
    host.guard("--start", run_rc=1, core_rc=0)
    log = host.log()
    assert host.whose() == "old", "откат nostart не вернул прежний код"
    stop = _at(log, f"systemctl stop {CORE} [")
    assert log[stop].endswith("[new]"), _sys(log)
    assert stop < _at(log, f"nft delete table {TABLE}"), log
    assert not [c for c in _sys(log) if c.startswith("systemctl start") and CORE in c], _sys(log)
    assert not [c for c in _sys(log) if c.startswith(("systemctl stop awg-bot ", "systemctl start awg-bot "))], \
        _sys(log)


def test_guard_rollback_before_start_brings_core_back_where_the_old_code_has_it(tmp_path):
    """То же, но в прежнем коде core есть: после отката он поднимается заново,
    не дожидаясь (`--no-block` — из запуска бота ждать нельзя), уже на прежнем
    коде; его состояние в ядре не трогается."""
    host = _guarded(tmp_path)
    mark = host.inst / ".prev-code" / core_value("CORE_MARK")
    mark.write_text("# core\n", encoding="utf-8")
    host.guard("--start", run_rc=1, core_rc=0)
    log = host.log()
    assert host.whose() == "old", "откат nostart не вернул прежний код"
    stop = _at(log, f"systemctl stop {CORE} [")
    start = _at(log, f"systemctl start --no-block {CORE} [")
    assert stop < start and log[stop].endswith("[new]") and log[start].endswith("[old]"), _sys(log)
    assert not [c for c in log if c.startswith(("nft delete table", "iptables "))], log


def test_guard_rollback_from_exec_start_pre_does_not_stop_core(tmp_path):
    """nostart — откат из ExecStartPre юнита (сторож потерян перезагрузкой и
    не взводится), core ещё не работает (откат идёт из его же запуска либо до
    него): systemctl из запуска ждал бы сам себя — ни бот, ни core не
    останавливаются и не запускаются, прежний код всё равно на месте."""
    host = _guarded(tmp_path)
    host.guard("--start", run_rc=1)
    log = host.log()
    assert host.whose() == "old", "откат nostart не вернул прежний код"
    touched = [c for c in _sys(log) if CORE in c and not c.startswith("systemctl is-active")]
    assert touched == [], f"nostart тронул core: {_sys(log)}"
    assert not [c for c in _sys(log) if c.startswith(("systemctl stop awg-bot ", "systemctl start awg-bot "))], \
        _sys(log)


def test_fleet_revert_stops_core_before_the_code_returns(tmp_path):
    """Откат набора: стоп бота → стоп core (код ещё шага набора) → прежний код."""
    from tests.unit.test_review_fixes_update_run import _Box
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
    bot, core = _at(log, "systemctl stop awg-bot ["), _at(log, f"systemctl stop {CORE} [")
    assert bot < core and log[core].endswith("[mid]"), _sys(log)
    assert _at(log, "systemctl start awg-bot [old]") > core, _sys(log)


def test_restore_with_a_release_switch_stops_core_after_the_bot_and_before_the_swap(tmp_path):
    """Восстановление с переходом на выпуск копии: код меняется и под core —
    стоп после бота, до смены кода (скрипт выпуска ещё не запущен)."""
    from tests.unit.test_restore_release_shell import Release
    from tests.unit.test_restore_safety import Host
    sc = flat()
    h = Host(tmp_path)
    rel = Release(sc, h)
    r = rel.run(sc)
    assert r.returncode == 0, r.stderr
    c = h.calls()
    bot, core = c.index("systemctl stop awg-bot"), c.index(f"systemctl stop {CORE}")
    assert bot < core < c.index("new-script __restore_after_update"), c
    assert c.count(f"systemctl stop {CORE}") == 1, c


def test_restore_refused_before_the_stop_does_not_touch_core(tmp_path):
    from tests.unit.test_restore_release_shell import Release
    from tests.unit.test_restore_safety import Host
    sc = flat()
    h = Host(tmp_path)
    rel = Release(sc, h)
    r = rel.run(sc, refuse="архив выпуска не совпал с бэкапом — переходить на него не буду")
    assert r.returncode != 0
    assert [x for x in h.calls() if CORE in x] == [], h.calls()


def test_plain_restore_without_a_release_switch_does_not_stop_core(tmp_path):
    """Восстановление в той же версии код не меняет — core работает дальше."""
    from tests.unit.test_restore_safety import Host, run
    sc = flat()
    h = Host(tmp_path)
    r = run(sc, h, "--yes", str(h.src))
    assert r.returncode == 0, r.stderr
    assert "systemctl stop awg-bot" in h.calls()
    assert [x for x in h.calls() if CORE in x] == [], f"восстановление без смены кода тронуло core: {h.calls()}"


# ── core_state_to_legacy ─────────────────────────────────────────────────────

class _Legacy:
    """Настоящая core_state_to_legacy под set -euo pipefail; nft и iptables —
    заглушки в PATH (или их нет вовсе)."""

    def __init__(self, tmp: Path, script: str, *, nft: bool = True, **kernel):
        self.tmp = tmp
        self.bin = tmp / "bin"; self.bin.mkdir()
        self.calls = tmp / "calls"; self.calls.write_text("", encoding="utf-8")
        self.kernel = tmp / "kernel"
        _legacy_kernel(self.bin, self.kernel, **kernel)
        if not nft:
            (self.bin / "nft").unlink()
        self.state = tmp / core_value("CORE_STATE_DIR").lstrip("/")
        (self.state / "desired").mkdir(parents=True)
        (self.state / "desired" / "fw.drop.json").write_text("{}", encoding="utf-8")
        (self.state / "other").write_text("keep", encoding="utf-8")
        (self.state / "route-learned.json").write_text('{"at": 1, "sets": {}}', encoding="utf-8")
        prog = "\n".join(["set -euo pipefail", core_globals(tmp),
                          'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }',
                          _func(script, "uplink_txn_to_legacy"),
                          _func(script, "core_state_to_legacy"), "core_state_to_legacy", 'echo "rc=$?"'])
        self.r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                                env={"PATH": f"{self.bin}:/usr/bin:/bin", "CALLS": str(self.calls)})

    def log(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()

    def rules(self) -> list[str]:
        return (self.kernel / "rules").read_text(encoding="utf-8").split()

    def table(self) -> bool:
        return (self.kernel / "table").exists()

    def route(self) -> bool:
        return (self.kernel / "route").exists()


def test_set_addresses_become_rules_and_only_then_the_table_goes(tmp_path, script):
    """Каждый адрес набора — правилом в начало FORWARD, и только потом таблица
    снимается: окна без блокировок нет. Каталог принятого состояния core —
    прочь, остальное в каталоге core не трогается."""
    h = _Legacy(tmp_path, script, blocked="elements = { 10.8.1.5, 10.8.1.7 }\n")
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    log = h.log()
    ins = [i for i, c in enumerate(log) if c.startswith("iptables -w 5 -I FORWARD 1 -s ")]
    assert [log[i] for i in ins] == ["iptables -w 5 -I FORWARD 1 -s 10.8.1.5/32 -j DROP",
                                     "iptables -w 5 -I FORWARD 1 -s 10.8.1.7/32 -j DROP"], log
    assert max(ins) < log.index(f"nft delete table {TABLE}"), f"таблица снята раньше правил: {log}"
    assert sorted(h.rules()) == ["10.8.1.5", "10.8.1.7"] and not h.table()
    assert not (h.state / "desired").exists(), "принятое состояние core осталось"
    # каталог состояния уходит целиком, как при uninstall, — и только он
    assert not h.state.exists() and h.state.parent.is_dir(), "каталог состояния core остался или снято больше него"


def test_an_address_whose_rule_already_stands_is_not_inserted_twice(tmp_path, script):
    """`-C` ответил 0 — правило уже стоит (прежняя версия или руками): второй
    дубль не ставится — её разблокировка сняла бы один и оставила адрес закрытым."""
    h = _Legacy(tmp_path, script, blocked="elements = { 10.8.1.5, 10.8.1.7 }\n", present=("10.8.1.5",))
    assert h.r.returncode == 0, h.r.stderr
    ins = [c for c in h.log() if " -I " in c]
    assert ins == ["iptables -w 5 -I FORWARD 1 -s 10.8.1.7/32 -j DROP"], h.log()
    assert sorted(h.rules()) == ["10.8.1.5", "10.8.1.7"], h.rules()


@pytest.mark.parametrize("nft, table", [(True, False), (False, False)], ids=["no-table", "no-nft"])
def test_without_the_table_or_nft_iptables_is_not_called_and_desired_still_goes(tmp_path, script, nft, table):
    h = _Legacy(tmp_path, script, nft=nft, table=table)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert [c for c in h.log() if c.startswith("iptables")] == [], h.log()
    assert not [c for c in h.log() if c.startswith("nft delete")], h.log()
    assert not (h.state / "desired").exists(), "принятое состояние core осталось без таблицы"


def test_one_refused_insert_warns_with_the_address_and_the_rest_still_go(tmp_path, script):
    """Вставка одного адреса отказала — предупреждение с этим адресом, прочие
    вставлены, таблица снята (прежняя версия её не знает и не снимет никогда),
    функция не обрывает откат."""
    h = _Legacy(tmp_path, script, blocked="elements = { 10.8.1.5, 10.8.1.6, 10.8.1.7 }\n", refuse=("10.8.1.6",))
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert "10.8.1.6" in h.r.stderr and "WARN" in h.r.stderr, h.r.stderr
    assert "10.8.1.5" not in h.r.stderr and "10.8.1.7" not in h.r.stderr, h.r.stderr
    assert sorted(h.rules()) == ["10.8.1.5", "10.8.1.7"], h.rules()
    assert not h.table(), "таблица core осталась после частичного отказа"


def test_the_set_text_with_several_addresses_per_line_and_wrapping_is_read_whole(tmp_path, script):
    """`nft list set` выводит набор целиком таблицей, по нескольку адресов в
    строке с переносами: ни один адрес не теряется, повтор — один раз."""
    text = ("table inet awg_bot_drop {\n"
            "\tset blocked4 {\n"
            "\t\ttype ipv4_addr\n"
            "\t\telements = { 10.8.1.5, 10.8.1.17, 10.8.1.200,\n"
            "\t\t\t     10.8.2.3, 10.8.1.5,\n"
            "\t\t\t     192.168.77.1 }\n"
            "\t}\n"
            "}\n")
    h = _Legacy(tmp_path, script, blocked=text)
    assert h.r.returncode == 0, h.r.stderr
    assert sorted(h.rules()) == sorted(["10.8.1.5", "10.8.1.17", "10.8.1.200", "10.8.2.3", "192.168.77.1"]), \
        h.rules()
    assert len([c for c in h.log() if " -I " in c]) == 5, h.log()


def test_an_empty_set_only_takes_the_table_down(tmp_path, script):
    h = _Legacy(tmp_path, script, blocked="table inet awg_bot_drop {\n\tset blocked4 {\n\t\ttype ipv4_addr\n\t}\n}\n")
    assert h.r.returncode == 0, h.r.stderr
    assert [c for c in h.log() if c.startswith("iptables")] == [], h.log()
    assert not h.table()


ROUTE = core_value("CORE_ROUTE_TABLE")


def test_the_transit_table_goes_down_after_the_blocks_moved_to_rules(tmp_path, script):
    """Откат на версию без core: таблица VPN-транзита снята — прежняя версия её
    не знает и не снимет никогда, а оставшись, она метила бы трафик устройств, у
    которых транзит с тех пор выключили. Блокировки при этом идут прежним
    порядком: адреса правилами, затем таблица блокировок; снимок наученных
    адресов core — прочь вместе с принятым состоянием."""
    h = _Legacy(tmp_path, script, blocked="elements = { 10.8.1.5 }\n", route=True)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    log = h.log()
    assert not h.route(), f"таблица VPN-транзита осталась после отката: {log}"
    assert f"nft delete table {ROUTE}" in log, log
    ins = _at(log, "iptables -w 5 -I FORWARD 1 -s 10.8.1.5/32")
    assert ins < log.index(f"nft delete table {TABLE}") < log.index(f"nft delete table {ROUTE}"), \
        f"порядок блокировок сломан или транзит снят раньше них: {log}"
    assert sorted(h.rules()) == ["10.8.1.5"] and not h.table()
    assert not (h.state / "route-learned.json").exists(), "снимок наученных адресов core пережил откат"
    # каталог состояния уходит целиком, как при uninstall, — и только он
    assert not h.state.exists() and h.state.parent.is_dir(), "каталог состояния core остался или снято больше него"


def test_the_transit_table_goes_down_even_without_the_drop_table(tmp_path, script):
    """Блокировок у core не было (таблицы нет), а транзит стоит — он снимается
    сам по себе, iptables при этом не зовётся вовсе."""
    h = _Legacy(tmp_path, script, table=False, route=True)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert not h.route(), h.log()
    assert [c for c in h.log() if c.startswith("iptables")] == [], h.log()
    assert not [c for c in h.log() if c == f"nft delete table {TABLE}"], h.log()


@pytest.mark.parametrize("nft", [True, False], ids=["no-route-table", "no-nft"])
def test_without_the_transit_table_nothing_is_deleted_and_the_learned_file_still_goes(tmp_path, script, nft):
    """Таблицы транзита нет (или нет nft) — снимать нечего и откат не
    обрывается под `set -e`; снимок наученных адресов всё равно удаляется:
    к следующему обновлению он устарел бы и вернул в наборы чужие адреса."""
    h = _Legacy(tmp_path, script, nft=nft, table=False, route=False)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert not [c for c in h.log() if c.startswith("nft delete")], h.log()
    assert not (h.state / "route-learned.json").exists(), "снимок наученных адресов core остался"
    assert not (h.state / "desired").exists()


# ── откат на версию без core: перехват DNS ───────────────────────────────────
DNS_TABLE = core_value("CORE_DNS_TABLE")
SUBNET, RESOLVER, ADMIN = "10.8.1.0/24", "10.8.1.1", "10.255.53.53"


def _dns_table_text(subnet=SUBNET, to=RESOLVER, admin=ADMIN) -> str:
    """Таблица перехвата так, как её печатает `nft list table`."""
    lines = ["table inet awg_bot_dns {", "\tchain dns_intercept {",
             "\t\ttype nat hook prerouting priority dstnat; policy accept;"]
    if admin:
        lines.append(f"\t\tip saddr {subnet} ip daddr {admin} return")
    lines += [f"\t\tip saddr {subnet} meta l4proto {{ tcp, udp }} th dport 53 dnat ip to {to}:53", "\t}",
              "\tchain dot_reject {", "\t\ttype filter hook forward priority filter - 5; policy accept;",
              f"\t\tip saddr {subnet} tcp dport 853 reject with tcp reset", "\t}", "}"]
    return "\n".join(lines) + "\n"


class _DnsLegacy:
    """Настоящая core_state_to_legacy над ядром, где стоит (или нет) таблица
    перехвата DNS core. iptables — цепочки файлами `<таблица>.<цепочка>`:
    `-C` ищет правило, `-I [n]` вставляет на место n (по умолчанию первым),
    как настоящий; `refuse` — вставка отказывает."""

    def __init__(self, tmp: Path, script: str, *, table: str | None, present=(), refuse=False):
        self.bin = tmp / "bin"; self.bin.mkdir()
        self.calls = tmp / "calls"; self.calls.write_text("", encoding="utf-8")
        self.k = tmp / "kernel"; self.k.mkdir()
        if table is not None:
            (self.k / "dns.txt").write_text(table, encoding="utf-8")
        for t_ch, rule in present:
            with open(self.k / t_ch, "a", encoding="utf-8") as f:
                f.write(rule + "\n")
        _exe(self.bin / "nft",
             '#!/bin/sh\necho "nft $*" >> "$CALLS"\n'
             f'K="{self.k}"\n'
             '[ "$4" = awg_bot_dns ] || exit 1\n'
             'case "$1 $2" in\n'
             '  "list table") [ -f "$K/dns.txt" ] && cat "$K/dns.txt" ;;\n'
             '  "delete table") [ -f "$K/dns.txt" ] && rm -f "$K/dns.txt" ;;\n'
             '  *) exit 1 ;;\nesac\n')
        _exe(self.bin / "iptables",
             '#!/bin/sh\necho "iptables $*" >> "$CALLS"\n'
             f'K="{self.k}"\n'
             '[ "$1" = -w ] && shift 2\n'
             't=filter; [ "$1" = -t ] && { t="$2"; shift 2; }\n'
             'op="$1"; ch="$2"; shift 2; R="$K/$t.$ch"; touch "$R"\n'
             'case "$op" in\n'
             '  -C) grep -qxF -- "$*" "$R"; exit $? ;;\n'
             + ('  -I) exit 1 ;;\n' if refuse else
                '  -I) n=1; case "$1" in [0-9]*) n="$1"; shift ;; esac\n'
                '      awk -v r="$*" -v n="$n" \'NR == n {print r; done = 1} {print} END {if (!done) print r}\' "$R" > "$R.t"\n'
                '      mv "$R.t" "$R"; exit 0 ;;\n')
             + 'esac\nexit 2\n')
        self.state = tmp / core_value("CORE_STATE_DIR").lstrip("/")
        (self.state / "desired").mkdir(parents=True)
        prog = "\n".join(["set -euo pipefail", core_globals(tmp),
                          'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }',
                          _func(script, "uplink_txn_to_legacy"),
                          _func(script, "core_state_to_legacy"), "core_state_to_legacy", 'echo "rc=$?"'])
        self.r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                                env={"PATH": f"{self.bin}:/usr/bin:/bin", "CALLS": str(self.calls)})

    def log(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()

    def chain(self, name: str) -> list[str]:
        f = self.k / name
        return [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln] if f.exists() else []

    def table(self) -> bool:
        return (self.k / "dns.txt").exists()


def _old_release_rules(addr=RESOLVER, admin=ADMIN):
    """Правила перехвата так, как их ставил и снимает выпуск без core."""
    from tests.unit.test_routing_host_setup import _legacy_rules
    rules = _legacy_rules(addr)
    nat = [r for r in rules["nat.PREROUTING"] if admin in r or "DNAT" in r]
    return nat, rules["filter.FORWARD"]


def test_rollback_to_a_version_without_core_brings_the_dns_interception_back_as_rules(tmp_path, script):
    """Откат на версию без core: перехват DNS пользователей возвращается
    правилами iptables в том виде, в каком их ставила та версия (её откат
    обвязки и смена адреса резолвера снимают их по совпадению), и только
    потом таблица core снимается — окна без перехвата нет. Иначе таблица
    осталась бы, а та версия её не знает: при смене адреса резолвера или
    откате обвязки запросы :53 уходили бы туда, где никто не слушает — DNS
    пропал бы у всех до перезагрузки."""
    h = _DnsLegacy(tmp_path, script, table=_dns_table_text())
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    nat, fwd = _old_release_rules()
    assert sorted(h.chain("nat.PREROUTING")) == sorted(nat), h.chain("nat.PREROUTING")
    assert h.chain("filter.FORWARD") == fwd, h.chain("filter.FORWARD")
    pre = h.chain("nat.PREROUTING")
    last_return = max(i for i, r in enumerate(pre) if r.endswith("-j RETURN"))
    first_dnat = min(i for i, r in enumerate(pre) if "-j DNAT" in r)
    assert last_return < first_dnat, f"исключение резолвера админа ниже перехвата: {pre}"
    assert not h.table(), "таблица перехвата core пережила откат"
    log = h.log()
    inserts = [i for i, c in enumerate(log) if " -I " in c]
    assert inserts and max(inserts) < log.index(f"nft delete table {DNS_TABLE}"), \
        f"таблица снята раньше, чем встали правила: {log}"
    assert "перехват DNS" in h.r.stdout, h.r.stdout


def test_rollback_without_the_admin_resolver_rule_puts_only_the_interception(tmp_path, script):
    h = _DnsLegacy(tmp_path, script, table=_dns_table_text(admin=None, to="10.255.53.1"))
    assert h.r.returncode == 0, h.r.stderr
    pre = h.chain("nat.PREROUTING")
    assert sorted(pre) == sorted(f"-s {SUBNET} -p {p} --dport 53 -j DNAT --to-destination 10.255.53.1:53"
                                 for p in ("udp", "tcp")), pre
    assert not h.table()


def test_rules_already_standing_are_not_inserted_twice(tmp_path, script):
    """Правила уже стоят (прежняя версия или руками) — дубля нет: её откат
    обвязки снимает по одному совпадению, и дубль держал бы перехват дальше."""
    nat, fwd = _old_release_rules()
    present = [("nat.PREROUTING", r) for r in nat] + [("filter.FORWARD", r) for r in fwd]
    h = _DnsLegacy(tmp_path, script, table=_dns_table_text(), present=present)
    assert h.r.returncode == 0, h.r.stderr
    assert sorted(h.chain("nat.PREROUTING")) == sorted(nat) and h.chain("filter.FORWARD") == fwd
    assert not [c for c in h.log() if " -I " in c], h.log()


def test_an_unparsed_dns_table_is_taken_down_with_a_warning_and_no_rules(tmp_path, script):
    """Текст таблицы не разобрался (другая версия nft печатает иначе) —
    правила не ставятся наугад, таблица всё равно снимается (прежняя версия
    её не знает), строка предупреждения; откат не обрывается."""
    h = _DnsLegacy(tmp_path, script, table="table inet awg_bot_dns {\n\tchain dns_intercept {\n\t}\n}\n")
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert [c for c in h.log() if c.startswith("iptables")] == [], h.log()
    assert not h.table() and "WARN" in h.r.stderr and "перехвата DNS" in h.r.stderr, h.r.stderr


def test_without_the_dns_table_nothing_is_put_or_deleted(tmp_path, script):
    h = _DnsLegacy(tmp_path, script, table=None)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert [c for c in h.log() if c.startswith("iptables")] == [], h.log()
    assert f"nft delete table {DNS_TABLE}" not in h.log()


def test_a_refused_interception_rule_warns_and_the_rollback_goes_on(tmp_path, script):
    """iptables отказал во вставке перехвата — предупреждение (проверить после
    отката), откат не обрывается под `set -e`."""
    h = _DnsLegacy(tmp_path, script, table=_dns_table_text(), refuse=True)
    assert h.r.returncode == 0 and "rc=0" in h.r.stdout, h.r.stderr
    assert "WARN" in h.r.stderr and "перехват DNS" in h.r.stderr, h.r.stderr


def _prev_code(tmp_path: Path, script: str, *, with_core: bool) -> list[str]:
    """Настоящая restore_prev_code: прежний код (с core или без) на место
    нового; core_state_to_legacy — журналом."""
    inst = tmp_path / "opt"; inst.mkdir(parents=True)
    (inst / "awgbot").mkdir(); (inst / "awg-bot.sh").write_text("new", encoding="utf-8")
    (inst / core_value("CORE_MARK")).parent.mkdir(parents=True)
    (inst / core_value("CORE_MARK")).write_text("# core\n", encoding="utf-8")
    prev = tmp_path / "prev"
    (prev / "awgbot").mkdir(parents=True)
    (prev / "awgbot" / "__main__.py").write_text("# old\n", encoding="utf-8")
    (prev / "awg-bot.sh").write_text("old", encoding="utf-8")
    if with_core:
        (prev / core_value("CORE_MARK")).parent.mkdir(parents=True)
        (prev / core_value("CORE_MARK")).write_text("# core\n", encoding="utf-8")
    log = tmp_path / "calls"
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"', core_globals(tmp_path),
                      'warn() { echo "WARN $*" >&2; }', "sbin_copies() { :; }",
                      "prev_units_restore() { :; }",      # юниты рядом с кодом — test_update_units_back.py
                      f'core_state_to_legacy() {{ echo "legacy $(cat "$INSTALL_DIR/awg-bot.sh")" >> "{log}"; }}',
                      _func(script, "restore_prev_code"), f'restore_prev_code "{prev}"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert (inst / "awg-bot.sh").read_text(encoding="utf-8") == "old"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_restore_prev_code_returns_core_state_only_to_a_version_without_core(tmp_path, script):
    """Вернулась версия без core — её состояние в прежний вид, уже на
    вернувшемся коде; вернулась версия с core — она сама примет то, что в
    ядре, и снимать таблицу нельзя."""
    assert _prev_code(tmp_path / "a", script, with_core=False) == ["legacy old"]
    assert _prev_code(tmp_path / "b", script, with_core=True) == []


# ── удаление ─────────────────────────────────────────────────────────────────

def test_uninstall_disables_core_and_removes_both_unit_files(tmp_path):
    """`awg-bot uninstall`: core снят с автозагрузки и остановлен, оба файла
    юнитов удалены — иначе core поднимался бы при загрузке над пустым каталогом."""
    from tests.unit.test_reserve_uninstall import CLI, _func as rfunc
    inst = tmp_path / "opt"; (inst / "install").mkdir(parents=True)
    (tmp_path / "install" / "lib").mkdir(parents=True)
    (tmp_path / "install" / "lib" / "update.sh").write_text("# DUMMY lib\n", encoding="utf-8")
    self_path = _exe(tmp_path / "awg-bot.sh", '#!/bin/bash\nrm -f "$0"\n')
    (tmp_path / "etc" / "conf").mkdir(parents=True)
    (tmp_path / "etc" / "conf" / "app.yaml").write_text('role: "client"\n', encoding="utf-8")
    bot_unit = tmp_path / "unit"; bot_unit.write_text("[Unit]\n", encoding="utf-8")
    log = tmp_path / "calls"
    globs = core_globals(tmp_path)
    core_unit = tmp_path / core_value("CORE_UNIT_PATH").lstrip("/")
    core_unit.write_text("[Unit]\n", encoding="utf-8")
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; ETC_DIR="{tmp_path / "etc"}"; SELF_PATH="{self_path}"; SELF_DIR="{tmp_path}"',
        f'SERVICE=awg-bot; UNIT_PATH="{bot_unit}"; SELF_LINK="{tmp_path / "link"}"', globs,
        "require_root() { :; }; confirm() { return 0; }; update_guard_disarm() { :; }",
        'warn() { :; }; ok() { :; }; log() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; }}',
        rfunc(CLI, "cmd_uninstall"), "cmd_uninstall"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert f"systemctl disable --now {CORE}" in calls, calls
    assert not bot_unit.exists() and not core_unit.exists(), "файл юнита пережил снятие"
    assert calls.index(f"systemctl disable --now {CORE}") < calls.index("systemctl daemon-reload"), calls


def test_uninstall_tail_takes_the_drop_table_and_the_core_state_down(tmp_path):
    """Хвост снятия: таблица блокировок core и его принятое состояние — без
    вопроса: список в следующей установке был бы чужим."""
    from tests.unit.test_reserve_uninstall import _Host, _post
    h = _Host(tmp_path)
    r = _post(h, zone=None)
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
    from tests.unit.test_reserve_uninstall import _Host, _wipe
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


# ── статус ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("unit", [True, False], ids=["core-unit", "no-core-unit"])
def test_status_names_core_only_where_its_unit_is(tmp_path, script, unit):
    """`awg-bot status`: строка о core — с его состоянием и командой журнала,
    когда юнит есть; на установке без core строки нет (а не «inactive»,
    сбивающее с толку)."""
    globs = core_globals(tmp_path)
    core_unit = tmp_path / core_value("CORE_UNIT_PATH").lstrip("/")
    if unit:
        core_unit.write_text("[Unit]\n", encoding="utf-8")
    prog = "\n".join([
        "set -euo pipefail", "SERVICE=awg-bot; INSTALL_DIR=/opt/awg-bot; CONF_DIR=/c; ENV_FILE=/e; DATA_DIR=/d",
        globs, 'warn() { echo "WARN $*" >&2; }',
        'systemctl() { case "$1" in is-active) [ "$2" = "awg-core" ] && { echo active; return 0; }; return 3 ;; '
        'status) echo "awg-bot.service - bot" ;; esac; }',
        _func(script, "cmd_status"), "cmd_status"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    core = [ln for ln in r.stdout.splitlines() if ln.startswith("core:")]
    if unit:
        assert core == [f"core: active — journalctl -u {CORE} -e -o short-iso"], r.stdout
    else:
        assert core == [], r.stdout
