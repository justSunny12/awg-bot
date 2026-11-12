"""core/iface — параметры, пиры конфига, правка пиров и перезапуск интерфейса.

Core один правит конфиг интерфейса AWG (`<каталог AWG>/<имя>.conf`) и
приводит к нему ядро; закрытый ключ интерфейса за его пределы не выходит.
Проверяется по журналу подставного хоста (`tests/corekit.py`: `FakeHost`,
`Awg`): какие файлы записаны, какие программы позваны, что ушло им вводом и
что вернулось клиенту.

Цена ошибки: закрытый ключ сервера в ответе или в отказе — он уходит в журнал
агента, в чат администратора и в отчёты; с ним любой выдаёт себя за сервер.
Временный файл с разобранным конфигом — тот же ключ на диске. Ядро, не
принявшее конфиг, при новом тексте в файле — следующий перезапуск поднимает
не то, что работало, а откат, о котором никто не узнал, — пиры, которых нет.
Правка без замка — два устройства, добавленные одновременно, и одно из них
потеряно (человек получил конфиг, а пира на сервере нет). Неверный открытый
ключ в параметрах — конфиги всех новых устройств не подключаются.
"""
from __future__ import annotations

import base64
import logging
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import ConfPeer, Opt, Peer
from awgbot.core.iface.ops import AWG_DIR, QUICK_S, READ_S, STRIP_S, SYNC_S
from awgbot.core.os.host import Done, tail
from awgbot.infra.awg import parsers
from awgbot.proto import frame, hello
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from awgbot.util import awgconf, probenet, wgkeys
from tests.corekit import Awg, FakeHost, core_over

pytestmark = pytest.mark.unit


def _key(i):
    return base64.b64encode(i.to_bytes(32, "big")).decode()


PRIV = base64.b64encode(bytes(range(32))).decode()        # закрытый ключ интерфейса: наружу — никогда
PUB = wgkeys.pubkey_of(PRIV)
PSK = base64.b64encode(b"\xab" * 32).decode()
K1, K2, NEW = _key(1), _key(2), _key(77)
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\nListenPort = 43125\n"
        "Jc = 4\nJmin = 10\nJmax = 50\nH1 = 100-200\nI2 =\n# I1 = <b 0xdeadbeef>\n"
        "PostUp = iptables -A FORWARD -i %i -j ACCEPT\n"
        f"\n[Peer]\n# чужой пир\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, fd00::2/128\nPersistentKeepalive = 25\n"
        f"\n[Peer]\nPublicKey = {K2}\nPresharedKey = {PSK}\nAllowedIPs = 10.8.1.3/32\n")


def _leaks(text):
    """Есть ли в тексте закрытый ключ — целиком или куском от 12 знаков."""
    body = PRIV.rstrip("=")
    return any(body[i:i + 12] in text for i in range(len(body) - 11))


class Env:
    """Core над подставным хостом с интерфейсом awg0 и клиент класса `agent`."""

    def __init__(self, conf=CONF, *, awg_dir=None):
        self.host = FakeHost()
        self.awg = Awg(self.host, awg_dir=awg_dir).put("awg0", conf)
        self.path = self.awg.path("awg0")
        self.core = core_over(self.host) if awg_dir is None else core_over(self.host, awg_dir=awg_dir)
        self.stub = self.client()

    def client(self, cls="agent"):
        ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        ip.hello()
        self.ip = ip
        return remote(iface_api.Api, "iface", ip)

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]

    def writes(self):
        return [e for e in self.host.events if e.kind == "write"]

    def refusal(self, call, *args):
        with pytest.raises(RemoteError) as ei:
            call(*args)
        e = ei.value
        assert not _leaks(repr(e.data)) and not _leaks(str(e)), f"закрытый ключ в отказе: {e.data!r}"
        return e


@pytest.fixture
def env():
    return Env()


def _want_after_put(text, pub, psk, ip):
    header, peers = awgconf.split_conf(text)
    return parsers._build_conf(header, [*peers, parsers._peer_block(pub, psk, ip)])


def _want_after_del(text, pub):
    header, peers = awgconf.split_conf(text)
    return parsers._build_conf(header, [p for p in peers if p["pubkey"] != pub])


# ── договор ──────────────────────────────────────────────────────────────────
def test_reads_and_acts_and_their_time_classes():
    """Чтения не меняют состояния, правка и перезапуск — действия; перезапуск —
    в классе «скрипт»: вниз и вверх не укладываются в «применение»."""
    ops = ops_of(iface_api.Api, "iface")
    assert {n: kind_of(f) for n, f in ops.items()} == {
        "names": "read", "show": "read", "handshake": "read", "params": "read", "conf_peers": "read", "allowed": "read", "addrs": "read",
        "heads": "read", "open_text": "read", "psk": "read",
        "live_addrs": "read", "addrs_all": "read", "peer_put": "act", "peer_del": "act", "peer_allowed_live": "act",
        "peer_endpoint_live": "act", "addr_put": "act", "addr_del": "act", "restart": "act", "postup_drop": "act",
        "define": "act", "retire": "act"}
    assert time_ms(ops["restart"]) == timeouts.CLASS_MS["script"]
    assert time_ms(ops["peer_put"]) == time_ms(ops["peer_del"]) == timeouts.CLASS_MS["apply"]


def test_program_deadlines_fit_inside_the_operation_class():
    """Программе — меньше, чем операции: отказ зависшей программы должен успеть
    уйти ответом, а не превратиться у клиента в голый `timeout`."""
    assert 0 < READ_S < timeouts.CLASS_MS["read"] / 1000
    assert 2 * QUICK_S < timeouts.CLASS_MS["script"] / 1000, "вниз и вверх не укладываются в класс"


