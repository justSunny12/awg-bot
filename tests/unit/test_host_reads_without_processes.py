"""Чтения хоста прежнего слоя без своих программ: общий ключ и конфиг интерфейса
— чтением файла (`awg.read_local`), проверка конфига на старте — у службы
хоста (`iface.conf_peers`), счётчик линка пары резерва — у неё же (`iface.show`).

Цена ошибки:
- отказ службы хоста принят за факт: «конфиг не читается» в замечаниях при
  запуске, когда служба хоста просто ещё не поднялась, — администратор ищет
  поломку, которой нет; «линк пары молчит» по неответу службы хоста — ложное
  «резерв недоступен» и закрытая сессия пары;
- нечитаемый общий ключ отдан пустой строкой — конфиги устройств выдаются без
  ключа и молча не подключаются; нечитаемый ключ лёг в кэш параметров;
- гостевой экземпляр дошёл до службы хоста — читает конфиг и счётчики самого
  хоста резерва как свои.
"""
from __future__ import annotations

import logging
import subprocess

import pytest

from awgbot.common import config
from awgbot.core.iface.ops import PSK_NAME
from awgbot.core.os.host import Done
from awgbot.domain.services.reserve.liveness import ReserveLivenessMixin
from awgbot.infra import awg, coreclient
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.runtime import preflight
from tests.corekit import wgkey

pytestmark = pytest.mark.unit

PRIV, K1, K2 = wgkey("PRIV"), wgkey("K1"), wgkey("K2")
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\nListenPort = 43125\nJc = 4\n"
        f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n")
SILENT = [("unavailable", {"why": "absent"}), ("unavailable", {"why": "connect", "os": "ECONNREFUSED"}),
          ("timeout", {"op": "x"}), ("busy", {"why": "pool"})]


class _Refusing:
    """Служба хоста, отказывающая любой операцией одним и тем же отказом."""

    def __init__(self, name, data):
        self.name, self.data, self.calls = name, data, []

    def call(self, method, *a, **k):
        self.calls.append(method)
        raise RemoteError(self.name, self.data, via="core")


@pytest.fixture
def refusing(core_inproc):
    def use(name, data):
        stub = _Refusing(name, data)
        coreclient.use(stub)
        return stub
    yield use
    coreclient.use(core_inproc)


@pytest.fixture(autouse=True)
def _no_programs(monkeypatch):
    """Ни одно из этих мест своих программ не запускает."""
    def boom(*a, **k):
        pytest.fail(f"запущена программа: {a}")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(config, "GUEST", False)


# ── read_local: файл без программы ──────────────────────────────────────────

def test_read_local_reads_the_file_and_survives_bytes_out_of_utf8(tmp_path):
    path = tmp_path / "k"
    path.write_bytes(b"hello \xff world\n")
    assert awg.read_local(str(path)) == "hello � world\n"


@pytest.mark.parametrize("make", ["absent", "dir"])
def test_read_local_that_cannot_read_is_awg_error_as_the_program_refusal_was(tmp_path, make):
    path = tmp_path / "нет" if make == "absent" else tmp_path
    with pytest.raises(awg.AwgError) as ei:
        awg.read_local(str(path))
    assert str(path) in str(ei.value)


# ── общий ключ для конфигов устройств ───────────────────────────────────────

@pytest.fixture
def server(core_inproc, tmp_path, monkeypatch):
    # общий ключ — файл каталога AWG у службы хоста: тест кладёт его в свой каталог, служба читает оттуда
    core_inproc.awg().put(config.AWG_INTERFACE, CONF)
    core_inproc.disk(core_inproc.awg().dir, tmp_path)
    awg.invalidate_server_params()
    yield tmp_path / PSK_NAME
    awg.invalidate_server_params()


def test_the_shared_key_is_read_from_its_file(server, core_inproc):
    server.write_text(K2 + "\n", encoding="utf-8")
    got = awg.read_server_params(force=True)
    assert got["psk"] == K2 and got["listen_port"] == 43125
    assert core_inproc.calls == ["iface.params", "iface.psk"], "остальное — у службы хоста"


def test_a_shared_key_that_cannot_be_read_gives_no_params_and_is_not_cached(server):
    """Не узнать — отказ, как прежде при отказе программы: конфиг без общего
    ключа не выдаётся, и в кэш такой ответ не ложится."""
    with pytest.raises(awg.AwgError):
        awg.read_server_params(force=True)
    server.write_text(K2 + "\n", encoding="utf-8")
    assert awg.read_server_params()["psk"] == K2, "отказ чтения остался в кэше параметров"


def test_the_guest_reads_its_params_its_own_way(server, monkeypatch):
    from awgbot.infra.awg import iface_zone
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: pytest.fail("гость пошёл к службе хоста"))
    monkeypatch.setattr(awg, "read_local", lambda p: pytest.fail("гостевой путь остаётся прежним"))
    monkeypatch.setattr(iface_zone, "read_server_params", lambda force=False, iface=None: {"psk": "ZONE"})
    assert awg.read_server_params(force=True) == {"psk": "ZONE"}


