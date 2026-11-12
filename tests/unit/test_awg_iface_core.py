"""Интерфейс AWG прежнего слоя поверх core (infra/awg: peers, params, server → core/iface).

`add_peer`, `remove_peer`, `read_server_params`, `read_occupied_ips`,
`show_dump`, `awg_responding`, `restart_server` в обычном режиме зовут core;
здесь core настоящий, в том же процессе, над подставным хостом с конфигом
интерфейса (`tests/corekit.py`: `LocalCore`, `Awg`; фикстура `core_inproc`).

Форма ответов — та же, что у прежнего пути (`infra/awg/iface_zone.py`, им
идёт гостевой экземпляр): на одном и том же конфиге и одном и том же выводе
`awg show dump` оба пути дают одно и то же.

Цена ошибки: другая форма параметров — генератор конфигов кладёт в конфиги
устройств не те ключи или не тот порт, устройства молча не подключаются.
Кэш не по интерфейсу — во время переезда конфиги нового интерфейса уходят с
ключом и портом старого. Отказ core не `AwgError` — сервисы, которые ловят
только его, падают посреди добавления устройства, не откатив базу. Запись
core, которую вотчдог не узнал своей, — «внешнее изменение конфига» на каждом
добавлении устройства. Негодный ключ или адрес, дошедший до core, — отказ
другого вида там, где ждали проверку слоя.
"""
from __future__ import annotations

import base64
import logging
import subprocess
import threading

import pytest

from awgbot.common import config
from awgbot.core.iface.ops import PSK_NAME
from awgbot.core.os.host import Done
from awgbot.infra import awg, coreclient, zonexec
from awgbot.infra.awg import iface_zone, parsers
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.util import awgconf, probenet, wgkeys
from tests.corekit import File

pytestmark = pytest.mark.unit


def _key(i):
    return base64.b64encode(i.to_bytes(32, "big")).decode()


PRIV = base64.b64encode(bytes(range(32))).decode()
PUB = wgkeys.pubkey_of(PRIV)
PSK = base64.b64encode(b"\xab" * 32).decode()
K1, K2, NEW = _key(1), _key(2), _key(77)
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\nListenPort = 43125\n"
        "Jc = 4\nJmin = 10\nJmax = 50\nS1 = 20\nS2 = 30\nH1 = 100-200\nH2 = 300-400\nI2 =\n"
        "# I1 = <b 0xdeadbeef>\n"
        f"\n[Peer]\n# чужой пир\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\nPersistentKeepalive = 25\n"
        f"\n[Peer]\nPublicKey = {K2}\nPresharedKey = {PSK}\nAllowedIPs = 10.8.1.3/32\n")
IFACE_LINE = "\t".join(["(hidden)", "(hidden)", "43125", "off"])
DUMP = "\n".join([IFACE_LINE,
                  "\t".join([K1, PSK, "203.0.113.5:40000", "10.8.1.2/32", "1762400000", "1234", "5678", "25"]),
                  "\t".join([K2, "(none)", "(none)", "10.8.1.3/32", "off"]),
                  "\t".join([NEW, PSK, "198.51.100.7:1", "10.8.1.4/32,10.8.1.5/32", "0", "0", "0", "off"])]) + "\n"