def test_worst_peer_change_still_answers_inside_its_class(env):
    """Худший путь правки пира: разбор прошёл, ядро зависло, возврат — снова
    разбор и снова зависшее ядро. Сумма сроков программ на этом пути обязана
    быть меньше класса операции — иначе ответ об отказе не успевает уйти."""
    env.host.on(("awg", "syncconf"), ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": ""}))
    env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    spent = sum(e.timeout for e in env.runs())
    assert [e.argv[0] for e in env.runs()] == ["awg-quick", "awg", "awg-quick", "awg"], env.runs()
    assert spent < timeouts.CLASS_MS["apply"] / 1000, \
        f"сроки программ на худшем пути — {spent} с, класс операции — {timeouts.CLASS_MS['apply'] / 1000} с"


# ── параметры ────────────────────────────────────────────────────────────────
def test_params_derive_the_public_key_and_read_port_and_protocol_values(env):
    got = env.stub.params("awg0")
    assert got.pub == PUB, "открытый ключ не выведен из закрытого"
    assert got.port == 43125
    assert got.opts == (Opt("Jc", "4"), Opt("Jmin", "10"), Opt("Jmax", "50"), Opt("H1", "100-200"),
                        Opt("I1", "<b 0xdeadbeef>"), Opt("I2", "")), got.opts
    assert not _leaks(repr(got)), "закрытый ключ в ответе"


def test_private_key_goes_to_awg_pubkey_as_input_only(env):
    """Закрытый ключ — вводом программы, не аргументом (виден в списке
    процессов) и не файлом; файлы хоста при чтении не меняются."""
    env.stub.params("awg0")
    assert [e.argv for e in env.runs()] == [("awg", "pubkey")], env.runs()
    assert env.runs()[0].stdin == (PRIV + "\n").encode()
    assert env.runs()[0].timeout == READ_S
    assert env.writes() == [], "чтение параметров записало файл"


def test_params_on_the_wire_carry_no_private_key(env):
    d = env.core.dispatcher
    s = Session("agent")
    d.handle(s, Request("hello", hello.request_params("agent"), Meta(), 0))
    resp, _ = d.handle(s, Request("iface.params", {"iface": "awg0"}, Meta(), 1))
    assert resp.error is None, resp.error
    line = frame.dump(resp.to_wire()).decode()
    assert PUB in line and not _leaks(line), "закрытый ключ в строке провода"


def test_commented_private_key_and_port_are_not_taken():
    """Действующие только незакомментированные `PrivateKey` и `ListenPort`:
    прежний ключ в комментарии дал бы всем устройствам чужой открытый ключ."""
    e = Env(f"[Interface]\n# PrivateKey = {_key(5)}\nPrivateKey = {PRIV}\n# ListenPort = 1111\n")
    got = e.stub.params("awg0")
    assert got.pub == PUB and got.port is None, got


def test_no_private_key_is_failed_without_any_program():
    e = Env(f"[Interface]\n# PrivateKey = {PRIV}\nListenPort = 443\n")
    err = e.refusal(e.stub.params, "awg0")
    assert (err.name, err.data) == ("failed", {"why": "no_private_key"}), err
    assert e.runs() == [], "без ключа позвали программу"


@pytest.mark.parametrize("port", ["0", "65536", "abc", "", "-1", "1e3"])
def test_unusable_port_is_none(port):
    assert Env(f"[Interface]\nPrivateKey = {PRIV}\nListenPort = {port}\n").stub.params("awg0").port is None


def test_pubkey_output_that_is_not_a_key_is_failed_output(env):
    env.host.on(("awg", "pubkey"), Done(0, f"warning\n{PRIV}\n", ""))
    err = env.refusal(env.stub.params, "awg0")
    assert (err.name, err.data) == ("failed", {"cmd": "awg", "why": "output"}), err


def test_pubkey_failure_is_failed_with_scrubbed_stderr(env):
    env.host.on(("awg", "pubkey"), Done(1, PRIV, f"Key {PRIV} is not the correct length or format"))
    err = env.refusal(env.stub.params, "awg0")
    assert err.name == "failed" and err.data["cmd"] == "awg" and err.data["code"] == 1, err
    assert err.data["tail"] == "Key <key> is not the correct length or format", err.data


def test_pubkey_timeout_with_the_key_in_the_host_tail_carries_no_tail(env):
    """Хвост собрал сам хост и обрезал где придётся — в отказ он не идёт вовсе
    (кусок ключа после обрезки уже не узнать); имя программы и причина — идут."""
    env.host.on(("awg", "pubkey"), ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": f"read {PRIV}"}))
    err = env.refusal(env.stub.params, "awg0")
    assert err.data == {"cmd": "awg", "why": "timeout"}, err.data


def test_long_protocol_value_is_not_cut_silently():
    """Значение параметра протокола длиннее предела ответа не должно уйти
    обрезанным: обрезанный `I1` даёт конфиг устройства, который молча не
    подключается. Либо значение целиком, либо отказ."""
    long_i1 = "<b 0x" + "ab" * 4200 + ">"
    e = Env(f"[Interface]\nPrivateKey = {PRIV}\nI1 = {long_i1}\n")
    try:
        got = e.stub.params("awg0")
    except RemoteError:
        return
    assert dict((o.key, o.value) for o in got.opts)["I1"] == long_i1, \
        f"I1 обрезан молча: {len(dict((o.key, o.value) for o in got.opts)['I1'])} знаков из {len(long_i1)}"


def test_unknown_interface_is_invalid():
    e = Env()
    for call in (e.stub.params, e.stub.conf_peers, e.stub.restart):
        err = e.refusal(call, "awg7")
        assert (err.name, err.data) == ("invalid", {"path": "iface", "why": "unknown"}), err
    assert e.host.events == [], "к хосту ушла команда по несуществующему интерфейсу"


def test_configs_are_read_from_the_named_awg_dir():
    e = Env(awg_dir="/srv/awg")
    assert e.path == "/srv/awg/awg0.conf"
    assert e.stub.params("awg0").pub == PUB
    assert AWG_DIR == "/etc/amnezia/amneziawg"


# ── пиры конфига ─────────────────────────────────────────────────────────────
def test_conf_peers_are_the_peers_of_the_file_without_keys_of_the_link(env):
    got = env.stub.conf_peers("awg0")
    assert got == (ConfPeer(K1, ("10.8.1.2/32",), ("10.8.1.2/32, fd00::2/128",)),
                   ConfPeer(K2, ("10.8.1.3/32",), ("10.8.1.3/32",))), got
    assert PSK not in repr(got) and not _leaks(repr(got))
    assert env.host.events == [], "чтение пиров конфига позвало программу или записало файл"


# ── правка пиров ─────────────────────────────────────────────────────────────
def test_peer_put_writes_backup_then_file_then_strip_then_syncconf(env):
    assert env.stub.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",))) is True
    new = _want_after_put(CONF, NEW, PSK, "10.8.1.9")
    ev = env.host.events
    assert [(e.kind, e.path or e.argv) for e in ev] == [
        ("write", env.path + ".bak"), ("write", env.path),
        ("run", ("awg-quick", "strip", env.path)), ("run", ("awg", "syncconf", "awg0", "/dev/stdin"))], ev
    assert ev[0].data == CONF.encode() and ev[0].mode == 0o600, "в .bak не прежний текст или не 0600"
    assert ev[1].data == new.encode() and ev[1].mode == 0o600, "новый текст не тот или права не 0600"
    stripped = env.awg._strip(ev[2].argv, None).out
    assert ev[3].stdin == stripped.encode(), "ввод syncconf — не вывод strip"
    assert ev[2].stdin is None and ev[2].timeout == STRIP_S and ev[3].timeout == SYNC_S
    assert env.awg.kernel["awg0"][NEW] == ["10.8.1.9/32"], "ядро не получило пира"


def test_peer_put_text_equals_the_previous_build_and_keeps_foreign_blocks(env):
    env.stub.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    text = env.awg.text()
    assert text == _want_after_put(CONF, NEW, PSK, "10.8.1.9")
    assert "# чужой пир\n" in text and "AllowedIPs = 10.8.1.2/32, fd00::2/128\nPersistentKeepalive = 25\n" in text


def test_no_temporary_file_and_no_key_in_arguments(env):
    """Разобранный конфиг с закрытым ключом идёт вводом: ни временного файла,
    ни ключа в аргументах программ."""
    env.stub.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    env.stub.peer_del("awg0", K1)
    assert {e.path for e in env.writes()} == {env.path, env.path + ".bak"}, env.writes()
    assert not any(_leaks(" ".join(e.argv)) for e in env.runs()), "закрытый ключ в аргументах программы"


def _only_peer_reads(env) -> bool:
    """На пути «без изменений» core только сверяет ядро с файлом (`awg show <имя> peers`):
    ни записи файла, ни syncconf."""
    return all(e.kind == "run" and e.argv[:2] == ("awg", "show") and e.argv[3:] == ("peers",)
               for e in env.host.events)


def test_peer_already_written_is_false_and_the_host_untouched(env):
    assert env.stub.peer_put("awg0", Peer(K2, PSK, ("10.8.1.99/32",))) is False
    assert _only_peer_reads(env) and env.awg.synced == [] and env.awg.text() == CONF, env.host.events


def test_peer_del_removes_only_that_block(env):
    assert env.stub.peer_del("awg0", K2) is True
    assert env.awg.text() == _want_after_del(CONF, K2)
    assert K2 not in env.awg.kernel["awg0"] and K1 in env.awg.kernel["awg0"]
    assert [e.kind for e in env.host.events] == ["write", "write", "run", "run"]


def test_peer_del_of_an_absent_peer_is_false_and_the_host_untouched(env):
    assert env.stub.peer_del("awg0", NEW) is False
    assert _only_peer_reads(env) and env.awg.synced == [], env.host.events


def test_peer_put_twice_changes_the_host_once(env):
    peer = Peer(NEW, PSK, ("10.8.1.9/32",))
    assert env.stub.peer_put("awg0", peer) is True
    n, synced = len(env.host.events), len(env.awg.synced)
    assert env.stub.peer_put("awg0", peer) is False
    again = env.host.events[n:]
    assert [e.argv for e in again] == [("awg", "show", "awg0", "peers")], again   # только сверка ядра
    assert len(env.awg.synced) == synced and env.awg.text().count(NEW) == 1


# ── путь «без изменений»: ядро сверяется с файлом ──────────────────────────
# Прошлую правку мог оборвать перезапуск core между записью файла и syncconf:
# файл уже такой, а ядро — нет. Повтор отвечает «не было» / «уже есть», и без
# сверки отозванное устройство сохранило бы доступ, а выданное — не получило.

def test_a_peer_left_in_the_kernel_after_its_removal_from_the_file_is_synced_away(env):
    """Пир удалён из файла, а в ядре остался (обрыв до syncconf): повтор
    удаления отвечает «не было», но ядро приведено к файлу — доступа нет."""
    env.awg.kernel["awg0"][NEW] = ["10.8.1.9/32"]
    assert env.stub.peer_del("awg0", NEW) is False
    assert NEW not in env.awg.kernel["awg0"], "отозванный пир остался в ядре"
    assert [name for name, _ in env.awg.synced] == ["awg0"], env.awg.synced
    assert env.writes() == [] and env.awg.text() == CONF, "сверка ядра переписала файл"


def test_a_peer_missing_from_the_kernel_after_its_write_to_the_file_is_synced_in(env):
    """Пир уже в файле, а в ядре его нет: повтор выдачи отвечает «уже есть», но
    ядро приведено к файлу — устройство подключается."""
    del env.awg.kernel["awg0"][K2]
    assert env.stub.peer_put("awg0", Peer(K2, PSK, ("10.8.1.3/32",))) is False
    assert K2 in env.awg.kernel["awg0"], "выданный пир так и не попал в ядро"
    assert [name for name, _ in env.awg.synced] == ["awg0"] and env.writes() == []


def test_a_down_interface_is_not_synced_on_the_unchanged_path():
    """Интерфейс не поднят (`awg show` с кодом ≠ 0): сверять не с чем — ни
    syncconf, ни отказа; ответ прежний."""
    e = Env()
    e.awg.kernel.pop("awg0")
    assert e.stub.peer_del("awg0", NEW) is False
    assert e.stub.peer_put("awg0", Peer(K2, PSK, ("10.8.1.3/32",))) is False
    assert e.awg.synced == [] and "awg0" not in e.awg.kernel
    assert [x.argv for x in e.runs()] == [("awg", "show", "awg0", "peers")] * 2, e.runs()


def test_a_failed_sync_on_the_unchanged_path_is_a_refusal(env):
    """Ядро расходится с файлом, а syncconf отказал: отказ операции, а не «не
    было» — повтор обязан сойтись, а не молча оставить пир в ядре."""
    from awgbot.core.os.host import Done
    env.awg.kernel["awg0"][NEW] = ["10.8.1.9/32"]
    env.host.on(("awg", "syncconf"), Done(1, "", "Unable to modify interface: Operation not permitted\n"))
    err = env.refusal(env.stub.peer_del, "awg0", NEW)
    assert err.name == "failed", err
    assert NEW in env.awg.kernel["awg0"]


def test_peer_without_shared_key_gets_no_preshared_line(env):
    # Прежде здесь же проверялся пир с несколькими сетями; теперь core даёт пиру
    # ровно один адрес /32 из сетей интерфейса — отказ на прочее ниже.
    env.stub.peer_put("awg0", Peer(NEW, None, ("10.8.1.9/32",)))
    assert env.awg.text().endswith(f"[Peer]\nPublicKey = {NEW}\nAllowedIPs = 10.8.1.9/32\n")


# ── адрес пира: ровно один /32 из сетей интерфейса ───────────────────────────
# Пир с подсетью, со «всем интернетом» или с чужим адресом забрал бы на себя
# трафик других устройств (ядро ведёт пакет к пиру по AllowedIPs): устройство
# соседа перестаёт получать ответы, а владелец такого пира — читает их.

WITH_SECOND = CONF.replace("Address = 10.8.1.1/24\n", "Address = 10.8.1.1/24\nAddress = 10.77.0.1/24\n")


@pytest.mark.parametrize("ips", [
    ("10.8.1.9/32", "10.8.1.10/32"),                       # два адреса
    ("10.8.1.9/32", "192.168.50.0/24"),                    # адрес и чужая подсеть
    ("10.8.1.0/24",),                                      # вся сеть интерфейса
    ("0.0.0.0/0",),                                        # весь интернет
    ("10.9.1.9/32",),                                      # вне сетей интерфейса
    ("192.168.1.5/32",),
], ids=["two", "addr-and-net", "subnet24", "default", "other-net", "lan"])
def test_peer_address_outside_one_host_of_the_interface_nets_is_refused(env, ips):
    err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ips))
    assert (err.name, err.data) == ("invalid", {"path": "peer", "why": "ips"}), err
    assert env.awg.text() == CONF, "конфиг тронут при отказе"
    assert env.writes() == [] and env.runs() == [], env.host.commands()
    assert NEW not in env.awg.kernel["awg0"], "пир дошёл до ядра"


