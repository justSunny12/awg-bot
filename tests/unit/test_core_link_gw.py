"""core: группа `link` (`core/link/`) — скрипт обвязки шлюза `routing-gw-setup.sh`
под core: конфиг линка (`--link-apply`), транзакция аплинка (`--uplink`, затем
`--uplink-commit`/`--uplink-revert` под одним замком), сопряжение (`--join`,
затем `--apply` с `JOIN_FINISH=1`); замок обвязки `ApplyLock`
(`core/os/applylock.py`) и правка строк юнита обвязки под ним
(`core/unit/ops.py`); провод и фасад агента `infra/gwguard/script.py`.

Хост — подставной (`FakeHost`): юнит обвязки — файл в его памяти, скрипт —
его ответ (`on_setup` читает временный файл core в момент прогона); замок —
настоящий flock на файле во временном каталоге теста, «чужой прогон
обвязки» — flock того же файла, взятый тестом.

Цена ошибки:
- ключ вне белого списка (`PostUp`, `DNS`) дошёл до скрипта — awg-quick
  исполнит его от root;
- окружение скрипта не из строк юнита — второй рубеж сверяет конфиг не с
  тем, с чем стартует обвязка, а чужой ключ окружения (`PATH`, `LD_PRELOAD`)
  меняет поведение скрипта от root;
- временный файл с приватным ключом читаем не только root или остаётся после
  прогона;
- замок обвязки отпущен между ключами признания и `--uplink` — прогон юнита
  на загрузке записывает юнит поверх со старыми ключами, линк опускается как
  у чужого; не отпущен после итога — следующий прогон обвязки ждёт четверть
  часа; занятый замок не назван `busy` — агент принимает «занято» за отказ и
  не повторяет;
- гостевой экземпляр дошёл до core — правит обвязку самого хоста.
"""
from __future__ import annotations

import fcntl
import logging
import os
import re
import time

import pytest

from awgbot.common import config, timeouts, wgconf
from awgbot.core.link import api as link_api
from awgbot.core.link import gw as G
from awgbot.core.link.gw import GwLink, render
from awgbot.core.link.model import CONF_LINES, Conf, ConfLine, EnvLine, Script
from awgbot.core.os import applylock
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.job import api as job_api
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.unit import ops as U
from awgbot.core.unit.model import GW_UNIT, UnitEnvLine
from awgbot.core.unit.ops import Units
from awgbot.infra import coreclient, gwguard
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, File, core_over
from tests.unit._gw_unit_common import SETUP, UNIT_TEXT, gw_lock, on_setup
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

UNIT_PATH = f"{U.UNIT_DIR}/{GW_UNIT}"
KEY_A = "A" * 43 + "="                          # ключ признания по форме (base64 32 байт)
KEY_B = "b+/" + "9" * 40 + "="
HOST_TIMEOUT = ApiError("failed", {"cmd": "routing-gw-setup.sh", "why": "timeout", "tail": ""})   # как у LinuxHost
UPLINK = ("[Interface]\nPrivateKey = DUMMY-UPLINK-PRIVATE-KEY=\nAddress = 10.8.1.5/32\nTable = off\nJc = 4\n\n"
          "[Peer]\nPublicKey = DUMMY-SRV-PUBLIC-KEY=\nPresharedKey = DUMMY-UPLINK-PSK=\n"
          "Endpoint = vps.example.org:43125\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n")


# ── обвязка теста ────────────────────────────────────────────────────────────

def _conf(text: str, kind: str = "link") -> Conf:
    """Конфиг параметрами, как его отдаёт агент: секции по порядку, номер — среди одноимённых."""
    parsed = wgconf.parse(text)
    lines, counts = [], {}
    for section, items in parsed.sections:
        idx = counts.get(section, 0)
        counts[section] = idx + 1
        lines += [ConfLine(section, idx, k, v) for k, v in items]
    return Conf(kind, tuple(lines), parsed.stamp)   # type: ignore[arg-type]


def _taken(path) -> bool:
    """Занят ли flock файла — проба из теста, как её сделал бы скрипт с `-n`."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def _hold(path) -> int:
    """Чужой прогон обвязки держит замок (вернуть — os.close)."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


class _Clock:
    """Часы замка: `sleep` двигает их, а не ждёт; `slept` — сколько «ждали»."""

    def __init__(self, monkeypatch):
        self.t = 1000.0
        self.slept = 0.0
        monkeypatch.setattr(applylock.time, "sleep", self._sleep)

    def __call__(self) -> float:
        return self.t

    def _sleep(self, s):
        self.t += s
        self.slept += s


class _Gw:
    """Шлюз для core: юнит обвязки на хосте, замок во временном каталоге,
    скрипт обвязки — `answer(run) -> (код, вывод)` (по умолчанию «удался»).
    `runs` — прогоны скрипта (`SetupRun`), `modes` — права временного файла
    в момент прогона, `held` — занят ли замок в момент прогона."""

    def __init__(self, tmp_path, monkeypatch=None, *, unit: str | None = UNIT_TEXT, scripts: str | None = SCRIPTS,
                 clock=None):
        self.host = FakeHost(scripts=(SCRIPTS,))
        if unit is not None:
            self.host.files[UNIT_PATH] = File(unit.encode("utf-8"), 0o600)
        self.lock_path = tmp_path / "awg-gw-apply.lock"
        self.lock = ApplyLock(str(self.lock_path), clock=clock) if clock else ApplyLock(str(self.lock_path))
        self.units = Units(self.host, lock=self.lock)
        self.state = tmp_path / "core"
        self.jobs = Jobs()
        self.gw = GwLink(self.host, self.units, self.lock, scripts=scripts, state=self.state, jobs=self.jobs)
        self.runs, self.modes, self.held = [], [], []
        self.answer = lambda run: (0, "")
        on_setup(self.host, self._script)

    def _script(self, run):
        self.runs.append(run)
        f = self.host.files.get(run.path)
        self.modes.append(f.mode if f else None)
        self.held.append(_taken(self.lock_path))
        return self.answer(run)

    def unit_lines(self) -> dict[str, str]:
        return {ln.key: ln.value for ln in U.env_lines(self.host.files[UNIT_PATH].data.decode("utf-8"))}

    def leftovers(self) -> list[str]:
        """Временные файлы конфигов, что остались в каталоге core."""
        return [p for p in self.host.files if p.startswith(f"{self.state}/link/")]

    def tmp_path_of(self, kind: str) -> str:
        """Временный файл вида `kind` последнего прогона — из журнала записей хоста;
        имя — на вызов: `<вид>-<pid>-<номер>.conf` в каталоге core."""
        paths = [e.path for e in self.host.events if e.kind == "write" and e.path.startswith(f"{self.state}/link/{kind}-")]
        assert paths, f"временного файла вида {kind} не было"
        assert re.fullmatch(rf"{re.escape(str(self.state))}/link/{kind}-{os.getpid()}-\d+\.conf", paths[-1]), paths[-1]
        return paths[-1]

    def job(self, started) -> "object":
        """Итог задания core (сопряжение — заданием): ждём не дольше 5 с."""
        got = self.jobs.wait(started.job, 5)
        assert got.done, f"задание {started.job} не закончилось за 5 с"
        return got