def _cp(stdout=b"", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


@pytest.fixture
def host(core_inproc, monkeypatch):
    """awg0 с конфигом CONF на хосте core; общий ключ — файл рядом, его тоже отдаёт core."""
    monkeypatch.setattr(config, "GUEST", False)
    a = core_inproc.awg().put("awg0", CONF)
    core_inproc.host.files[f"{a.dir}/{PSK_NAME}"] = File((PSK + "\n").encode(), 0o600)

    def read_local(path):
        pytest.fail(f"бот сам прочитал {path}: это делает core")
    monkeypatch.setattr(awg, "read_local", read_local)
    awg.invalidate_server_params()
    yield a
    awg.invalidate_server_params()


class _Refusing:
    """Core, отказывающий любой операцией одним и тем же отказом."""

    def __init__(self, name, data):
        self.error = (name, data)
        self.calls = []

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        self.calls.append(method)
        raise RemoteError(*self.error, via="core")


class _Watching:
    """Вызывающая сторона, которая на каждом вызове core смотрит, что видят
    вотчдог и соседний поток: идёт ли «наша запись» и свободен ли замок правки."""

    def __init__(self, inner):
        self.inner = inner
        self.seen = []

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        free = []
        t = threading.Thread(target=lambda: free.append(awg.mutation_lock.acquire(blocking=False)
                                                        and (awg.mutation_lock.release() or True)))
        t.start()
        t.join(5)
        self.seen.append((method, awg.is_writing(), free == [True]))
        return self.inner.call(method, params, **kw)


# ── параметры: та же форма, что у прежнего пути ──────────────────────────────
def _old_params(monkeypatch, text, iface=None):
    """Прежний путь (гость) на том же конфиге."""
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(awg, "read_file", lambda path: PSK + "\n" if path == str(config.PSK_PATH) else text)
    monkeypatch.setattr(awg, "pubkey_of", wgkeys.pubkey_of)
    awg.invalidate_server_params()
    try:
        return iface_zone.read_server_params(True, iface)
    finally:
        awg.invalidate_server_params()
        monkeypatch.setattr(config, "GUEST", False)


def test_server_params_have_the_same_form_as_the_previous_path(host, monkeypatch):
    new = awg.read_server_params(force=True)
    old = _old_params(monkeypatch, CONF)
    assert new == old, f"\nновый: {new}\nпрежний: {old}"
    assert list(new) == list(old) and list(new["obfuscation"]) == list(awgconf.OBFUSCATION_KEYS)
    assert {k: type(v) for k, v in new.items()} == {"obfuscation": dict, "listen_port": int,
                                                    "server_pubkey": str, "psk": str}
    assert new["server_pubkey"] == PUB and new["psk"] == PSK and new["listen_port"] == 43125
    assert new["obfuscation"]["I1"] == "<b 0xdeadbeef>" and new["obfuscation"]["I2"] == ""
    assert new["obfuscation"]["S3"] == "", "непрочитанный параметр — не пустая строка"
    assert PRIV not in repr(new), "закрытый ключ сервера дошёл до бота"


def test_server_params_come_from_core_not_from_the_bot(host, core_inproc):
    awg.read_server_params(force=True)
    assert core_inproc.calls == ["iface.params", "iface.psk"], core_inproc.calls
    assert ("awg", "pubkey") in core_inproc.host.commands()


def test_missing_port_falls_back_to_the_configured_server_port(core_inproc, host, monkeypatch):
    monkeypatch.setattr(config, "SERVER_PORT", 51820)
    host.put("awg0", f"[Interface]\nPrivateKey = {PRIV}\nJc = 4\n")
    got = awg.read_server_params(force=True)
    assert got["listen_port"] == 51820 and type(got["listen_port"]) is int, got


def test_params_are_cached_per_interface_and_invalidated(host, core_inproc):
    """Кэш — по интерфейсу: соседний не отдаёт чужих ключа и порта, и сброс
    одного не трогает другого."""
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\nListenPort = 443\nJc = 9\n")
    a0, a1 = awg.read_server_params(), awg.read_server_params(iface="awg1")
    assert (a0["listen_port"], a1["listen_port"]) == (43125, 443)
    assert a1["server_pubkey"] == wgkeys.pubkey_of(_key(9)) != a0["server_pubkey"]
    assert a1["obfuscation"]["Jc"] == "9" and a0["obfuscation"]["Jc"] == "4"
    assert core_inproc.calls.count("iface.params") == 2
    awg.read_server_params()
    awg.read_server_params(iface="awg1")
    assert core_inproc.calls.count("iface.params") == 2, "в пределах срока кэша core позван снова"
    awg.invalidate_server_params("awg1")
    assert awg.read_server_params()["listen_port"] == 43125
    assert core_inproc.calls.count("iface.params") == 2, "сброс awg1 сбросил кэш awg0"
    awg.read_server_params(iface="awg1")
    assert core_inproc.calls.count("iface.params") == 3
    awg.read_server_params(force=True)
    assert core_inproc.calls.count("iface.params") == 4, "force не пошёл в core"
    awg.invalidate_server_params()
    awg.read_server_params()
    awg.read_server_params(iface="awg1")
    assert core_inproc.calls.count("iface.params") == 6, "сброс без аргумента — не все интерфейсы"


def test_cached_params_are_a_copy(host):
    awg.read_server_params()["listen_port"] = 1
    assert awg.read_server_params()["listen_port"] == 43125, "правка ответа испортила кэш"


def test_params_refusal_is_awg_error_without_the_key(host):
    host.put("awg0", f"[Interface]\n# PrivateKey = {PRIV}\nListenPort = 443\n")
    with pytest.raises(awg.AwgError) as ei:
        awg.read_server_params(force=True)
    assert "no_private_key" in str(ei.value) and PRIV not in str(ei.value), ei.value


# ── занятые адреса ───────────────────────────────────────────────────────────
def test_occupied_ips_are_the_same_as_the_previous_parse(host, core_inproc):
    assert awg.read_occupied_ips() == parsers.parse_occupied_ips(CONF) == {"10.8.1.2", "10.8.1.3"}
    assert core_inproc.calls == ["iface.allowed"] and core_inproc.host.commands() == []


def test_occupied_ips_are_the_addresses_as_written_not_the_network(host):
    """Строка `AllowedIPs = 10.8.1.5/24` (руками, другим инструментом) — занят
    адрес 10.8.1.5, как его брал прежний разбор. Приведение к сети давало
    10.8.1.0: выдача считала свободным 10.8.1.5 и отдавала его новому
    устройству — два пира с одним адресом, у одного из них нет связи. Берётся
    первый адрес каждой строки, как записан."""
    text = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\n"
            f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.5/24\n"
            f"\n[Peer]\nPublicKey = {K2}\nAllowedIPs = 10.8.1.7/32, 10.8.1.8/32\n")
    host.put("awg0", text)
    got = awg.read_occupied_ips()
    assert {"10.8.1.5", "10.8.1.7"} <= got and "10.8.1.0" not in got, got


