"""core: линк шлюза к резерву под core — скрипт `reserve-gw-setup.sh` из
каталога поставки (`GwLink.rsv_up`, `GwLink.rsv`), счётчики линка `awgrsv`
(`GwLink.rsv_transfer`), провод (`link.gw_rsv_up`, `link.gw_rsv`,
`link.gw_rsv_transfer`) и фасад агента `infra/gwguard/rsv.py`.

Хост — подставной (`FakeHost`): скрипт — его ответ; текст конфига читается из
временного файла core в момент прогона (как `on_setup` у обвязки шлюза).

Цена ошибки:
- ключ вне белого списка (`PostUp`, `DNS`) дошёл до скрипта — awg-quick
  исполнит его от root; конфиг чужого вида (`link`) поставлен как линк к
  резерву — шлюз уводит трафик не туда;
- временный файл с приватным ключом линка читаем не только root или
  остаётся после прогона;
- аргумент режима не по форме (`open` с произвольной строкой, `tg` не
  `on`/`off`) дошёл до скрипта от root — подстановка в его nft-набор;
- адреса устройств администратора не дошли до скрипта (`ADMIN_IPS`) — набор
  `rsv_admin4` пуст, администратор без доступа к шлюзу через резерв;
- отказ скрипта проглочен фасадом — агент считает линк поднятым и не
  повторяет подъём; счётчики не той суммы — учёт трафика резерва врёт;
- гостевой экземпляр дошёл до core — правит линк самого хоста.
"""
from __future__ import annotations

import os
import re

import pytest

from awgbot.common import config, timeouts, wgconf
from awgbot.core.link import api as link_api
from awgbot.core.link import gw as G
from awgbot.core.link.gw import GwLink
from awgbot.core.link.model import RSV_ARG, Conf, Script, Transfer
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Done
from awgbot.core.unit.ops import Units
from awgbot.infra import coreclient
from awgbot.infra.gwguard import rsv as rsvlink
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, core_over
from tests.unit.test_core_link_gw import _conf
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

RSV = SCRIPTS + "reserve-gw-setup.sh"           # скрипт линка к резерву в каталоге поставки core
TRANSFER = ("awg", "show", "awgrsv", "transfer")
HOST_TIMEOUT = ApiError("failed", {"cmd": "reserve-gw-setup.sh", "why": "timeout", "tail": ""})   # как у LinuxHost
CONF = ("[Interface]\nAddress = 10.99.97.2/30\nPrivateKey = DUMMY-RSV-PRIV=\nTable = off\nJc = 5\n\n"
        "[Peer]\nPublicKey = DUMMY-ZONE-PUB=\nPresharedKey = DUMMY-RSV-PSK=\nAllowedIPs = 10.99.97.1/32\n"
        "Endpoint = 198.51.100.7:45001\nPersistentKeepalive = 25-35\n")
CONF_TEXT = wgconf.render(wgconf.parse(CONF), "rsvlink")   # что core собирает из строк: порядок белого списка


class _Run:
    """Прогон скрипта резерва глазами хоста: argv, окружение ровно от core,
    текст и права временного файла в момент прогона (режим без файла — None)."""

    def __init__(self, host, argv):
        self.argv = list(argv)
        self.env = dict(host.events[-1].env)
        self.timeout = host.events[-1].timeout
        f = host.files.get(self.argv[2]) if len(self.argv) > 2 else None
        self.text = f.data.decode("utf-8") if f else None
        self.mode = f.mode if f else None


def on_rsv(host, runs, answer=lambda run: (0, "")):
    """Отвечать на скрипт резерва функцией `answer(run) -> (код, вывод)`; прогоны — в `runs`."""
    def fn(argv, stdin):
        run = _Run(host, argv)
        runs.append(run)
        rc, out = answer(run)
        return Done(rc, out, "")
    host.on((RSV,), fn)


class _Gw:
    """Шлюз для core без юнита обвязки: линку к резерву он не нужен."""

    def __init__(self, tmp_path, *, scripts: str | None = SCRIPTS):
        self.host = FakeHost(scripts=(SCRIPTS,))
        self.lock = ApplyLock(str(tmp_path / "awg-gw-apply.lock"))
        self.state = tmp_path / "core"
        self.gw = GwLink(self.host, Units(self.host, lock=self.lock), self.lock, scripts=scripts, state=self.state)
        self.runs: list[_Run] = []
        self.answer = lambda run: (0, "")
        on_rsv(self.host, self.runs, lambda run: self.answer(run))

    def leftovers(self) -> list[str]:
        return [p for p in self.host.files if p.startswith(f"{self.state}/link/")]