# ── render: конфиг по строкам и белому списку ────────────────────────────────

def test_lines_in_any_order_render_to_the_canonical_text_with_the_stamp():
    """Агент отдаёт строки; core собирает текст сам: [Interface] перед [Peer],
    ключи — в порядке белого списка, штамп контракта первой строкой. Тот же
    конфиг в другом порядке строк — тот же текст: иначе скрипт видел бы
    «новый» конфиг и перезапускал линк на каждой доставке."""
    conf = _conf(LINK)
    shuffled = Conf("link", tuple(reversed(conf.lines)), "1")
    want = wgconf.render(wgconf.parse(LINK), "link", stamp="1")
    assert want == LINK, "образец LINK не канонический — тест сверял бы не то"
    assert render(conf) == want
    assert render(shuffled) == want, "порядок строк параметров изменил текст конфига"
    assert render(Conf("link", conf.lines, "")).startswith("[Interface]\n"), "штамп без номера контракта"


@pytest.mark.parametrize("stamp", ["1\nPostUp = id", "1 2", "v1", "１"])
def test_a_stamp_that_is_not_a_number_is_invalid(stamp):
    """Штамп ложится в текст первой строкой как есть: перевод строки в нём дал
    бы конфигу строку мимо белого списка. Только номер контракта."""
    with pytest.raises(ApiError) as ei:
        render(Conf("link", _conf(LINK).lines, stamp))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "shape"), ei.value


def test_two_peers_are_refused_by_the_allow_list():
    """Конфиг интерфейса шлюза — ровно один [Peer]: второй пир по номеру
    секции — отказ белого списка (второй пир с AllowedIPs увёл бы трафик
    мимо сервера AWG)."""
    lines = _conf(LINK).lines + (ConfLine("Peer", 1, "PublicKey", "DUMMY-OTHER-PUBLIC-KEY="),
                                 ConfLine("Peer", 1, "AllowedIPs", "10.8.1.0/24"))
    with pytest.raises(ApiError) as ei:
        render(Conf("link", lines, "1"))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "conf", "why": "whitelist"}), ei.value


def test_lines_of_one_section_number_are_one_section():
    """Строки с одним номером секции — одна секция, а не две: повтор ключа в
    ней — отказ, а не тихая замена значения."""
    conf = _conf(LINK)
    with pytest.raises(ApiError, match="invalid") as ei:
        render(Conf("link", conf.lines + (ConfLine("Peer", 0, "Endpoint", "evil.example.org:1"),), "1"))
    assert ei.value.data["why"] == "whitelist"


@pytest.mark.parametrize("section", ["Foo", "interface"])
def test_a_section_that_is_not_interface_or_peer_is_refused_in_words(section):
    """Секция, которой нет в белом списке, — тот же отказ `invalid`, а не
    внутренняя ошибка core: агент показывает причину, а не «core упал»."""
    lines = _conf(LINK).lines + (ConfLine(section, 0, "Address", "10.0.0.1/32"),)
    with pytest.raises(ApiError) as ei:
        render(Conf("link", lines, "1"))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "whitelist"), ei.value


def test_an_uplink_without_table_off_is_left_to_the_script():
    """Белый список аплинка значение Table не проверяет (Table = off
    проверяют агент и скрипт отдельно): core собирает такой конфиг, а
    отвергает его второй рубеж — скрипт; core не выдумывает третьего правила."""
    text = render(_conf(UPLINK.replace("Table = off\n", ""), "uplink"))
    assert "Table" not in text and text.startswith("[Interface]\nPrivateKey = "), text
    assert render(_conf(UPLINK, "uplink")) == wgconf.render(wgconf.parse(UPLINK), "uplink")


def test_a_key_outside_the_allow_list_is_refused_before_any_file_or_run(tmp_path, caplog):
    """PostUp в конфиге линка — отказ до файла и до скрипта; в ответе только
    слово, причина — в журнале core (значение ключа наружу не уходит)."""
    g = _Gw(tmp_path)
    bad = LINK.replace("Jc = 4\n", "Jc = 4\nPostUp = /bin/sh -c id\n")
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            g.gw.link_apply(_conf(bad), (), ())
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "conf", "why": "whitelist"}), ei.value
    assert g.host.events == [] and g.runs == [], "конфиг вне белого списка дошёл до диска или скрипта"
    assert any("PostUp" in r.getMessage() for r in caplog.records), "причина отказа не записана в журнал"
    assert "/bin/sh" not in str(ei.value.data)


# ── link_apply ───────────────────────────────────────────────────────────────