def test_occupied_ips_count_a_peer_whose_key_is_out_of_shape(host):
    """Пир с ключом не по форме (испорчен руками) в конфиге стоит и адрес
    держит: выдача не должна отдать этот адрес новому устройству — прежний
    разбор конфига его учитывал."""
    text = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\n"
            f"\n[Peer]\nPublicKey = {K1[:20]}\nAllowedIPs = 10.8.1.9/32\n"
            f"\n[Peer]\nPublicKey = {K2}\nAllowedIPs = 10.8.1.3/32\n")
    host.put("awg0", text)
    got = awg.read_occupied_ips()
    assert "10.8.1.9" in got, f"адрес пира с испорченным ключом считается свободным: {got}"
    assert got == parsers.parse_occupied_ips(text), got


def test_occupied_ips_of_the_named_interface(host):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.7/32\n")
    assert awg.read_occupied_ips("awg1") == {"10.9.1.7"}


# ── состояние со слов ядра ───────────────────────────────────────────────────
def test_show_dump_has_the_same_form_as_the_previous_parse(host, core_inproc, monkeypatch):
    core_inproc.host.on(("awg", "show"), Done(0, DUMP, ""))
    new = awg.show_dump()
    from tests.zonekit import ZoneRuns
    ZoneRuns(monkeypatch).on(("awg", "show"), (0, DUMP.encode(), b""))
    old = iface_zone.show_dump()
    assert new == old, f"\nновый: {new}\nпрежний: {old}"
    assert [list(p) for p in new] == [list(p) for p in old]
    assert new[0] == {"public_key": K1, "endpoint": "203.0.113.5:40000", "allowed_ips": "10.8.1.2/32",
                      "address": "10.8.1.2", "last_handshake": 1762400000, "rx": 1234, "tx": 5678}
    assert PSK not in repr(new), "общий ключ пира в ответе"


def test_show_dump_asks_the_named_interface(host, core_inproc):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\n")      # core спрашивает только интерфейс с конфигом
    core_inproc.host.on(("awg", "show"), Done(0, IFACE_LINE + "\n", ""))
    assert awg.show_dump("awg1") == []
    assert core_inproc.host.commands() == [("awg", "show", "awg1", "dump")]


def test_awg_responding_when_the_interface_answers(host, core_inproc):
    assert awg.awg_responding() is True
    assert core_inproc.host.commands() == [("awg", "show", config.AWG_INTERFACE, "dump")]