def test_peer_address_from_the_second_address_line_passes():
    """Сетей у интерфейса может быть несколько (вторая строка `Address` —
    ответчик кворума и его зонды): адрес из второй сети законен."""
    env = Env(WITH_SECOND)
    assert env.stub.peer_put("awg0", Peer(NEW, PSK, ("10.77.0.9/32",))) is True
    assert f"PublicKey = {NEW}\n" in env.awg.text() and "AllowedIPs = 10.77.0.9/32\n" in env.awg.text()


def test_peer_on_an_interface_without_address_lines_is_refused():
    """Конфиг без `Address` — сетей нет, адрес пира сверить не с чем: отказ, а
    не пропуск любого адреса."""
    bare = CONF.replace("Address = 10.8.1.1/24\n", "")
    env = Env(bare)
    err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    assert (err.name, err.data) == ("invalid", {"path": "peer", "why": "ips"}), err
    assert env.awg.text() == bare and env.writes() == []


# ── отказ ядра: прежний текст на месте и в ядре ──────────────────────────────
def _assert_rolled_back(env, before_kernel):
    assert env.awg.text() == CONF, "прежний текст не возвращён в файл"
    assert env.awg.kernel["awg0"] == before_kernel, "ядро не приведено к прежнему конфигу"
    last = env.runs()[-2:]
    assert [r.argv[:2] for r in last] == [("awg-quick", "strip"), ("awg", "syncconf")], env.runs()
    old = env.awg._strip(last[0].argv, None).out.encode()
    assert last[1].stdin == old
    assert env.awg.synced and env.awg.synced[-1] == ("awg0", old), "ядро не приняло прежний конфиг"