def test_link_apply_runs_the_script_with_the_core_file_and_the_unit_environment(tmp_path):
    """`--link-apply <временный файл core>` со сроком 90 с; окружение — строки
    юнита обвязки (пустые не передаются: скрипт возьмёт своё умолчание),
    `HOST_CONF_DIR` по умолчанию и `IFACE_NETS` — подсети интерфейсов, что
    сверял агент; ничего сверх названного (ни строки прогона юнита, ни
    окружения процесса core)."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "── Конфиг линка\nlink: syncconf\n")
    got = g.gw.link_apply(_conf(LINK), ("192.168.68.0/24", "10.0.5.0/24"), ())
    assert got == Script(True, "syncconf", "── Конфиг линка\nlink: syncconf"), got
    (run,) = g.runs
    assert run.argv == [SETUP, "--link-apply", g.tmp_path_of("link")], run.argv
    assert run.text == LINK, "скрипту подан не тот текст"
    ev = [e for e in g.host.events if e.kind == "run"][0]
    assert ev.timeout == G.LINK_S == timeouts.LOCAL_SCRIPT * 3 / 4 == 90.0
    assert run.env == {"CLIENT_SUBNET": "10.8.1.0/24", "LINK_IF": "awglink", "ADMIN_IPS": "10.8.1.2",
                       "GATEWAY_PUBKEY": "AAAAPUBKEY=", "LAN_MODE": "1", "LAN_SUBNETS": "192.168.68.0/24",
                       "RESOLVER": "10.9.1.1", "LINK_CHANNEL_PORT": "8787",
                       "HOST_CONF_DIR": "/etc/amnezia/amneziawg",
                       "IFACE_NETS": "192.168.68.0/24 10.0.5.0/24", "AWG_GW_LOCK_HELD": "1"}, run.env


def test_without_the_unit_the_environment_is_the_defaults_only(tmp_path):
    """Юнита ещё нет (сопряжение): имя интерфейса линка и каталог конфигов —
    умолчания core, подсетей интерфейсов нет — пустая строка, а не отказ."""
    g = _Gw(tmp_path, unit=None)
    g.gw.link_apply(_conf(LINK), (), ())
    assert g.runs[0].env == {"LINK_IF": "awglink", "HOST_CONF_DIR": "/etc/amnezia/amneziawg", "IFACE_NETS": "",
                             "AWG_GW_LOCK_HELD": "1"}, g.runs[0].env


def test_extra_lines_go_over_the_unit_lines(tmp_path):
    """`extra` — сверх строк юнита: при сопряжении подсеть пользователей и
    соседи — из конфига линка, вид проверки — join."""
    g = _Gw(tmp_path)
    g.gw.link_apply(_conf(LINK), (), (EnvLine("CLIENT_SUBNET", "10.241.0.0/24"),
                                      EnvLine("PEER_LAN_NETS", "192.168.70.0/24 192.168.71.0/24"),
                                      EnvLine("LINK_CHECK_KIND", "join")))
    env = g.runs[0].env
    assert (env["CLIENT_SUBNET"], env["PEER_LAN_NETS"], env["LINK_CHECK_KIND"]) == (
        "10.241.0.0/24", "192.168.70.0/24 192.168.71.0/24", "join"), env
    assert env["ADMIN_IPS"] == "10.8.1.2", "строки юнита пропали из-за добавок"


@pytest.mark.parametrize("line, why", [
    (EnvLine("PATH", "/tmp/evil"), "unknown"),
    (EnvLine("LD_PRELOAD", "/tmp/x.so"), "unknown"),
    (EnvLine("AWG_GW_LOCK_HELD", "1"), "unknown"),
    (EnvLine("CLIENT_SUBNET", "10.8.1.0/24; reboot"), "shape"),
    (EnvLine("PEER_LAN_NETS", "$(id)"), "shape"),
    (EnvLine("RESOLVER", "10.9.1.1\nExecStart=/bin/sh"), "shape"),
    (EnvLine("LAN_SUBNETS", "1" * 1025), "shape"),
], ids=["path", "ld-preload", "lock-held", "semicolon", "subst", "newline", "too-long"])
def test_a_foreign_key_or_a_bad_value_in_extra_is_refused_before_the_script(tmp_path, line, why):
    """Добавка к окружению — только ключи обвязки и значения без кавычек,
    подстановок и переводов строк: скрипт исполняется от root. Отказ — до
    файла и до прогона; `AWG_GW_LOCK_HELD` агенту не дан: замок держит core."""
    g = _Gw(tmp_path)
    with pytest.raises(ApiError) as ei:
        g.gw.link_apply(_conf(LINK), (), (line,))
    assert (ei.value.name, ei.value.data["why"]) == ("invalid", why), ei.value
    assert g.runs == [] and g.leftovers() == []


def test_the_temporary_file_is_root_only_and_gone_after_the_run(tmp_path):
    """В конфиге линка — приватный ключ и PSK: файл 0600 в каталоге 0700, и
    после прогона его нет. Порядок: каталог, файл, прогон, удаление."""
    g = _Gw(tmp_path)
    g.gw.link_apply(_conf(LINK), (), ())
    path = g.tmp_path_of("link")
    assert g.modes == [0o600], g.modes
    assert [(e.kind, e.path or e.argv[1]) for e in g.host.events] == [
        ("mkdir", f"{g.state}/link"), ("write", path), ("run", "--link-apply"), ("remove", path)]
    assert [e.mode for e in g.host.events if e.kind == "mkdir"] == [0o700]
    assert g.leftovers() == [], "временный файл с ключом линка остался"


@pytest.mark.parametrize("answer", [lambda run: (1, "ОШИБКА: не прошёл проверку\n"), HOST_TIMEOUT],
                         ids=["refused", "timeout"])
def test_the_temporary_file_is_gone_after_a_failed_run_too(tmp_path, answer):
    g = _Gw(tmp_path)
    if isinstance(answer, BaseException):
        g.host.on((SETUP,), answer)
    else:
        g.answer = answer
    assert g.gw.link_apply(_conf(LINK), (), ()).ok is False
    assert g.leftovers() == [], "после отказа скрипта файл с ключом линка остался"


def test_the_outcome_is_the_last_link_line_and_a_nonzero_code_is_not_a_failure_of_core(tmp_path):
    """Скрипт отказал (код 1) — это не отказ операции, а `ok=False` с выводом:
    решает агент. Итог — последняя строка `link: …`; строк нет — пусто."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "link: unchanged\nчто-то ещё\nlink: restarted\nхвост\n")
    assert g.gw.link_apply(_conf(LINK), (), ()).how == "restarted"
    g.answer = lambda run: (1, "  ОШИБКА: конфиг линка не прошёл проверку — не установлен\n")
    got = g.gw.link_apply(_conf(LINK), (), ())
    assert got == Script(False, "", "ОШИБКА: конфиг линка не прошёл проверку — не установлен"), got


def test_a_long_output_is_cut_to_its_tail(tmp_path):
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "x. " * 1667 + "\nlink: syncconf\n")   # не похоже на ключ: вывод чистят от ключей
    got = g.gw.link_apply(_conf(LINK), (), ())
    assert len(got.out) == 4000 and got.out.endswith("link: syncconf") and got.how == "syncconf"


def test_a_script_over_its_ceiling_is_named_in_words(tmp_path):
    """Срок прогона хоста (90 с) — не исключение, а итог с понятной причиной."""
    g = _Gw(tmp_path)
    g.host.on((SETUP,), HOST_TIMEOUT)
    assert g.gw.link_apply(_conf(LINK), (), ()) == Script(False, "timeout", "скрипт routing-gw-setup.sh не отработал за 90 с")


def test_another_host_refusal_is_not_hidden(tmp_path):
    g = _Gw(tmp_path)
    g.host.on((SETUP,), ApiError("unavailable", {"cmd": "routing-gw-setup.sh"}))
    with pytest.raises(ApiError, match="unavailable"):
        g.gw.link_apply(_conf(LINK), (), ())
    assert g.leftovers() == []