# ── проверка конфига интерфейса на старте ───────────────────────────────────

def _conf_warns(monkeypatch):
    class Svc:
        def server_ok(self):
            return True
    for name in ("_host_autostart_warnings", "_firewall_warnings", "_pair_liveness_warnings", "_resolver_warnings"):
        if hasattr(preflight, name):
            monkeypatch.setattr(preflight, name, lambda *a, **k: [])
    return [w for w in preflight.collect_warnings(Svc(), server_ok=True) if "не читается" in w]


def test_a_readable_config_is_quiet_and_asked_from_the_host_service(core_inproc, monkeypatch):
    core_inproc.awg().put(config.AWG_INTERFACE, CONF)
    assert _conf_warns(monkeypatch) == []
    assert "iface.conf_peers" in core_inproc.calls
    assert ("awg", "pubkey") not in core_inproc.host.commands(), "проверка чтения запустила программу у службы хоста"


def test_a_missing_config_is_reported(core_inproc, monkeypatch):
    warns = _conf_warns(monkeypatch)
    assert len(warns) == 1 and config.CONF_PATH in warns[0] and "файла нет" in warns[0], warns
    assert "core" not in warns[0]


def test_a_config_the_host_service_cannot_read_is_reported(core_inproc, monkeypatch):
    core_inproc.awg().put(config.AWG_INTERFACE, CONF)
    core_inproc._ensure()

    def broken(path, **kw):
        raise PermissionError(13, "Permission denied", path)
    monkeypatch.setattr(core_inproc.host, "read", broken)
    warns = _conf_warns(monkeypatch)
    assert len(warns) == 1 and "служба хоста отказала (failed, read)" in warns[0], warns


@pytest.mark.parametrize("name, data", SILENT)
def test_a_silent_host_service_at_start_is_not_an_unreadable_config(refusing, monkeypatch, caplog, name, data):
    """Служба хоста на старте может ещё не отвечать: это «не узнать», замечания
    без факта нет — только строка в журнал."""
    stub = refusing(name, data)
    with caplog.at_level(logging.WARNING):
        assert _conf_warns(monkeypatch) == []
    assert "iface.conf_peers" in stub.calls
    assert any("конфиг интерфейса не проверен" in r.getMessage() for r in caplog.records), caplog.text


@pytest.mark.parametrize("readable", [True, False])
def test_the_guest_checks_its_own_config_without_the_host_service(tmp_path, monkeypatch, readable):
    path = tmp_path / "awg0.conf"
    if readable:
        path.write_text(CONF, encoding="utf-8")
    monkeypatch.setattr(config, "CONF_PATH", str(path))
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: pytest.fail("гость пошёл к службе хоста"))
    warns = _conf_warns(monkeypatch)
    assert (warns == []) is readable, warns


# ── счётчик линка пары резерва ──────────────────────────────────────────────

class _Pair(ReserveLivenessMixin):
    def _pair_env(self):
        return {"PAIR_IF": "awgpair"}


def test_pair_rx_is_the_sum_over_the_peers_of_the_link(core_inproc):
    a = core_inproc.awg()
    a.kernel["awgpair"] = {K1: ["10.99.98.2/32"], K2: ["10.99.98.3/32"]}
    a.live[K1] = ("198.51.100.7:51831", 1762400000, 1234, 99)
    assert _Pair()._pair_rx() == 1234, "пир без рукопожатия идёт нулём"
    a.live[K2] = ("198.51.100.8:51831", 1762400001, 766, 5)
    assert _Pair()._pair_rx() == 2000
    assert set(core_inproc.calls) == {"iface.show"}
    assert all(c[:2] == ("awg", "show") for c in core_inproc.host.commands()), core_inproc.host.commands()


def test_a_link_without_peers_reads_zero_not_unknown(core_inproc):
    core_inproc.awg().kernel["awgpair"] = {}
    assert _Pair()._pair_rx() == 0


@pytest.mark.parametrize("answer", [Done(1, "", "Unable to access interface: No such device"),
                                    ApiError("unavailable", {"cmd": "awg"}),
                                    ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": ""})],
                         ids=["no-link", "no-awg", "hung"])
def test_a_link_the_kernel_does_not_show_is_not_read(core_inproc, answer):
    core_inproc.host.on(("awg", "show"), answer)
    assert _Pair()._pair_rx() is None


@pytest.mark.parametrize("name, data", SILENT)
def test_a_silent_host_service_is_not_read_rather_than_silence_on_the_link(refusing, name, data):
    """«Не прочитан» (None) — не ноль: по нулю счётчик «не вырос», и тишина
    службы хоста стала бы тишиной второй стороны пары."""
    refusing(name, data)
    assert _Pair()._pair_rx() is None


def test_the_guest_does_not_ask_about_the_pair_link(monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: pytest.fail("гость пошёл к службе хоста"))
    assert _Pair()._pair_rx() is None