def test_syncconf_refusal_puts_the_previous_text_back_and_says_why(env):
    before = dict(env.awg.kernel["awg0"])
    real = env.awg._syncconf
    n = {"calls": 0}

    def once(argv, stdin):
        n["calls"] += 1
        if n["calls"] == 1:
            return Done(1, f"PrivateKey = {PRIV}", f"Line unrecognized: `PrivateKey = {PRIV}'\n")
        return real(argv, stdin)
    env.host.on(("awg", "syncconf"), once)
    err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    assert (err.name, err.data["cmd"], err.data["code"]) == ("failed", "awg", 1), err.data
    assert err.data["tail"] == "Line unrecognized: `PrivateKey = <key>'", err.data
    _assert_rolled_back(env, before)


def test_strip_refusal_with_the_key_in_stderr_is_scrubbed_and_rolled_back(env):
    before = dict(env.awg.kernel["awg0"])
    real = env.awg._strip
    n = {"calls": 0}

    def once(argv, stdin):
        n["calls"] += 1
        return Done(1, "", f"awg-quick: bad line PrivateKey={PRIV}") if n["calls"] == 1 else real(argv, stdin)
    env.host.on(("awg-quick", "strip"), once)
    err = env.refusal(env.stub.peer_del, "awg0", K1)
    assert (err.name, err.data["cmd"]) == ("failed", "awg-quick") and "<key>" in err.data["tail"], err.data
    _assert_rolled_back(env, before)