@pytest.mark.parametrize("answer", [
    Done(1, "", "Unable to access interface: No such device"),
    ApiError("unavailable", {"cmd": "awg"}),
    ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": ""}),
])
def test_awg_responding_is_false_when_the_kernel_refuses(core_inproc, answer):
    core_inproc.host.on(("awg", "show"), answer)
    assert awg.awg_responding() is False


class _Link:
    """Интерфейс хоста бота глазами ядра — каталогом в подставном
    `/sys/class/net`: есть интерфейс или нет. Программ бот для этого не
    запускает: любой запуск — ошибка теста (`calls`)."""

    def __init__(self, monkeypatch, tmp_path, *, up=True):
        self.calls = []
        net = tmp_path / "sys-net"
        net.mkdir()
        if up:
            (net / config.AWG_INTERFACE).mkdir()
        monkeypatch.setattr(awg, "SYS_NET", str(net))
        monkeypatch.setattr(zonexec, "_spawn", self.run)

    def run(self, args, *a, **kw):
        self.calls.append(list(args))
        raise AssertionError(f"бот запустил программу: {args}")


@pytest.mark.parametrize("name, data", [("internal", {"why": "result_signature"}), ("denied", {"why": "part"}),
                                        ("failed", {"cmd": "awg", "code": 1, "tail": "No such device"}),
                                        ("unavailable", {"cmd": "awg"})])
def test_awg_responding_is_false_when_core_answers_that_the_interface_does_not(monkeypatch, tmp_path, name, data):
    """Core на месте и ответил отказом об интерфейсе (или о программе `awg` на
    хосте — `unavailable` с именем программы) — AWG не отвечает, и обходной
    проверки нет: она сказала бы «жив» про интерфейс, который не отдаёт пиров."""
    _Link(monkeypatch, tmp_path, up=True)                     # интерфейс в ядре есть — и это ничего не решает
    coreclient.use(_Refusing(name, data))
    assert awg.awg_responding() is False, "при ответе core интерфейс проверялся мимо него"


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}),
                                        ("unavailable", {"why": "connect", "os": "Connection refused"}),
                                        ("timeout", {"op": "iface.show"}), ("busy", {"why": "pool"})])
@pytest.mark.parametrize("up", [True, False], ids=["link-up", "no-link"])
def test_awg_responding_without_core_asks_the_interface_directly(monkeypatch, tmp_path, caplog, name, data, up):
    """Core недоступен (не поднялся, перезапускается, не ответил в срок, занят) —
    это не «сервер AWG лежит»: интерфейс спрашивается напрямую. Иначе монитор
    слал бы администратору «сервер не отвечает» и тревогу о простое, а люди в
    приветствии видели бы «🔴 Сервер не отвечает» при работающем VPN. Ответ —
    по интерфейсу в ядре (каталог `/sys/class/net`, без программы): есть — жив,
    нет — не жив; и строка в журнал, что core недоступен."""
    link = _Link(monkeypatch, tmp_path, up=up)
    coreclient.use(_Refusing(name, data))
    with caplog.at_level(logging.WARNING):
        assert awg.awg_responding() is up
    assert link.calls == [], f"обход отказа core запустил программу: {link.calls}"
    assert any("core недоступен" in r.getMessage() for r in caplog.records), caplog.text


def test_awg_responding_without_core_and_without_sysfs_is_false(monkeypatch, tmp_path):
    """Ни core, ни каталога интерфейсов ядра (не Linux, закрытая песочница) —
    сказать «жив» не на чем: не отвечает."""
    _Link(monkeypatch, tmp_path, up=False)
    monkeypatch.setattr(awg, "SYS_NET", str(tmp_path / "нет-такого"))
    coreclient.use(_Refusing("unavailable", {"why": "absent"}))
    assert awg.awg_responding() is False


def test_the_guest_asks_its_own_interface_not_the_core_and_not_sysfs(monkeypatch, tmp_path):
    """Гостевой экземпляр: свой интерфейс в зоне он спрашивает сам (прежний
    путь), службу хоста не трогает."""
    from awgbot.infra.awg import iface_zone
    _Link(monkeypatch, tmp_path, up=False)
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: (_ for _ in ()).throw(AssertionError("гость пошёл к службе хоста")))
    monkeypatch.setattr(iface_zone, "awg_responding", lambda: True)
    assert awg.awg_responding() is True