def test_without_the_scripts_directory_everything_is_unavailable_and_nothing_is_left(tmp_path):
    """Core без каталога скриптов поставки — `unavailable {why: scripts}`;
    временный файл конфига не остаётся, замок не остаётся взятым."""
    g = _Gw(tmp_path, scripts=None)
    calls = [lambda: g.gw.link_apply(_conf(LINK), (), ()),
             lambda: g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0),
             lambda: g.gw.uplink_end("awg0", True),
             lambda: g.gw.join(_conf(LINK), 8787),
             lambda: g.gw.join_finish(8787, ())]
    for call in calls:
        with pytest.raises(ApiError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value
    assert g.leftovers() == [] and not _taken(g.lock_path) and not g.lock.held


# ── транзакция аплинка ───────────────────────────────────────────────────────

def test_begin_writes_the_keys_before_the_uplink_and_holds_the_lock(tmp_path):
    """Начало транзакции: ключи признания в юнит, потом `--uplink` с
    `UPLINK_IF` и `AWG_GW_LOCK_HELD=1` (скрипт не ждёт сам себя); окружение
    прогона — уже с новыми ключами. Замок остаётся у core до итога: проба
    flock из теста его видит занятым."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "uplink: installed\n")
    got = g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0",
                            (UnitEnvLine("GATEWAY_PUBKEY", KEY_A), UnitEnvLine("GATEWAY_PREV_PUBKEY", KEY_B)), 0)
    assert got == Script(True, "installed", "uplink: installed"), got
    steps = [(e.kind, e.path or " ".join(e.argv[:2])) for e in g.host.events]
    assert steps.index(("write", UNIT_PATH)) < steps.index(("run", f"{SETUP} --uplink")), steps
    (run,) = g.runs
    assert run.argv == [SETUP, "--uplink", g.tmp_path_of("uplink")] and run.text == render(_conf(UPLINK, "uplink"))
    assert run.env["UPLINK_IF"] == "awg0" and run.env["AWG_GW_LOCK_HELD"] == "1", run.env
    assert (run.env["GATEWAY_PUBKEY"], run.env["GATEWAY_PREV_PUBKEY"]) == (KEY_A, KEY_B), "скрипт видел старые ключи"
    assert g.held == [True], "скрипт звали без замка обвязки"
    assert _taken(g.lock_path) and g.lock.held, "замок отпущен между началом и итогом транзакции"
    assert g.unit_lines()["GATEWAY_PUBKEY"] == KEY_A and g.leftovers() == []


def test_begin_without_keys_does_not_touch_the_unit(tmp_path):
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
    assert [e for e in g.host.events if e.path == UNIT_PATH] == [] and len(g.runs) == 1
    g.gw.uplink_end("awg0", True)


@pytest.mark.parametrize("commit, mode", [(True, "--uplink-commit"), (False, "--uplink-revert")])
@pytest.mark.parametrize("answer", [lambda run: (0, "uplink: reverted\n"), lambda run: (1, "ОШИБКА: не поднялся\n"),
                                    HOST_TIMEOUT], ids=["ok", "refused", "timeout"])
def test_end_releases_the_lock_in_any_outcome(tmp_path, commit, mode, answer):
    """Итог — `--uplink-commit` или `--uplink-revert` под тем же замком; замок
    отпускается при любом исходе скрипта, в том числе отказе и сроке: иначе
    следующий прогон обвязки (юнит на загрузке, документ) ждал бы его до
    предельного срока."""
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
    if isinstance(answer, BaseException):
        g.host.on((SETUP, mode), answer)
    else:
        g.answer = answer
    g.gw.uplink_end("awg0", commit)
    runs = [e for e in g.host.events if e.kind == "run"]
    assert [e.argv[1:] for e in runs] == [("--uplink", g.tmp_path_of("uplink")), (mode,)], [e.argv for e in runs]
    assert runs[-1].env["UPLINK_IF"] == "awg0" and runs[-1].env["AWG_GW_LOCK_HELD"] == "1", runs[-1].env
    if not isinstance(answer, BaseException):
        assert g.held[-1] is True, "итог шёл без замка обвязки"
    assert not _taken(g.lock_path) and not g.lock.held, "замок обвязки остался взятым после итога"


def test_a_begin_that_ran_over_its_ceiling_keeps_the_lock_until_the_end(tmp_path):
    """`--uplink` не уложился в срок: юнит аплинка, может быть, ещё работает —
    замок не отпускается сам, его отпускает итог, который агент зовёт всегда."""
    g = _Gw(tmp_path)
    g.host.on((SETUP, "--uplink"), HOST_TIMEOUT)
    got = g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
    assert got == Script(False, "timeout", "скрипт routing-gw-setup.sh не отработал за 90 с")
    assert _taken(g.lock_path)
    g.gw.uplink_end("awg0", False)
    assert not _taken(g.lock_path)


def test_a_second_begin_while_one_runs_is_busy_ours_and_touches_nothing(tmp_path):
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
    before = list(g.host.events)
    with pytest.raises(ApiError) as ei:
        g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 300)
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "ours"}), ei.value
    assert g.host.events == before, "второе начало транзакции что-то записало или запустило"
    assert _taken(g.lock_path), "отказ второго начала отпустил замок первого"


@pytest.mark.parametrize("wait", [0, 20])
def test_a_foreign_run_holding_the_lock_longer_than_wait_is_busy_script(tmp_path, monkeypatch, wait):
    """Замок держит прогон скрипта (юнит на загрузке): core ждёт `wait` секунд
    и отвечает `busy {why: script}` — юнит и аплинк не тронуты, замок не
    остаётся за core. `wait=0` — одна попытка: тик монитора не ждёт."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), wait)
    finally:
        os.close(fd)
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "script", "seconds": wait}), ei.value
    assert wait <= clock.slept < wait + 1.1, f"ждали {clock.slept} с при wait={wait}"
    assert g.host.events == [] and g.runs == [], "при занятой обвязке что-то записано или запущено"
    assert not g.lock.held and not _taken(g.lock_path)