# ── rsv_up ───────────────────────────────────────────────────────────────────

def test_up_runs_the_script_with_the_core_file_and_the_admin_addresses(tmp_path):
    """`--up <временный файл core>` со сроком 90 с; текст — собранный core по
    белому списку `rsvlink`; окружение — только `ADMIN_IPS` через запятую
    (скрипт кладёт их в набор `rsv_admin4`), ничего из окружения core."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "── Линк к резерву\nподнят\n")
    got = g.gw.rsv_up(_conf(CONF, "rsvlink"), ("10.8.1.2", "10.8.1.3"))
    assert got == Script(True, "", "── Линк к резерву\nподнят"), got
    (run,) = g.runs
    assert run.argv[:2] == [RSV, "--up"] and len(run.argv) == 3, run.argv
    # имя временного файла — на вызов: два прогона подряд не делят один файл
    assert re.fullmatch(rf"{re.escape(str(g.state))}/link/rsvlink-{os.getpid()}-\d+\.conf", run.argv[2]), run.argv
    assert run.text == CONF_TEXT, "скрипту подан не тот текст конфига"
    assert "PrivateKey = DUMMY-RSV-PRIV=" in run.text and "Table = off" in run.text
    assert run.env == {"ADMIN_IPS": "10.8.1.2,10.8.1.3"}, run.env
    assert run.timeout == G.RSV_S == timeouts.LOCAL_SCRIPT * 3 / 4 == 90.0


def test_up_without_admin_addresses_passes_an_empty_variable(tmp_path):
    """Адресов нет — переменная пустая, а не унаследованная: скрипт возьмёт
    `ADMIN_IPS:-` из состояния только при пустой, чужое значение не придёт."""
    g = _Gw(tmp_path)
    assert g.gw.rsv_up(_conf(CONF, "rsvlink"), ()).ok
    assert g.runs[0].env == {"ADMIN_IPS": ""}, g.runs[0].env


def test_the_temporary_file_is_root_only_and_gone_after_the_run(tmp_path):
    """В конфиге — приватный ключ и PSK: файл 0600 в каталоге 0700, после прогона
    его нет; порядок — каталог, файл, прогон, удаление."""
    g = _Gw(tmp_path)
    g.gw.rsv_up(_conf(CONF, "rsvlink"), ())
    path = g.runs[0].argv[2]
    assert path.startswith(f"{g.state}/link/rsvlink-{os.getpid()}-") and path.endswith(".conf"), path
    assert [r.mode for r in g.runs] == [0o600]
    assert [(e.kind, e.path or e.argv[1]) for e in g.host.events] == [
        ("mkdir", f"{g.state}/link"), ("write", path), ("run", "--up"), ("remove", path)]
    assert [e.mode for e in g.host.events if e.kind == "mkdir"] == [0o700]
    assert g.leftovers() == [], "временный файл с ключом линка к резерву остался"


@pytest.mark.parametrize("answer", [lambda run: (1, "ОШИБКА: имя резерва не резолвится\n"), HOST_TIMEOUT],
                         ids=["refused", "timeout"])
def test_the_temporary_file_is_gone_after_a_failed_run_too(tmp_path, answer):
    g = _Gw(tmp_path)
    if isinstance(answer, BaseException):
        g.host.on((RSV,), answer)
    else:
        g.answer = answer
    assert g.gw.rsv_up(_conf(CONF, "rsvlink"), ()).ok is False
    assert g.leftovers() == [], "после отказа скрипта файл с ключом остался"


@pytest.mark.parametrize("kind", ["link", "uplink"])
def test_a_conf_of_another_kind_is_refused_before_any_file_or_run(tmp_path, kind):
    """Конфиг линка до сервера или аплинка под видом линка к резерву — отказ
    формы до диска и до скрипта: у них свой белый список и свой скрипт."""
    g = _Gw(tmp_path)
    with pytest.raises(ApiError) as ei:
        g.gw.rsv_up(_conf(LINK, kind), ())
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "conf.kind", "why": "shape"}), ei.value
    assert g.host.events == [] and g.runs == []


@pytest.mark.parametrize("extra", ["PostUp = /bin/sh -c id\n", "DNS = 1.1.1.1\n", "SaveConfig = true\n"])
def test_a_key_outside_the_rsvlink_allow_list_is_refused_before_any_file_or_run(tmp_path, extra):
    g = _Gw(tmp_path)
    bad = CONF.replace("Jc = 5\n", "Jc = 5\n" + extra)
    with pytest.raises(ApiError) as ei:
        g.gw.rsv_up(_conf(bad, "rsvlink"), ())
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "conf", "why": "whitelist"}), ei.value
    assert g.host.events == [] and g.runs == [], "конфиг вне белого списка дошёл до диска или скрипта"


def test_up_twice_runs_the_script_twice_and_leaves_nothing(tmp_path):
    """Повтор того же конфига — второй прогон («без изменений» решает скрипт),
    а не залипший файл или отказ: такт повторяет подъём после отказа."""
    g = _Gw(tmp_path)
    for _ in range(2):
        assert g.gw.rsv_up(_conf(CONF, "rsvlink"), ("10.8.1.2",)).ok
    assert [r.argv[1] for r in g.runs] == ["--up", "--up"] and g.runs[0].text == g.runs[1].text
    assert g.leftovers() == []


# ── rsv: прочие режимы ───────────────────────────────────────────────────────

@pytest.mark.parametrize("mode, arg, argv", [
    ("status", "", ["--status"]),
    ("reassert", "", ["--reassert"]),
    ("open", "10.8.1.0/24,10.9.1.0/24", ["--open", "10.8.1.0/24,10.9.1.0/24"]),
    ("open", "198.51.100.7", ["--open", "198.51.100.7"]),
    ("close", "", ["--close"]),
    ("down", "", ["--down"]),
    ("remove", "", ["--remove"]),
    ("tg", "on", ["--tg", "on"]),
    ("tg", "off", ["--tg", "off"]),
])
def test_each_mode_runs_the_script_with_its_own_arguments(tmp_path, mode, arg, argv):
    """Режим — ключ скрипта, аргумент — отдельным словом и только у `open`/`tg`;
    окружения нет; срок — 90 с."""
    g = _Gw(tmp_path)
    assert g.gw.rsv(mode, arg).ok
    (run,) = g.runs
    assert run.argv == [RSV, *argv], run.argv
    assert run.env == {} and run.timeout == 90.0
    assert g.host.kinds() == ["run"], "режим без конфига не должен трогать файлы"


@pytest.mark.parametrize("arg", ["", "10.8.1.0/24; reboot", "10.8.1.0/24 10.9.1.0/24", "a.b.c.d/24",
                                 "10.8.1.0/24\n", "$(id)", "1" * 1025])
def test_open_with_empty_or_foreign_sources_is_refused_before_the_script(tmp_path, arg):
    """Пустые источники — не «открыть всем», а отказ (закрыть — `close`);
    пробел, точка с запятой, перевод строки, буквы — не форма списка подсетей."""
    g = _Gw(tmp_path)
    with pytest.raises(ApiError) as ei:
        g.gw.rsv("open", arg)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "arg", "why": "shape"}), ei.value
    assert g.host.events == []


@pytest.mark.parametrize("arg", ["", "1", "ON", "yes", "on off"])
def test_tg_takes_only_on_or_off(tmp_path, arg):
    g = _Gw(tmp_path)
    with pytest.raises(ApiError) as ei:
        g.gw.rsv("tg", arg)
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "shape"), ei.value
    assert g.host.events == []


@pytest.mark.parametrize("mode", ["status", "reassert", "close", "down", "remove"])
def test_an_argument_to_a_mode_without_one_is_refused(tmp_path, mode):
    """`--down /etc/passwd` скрипт, возможно, проигнорировал бы — но лишнее
    слово до root не доходит вовсе."""
    g = _Gw(tmp_path)
    with pytest.raises(ApiError) as ei:
        g.gw.rsv(mode, "x")
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "arg", "why": "shape"}), ei.value
    assert g.host.events == []


def test_a_nonzero_code_is_ok_false_with_the_tail_and_not_a_failure_of_core(tmp_path):
    """Скрипт отказал — итог `ok=False` с выводом (решает агент), а не исключение."""
    g = _Gw(tmp_path)
    g.answer = lambda run: (1, "  шаг\nОШИБКА: nft не принял таблицу awg_rsv_guard\n")
    got = g.gw.rsv("reassert", "")
    assert got == Script(False, "", "шаг\nОШИБКА: nft не принял таблицу awg_rsv_guard"), got


def test_a_long_output_is_cut_to_its_tail(tmp_path):
    g = _Gw(tmp_path)
    g.answer = lambda run: (0, "x- " * 1667 + "\nlink=up\n")    # не похоже на ключ: вывод чистят от ключей
    got = g.gw.rsv("status", "")
    assert len(got.out) == 4000 and got.out.endswith("link=up"), got.out[-20:]


def test_a_key_printed_by_the_reserve_script_does_not_leave_core(tmp_path):
    """`awg` при ошибке формата печатает строку конфига линка к резерву с
    ключом — агенту и в его журнал уходит `<key>`, а не ключ."""
    secret = "C" * 43 + "="
    g = _Gw(tmp_path)
    g.answer = lambda run: (1, f"Line unrecognized: `PresharedKey={secret}'\nОШИБКА: линк к резерву не поднялся\n")
    got = g.gw.rsv("status", "")
    assert secret not in got.out and secret[:42] not in got.out, f"ключ ушёл агенту: {got.out!r}"
    assert "<key>" in got.out and got.out.endswith("ОШИБКА: линк к резерву не поднялся"), got.out


def test_a_script_over_its_ceiling_is_named_in_words(tmp_path):
    g = _Gw(tmp_path)
    g.host.on((RSV,), HOST_TIMEOUT)
    assert g.gw.rsv("down", "") == Script(False, "timeout", "скрипт reserve-gw-setup.sh не отработал за 90 с")
    assert g.gw.rsv_up(_conf(CONF, "rsvlink"), ()) == Script(False, "timeout", "скрипт reserve-gw-setup.sh не отработал за 90 с")


def test_another_host_refusal_is_not_hidden(tmp_path):
    """Нет бинаря и прочие отказы хоста — не «скрипт отказал», а отказ операции."""
    g = _Gw(tmp_path)
    g.host.on((RSV,), ApiError("unavailable", {"cmd": "reserve-gw-setup.sh"}))
    with pytest.raises(ApiError, match="unavailable"):
        g.gw.rsv("status", "")
    with pytest.raises(ApiError, match="unavailable"):
        g.gw.rsv_up(_conf(CONF, "rsvlink"), ())
    assert g.leftovers() == []


def test_without_the_scripts_directory_everything_is_unavailable_and_nothing_is_left(tmp_path):
    g = _Gw(tmp_path, scripts=None)
    for call in (lambda: g.gw.rsv_up(_conf(CONF, "rsvlink"), ("10.8.1.2",)),
                 lambda: g.gw.rsv("status", ""), lambda: g.gw.rsv("open", "10.8.1.0/24")):
        with pytest.raises(ApiError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value
    assert g.runs == [] and g.leftovers() == [], "временный файл с ключом остался"


# ── rsv_transfer ─────────────────────────────────────────────────────────────

def test_transfer_is_the_sum_over_the_peers(tmp_path):
    """У линка к резерву один пир, но сумма — по всем строкам: строки не по
    форме (пустые, без чисел) не в счёт; ключи наружу не уходят."""
    g = _Gw(tmp_path)
    g.host.on(TRANSFER, Done(0, "PUBA=\t100\t200\nPUBB=\t5\t6\n\nмусор\nPUBC=\tx\t7\n", ""))
    got = g.gw.rsv_transfer()
    assert got == Transfer(True, 105, 206), got
    assert g.host.commands() == [TRANSFER]
    assert g.host.events[0].timeout < timeouts.LOCAL_READ


def test_transfer_of_a_link_without_traffic_is_present_and_zero(tmp_path):
    g = _Gw(tmp_path)
    g.host.on(TRANSFER, Done(0, "", ""))
    assert g.gw.rsv_transfer() == Transfer(True, 0, 0), "пустой вывод — линк есть, трафика нет"


def test_transfer_without_the_link_is_not_present(tmp_path):
    """Интерфейса нет (`awg` с кодом 1) — `present=False`, а не нули: нули агент
    посчитал бы сбросом счётчиков."""
    g = _Gw(tmp_path)
    g.host.on(TRANSFER, Done(1, "", "Unable to access interface: No such device"))
    assert g.gw.rsv_transfer() == Transfer(False, 0, 0)


# ── провод ───────────────────────────────────────────────────────────────────

def _stub(tmp_path, host):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return remote(link_api.Api, "link", ip), ip


def test_operation_kinds():
    """Подъём и режимы — действия класса «скрипт», счётчики — чтение."""
    ops = ops_of(link_api.Api, "link")
    assert {n: kind_of(ops[n]) for n in ("gw_rsv_up", "gw_rsv", "gw_rsv_transfer")} == {
        "gw_rsv_up": "act", "gw_rsv": "act", "gw_rsv_transfer": "read"}
    assert G.RSV_S < timeouts.LOCAL_SCRIPT


def test_the_operations_over_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    runs: list[_Run] = []
    on_rsv(host, runs, lambda run: (0, "link=up\nopen=1\n" if run.argv[1] == "--status" else ""))
    host.on(TRANSFER, Done(0, "PUBA=\t7\t8\n", ""))
    api, _ip = _stub(tmp_path, host)
    assert api.gw_rsv_up(_conf(CONF, "rsvlink"), ("10.8.1.2", "10.8.1.3")).ok
    assert api.gw_rsv("status", "") == Script(True, "", "link=up\nopen=1")
    assert api.gw_rsv("open", "10.8.1.0/24,10.9.1.0/24").ok
    assert api.gw_rsv_transfer() == Transfer(True, 7, 8)
    assert [r.argv[1] for r in runs] == ["--up", "--status", "--open"], [r.argv for r in runs]
    assert runs[0].text == CONF_TEXT and runs[0].env == {"ADMIN_IPS": "10.8.1.2,10.8.1.3"}
    assert runs[2].argv[2] == "10.8.1.0/24,10.9.1.0/24"


def test_a_mode_outside_the_list_is_refused_before_the_core_module(tmp_path):
    """Режим не из перечня — заглушка не отправляет, core в обход заглушки
    отвечает `invalid` до модуля: скрипт не запускается."""
    host = FakeHost(scripts=(SCRIPTS,))
    runs: list[_Run] = []
    on_rsv(host, runs)
    api, ip = _stub(tmp_path, host)
    with pytest.raises(ValueError):
        api.gw_rsv("join", "")                       # type: ignore[arg-type]
    for mode in ("join", "up", "--down", ""):
        with pytest.raises(RemoteError) as ei:
            ip.call("link.gw_rsv", {"mode": mode, "arg": ""})
        assert ei.value.name == "invalid", (mode, ei.value)
    assert runs == [] and host.events == []


def test_an_argument_over_the_contract_is_refused_before_the_core_module(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    runs: list[_Run] = []
    on_rsv(host, runs)
    api, ip = _stub(tmp_path, host)
    long = "1" * (RSV_ARG + 1)
    with pytest.raises(ValueError, match="above_max"):
        api.gw_rsv("open", long)
    with pytest.raises(RemoteError) as ei:
        ip.call("link.gw_rsv", {"mode": "open", "arg": long})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert runs == [] and host.events == []


@pytest.mark.parametrize("ips", [["10.8.1.2/32"], ["10.8.1.2; id"], ["::1"], ["10.8.1.%d" % i for i in range(65)]])
def test_admin_addresses_not_by_form_are_refused_before_the_core_module(tmp_path, ips):
    """Адреса администратора — IPv4 по одному и не больше 64: подсеть, слово
    или 65-й адрес — отказ до скрипта, а не подстановка в набор nft от root."""
    host = FakeHost(scripts=(SCRIPTS,))
    runs: list[_Run] = []
    on_rsv(host, runs)
    _api, ip = _stub(tmp_path, host)
    conf = _conf(CONF, "rsvlink")
    wire = {"kind": conf.kind, "stamp": conf.stamp,
            "lines": [{"section": ln.section, "index": ln.index, "key": ln.key, "value": ln.value} for ln in conf.lines]}
    with pytest.raises(RemoteError) as ei:
        ip.call("link.gw_rsv_up", {"conf": wire, "admin_ips": ips})
    assert ei.value.name == "invalid", ei.value
    assert runs == [] and host.events == []


# ── фасад агента: infra/gwguard/rsv.py ───────────────────────────────────────

@pytest.fixture()
def rsv(core_inproc):
    """Core в том же процессе: скрипт резерва отвечает `core_inproc.answer`."""
    core_inproc.runs = []
    core_inproc.answer = lambda run: (0, "")
    on_rsv(core_inproc.host, core_inproc.runs, lambda run: core_inproc.answer(run))
    return core_inproc


def test_up_hands_the_text_as_lines_and_the_admin_addresses(rsv):
    """Фасад разбирает текст белым списком и отдаёт строки; пустые адреса
    отброшены, порядок сохранён; вывод скрипта — ответ фасада."""
    rsv.answer = lambda run: (0, "линк поднят\n")
    assert rsvlink.up(CONF, ["10.8.1.2", "", "10.8.1.3"]) == "линк поднят"
    (run,) = rsv.runs
    assert run.argv[1] == "--up" and run.text == CONF_TEXT
    assert run.env == {"ADMIN_IPS": "10.8.1.2,10.8.1.3"}, run.env
    assert rsvlink.up(CONF) == "линк поднят" and rsv.runs[-1].env == {"ADMIN_IPS": ""}


@pytest.mark.parametrize("text", [CONF.replace("Jc = 5\n", "Jc = 5\nPostUp = id\n"), "мусор\n",
                                  CONF + "\n[Peer]\nPublicKey = X\n", ""],
                         ids=["postup", "garbage", "two-peers", "empty"])
def test_up_with_a_text_outside_the_allow_list_is_refused_without_core(rsv, text):
    with pytest.raises(rsvlink.RsvError, match="конфиг линка к резерву"):
        rsvlink.up(text, ["10.8.1.2"])
    assert "link.gw_rsv_up" not in rsv.calls and rsv.runs == []


def test_up_with_an_admin_address_not_by_form_is_refused_in_words_without_the_script(rsv):
    with pytest.raises(rsvlink.RsvError, match="линк к резерву"):
        rsvlink.up(CONF, ["10.8.1.2/32"])
    assert rsv.runs == []


def test_up_refused_by_the_script_is_an_error_with_the_tail(rsv):
    """Отказ скрипта — `RsvError` с хвостом вывода: по нему агент пишет
    «⚠️ Линк к резерву не поднялся: … — повторю» и повторяет тактом."""
    rsv.answer = lambda run: (1, "шаг 1\nОШИБКА: имя резерва не резолвится\n")
    with pytest.raises(rsvlink.RsvError) as ei:
        rsvlink.up(CONF, ["10.8.1.2"])
    assert "--up" in str(ei.value) and "имя резерва не резолвится" in str(ei.value), ei.value


def test_up_refused_by_core_is_an_error_in_words(rsv):
    rsv.host.on((RSV,), ApiError("unavailable", {"cmd": "reserve-gw-setup.sh", "why": "absent"}))
    with pytest.raises(rsvlink.RsvError, match=r"служба хоста отказала \(unavailable"):
        rsvlink.up(CONF, [])


@pytest.mark.parametrize("call, argv", [
    (lambda: rsvlink.run("tg", "on"), ["--tg", "on"]),
    (lambda: rsvlink.run("--tg", "off"), ["--tg", "off"]),
    (lambda: rsvlink.run("status"), ["--status"]),
    (lambda: rsvlink.run("open", "10.8.1.0/24", "10.9.1.0/24"), ["--open", "10.8.1.0/24,10.9.1.0/24"]),
    (lambda: rsvlink.reassert(), ["--reassert"]),
    (lambda: rsvlink.open_forward(["10.8.1.0/24", "", "10.9.1.0/24"]), ["--open", "10.8.1.0/24,10.9.1.0/24"]),
    (lambda: rsvlink.open_forward(["", ""]), ["--close"]),
    (lambda: rsvlink.close_forward(), ["--close"]),
    (lambda: rsvlink.down(), ["--down"]),
    (lambda: rsvlink.remove(), ["--remove"]),
])
def test_the_facade_calls_reach_the_script_with_the_former_arguments(rsv, call, argv):
    """Прежний вид вызовов агента (`run("tg", "on")` из канала гостя, пересылка
    открыта/закрыта такта) доходит до скрипта теми же ключами; пустой список
    источников — закрыть, а не открыть всем."""
    call()
    (run,) = rsv.runs
    assert run.argv[1:] == argv, run.argv


def test_status_is_a_dict_of_the_script_output(rsv):
    rsv.answer = lambda run: (0, "link=up\nopen=1\nsrc=10.8.1.0/24\nrx=10\ntx=20\nconf=present\n")
    assert rsvlink.status() == {"link": "up", "open": "1", "src": "10.8.1.0/24", "rx": "10", "tx": "20",
                                "conf": "present"}


@pytest.mark.parametrize("answer", [lambda run: (1, "link=up\n"),
                                    ApiError("unavailable", {"cmd": "reserve-gw-setup.sh"})], ids=["code", "core"])
def test_status_of_a_failed_script_is_empty(rsv, answer):
    """Скрипт отказал — всё пусто: полслова от упавшего скрипта приняли бы за
    «линк поднят»."""
    if isinstance(answer, BaseException):
        rsv.host.on((RSV,), answer)
    else:
        rsv.answer = answer
    assert rsvlink.status() == {}


def test_a_failed_mode_is_an_error_with_the_tail(rsv):
    rsv.answer = lambda run: (1, "ОШИБКА: nft не принял таблицу\n")
    with pytest.raises(rsvlink.RsvError) as ei:
        rsvlink.run("tg", "on")
    assert "--tg" in str(ei.value) and "nft не принял таблицу" in str(ei.value), ei.value


def test_a_mode_refused_by_core_is_an_error_without_the_script(rsv):
    """`tg` не `on`/`off` — отказ core словами, скрипт не запущен."""
    with pytest.raises(rsvlink.RsvError, match=r"служба хоста отказала \(invalid, shape\)"):
        rsvlink.run("tg", "maybe")
    with pytest.raises(rsvlink.RsvError):
        rsvlink.run("join")
    assert rsv.runs == []


def test_counters_come_from_core(rsv):
    rsv.host.on(TRANSFER, Done(0, "PUBA=\t100\t200\nPUBB=\t1\t2\n", ""))
    assert rsvlink.counters() == (101, 202)
    assert "link.gw_rsv_transfer" in rsv.calls


@pytest.mark.parametrize("answer", [Done(1, "", "No such device"), HOST_TIMEOUT], ids=["absent", "timeout"])
def test_counters_without_the_link_or_core_are_none(rsv, answer):
    """Линка нет или core не ответил — None, а не (0, 0): нули учёт принял бы
    за сброс и посчитал следующий замер приростом."""
    rsv.host.on(TRANSFER, answer)
    assert rsvlink.counters() is None


def test_the_guest_instance_never_reaches_core(rsv, monkeypatch):
    """Гостевой экземпляр — не шлюз: линк к резерву хоста он не трогает и к
    core не ходит."""
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "link", lambda: asked.append("link") or (_ for _ in ()).throw(AssertionError))
    for call in (lambda: rsvlink.up(CONF, ["10.8.1.2"]), lambda: rsvlink.run("tg", "on"), rsvlink.reassert,
                 lambda: rsvlink.open_forward(["10.8.1.0/24"]), rsvlink.close_forward, rsvlink.down, rsvlink.remove):
        with pytest.raises(rsvlink.RsvError, match="гостевой"):
            call()
    assert rsvlink.status() == {} and rsvlink.counters() is None
    assert asked == [] and rsv.calls == [] and rsv.runs == [], "гость дошёл до core"


def test_the_kind_of_the_conf_is_fixed_by_the_facade():
    """Фасад отдаёт вид `rsvlink`, а не `link`: иначе служба хоста отказала бы, а
    белый список линка не принял бы `Table`."""
    from awgbot.infra.gwguard import script
    conf = script.conf_lines(CONF, "rsvlink")
    assert isinstance(conf, Conf) and conf.kind == "rsvlink"
    assert G.render(conf) == CONF_TEXT