# ── правка пиров ─────────────────────────────────────────────────────────────
def test_add_peer_writes_the_previous_text_and_reaches_the_kernel(host, core_inproc):
    assert awg.add_peer(NEW, PSK, "10.8.1.9") is None
    header, peers = awgconf.split_conf(CONF)
    assert host.text() == parsers._build_conf(header, [*peers, parsers._peer_block(NEW, PSK, "10.8.1.9")])
    assert host.kernel["awg0"][NEW] == ["10.8.1.9/32"]
    assert core_inproc.calls == ["iface.peer_put"]


def test_add_peer_twice_changes_the_host_once(host, core_inproc):
    awg.add_peer(NEW, PSK, "10.8.1.9")
    n = len(core_inproc.host.events)
    awg.add_peer(NEW, PSK, "10.8.1.9")
    again = core_inproc.host.events[n:]
    # повтор — только сверка ядра с файлом (`awg show … peers`): ни записи, ни syncconf
    assert [e.argv for e in again] == [("awg", "show", "awg0", "peers")], again
    assert host.text().count(NEW) == 1


def test_remove_peer_drops_the_block_and_is_idempotent(host, core_inproc):
    awg.remove_peer(K2)
    assert K2 not in host.text() and K1 in host.text() and K2 not in host.kernel["awg0"]
    n = len(core_inproc.host.events)
    awg.remove_peer(K2)
    again = core_inproc.host.events[n:]
    assert [e.argv for e in again] == [("awg", "show", "awg0", "peers")], again


def test_remove_peer_touches_only_the_named_interface(host):
    """Во время переезда старый пир живёт в конфиге старого интерфейса: удаление
    по умолчанию оставило бы ему доступ."""
    other = f"[Interface]\nPrivateKey = {_key(9)}\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.5/32\n"
    host.put("awg1", other)
    awg.remove_peer(K1, iface="awg1")
    assert K1 not in host.text("awg1") and host.text("awg0") == CONF, "снесли пира на чужом интерфейсе"


def test_add_peer_on_the_named_interface(host):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\nAddress = 10.9.1.1/24\n")
    awg.add_peer(NEW, PSK, "10.9.1.9", iface="awg1")
    assert NEW in host.text("awg1") and host.text("awg0") == CONF


def test_add_peer_outside_the_interface_nets_is_an_awg_error_and_the_config_untouched(host):
    """Адрес не из сети интерфейса core не принимает: прежняя функция отдаёт
    свой отказ с причиной, конфиг как был (бот не считает устройство выданным)."""
    with pytest.raises(awg.AwgError) as ei:
        awg.add_peer(NEW, PSK, "10.9.1.9")
    assert "ips" in str(ei.value), ei.value
    assert host.text() == CONF and NEW not in host.text()


@pytest.mark.parametrize("call", [
    lambda: awg.add_peer("not-a-key", PSK, "10.8.1.9"),
    lambda: awg.add_peer(NEW, "short", "10.8.1.9"),
    lambda: awg.add_peer(NEW, PSK, "10.8.1.300"),
    lambda: awg.add_peer(NEW, PSK, "10.8.1.9/32"),
    lambda: awg.add_peer(NEW, PSK, "10.8.1.9\n[Peer]"),
    lambda: awg.remove_peer("not-a-key"),
    lambda: awg.remove_peer(""),
])
def test_bad_key_or_address_is_refused_before_core(host, core_inproc, call):
    with pytest.raises(awg.AwgError):
        call()
    assert core_inproc.calls == [], f"дошло до core: {core_inproc.calls}"
    assert host.text() == CONF


def test_kernel_refusal_is_awg_error_with_program_and_tail_without_the_key(host, core_inproc):
    """Ядро не приняло: `AwgError` с именем программы и хвостом её вывода (по
    журналу видно, что случилось), но без закрытого ключа; прежний конфиг на месте."""
    real = host._syncconf
    n = {"calls": 0}

    def once(argv, stdin):
        n["calls"] += 1
        return Done(1, "", f"Line unrecognized: `PrivateKey = {PRIV}'") if n["calls"] == 1 else real(argv, stdin)
    core_inproc.host.on(("awg", "syncconf"), once)
    with pytest.raises(awg.AwgError) as ei:
        awg.add_peer(NEW, PSK, "10.8.1.9")
    text = str(ei.value)
    assert "failed" in text and "awg" in text and "Line unrecognized" in text and "<key>" in text, text
    assert PRIV not in text, text
    assert host.text() == CONF, "прежний конфиг не возвращён"