def test_host_timeout_with_the_key_in_its_tail_carries_no_tail(env):
    """Отказ поднял сам хост (таймаут): в его хвосте мог оказаться вывод strip —
    разобранный конфиг с ключом. Такой хвост в отказ не идёт вовсе."""
    env.host.on(("awg-quick", "strip"), ApiError("failed", {"cmd": "awg-quick", "why": "timeout",
                                                            "tail": f"[Interface]\nPrivateKey = {PRIV}"}))
    err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    assert err.data == {"cmd": "awg-quick", "why": "timeout"}, err.data


def test_host_tail_cut_inside_the_key_leaks_no_piece_of_it(env):
    """Хост режет хвост вывода по знакам (`tail`: последние 2000), и при длинном
    конфиге срез может прийтись на середину строки ключа: тогда в хвосте —
    кусок закрытого ключа, короче полного. Кусок тоже секрет: недостающие знаки
    перебираются по открытому ключу."""
    out = env.awg._strip(("awg-quick", "strip", env.path), None).out
    start = out.index(PRIV) + 10                           # срез — через 10 знаков ключа
    long_out = out + "# " + "y" * (2000 - (len(out) - start) - 2)     # конфиг длиной ровно до среза
    host_tail = tail(long_out)
    assert host_tail.startswith(PRIV[10:20]), "сценарий не тот: срез не внутри ключа"
    env.host.on(("awg-quick", "strip"), ApiError("failed", {"cmd": "awg-quick", "why": "timeout",
                                                            "tail": host_tail}))
    env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))


def test_rollback_refused_too_logs_an_error_and_returns_the_first_refusal(env, caplog):
    calls = {"n": 0}

    def refuse(argv, stdin):
        calls["n"] += 1
        return Done(1, "", "first" if calls["n"] == 1 else "second")
    env.host.on(("awg", "syncconf"), refuse)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    assert err.data["tail"] == "first", f"наружу ушёл не исходный отказ: {err.data}"
    assert env.awg.text() == CONF, "прежний текст не возвращён в файл"
    errors = [r for r in caplog.records if r.name == "awgbot.core" and r.levelno == logging.ERROR]
    assert len(errors) == 1 and "awg0" in errors[0].getMessage() and "second" in errors[0].getMessage(), \
        caplog.text
    assert not _leaks(caplog.text)