def test_begin_waits_for_the_lock_no_longer_than_its_ceiling(tmp_path, monkeypatch):
    """Договор пускает `wait` до 300 с, но начало транзакции обязано уложиться в
    класс операции целиком: замка ждут не дольше `WAIT_MAX` (20 с), дальше
    `busy` — иначе ответ не успел бы уйти, агент счёл бы начало отказом по
    сроку, а core довёл бы его до конца с замком за собой."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 300)
    finally:
        os.close(fd)
    assert ei.value.name == "busy", ei.value
    assert G.WAIT_MAX <= clock.slept < G.WAIT_MAX + 1.1, f"ждали {clock.slept} с"
    assert G.WAIT_MAX + U.RELOAD_S + G.SCRIPT_MIN_S < G.BEGIN_S < timeouts.LOCAL_SCRIPT


def test_begin_gives_the_script_only_what_is_left_of_the_budget(tmp_path, monkeypatch):
    """Замок, перезагрузка юнита и скрипт делят один бюджет: долгий
    `daemon-reload` укорачивает срок скрипта; осталось меньше `SCRIPT_MIN_S` —
    скрипт не запускается, итог «срок вышел», замок отпущен (транзакции нет,
    итог агента пойдёт под коротким замком)."""
    now = [1000.0]
    monkeypatch.setattr(G.time, "monotonic", lambda: now[0])
    g = _Gw(tmp_path)

    def slow_reload(argv, stdin):
        now[0] += 60.0
        return Done(0, "", "")
    g.host.on(("systemctl", "daemon-reload"), slow_reload)
    got = g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0)
    assert got.ok, got
    ev = [e for e in g.host.events if e.kind == "run" and e.argv[0] == SETUP][-1]
    assert ev.timeout == pytest.approx(G.BEGIN_S - 60.0) and ev.timeout < G.UPLINK_S, ev.timeout
    g.gw.uplink_end("awg0", True)

    (tmp_path / "two").mkdir()
    g2 = _Gw(tmp_path / "two")
    g2.host.on(("systemctl", "daemon-reload"), lambda argv, stdin: (now.__setitem__(0, now[0] + G.BEGIN_S), Done(0, "", ""))[1])
    got = g2.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0)
    assert got == Script(False, "", "начало транзакции аплинка: срок вышел до запуска скрипта"), got
    assert g2.runs == [] and not g2.lock.held and not _taken(g2.lock_path)
    assert g2.gw.uplink_end("awg0", False).ok and not g2.lock.held


def test_a_foreign_run_that_ends_within_wait_lets_the_transaction_through(tmp_path, monkeypatch):
    """Чужой прогон отпустил замок раньше срока — транзакция идёт, а не `busy`."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    real = clock._sleep

    def sleep(s):
        real(s)
        if clock.slept >= 3:
            os.close(fd) if not getattr(sleep, "done", False) else None
            sleep.done = True
    monkeypatch.setattr(applylock.time, "sleep", sleep)
    got = g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 20)
    assert got.ok and g.held == [True] and 3 <= clock.slept < 20
    g.gw.uplink_end("awg0", True)


def test_the_conf_shape_is_checked_before_the_lock(tmp_path, monkeypatch):
    """Конфиг не по белому списку — `invalid` сразу, даже когда обвязку держит
    чужой прогон: замок не берётся, ничего не ждётся, юнит не тронут."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    bad = _conf(UPLINK.replace("Table = off\n", "Table = off\nDNS = 1.1.1.1\n"), "uplink")
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_begin(bad, "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 300)
    finally:
        os.close(fd)
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "whitelist"), ei.value
    assert clock.slept == 0 and g.host.events == [] and not g.lock.held


@pytest.mark.parametrize("unit, why", [(None, "absent"), (UNIT_TEXT, "shape")])
def test_a_refused_key_write_in_begin_releases_the_lock_and_runs_nothing(tmp_path, unit, why):
    """Ключи признания не записались (юнита нет; ключ не по форме) — `--uplink`
    не запускается, замок отпущен: транзакция не началась."""
    g = _Gw(tmp_path, unit=unit)
    key = KEY_A if why == "absent" else "не ключ"
    with pytest.raises(ApiError) as ei:
        g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", key),), 0)
    assert ei.value.data.get("why") == why, ei.value
    assert g.runs == [] and not g.lock.held and not _taken(g.lock_path)


def test_end_without_begin_runs_under_a_brief_lock(tmp_path):
    """Агент или core перезапускались посреди транзакции: начала у core нет,
    журнал у агента есть — откат идёт под коротким замком и проходит; после
    него замок свободен."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "uplink: reverted\n")
    assert g.gw.uplink_end("awg0", False) == Script(True, "reverted", "uplink: reverted")
    assert [r.argv[1] for r in g.runs] == ["--uplink-revert"] and g.held == [True]
    assert g.runs[0].env["AWG_GW_LOCK_HELD"] == "1"
    assert not g.lock.held and not _taken(g.lock_path)


def test_end_without_begin_while_a_foreign_run_holds_the_lock_is_busy_after_five_seconds(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_end("awg0", False)
    finally:
        os.close(fd)
    assert (ei.value.name, ei.value.data.get("why")) == ("busy", "script"), ei.value
    assert G.RECOVER_WAIT_S <= clock.slept < G.RECOVER_WAIT_S + 1.1 and g.runs == []


def test_the_lock_expired_under_a_lost_agent_does_not_break_the_end(tmp_path, monkeypatch):
    """Агент пропал посреди транзакции, предельный срок отпустил замок; итог,
    позванный позже, идёт под коротким замком, а не «под чужим»."""
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 0.05)
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
    deadline = time.monotonic() + 3
    while g.lock.held and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not g.lock.held, "предельный срок не отпустил замок"
    assert g.gw.uplink_end("awg0", True).ok and g.held[-1] is True and not _taken(g.lock_path)


# ── сопряжение ───────────────────────────────────────────────────────────────

def test_join_runs_the_token_link_with_the_channel_port_only(tmp_path):
    """`--join <файл>`: юнита ещё нет — окружение только имя линка, каталог
    конфигов и порт канала; строки стоящего юнита (если он остался от прежней
    установки) в карантинный прогон не попадают."""
    g = _Gw(tmp_path)
    g.gw.join(_conf(LINK), 8787)
    (run,) = g.runs
    assert run.argv == [SETUP, "--join", g.tmp_path_of("link")] and run.text == LINK
    assert run.env == {"LINK_IF": "awglink", "HOST_CONF_DIR": "/etc/amnezia/amneziawg", "LINK_CHANNEL_PORT": "8787",
                       "AWG_GW_LOCK_HELD": "1"}, run.env
    assert g.modes == [0o600] and g.leftovers() == []
    g.gw.join(_conf(LINK), None)
    assert "LINK_CHANNEL_PORT" not in g.runs[-1].env