def test_unknown_interface_is_awg_error_naming_it(host):
    with pytest.raises(awg.AwgError) as ei:
        awg.add_peer(NEW, PSK, "10.8.1.9", iface="awg9")
    assert "awg9" in str(ei.value) and "invalid" in str(ei.value), ei.value


@pytest.mark.parametrize("fn, args", [("add_peer", (NEW, PSK, "10.8.1.9")), ("remove_peer", (K1,))])
def test_writing_is_on_and_the_lock_held_during_the_core_call_and_off_after(host, core_inproc, fn, args):
    """Для вотчдога запись core — наша: «бот пишет» горит, пока core правит файл,
    и гаснет после; замок правки конфига держится весь вызов (сосед не правит
    тот же файл в это время)."""
    watch = _Watching(core_inproc)
    coreclient.use(watch)
    getattr(awg, fn)(*args)
    assert watch.seen and all(writing and not free for _m, writing, free in watch.seen), watch.seen
    assert not awg.is_writing(), "«бот пишет» осталось после вызова"
    assert awg.mutation_lock.acquire(blocking=False), "замок правки не отпущен"
    awg.mutation_lock.release()


@pytest.mark.parametrize("fn, args", [("add_peer", (NEW, PSK, "10.8.1.9")), ("remove_peer", (K1,))])
def test_writing_is_off_after_a_refusal(fn, args):
    coreclient.use(_Refusing("failed", {"cmd": "awg", "code": 1, "tail": "boom"}))
    with pytest.raises(awg.AwgError):
        getattr(awg, fn)(*args)
    assert not awg.is_writing(), "«бот пишет» осталось после отказа"
    assert awg.mutation_lock.acquire(blocking=False)
    awg.mutation_lock.release()


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_restart_server_goes_through_core(host, core_inproc):
    awg.restart_server()
    path = host.path(config.AWG_INTERFACE)
    assert core_inproc.host.commands() == [("awg-quick", "down", path), ("awg-quick", "up", path)]


def test_restart_refusal_is_awg_error_with_the_program(host, core_inproc):
    core_inproc.host.on(("awg-quick", "up"), Done(1, "", "RTNETLINK answers: Address already in use"))
    with pytest.raises(awg.AwgError) as ei:
        awg.restart_server()
    assert "awg-quick" in str(ei.value) and "Address already in use" in str(ei.value), ei.value


# ── любой отказ core — AwgError ──────────────────────────────────────────────
@pytest.mark.parametrize("name, data, words", [
    ("unavailable", {"why": "absent"}, ("unavailable", "absent")),
    ("timeout", {"op": "iface.peer_put"}, ("timeout",)),
    ("failed", {"cmd": "awg", "code": 1, "tail": "boom"}, ("failed", "awg", "boom")),
    ("busy", {"why": "pool"}, ("служба хоста занята", "pool")),
    ("invalid", {"path": "iface", "why": "unknown"}, ("invalid", "unknown")),
])
@pytest.mark.parametrize("fn, args", [
    ("add_peer", (NEW, PSK, "10.8.1.9")), ("remove_peer", (K1,)), ("read_server_params", (True,)),
    ("read_occupied_ips", ()), ("show_dump", ()), ("restart_server", ()),
])
def test_any_core_refusal_is_awg_error_naming_it(fn, args, name, data, words):
    """Сервисы ловят `AwgError`: отказ core любого вида приходит им так, с
    именем отказа (и программы с хвостом, если отказала она) в тексте."""
    awg.invalidate_server_params()
    coreclient.use(_Refusing(name, data))
    with pytest.raises(awg.AwgError) as ei:
        getattr(awg, fn)(*args)
    for w in words:
        assert w in str(ei.value), f"в тексте отказа нет {w!r}: {ei.value}"