def test_missing_program_is_unavailable_and_rolled_back(env):
    env.host.on(("awg-quick", "strip"), ApiError("unavailable", {"cmd": "awg-quick"}))
    err = env.refusal(env.stub.peer_put, "awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    assert (err.name, err.data) == ("unavailable", {"cmd": "awg-quick"}), err
    assert env.awg.text() == CONF


# ── два интерфейса и замок ───────────────────────────────────────────────────
def test_two_interfaces_are_changed_independently(env):
    other = f"[Interface]\nPrivateKey = {_key(9)}\nAddress = 10.9.1.1/24\nListenPort = 443\n"
    env.awg.put("awg1", other)
    env.stub.peer_put("awg1", Peer(NEW, PSK, ("10.9.1.9/32",)))
    assert env.awg.text("awg0") == CONF, "правка awg1 тронула awg0"
    assert NEW in env.awg.text("awg1") and NEW not in env.awg.kernel["awg0"]
    assert ("awg", "syncconf", "awg1", "/dev/stdin") in env.host.commands()
    assert env.stub.params("awg1").port == 443 and env.stub.params("awg0").port == 43125


def test_parallel_puts_on_one_interface_lose_no_peer(env):
    """Двадцать добавлений одновременно: каждый пир — в файле и в ядре."""
    real = env.host.read

    def slow(path, **kw):
        data = real(path, **kw)
        time.sleep(0.002)                                  # окно между чтением файла и записью
        return data
    env.host.read = slow
    keys = [_key(1000 + i) for i in range(20)]
    errors = []
    gate = threading.Barrier(len(keys), timeout=10)

    def worker(i, pub):
        try:
            stub = env.client()
            gate.wait()
            stub.peer_put("awg0", Peer(pub, PSK, (f"10.8.1.{100 + i}/32",)))
        except Exception as e:                             # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=worker, args=(i, k)) for i, k in enumerate(keys)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not any(t.is_alive() for t in ts), "поток не закончил в срок"
    assert errors == [], errors
    text = env.awg.text()
    lost = [k for k in keys if k not in text]
    assert lost == [], f"потеряно пиров: {len(lost)}"
    assert set(keys) <= set(env.awg.kernel["awg0"])


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_restart_is_down_then_up_by_config_path(env):
    env.stub.restart("awg0")
    assert env.host.commands() == [("awg-quick", "down", env.path), ("awg-quick", "up", env.path)]
    assert [e.timeout for e in env.runs()] == [QUICK_S, QUICK_S]
    assert env.writes() == []


def test_restart_brings_up_even_when_down_fails(env):
    env.awg.kernel.pop("awg0")                             # интерфейса нет — down честно не срабатывает
    env.stub.restart("awg0")
    assert [c[1] for c in env.host.commands()] == ["down", "up"] and "awg0" in env.awg.kernel


def test_restart_up_failure_is_failed_and_scrubbed(env):
    env.host.on(("awg-quick", "up"), Done(1, "", f"[#] awg setconf awg0 /dev/fd/63\nbad key {PRIV}"))
    err = env.refusal(env.stub.restart, "awg0")
    assert (err.name, err.data["cmd"], err.data["code"]) == ("failed", "awg-quick", 1), err.data


def test_restart_without_config_refuses_before_down():
    e = Env()
    err = e.refusal(e.stub.restart, "awg5")
    assert err.name == "invalid" and e.host.commands() == [], "интерфейс увели вниз без конфига"


# ── проверка значений и допуск ───────────────────────────────────────────────
@pytest.mark.parametrize("name", ["--help", "-x", "", "a" * 16, "awg 0", "awg/0", "../awg0"])
def test_bad_interface_name_never_reaches_the_host(env, name):
    for method, params, call in (
        ("iface.params", {"iface": name}, lambda: env.stub.params(name)),
        ("iface.conf_peers", {"iface": name}, lambda: env.stub.conf_peers(name)),
        ("iface.peer_put", {"iface": name, "peer": {"pub": NEW, "psk": None, "ips": ["10.8.1.9/32"]}},
         lambda: env.stub.peer_put(name, Peer(NEW, None, ("10.8.1.9/32",)))),
        ("iface.peer_del", {"iface": name, "pub": NEW}, lambda: env.stub.peer_del(name, NEW)),
        ("iface.restart", {"iface": name}, lambda: env.stub.restart(name)),
    ):
        with pytest.raises(ValueError):
            call()
        with pytest.raises(RemoteError) as ei:
            env.ip.call(method, params)
        assert ei.value.name == "invalid", (method, ei.value)
    assert env.host.events == [], f"{name!r} дошло до хоста: {env.host.commands()}"


@pytest.mark.parametrize("peer", [
    {"pub": "not-a-key", "psk": None, "ips": ["10.8.1.9/32"]},
    {"pub": NEW, "psk": "short", "ips": ["10.8.1.9/32"]},
    {"pub": NEW, "psk": None, "ips": ["10.8.1.9/24"]},
    {"pub": NEW, "psk": None, "ips": ["fd00::9/128"]},
    {"pub": NEW, "psk": None, "ips": ["10.8.1.9/32\n[Peer]"]},
    {"pub": NEW, "psk": None, "ips": [f"10.8.{i}.0/24" for i in range(17)]},
])
def test_bad_peer_is_invalid_before_the_host(env, peer):
    """Ключ, адрес или их число не по форме — `invalid` у кодека: в конфиг не
    уходит ни строка, собранная из чужого текста, ни лишний блок."""
    with pytest.raises(RemoteError) as ei:
        env.ip.call("iface.peer_put", {"iface": "awg0", "peer": peer})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [] and env.awg.text() == CONF


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [
    ("iface.peer_put", {"iface": "awg0", "peer": {"pub": NEW, "psk": None, "ips": ["10.8.1.9/32"]}}),
    ("iface.peer_del", {"iface": "awg0", "pub": K1}),
    ("iface.restart", {"iface": "awg0"}),
    ("iface.params", {"iface": "awg0"}),
    ("iface.conf_peers", {"iface": "awg0"}),
])
def test_other_classes_have_no_interface_operations(env, cls, method, params):
    """Гость, открытие резерва и терминал интерфейс не правят и не читают: отказ
    тот же, что у несуществующей операции, хост не тронут."""
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op" and ei.value.data.get("op") == method, ei.value
    assert env.host.events == [] and env.awg.text() == CONF


# ── закрытый ключ — ни в одном ответе ────────────────────────────────────────
def test_no_answer_of_any_operation_carries_the_private_key(env):
    env.awg.live[K1] = ("203.0.113.5:40000", 1762400000, 10, 20)
    answers = [env.stub.show("awg0"), env.stub.params("awg0"), env.stub.conf_peers("awg0"),
               env.stub.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",))), env.stub.peer_del("awg0", NEW),
               env.stub.restart("awg0")]
    assert not _leaks(repr(answers)), answers


# ── второй адрес интерфейса ──────────────────────────────────────────────────
# Адрес ответчика кворума — адрес интерфейса с маской линии (биты хоста есть),
# ровно то, что передаёт сервис (`probenet.responder_cidr`).

RESP = probenet.responder_cidr("a")
WITH_RESP = CONF.replace("Address = 10.8.1.1/24\n", f"Address = 10.8.1.1/24\nAddress = {RESP}\n")
IP_REPLACE = ("ip", "addr", "replace", RESP, "dev", "awg0")
IP_DEL = ("ip", "addr", "del", RESP, "dev", "awg0")


def test_addrs_are_the_address_lines_of_the_file_as_written(env):
    env.awg.put("awg0", CONF.replace("Address = 10.8.1.1/24\n",
                                     f"Address = 10.8.1.1/24, fd00::1/64\nAddress = {RESP} # кворум\n"))
    got = env.stub.addrs("awg0")
    assert got == ("10.8.1.1/24, fd00::1/64", f"{RESP} # кворум"), got
    assert env.host.events == [], "чтение адресов позвало программу или записало файл"
    assert not _leaks(repr(got))


def test_addrs_of_an_unknown_interface_is_invalid(env):
    err = env.refusal(env.stub.addrs, "awg7")
    assert (err.name, err.data) == ("invalid", {"path": "iface", "why": "unknown"}), err