def test_join_finish_applies_the_standing_link_with_the_mark_and_the_extras(tmp_path):
    """`--apply <каталог>/<линк>.conf` с `JOIN_FINISH=1` — карантин снимает
    только этот прогон; подсеть пользователей и соседи — добавками."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "link: restarted\n")
    started = g.gw.join_finish(8787, (EnvLine("CLIENT_SUBNET", "10.8.1.0/24"), EnvLine("PEER_LAN_NETS", "10.241.0.0/16")))
    job = g.job(started)
    assert (job.ok, job.how, job.kind) == (True, "restarted", "gwjoin"), job
    (run,) = g.runs
    assert run.argv == [SETUP, "--apply", "/etc/amnezia/amneziawg/awglink.conf"], run.argv
    assert run.env == {"LINK_IF": "awglink", "HOST_CONF_DIR": "/etc/amnezia/amneziawg", "LINK_CHANNEL_PORT": "8787",
                       "CLIENT_SUBNET": "10.8.1.0/24", "PEER_LAN_NETS": "10.241.0.0/16", "JOIN_FINISH": "1",
                       "AWG_GW_LOCK_HELD": "1"}, run.env


def test_join_finish_mark_cannot_be_overridden_by_extras(tmp_path):
    g = _Gw(tmp_path)
    g.job(g.gw.join_finish(8787, (EnvLine("JOIN_FINISH", "0"),)))
    assert g.runs[0].env["JOIN_FINISH"] == "1"


# ── ApplyLock ────────────────────────────────────────────────────────────────

def test_brief_inside_a_running_transaction_does_not_wait_or_release(tmp_path, monkeypatch):
    """Правка юнита посреди своей транзакции: замок уже у core — короткий
    замок не ждёт сам себя и, выходя, не отпускает замок транзакции."""
    clock = _Clock(monkeypatch)
    lock = ApplyLock(str(tmp_path / "l"), clock=clock)
    lock.hold(0)
    with lock.brief(5):
        assert _taken(tmp_path / "l")
    assert clock.slept == 0 and lock.held and _taken(tmp_path / "l"), "короткий замок отпустил замок транзакции"
    assert lock.release() is True and not _taken(tmp_path / "l")
    assert lock.release() is False, "второе отпускание сказало, что держали"


def test_brief_alone_takes_and_returns_the_lock(tmp_path):
    lock = ApplyLock(str(tmp_path / "l"))
    with lock.brief(0):
        assert _taken(tmp_path / "l") and not lock.held
    assert not _taken(tmp_path / "l")


def test_brief_returns_the_lock_after_an_exception(tmp_path):
    lock = ApplyLock(str(tmp_path / "l"))
    with pytest.raises(RuntimeError):
        with lock.brief(0):
            raise RuntimeError("boom")
    assert not _taken(tmp_path / "l")


def test_the_hold_ceiling_releases_a_forgotten_lock_and_says_so(tmp_path, monkeypatch, caplog):
    """Агент пропал посреди транзакции — замок не держится вечно: предельный
    срок отпускает его с записью в журнал, а следующая транзакция берёт."""
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 0.05)
    lock = ApplyLock(str(tmp_path / "l"))
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        lock.hold(0)
        deadline = time.monotonic() + 3
        while lock.held and time.monotonic() < deadline:
            time.sleep(0.01)
    assert not lock.held and not _taken(tmp_path / "l"), "предельный срок не отпустил замок"
    assert [r.getMessage() for r in caplog.records if "без конца транзакции" in r.getMessage()], caplog.text
    assert lock.release() is False
    lock.hold(0)
    assert lock.held
    lock.release()


def test_the_ceiling_of_a_finished_transaction_does_not_release_the_next_one(tmp_path, monkeypatch):
    """Таймер предельного срока первой транзакции снимается её итогом: он не
    отпускает замок следующей, которая только началась."""
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 0.1)
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    lock.release()
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 900.0)
    lock.hold(0)
    time.sleep(0.3)
    assert lock.held and _taken(tmp_path / "l"), "таймер прежней транзакции отпустил замок следующей"
    lock.release()


def test_a_lock_file_that_cannot_be_opened_is_a_refusal_in_words(tmp_path):
    lock = ApplyLock(str(tmp_path / "нет" / "l"))
    with pytest.raises(ApiError) as ei:
        lock.hold(0)
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "lock"), ei.value
    assert not lock.held


# ── Units.env_put под замком ─────────────────────────────────────────────────

def test_unit_lines_wait_for_a_running_script_and_give_up_with_busy(tmp_path, monkeypatch):
    """Правка строк юнита обвязки идёт под замком обвязки: прогон скрипта
    держит его — core ждёт 5 с и отвечает `busy`, юнит не тронут (иначе прогон
    записал бы юнит поверх прежними строками)."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            g.units.env_put(GW_UNIT, (UnitEnvLine("LAN_MODE", "0"),))
    finally:
        os.close(fd)
    assert (ei.value.name, ei.value.data.get("why")) == ("busy", "script"), ei.value
    assert U.LOCK_WAIT_S <= clock.slept < U.LOCK_WAIT_S + 1.1, clock.slept
    assert g.host.events == [] and g.unit_lines()["LAN_MODE"] == "1"


def test_unit_lines_take_the_lock_for_the_write_and_return_it(tmp_path):
    g = _Gw(tmp_path)
    seen = []
    g.host.on(("systemctl", "daemon-reload"), lambda argv, stdin: (seen.append(_taken(g.lock_path)), Done(0, "", ""))[1])
    assert g.units.env_put(GW_UNIT, (UnitEnvLine("LAN_MODE", "0"),)).changed
    assert seen == [True], "строки юнита переписаны без замка обвязки"
    assert not _taken(g.lock_path)


# ── провод ───────────────────────────────────────────────────────────────────

def _stub(tmp_path, host):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return remote(link_api.Api, "link", ip), ip


def _wire_conf(conf: Conf) -> dict:
    return {"kind": conf.kind, "stamp": conf.stamp,
            "lines": [{"section": ln.section, "index": ln.index, "key": ln.key, "value": ln.value} for ln in conf.lines]}


def test_operation_kinds_and_time_classes():
    """Операции со скриптом — действия класса «скрипт» (до двух минут): прогон
    обвязки длится до 90 с, в классе действия ответ его не дождался бы.
    Полная обвязка после сопряжения — заданием: ответ — номер сразу (класс
    действия по умолчанию), прогон с apt идёт дольше любого класса."""
    ops = ops_of(link_api.Api, "link")
    assert set(ops) == {"gw_link_apply", "gw_uplink_begin", "gw_uplink_end", "gw_join", "gw_join_finish",
                        "gw_rsv_up", "gw_rsv", "gw_rsv_transfer",
                        "slot_run", "pair_run"}             # линки стороны сервера — test_core_link_server.py
    acts = {n: f for n, f in ops.items() if n not in ("gw_rsv_transfer", "gw_join_finish")}   # счётчики — чтение
    assert {kind_of(f) for f in acts.values()} == {"act"}
    assert {time_ms(f) for f in acts.values()} == {timeouts.CLASS_MS["script"]}
    assert kind_of(ops["gw_join_finish"]) == "act" and time_ms(ops["gw_join_finish"]) == timeouts.CLASS_MS["apply"]
    assert G.JOIN_FINISH_S > timeouts.LOCAL_SCRIPT, "полный прогон после сопряжения уложился бы в класс — задание лишнее"
    assert G.LINK_S < timeouts.LOCAL_SCRIPT and G.UPLINK_S < timeouts.LOCAL_SCRIPT


