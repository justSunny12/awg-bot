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
import subprocess
import threading

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.infra import awg, coreclient
from awgbot.infra.awg import iface_zone, parsers
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.util import awgconf, wgkeys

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
    """awg0 с конфигом CONF на хосте core; общий ключ — файл, который бот читает сам."""
    monkeypatch.setattr(config, "GUEST", False)
    a = core_inproc.awg().put("awg0", CONF)

    def read_file(path):
        assert path == config.PSK_PATH, f"бот сам прочитал {path}: это делает core"
        return PSK + "\n"
    monkeypatch.setattr(awg, "read_file", read_file)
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
    monkeypatch.setattr(awg, "_exec_sh", lambda script, **k: _cp((text + awg._SEP + PSK + "\n").encode()))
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
    assert core_inproc.calls == ["iface.params"], core_inproc.calls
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
    assert core_inproc.calls == ["iface.conf_peers"] and core_inproc.host.commands() == []


def test_occupied_ips_of_the_named_interface(host):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.7/32\n")
    assert awg.read_occupied_ips("awg1") == {"10.9.1.7"}


# ── состояние со слов ядра ───────────────────────────────────────────────────
def test_show_dump_has_the_same_form_as_the_previous_parse(host, core_inproc, monkeypatch):
    core_inproc.host.on(("awg", "show"), Done(0, DUMP, ""))
    new = awg.show_dump()
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(DUMP.encode()))
    old = iface_zone.show_dump()
    assert new == old, f"\nновый: {new}\nпрежний: {old}"
    assert [list(p) for p in new] == [list(p) for p in old]
    assert new[0] == {"public_key": K1, "endpoint": "203.0.113.5:40000", "allowed_ips": "10.8.1.2/32",
                      "address": "10.8.1.2", "last_handshake": 1762400000, "rx": 1234, "tx": 5678}
    assert PSK not in repr(new), "общий ключ пира в ответе"


def test_show_dump_asks_the_named_interface(host, core_inproc):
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


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("timeout", {"op": "iface.show"}),
                                        ("busy", {"why": "pool"}), ("internal", {"why": "result_signature"}),
                                        ("denied", {"why": "part"})])
def test_awg_responding_is_false_on_any_core_refusal(name, data):
    coreclient.use(_Refusing(name, data))
    assert awg.awg_responding() is False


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
    assert len(core_inproc.host.events) == n and host.text().count(NEW) == 1


def test_remove_peer_drops_the_block_and_is_idempotent(host, core_inproc):
    awg.remove_peer(K2)
    assert K2 not in host.text() and K1 in host.text() and K2 not in host.kernel["awg0"]
    n = len(core_inproc.host.events)
    awg.remove_peer(K2)
    assert len(core_inproc.host.events) == n


def test_remove_peer_touches_only_the_named_interface(host):
    """Во время переезда старый пир живёт в конфиге старого интерфейса: удаление
    по умолчанию оставило бы ему доступ."""
    other = f"[Interface]\nPrivateKey = {_key(9)}\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.5/32\n"
    host.put("awg1", other)
    awg.remove_peer(K1, iface="awg1")
    assert K1 not in host.text("awg1") and host.text("awg0") == CONF, "снесли пира на чужом интерфейсе"


def test_add_peer_on_the_named_interface(host):
    host.put("awg1", f"[Interface]\nPrivateKey = {_key(9)}\n")
    awg.add_peer(NEW, PSK, "10.9.1.9", iface="awg1")
    assert NEW in host.text("awg1") and host.text("awg0") == CONF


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
    ("busy", {"why": "pool"}, ("busy", "pool")),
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