def test_responder_address_is_accepted_by_addr_put_and_addr_del(env):
    """Сервис передаёт адрес ответчика как адрес интерфейса (`169.254.88.1/26`),
    а не как сеть: договор, который такой адрес отвергает, оставляет кворум без
    ответчика — второй адрес не встаёт ни в конфиг, ни на интерфейс, и голоса
    через AWG основы не проходят."""
    assert env.stub.addr_put("awg0", RESP) is True, "второй адрес не поставлен"
    assert env.stub.addr_del("awg0", RESP) is True, "второй адрес не снят"


def test_addr_put_writes_backup_then_file_then_sets_the_live_address_without_syncconf(env):
    """Адреса `syncconf` не ставит: ядро не трогается, адрес — `ip addr replace`."""
    kernel = dict(env.awg.kernel["awg0"])
    assert env.stub.addr_put("awg0", RESP) is True
    ev = env.host.events
    assert [(e.kind, e.path or e.argv) for e in ev] == [
        ("write", env.path + ".bak"), ("write", env.path), ("run", IP_REPLACE)], ev
    assert ev[0].data == CONF.encode() and ev[0].mode == 0o600, "в .bak не прежний текст или не 0600"
    assert ev[1].data == WITH_RESP.encode() and ev[1].mode == 0o600, "новый текст не тот или права не 0600"
    assert ev[2].timeout == READ_S and ev[2].stdin is None
    assert env.awg.synced == [] and env.awg.kernel["awg0"] == kernel, "правка адреса тронула пиров ядра"


def test_addr_put_text_is_the_previous_with_second(env):
    from awgbot.infra.awg import addrs
    env.stub.addr_put("awg0", RESP)
    assert env.awg.text() == addrs.with_second(CONF, RESP)[0]


def test_addr_put_again_leaves_the_file_but_sets_the_live_address_again(env):
    """Интерфейс могли поднять до строки: `ip addr replace` — каждый раз, а
    конфиг — один раз."""
    env.stub.addr_put("awg0", RESP)
    n = len(env.host.events)
    assert env.stub.addr_put("awg0", RESP) is False
    assert [(e.kind, e.argv) for e in env.host.events[n:]] == [("run", IP_REPLACE)], env.host.events[n:]
    assert env.awg.text() == WITH_RESP


def test_addr_del_drops_the_line_and_the_live_address(env):
    env.awg.put("awg0", WITH_RESP)
    assert env.stub.addr_del("awg0", RESP) is True
    ev = env.host.events
    assert [(e.kind, e.path or e.argv) for e in ev] == [
        ("write", env.path + ".bak"), ("write", env.path), ("run", IP_DEL)], ev
    assert ev[0].data == WITH_RESP.encode() and ev[1].data == CONF.encode()
    assert ev[0].mode == ev[1].mode == 0o600
    assert env.awg.synced == []


def test_addr_del_of_an_absent_line_leaves_the_file_and_still_drops_the_live_address(env):
    assert env.stub.addr_del("awg0", RESP) is False
    assert [(e.kind, e.argv) for e in env.host.events] == [("run", IP_DEL)], env.host.events
    assert env.awg.text() == CONF


def test_addr_put_on_a_config_without_address_does_not_write(env):
    bare = f"[Interface]\nPrivateKey = {PRIV}\nListenPort = 43125\n"
    env.awg.put("awg0", bare)
    assert env.stub.addr_put("awg0", RESP) is False
    assert env.writes() == [] and env.awg.text() == bare


@pytest.mark.parametrize("answer", [
    Done(2, "", "RTNETLINK answers: Cannot assign requested address"),
    Done(1, "", "Error: ipv4: Address not found."),
    ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}),
    ApiError("unavailable", {"cmd": "ip"}),
], ids=["code_2", "code_1", "timeout", "no_program"])
@pytest.mark.parametrize("op, start, want", [("addr_put", CONF, WITH_RESP), ("addr_del", WITH_RESP, CONF)])
def test_a_failing_ip_is_not_a_refusal_and_the_file_stays_changed(env, answer, op, start, want):
    """Конфиг — источник истины: интерфейс поднимут из него. Отказ `ip` (код,
    таймаут, нет программы) не отменяет правку файла и не становится отказом
    операции — как у прежнего пути, где `ip` не отработал молча."""
    env.awg.put("awg0", start)
    env.host.on(("ip", "addr"), answer)
    assert getattr(env.stub, op)("awg0", RESP) is True
    assert env.awg.text() == want


@pytest.mark.parametrize("op", ["addr_put", "addr_del"])
def test_address_change_without_a_config_is_invalid_and_ip_is_not_called(op):
    e = Env()
    err = e.refusal(getattr(e.stub, op), "awg5", RESP)
    assert (err.name, err.data) == ("invalid", {"path": "iface", "why": "unknown"}), err
    assert e.host.events == [], f"без конфига ушло на хост: {e.host.commands()}"


def test_unreadable_config_is_failed_read_and_ip_is_not_called(env):
    def broken(path, **kw):
        raise PermissionError(13, "Permission denied", path)
    env.host.read = broken
    err = env.refusal(env.stub.addr_put, "awg0", RESP)
    assert (err.name, err.data) == ("failed", {"why": "read"}), err
    assert env.host.events == []


@pytest.mark.parametrize("cidr", ["garbage", "", "fd00::1/64", f"{RESP}\nAddress = 10.0.0.1/8",
                                  "169.254.88.1/33", "169.254.88.1/26 # x", " 169.254.88.1/26"])