# ── вид конфига без ключей: та же форма, что у прежнего пути гостя ───────────
VIEW_CONFS = {
    "several_lines": (
        f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24, fd00::1/64\n"
        "Address = 169.254.88.1/26 # кворум\n# Address = 10.9.9.1/24\nListenPort = 43125\n"
        f"\n[Peer]\n# телефон\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, fd00::2/128\n"
        "AllowedIPs = 192.168.5.0/24 # за шлюзом\n# AllowedIPs = 10.8.1.99/32\nPersistentKeepalive = 25\n"
        f"\n[Peer]\nPublicKey = {K2}\nPresharedKey = {PSK}\nAllowedIPs = 169.254.88.4/32\n"
        f"\n[Peer]\nPublicKey = {NEW}\n"),
    "no_address": f"[Interface]\nPrivateKey = {PRIV}\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n",
    "no_peers": f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\n",
    "crlf": CONF.replace("\n", "\r\n"),
    "plain": CONF,
}


def _old_view(monkeypatch, text, iface=None):
    """Прежний путь (гость, `iface_zone.conf_view`) на том же тексте."""
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(awg, "read_file", lambda path: text)
    try:
        return iface_zone.conf_view(iface)
    finally:
        monkeypatch.setattr(config, "GUEST", False)


@pytest.mark.parametrize("name", list(VIEW_CONFS))
def test_conf_view_has_the_same_form_as_the_guest_path(host, core_inproc, monkeypatch, name):
    """Сверка пиров и правило зондов читают вид одинаково у основы и гостя:
    другая форма — сверка теряет устройства (адрес из последней строки
    `AllowedIPs`) или заводит зонды в карантин."""
    host.put("awg0", VIEW_CONFS[name])
    new = awg.conf_view()
    old = _old_view(monkeypatch, VIEW_CONFS[name])
    assert new == old, f"\nновый: {new}\nпрежний: {old}"
    assert type(new) is tuple and type(new[0]) is list and type(new[1]) is list
    assert all(type(p) is dict and list(p) == ["pubkey", "allowed"] and type(p["allowed"]) is list
               for p in new[1]), new
    assert PRIV not in repr(new) and PSK not in repr(new), "ключ в виде конфига"


def test_conf_view_of_several_lines_keeps_every_value_as_written(host):
    host.put("awg0", VIEW_CONFS["several_lines"])
    addrs, peers = awg.conf_view()
    assert addrs == ["10.8.1.1/24", "fd00::1/64", "169.254.88.1/26"], addrs
    assert peers == [{"pubkey": K1, "allowed": ["10.8.1.2/32, fd00::2/128", "192.168.5.0/24 # за шлюзом"]},
                     {"pubkey": K2, "allowed": ["169.254.88.4/32"]},
                     {"pubkey": NEW, "allowed": []}], peers


def test_conf_view_comes_from_core_and_the_bot_reads_no_config(host, core_inproc, monkeypatch):
    from tests.corekit import watch_conf_reads
    reads = watch_conf_reads(monkeypatch)
    awg.conf_view()
    awg.iface_addrs()
    assert reads == [], f"бот сам прочитал конфиг: {reads}"
    assert core_inproc.calls == ["iface.addrs", "iface.conf_peers", "iface.addrs"], core_inproc.calls
    assert core_inproc.host.commands() == [], "чтение вида позвало программу"


def test_conf_view_of_the_named_interface(host):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\nAddress = 10.9.1.1/24\n\n"
                     f"[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.7/32\n")
    assert awg.conf_view("awg1") == (["10.9.1.1/24"], [{"pubkey": K1, "allowed": ["10.9.1.7/32"]}])
    assert awg.iface_addrs("awg1") == ["10.9.1.1/24"]


@pytest.mark.parametrize("name", list(VIEW_CONFS))
def test_iface_addrs_are_the_addresses_of_the_view_and_of_the_guest_path(host, monkeypatch, name):
    host.put("awg0", VIEW_CONFS[name])
    got = awg.iface_addrs()
    assert got == awg.conf_view()[0]
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(awg, "read_file", lambda path: VIEW_CONFS[name])
    assert awg.iface_addrs() == got, "гость и основа видят разные адреса интерфейса"


@pytest.mark.parametrize("fn", ["conf_view", "iface_addrs"])
def test_view_of_an_unknown_interface_is_awg_error_naming_it(host, fn):
    with pytest.raises(awg.AwgError) as ei:
        getattr(awg, fn)("awg9")
    assert "awg9" in str(ei.value) and "invalid" in str(ei.value), ei.value