def test_the_operations_over_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    host.files[UNIT_PATH] = File(UNIT_TEXT.encode(), 0o600)
    api, _ip = _stub(tmp_path, host)
    seen = []
    on_setup(host, lambda run: (seen.append(run), (0, f"{'uplink' if 'uplink' in run.mode else 'link'}: ok\n"))[1])
    assert api.gw_link_apply(_conf(LINK), ("192.168.68.0/24",), ()) == Script(True, "ok", "link: ok")
    assert api.gw_uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0).ok
    assert api.gw_uplink_end("awg0", True).ok
    assert api.gw_join(_conf(LINK), 8787).ok
    started = api.gw_join_finish(None, (EnvLine("CLIENT_SUBNET", "10.8.1.0/24"),))
    job = remote(job_api.Api, "job", _ip).wait(started.job, 5)
    assert job.done and job.ok, job
    assert [r.mode for r in seen] == ["--link-apply", "--uplink", "--uplink-commit", "--join", "--apply"]
    assert seen[0].env["IFACE_NETS"] == "192.168.68.0/24"
    assert "LINK_CHANNEL_PORT" not in seen[-1].env and seen[-1].env["JOIN_FINISH"] == "1"
    assert not _taken(tmp_path / "desired" / "awg-gw-apply.lock")


def test_more_conf_lines_than_the_contract_allows_are_refused_before_the_host(tmp_path):
    """65 строк конфига — сверх договора: заглушка не отправляет, а core,
    получив в обход заглушки, отвечает `invalid` до модуля: ни юнита, ни
    замка, ни скрипта."""
    host = FakeHost(scripts=(SCRIPTS,))
    host.files[UNIT_PATH] = File(UNIT_TEXT.encode(), 0o600)
    api, ip = _stub(tmp_path, host)
    lines = tuple(ConfLine("Interface", 0, "Jc", str(i)) for i in range(CONF_LINES + 1))
    conf = Conf("uplink", lines, "")
    with pytest.raises(ValueError, match="above_max"):
        api.gw_uplink_begin(conf, "awg0", (), 0)
    with pytest.raises(RemoteError) as ei:
        ip.call("link.gw_uplink_begin", {"conf": _wire_conf(conf), "uplink_if": "awg0", "keys": [], "wait": 0})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert host.events == [] and not _taken(tmp_path / "desired" / "awg-gw-apply.lock")


def test_a_wait_over_five_minutes_is_refused_before_the_host(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    api, ip = _stub(tmp_path, host)
    with pytest.raises(ValueError, match="above_max"):
        api.gw_uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 301)
    with pytest.raises(RemoteError) as ei:
        ip.call("link.gw_uplink_begin", {"conf": _wire_conf(_conf(UPLINK, "uplink")), "uplink_if": "awg0",
                                         "keys": [], "wait": 301})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert host.events == []