@pytest.mark.parametrize("op", ["addr_put", "addr_del"])
def test_bad_cidr_is_invalid_before_the_host(env, op, cidr):
    """Строка уходит в конфиг и аргументом `ip`: не адрес IPv4 с маской — отказ
    кодека, ни строки в файле, ни команды."""
    with pytest.raises(RemoteError) as ei:
        env.ip.call(f"iface.{op}", {"iface": "awg0", "cidr": cidr})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [] and env.awg.text() == CONF


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [
    ("iface.addrs", {"iface": "awg0"}),
    ("iface.addr_put", {"iface": "awg0", "cidr": RESP}),
    ("iface.addr_del", {"iface": "awg0", "cidr": RESP}),
])
def test_other_classes_have_no_address_operations(env, cls, method, params):
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op" and ei.value.data.get("op") == method, ei.value
    assert env.host.events == [] and env.awg.text() == CONF


def test_address_and_peer_changes_on_one_interface_share_the_lock(env):
    """Правка адреса и правка пира — чтение файла, затем запись: без общего
    замка одна затирает другую (пир устройства или адрес ответчика пропадает
    из конфига, и следующий подъём интерфейса его не вернёт)."""
    real = env.host.read

    def slow(path, **kw):
        data = real(path, **kw)
        time.sleep(0.002)                                  # окно между чтением файла и записью
        return data
    env.host.read = slow
    keys = [_key(2000 + i) for i in range(12)]
    jobs = [("peer", i, k) for i, k in enumerate(keys)] + [("addr", 0, RESP)]
    errors = []
    gate = threading.Barrier(len(jobs), timeout=10)

    def worker(kind, i, value):
        try:
            stub = env.client()
            gate.wait()
            if kind == "addr":
                stub.addr_put("awg0", value)
            else:
                stub.peer_put("awg0", Peer(value, PSK, (f"10.8.1.{150 + i}/32",)))
        except Exception as e:                             # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=worker, args=j) for j in jobs]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not any(t.is_alive() for t in ts), "поток не закончил в срок"
    assert errors == [], errors
    text = env.awg.text()
    lost = [k for k in keys if k not in text]
    assert lost == [] and f"Address = {RESP}\n" in text, f"потеряно пиров: {len(lost)}, адрес: {RESP in text}"


def test_no_answer_of_the_address_operations_carries_the_private_key(env):
    answers = [env.stub.addrs("awg0"), env.stub.addr_put("awg0", RESP), env.stub.addr_del("awg0", RESP)]
    assert not _leaks(repr(answers)), answers


# ── замки интерфейсов: только для тех, чей конфиг есть ───────────────────────
def test_commands_on_unknown_interfaces_leave_no_lock_behind():
    """Команды правки с выдуманными, всякий раз новыми именами (`IfName` по
    форме, конфига нет) отказывают `invalid{iface: unknown}` и не оставляют
    по замку на имя: иначе память core росла бы без предела от одного
    агента, перебирающего имена. Хост при этом не трогается."""
    from awgbot.core.iface.ops import Iface
    host = FakeHost()
    Awg(host).put("awg0", CONF)
    ops = Iface(host)
    n = len(host.events)
    calls = (lambda name: ops.peer_put(name, Peer(NEW, PSK, ("10.8.1.9/32",))),
             lambda name: ops.peer_del(name, K1), lambda name: ops.addr_put(name, RESP),
             lambda name: ops.addr_del(name, RESP), ops.restart)
    for i in range(200):
        with pytest.raises(ApiError) as ei:
            calls[i % len(calls)](f"awg{i + 1}")
        assert (ei.value.name, ei.value.data) == ("invalid", {"path": "iface", "why": "unknown"}), ei.value
    assert ops._locks == {}, f"замки по несуществующим интерфейсам: {len(ops._locks)}"
    assert host.events[n:] == [], "к хосту ушла команда по несуществующему интерфейсу"
    assert ops.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",))) is True
    assert list(ops._locks) == ["awg0"], ops._locks


def test_the_lock_of_an_existing_interface_is_one_and_the_same(env):
    """Замок существующего интерфейса заводится один раз и потом тот же:
    правки пиров и адресов одного интерфейса идут друг за другом."""
    from awgbot.core.iface.ops import Iface
    ops = Iface(env.host)
    first = ops._lock("awg0")
    assert ops._lock("awg0") is first


# ── занятые адреса: строки AllowedIPs всех пиров ─────────────────────────────
def test_allowed_gives_every_peer_line_as_written_and_reads_no_program(env):
    """`allowed` — строки `AllowedIPs` всех пиров конфига, как записаны (IPv6 и
    все адреса строки — тоже): по ним агент считает занятые адреса. Только
    чтение файла: ни программы, ни записи."""
    assert env.stub.allowed("awg0") == ("10.8.1.2/32, fd00::2/128", "10.8.1.3/32")
    assert env.runs() == [] and env.writes() == [], env.host.events


def test_allowed_counts_a_peer_whose_key_is_out_of_shape():
    """Пир с ключом не по форме (испорчен руками) `conf_peers` не отдаёт, но
    его адрес в конфиге занят: выдай его новому устройству — два пира с одним
    адресом, у одного связи нет."""
    conf = CONF + f"\n[Peer]\nPublicKey = {K1[:20]}\nAllowedIPs = 10.8.1.9/32\n"
    env = Env(conf)
    assert "10.8.1.9/32" in env.stub.allowed("awg0"), env.stub.allowed("awg0")
    assert all(p.pub != K1[:20] for p in env.stub.conf_peers("awg0")), "испорченный ключ отдан как пир"


def test_allowed_carries_no_key_and_no_interface_lines(env):
    """Ни закрытого ключа, ни `Address` интерфейса, ни общих ключей пиров —
    только значения строк `AllowedIPs`."""
    got = repr(env.stub.allowed("awg0"))
    assert not _leaks(got) and PSK not in got and "10.8.1.1/24" not in got, got


@pytest.mark.parametrize("name", ["awg9", "all", "interfaces"])
def test_allowed_of_an_interface_without_a_config_is_unknown(env, name):
    with pytest.raises(RemoteError) as ei:
        env.stub.allowed(name)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "iface", "why": "unknown"}), ei.value
    assert env.runs() == []