# ── второй адрес интерфейса через core ───────────────────────────────────────

RESP = probenet.responder_cidr("a")          # адрес ответчика кворума — так его передаёт сервис


def test_ensure_second_address_writes_the_line_and_sets_the_live_address(host, core_inproc):
    from awgbot.infra.awg import addrs
    assert awg.ensure_second_address(RESP) is True
    assert host.text() == addrs.with_second(CONF, RESP)[0], "конфиг не тот, что у прежней сборки"
    assert core_inproc.host.commands() == [("ip", "addr", "replace", RESP, "dev", config.AWG_INTERFACE)]
    assert core_inproc.calls == ["iface.addr_put"]
    assert awg.ensure_second_address(RESP) is False, "повтор переписал конфиг"


def test_drop_second_address_removes_the_line_and_the_live_address(host, core_inproc):
    host.put("awg0", CONF.replace("Address = 10.8.1.1/24\n", f"Address = 10.8.1.1/24\nAddress = {RESP}\n"))
    assert awg.drop_second_address(RESP) is True
    assert host.text() == CONF
    assert core_inproc.host.commands()[-1] == ("ip", "addr", "del", RESP, "dev", config.AWG_INTERFACE)
    assert awg.drop_second_address(RESP) is False, "повторное снятие переписало конфиг"


def test_second_address_on_the_named_interface(host, core_inproc):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\nAddress = 10.9.1.1/24\n")
    assert awg.ensure_second_address(RESP, iface="awg1") is True
    assert f"Address = {RESP}" in host.text("awg1") and host.text("awg0") == CONF
    assert core_inproc.host.commands() == [("ip", "addr", "replace", RESP, "dev", "awg1")]


@pytest.mark.parametrize("fn", ["ensure_second_address", "drop_second_address"])
def test_second_address_writing_is_on_and_the_lock_held_during_the_core_call(host, core_inproc, fn):
    """Core правит конфиг — для вотчдога это запись бота: иначе каждое
    включение кворума — «внешнее изменение конфига» администратору."""
    watch = _Watching(core_inproc)
    coreclient.use(watch)
    getattr(awg, fn)(RESP)
    assert watch.seen and all(writing and not free for _m, writing, free in watch.seen), watch.seen
    assert not awg.is_writing(), "«бот пишет» осталось после вызова"
    assert awg.mutation_lock.acquire(blocking=False), "замок правки не отпущен"
    awg.mutation_lock.release()


@pytest.mark.parametrize("name, data, words", [
    ("unavailable", {"why": "absent"}, ("unavailable", "absent")),
    ("failed", {"cmd": "ip", "why": "timeout"}, ("failed", "ip", "timeout")),
    ("invalid", {"path": "iface", "why": "unknown"}, ("invalid", "unknown")),
    ("busy", {"why": "pool"}, ("служба хоста занята", "pool")),
])
@pytest.mark.parametrize("fn", ["ensure_second_address", "drop_second_address"])
def test_second_address_refusal_is_awg_error_and_writing_is_off(fn, name, data, words):
    """Сервис кворума ловит отказ и пишет строку журнала; отказ не `AwgError` —
    такт зондов падает дальше, а «бот пишет», оставшееся гореть, глушит вотчдог."""
    coreclient.use(_Refusing(name, data))
    with pytest.raises(awg.AwgError) as ei:
        getattr(awg, fn)(RESP)
    for w in words:
        assert w in str(ei.value), f"в тексте отказа нет {w!r}: {ei.value}"
    assert not awg.is_writing(), "«бот пишет» осталось после отказа"
    assert awg.mutation_lock.acquire(blocking=False)
    awg.mutation_lock.release()


@pytest.mark.parametrize("fn, args", [("conf_view", ()), ("iface_addrs", ())])
def test_view_refusal_is_awg_error_naming_it(fn, args):
    coreclient.use(_Refusing("unavailable", {"why": "absent"}))
    with pytest.raises(awg.AwgError) as ei:
        getattr(awg, fn)(*args)
    assert "unavailable" in str(ei.value) and "absent" in str(ei.value), ei.value