def test_an_interface_name_that_is_not_a_name_is_refused(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    _api, ip = _stub(tmp_path, host)
    with pytest.raises(RemoteError, match="invalid"):
        ip.call("link.gw_uplink_end", {"uplink_if": "awg0; reboot", "commit": True})
    assert host.events == []


# ── фасад агента: infra/gwguard/script.py ────────────────────────────────────

@pytest.fixture()
def gw(core_inproc, tmp_path, monkeypatch):
    core_inproc.host.files[UNIT_PATH] = File(UNIT_TEXT.encode(), 0o600)
    core_inproc.runs = []
    # итог — строкой своего режима, как у скрипта: `--uplink` говорит «uplink: …», прочие — «link: …»
    on_setup(core_inproc.host, lambda run: (core_inproc.runs.append(run), (
        0, "uplink: installed\n" if run.mode == "--uplink" else "link: syncconf\n"))[1])
    monkeypatch.setattr(config, "GW_LINK_CONF", str(tmp_path / "awglink.conf"))
    return core_inproc


def test_conf_lines_turn_a_text_into_numbered_lines():
    conf = gwguard.conf_lines(LINK, "link")
    assert conf.kind == "link" and conf.stamp == "1"
    assert {(ln.section, ln.index) for ln in conf.lines} == {("Interface", 0), ("Peer", 0)}
    assert render(conf) == LINK, "строки фасада не собрались в тот же конфиг"


@pytest.mark.parametrize("text", [LINK.replace("Jc = 4\n", "Jc = 4\nPostUp = id\n"), "мусор\n",
                                  LINK + "\n[Peer]\nPublicKey = X\n"], ids=["postup", "garbage", "two-peers"])
def test_conf_lines_refuse_a_text_outside_the_allow_list(text):
    with pytest.raises(gwguard.GwGuardError):
        gwguard.conf_lines(text, "link")


def test_link_apply_reads_the_agent_file_and_returns_the_old_pair(gw, tmp_path):
    p = tmp_path / "link.next"
    p.write_text(LINK, encoding="utf-8")
    got = gwguard.link_apply(str(p), iface_nets=["192.168.68.0/24"], env_extra={"CLIENT_SUBNET": "10.8.1.0/24",
                                                                                "PEER_LAN_NETS": ""})
    ok, out = got
    assert ok is True and gwguard.link_applied_how(got) == "syncconf", out
    (run,) = gw.runs
    assert run.mode == "--link-apply" and run.text == LINK
    assert run.env["IFACE_NETS"] == "192.168.68.0/24" and "PEER_LAN_NETS" not in run.env, run.env


def test_link_apply_of_a_missing_or_bad_file_does_not_ask_core(gw, tmp_path):
    ok, out = gwguard.link_apply(str(tmp_path / "нет.conf"))
    assert ok is False and "не прочитан" in out
    bad = tmp_path / "bad.conf"
    bad.write_text(LINK.replace("Jc = 4\n", "Jc = 4\nPostUp = id\n"), encoding="utf-8")
    ok, out = gwguard.link_apply(str(bad))
    assert ok is False and "белого списка" in out, out
    assert "link.gw_link_apply" not in gw.calls and gw.runs == []


def test_link_apply_refused_by_core_is_a_pair_not_an_exception(gw, tmp_path):
    p = tmp_path / "link.next"
    p.write_text(LINK, encoding="utf-8")
    ok, out = gwguard.link_apply(str(p), env_extra={"PATH": "/tmp"})
    assert ok is False and "служба хоста отказала (invalid, unknown)" in out, out


def test_uplink_begin_turns_busy_into_the_word_busy(gw, tmp_path):
    """Обвязку держит чужой прогон — «занята»: по этому слову агент отвечает
    серверу busy и повторит, а не «отвергнуто»."""
    p = tmp_path / "uplink.next"
    p.write_text(UPLINK, encoding="utf-8")
    fd = _hold(gw_lock(gw)._path)
    try:
        with pytest.raises(gwguard.GwGuardError, match="занята"):
            gwguard.uplink_begin(str(p), "awg0", {"GATEWAY_PUBKEY": KEY_A}, 0)
    finally:
        os.close(fd)
    assert gw.runs == []


def test_uplink_begin_and_finish_through_core(gw, tmp_path):
    p = tmp_path / "uplink.next"
    p.write_text(UPLINK, encoding="utf-8")
    got = gwguard.uplink_begin(str(p), "awg0", {"GATEWAY_PUBKEY": KEY_A, "GATEWAY_PREV_PUBKEY": ""}, 0)
    ok, out = got
    assert ok and gwguard.uplink_applied_how(got) == "installed", out
    assert gwguard.unit_env("GATEWAY_PUBKEY") == KEY_A and gwguard.unit_env("GATEWAY_PREV_PUBKEY") == ""
    lock = gw_lock(gw)
    assert lock.held
    assert gwguard.uplink_finish("awg0", True)[0] is True
    assert not lock.held and [r.mode for r in gw.runs] == ["--uplink", "--uplink-commit"]


def test_uplink_begin_with_a_bad_conf_refuses_in_words_without_core(gw, tmp_path):
    p = tmp_path / "uplink.next"
    p.write_text(UPLINK.replace("Table = off\n", "Table = off\nPostUp = id\n"), encoding="utf-8")
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.uplink_begin(str(p), "awg0", {}, 0)
    assert "занята" not in str(ei.value)
    assert "link.gw_uplink_begin" not in gw.calls


def test_join_link_hands_the_token_conf_and_the_port(gw, tmp_path):
    p = tmp_path / "join.conf"
    p.write_text(LINK, encoding="utf-8")
    assert gwguard.join_link(str(p), 8787, script="/ничего/не/значит")[0] is True
    (run,) = gw.runs
    assert run.mode == "--join" and run.text == LINK and run.env["LINK_CHANNEL_PORT"] == "8787"


def test_join_finish_takes_the_client_subnet_and_neighbours_from_the_standing_link(gw, tmp_path):
    """Юнита после сопряжения ещё нет: подсеть пользователей и соседи — из
    конфига линка на постоянных ключах; вид проверки join туда не попадает."""
    (tmp_path / "awglink.conf").write_text(
        LINK.replace("AllowedIPs = 10.8.1.0/24, 10.99.99.0/30", "AllowedIPs = 10.8.1.0/24, 10.99.99.0/30, 10.241.0.0/16"),
        encoding="utf-8")
    assert gwguard.join_finish(8787)[0] is True
    env = gw.runs[-1].env
    assert (env["CLIENT_SUBNET"], env["PEER_LAN_NETS"], env["JOIN_FINISH"]) == ("10.8.1.0/24", "10.241.0.0/16", "1")
    (tmp_path / "awglink.conf").write_text(
        LINK.replace("AllowedIPs = 10.8.1.0/24, 10.99.99.0/30", "AllowedIPs = 10.99.99.0/30"), encoding="utf-8")
    gwguard.join_finish(8787)
    env = gw.runs[-1].env
    assert "CLIENT_SUBNET" not in env and "LINK_CHECK_KIND" not in env, env


def test_join_finish_without_the_link_conf_still_runs(gw):
    assert gwguard.join_finish(0)[0] is True
    assert "LINK_CHANNEL_PORT" not in gw.runs[-1].env and "CLIENT_SUBNET" not in gw.runs[-1].env


def test_the_guest_instance_never_reaches_core(gw, monkeypatch, tmp_path):
    """Гостевой экземпляр (бот второй стороны в зоне резерва) — не шлюз:
    обвязку хоста он не трогает и к core не ходит ни разу."""
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "link", lambda: asked.append("link") or (_ for _ in ()).throw(AssertionError))
    p = tmp_path / "x.conf"
    p.write_text(LINK, encoding="utf-8")
    for call in (lambda: gwguard.link_apply(str(p)), lambda: gwguard.uplink_finish("awg0", False),
                 lambda: gwguard.join_link(str(p), 8787), lambda: gwguard.join_finish(8787)):
        ok, out = call()
        assert ok is False and "гостевой" in out, out
    with pytest.raises(gwguard.GwGuardError, match="гостевой"):
        gwguard.uplink_begin(str(p), "awg0", {}, 0)
    assert asked == [] and gw.calls == [] and gw.runs == [], "гость дошёл до core"


# ── вывод скрипта — без ключей ───────────────────────────────────────────────
# `awg` при ошибке формата печатает строку конфига как есть — с закрытым ключом
# или PSK линка. Вывод скрипта уходит агенту, в его журнал и в отказ серверу:
# ключ линка в журнале шлюза — чужой с доступом к журналу поднимает линк вместо шлюза.
SECRET = "B" * 43 + "="


@pytest.mark.parametrize("code", [0, 1], ids=["ok", "refused"])
def test_a_key_printed_by_the_script_does_not_leave_core(tmp_path, code):
    g = _Gw(tmp_path)
    g.answer = lambda run: (code, f"Line unrecognized: `PrivateKey={SECRET}'\n"
                                  f"Configuration parsing error\nlink: syncconf\n" if code == 0 else
                                  f"Line unrecognized: `PresharedKey={SECRET}'\nОШИБКА: конфиг линка не установлен\n")
    got = g.gw.link_apply(_conf(LINK), (), ())
    assert SECRET not in got.out and SECRET[:42] not in got.out, f"ключ ушёл агенту: {got.out!r}"
    assert "<key>" in got.out, got.out
    if code == 0:
        assert got.ok is True and got.how == "syncconf", got
    else:
        assert got.ok is False and got.out.endswith("ОШИБКА: конфиг линка не установлен"), got
