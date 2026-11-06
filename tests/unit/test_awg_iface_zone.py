"""Интерфейс гостевого экземпляра: прежний путь (infra/awg/iface_zone.py).

Гостевой экземпляр к core хоста не ходит — пиров, параметры и состояние
своего клона он читает и правит сам, прежними командами. Здесь те же
проверки, что были у этих функций до переезда на core (exec-обёртки с
замоканными примитивами `_exec`/`_exec_sh`/`read_file`), но в гостевом
режиме, и сторож: ни одного вызова core из гостя.

Цена ошибки: гость, ушедший в core, правит конфиг и ядро самого хоста —
пиры основы ложатся на интерфейс резерва (или наоборот), параметры для
конфигов устройств берутся с чужого интерфейса.
"""
import subprocess

import pytest

from awgbot.common import config
from awgbot.infra import awg

pytestmark = pytest.mark.unit

_VALID_PUB = "A" * 43 + "="            # проходит _RE_PUBKEY


def _cp(stdout=b"", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


@pytest.fixture(autouse=True)
def guest(monkeypatch, core_inproc):
    """Каждый тест — в гостевом режиме, и ни один не доходит до core хоста."""
    monkeypatch.setattr(config, "GUEST", True)
    yield
    assert core_inproc.calls == [], f"гость позвал core хоста: {core_inproc.calls}"


# ── состояние ────────────────────────────────────────────────────────────────
def test_show_dump_parses(monkeypatch):
    dump = ("IFACE_PRIV\tIFACE_PUB\t43125\toff\n"
            "pubkey\tpsk\t1.2.3.4:51820\t10.8.0.2/32\t1700000000\t100\t200\t25\n")
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(dump.encode()))
    peers = awg.show_dump()
    assert peers and peers[0]["rx"] == 100 and peers[0]["tx"] == 200


def test_awg_responding(monkeypatch):
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp())
    assert awg.awg_responding() is True

    def boom(args, **k):
        raise awg.AwgError("no daemon")
    monkeypatch.setattr(awg, "_exec", boom)
    assert awg.awg_responding() is False


# ── add_peer / remove_peer (оркестрация конфига) ─────────────────────────────
def _stub_conf_io(monkeypatch, conf_holder):
    monkeypatch.setattr(awg, "read_file", lambda p: conf_holder["conf"])
    monkeypatch.setattr(awg, "write_file", lambda p, c: conf_holder.__setitem__("conf", c))
    # Сигнатуры ровно как у настоящих: интерфейс необязателен, но принимается.
    # Двойник без него молча разошёлся бы с боевым кодом ровно на той правке,
    # ради которой интерфейс и появился.
    monkeypatch.setattr(awg, "_backup_conf", lambda iface=None: None)
    monkeypatch.setattr(awg, "apply_config", lambda iface=None: None)


def test_add_peer_appends_and_applies(monkeypatch):
    holder = {"conf": "[Interface]\nPrivateKey = X\nListenPort = 51820\n"}
    _stub_conf_io(monkeypatch, holder)
    psk = "B" * 43 + "="
    awg.add_peer(_VALID_PUB, psk, "10.8.0.7")
    assert _VALID_PUB in holder["conf"] and "10.8.0.7/32" in holder["conf"]


def test_add_peer_idempotent(monkeypatch):
    existing = f"[Interface]\nPrivateKey = X\n\n[Peer]\nPublicKey = {_VALID_PUB}\nAllowedIPs = 10.8.0.7/32\n"
    holder = {"conf": existing}
    _stub_conf_io(monkeypatch, holder)
    awg.add_peer(_VALID_PUB, "B" * 43 + "=", "10.8.0.8")
    assert holder["conf"] == existing                       # дубликат не добавлен


def test_remove_peer_drops_block(monkeypatch):
    conf = f"[Interface]\nPrivateKey = X\n\n[Peer]\nPublicKey = {_VALID_PUB}\nAllowedIPs = 10.8.0.7/32\n"
    holder = {"conf": conf}
    _stub_conf_io(monkeypatch, holder)
    awg.remove_peer(_VALID_PUB)
    assert _VALID_PUB not in holder["conf"]


def test_remove_peer_idempotent(monkeypatch):
    conf = "[Interface]\nPrivateKey = X\n"
    holder = {"conf": conf}
    _stub_conf_io(monkeypatch, holder)
    awg.remove_peer(_VALID_PUB)
    assert holder["conf"] == conf


# ── read_server_params (кэш/инвалидация) ─────────────────────────────────────
def test_read_server_params_caches_and_invalidates(monkeypatch):
    sep = awg._SEP
    payload = ("[Interface]\nListenPort = 51820\nPrivateKey = SRVPRIV==\n"
               + sep + "PSK==").encode()
    calls = {"n": 0}

    def fake_sh(script, *a, **k):
        calls["n"] += 1
        return _cp(payload)
    monkeypatch.setattr(awg, "_exec_sh", fake_sh)
    monkeypatch.setattr(awg, "pubkey_of", lambda priv: "SRVPUB==")
    awg.invalidate_server_params()
    r1 = awg.read_server_params()
    assert r1["listen_port"] == 51820 and r1["server_pubkey"] == "SRVPUB=="
    awg.read_server_params()                                # в пределах TTL → кэш
    assert calls["n"] == 1
    awg.read_server_params(force=True)                      # форс → новый exec
    assert calls["n"] == 2
    awg.invalidate_server_params()
    awg.read_server_params()
    assert calls["n"] == 3
    awg.invalidate_server_params()


def test_server_pubkey_is_derived_not_read_from_a_file(monkeypatch):
    """Публичный ключ сервера обязан выводиться из PrivateKey живого конфига.

    Пока его брали из wireguard_server_public_key.key (отдельного файла),
    файл и конфиг могли разойтись: смена серверного ключа без правки
    файла разослала бы всем конфиги с ЧУЖИМ публичным ключом, и заметили бы это
    только при первом переподключении.
    """
    sep = awg._SEP
    monkeypatch.setattr(awg, "_exec_sh", lambda script, *a, **k: _cp(
        ("[Interface]\nPrivateKey = THEPRIV==\nListenPort = 443\n" + sep + "PSK==").encode()))
    monkeypatch.setattr(awg, "pubkey_of",
                        lambda priv: "DERIVED" if priv == "THEPRIV==" else "WRONG")
    awg.invalidate_server_params()
    assert awg.read_server_params()["server_pubkey"] == "DERIVED"
    awg.invalidate_server_params()


def test_server_params_refuse_conf_without_private_key(monkeypatch):
    """Нет PrivateKey — отказ, а не пустой публичный ключ в конфигах пользователей."""
    sep = awg._SEP
    monkeypatch.setattr(awg, "_exec_sh", lambda script, *a, **k: _cp(
        ("[Interface]\nListenPort = 443\n" + sep + "PSK==").encode()))
    awg.invalidate_server_params()
    with pytest.raises(awg.AwgError, match="PrivateKey"):
        awg.read_server_params()
    awg.invalidate_server_params()


def test_server_params_are_cached_per_interface(monkeypatch):
    """Кэш параметров — ПО интерфейсу.

    Общий кэш отдавал бы параметры старого сервера для конфигов нового: чужой
    порт, чужой серверный ключ, чужая обфускация. Отказ молчаливый — превью
    выглядит нормально, а не подключается никто. Это опаснее всех прочих мест,
    где интерфейс имеет значение.
    """
    from awgbot.common import config
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", "/opt/awg")
    monkeypatch.setattr(config, "CONF_PATH", "/opt/awg/awg0.conf")
    monkeypatch.setattr(config, "PSK_PATH", "/opt/awg/psk")
    monkeypatch.setattr(awg, "pubkey_of", lambda priv: f"pub-of-{priv}")

    confs = {
        "/opt/awg/awg0.conf": "[Interface]\nPrivateKey = OLD\nListenPort = 42755\nJc = 4\n",
        "/opt/awg/awg1.conf": "[Interface]\nPrivateKey = NEW\nListenPort = 443\nJc = 9\n",
    }

    def fake_exec_sh(script, *args, **kw):
        path = [p for p in confs if p in args][0]          # путь — аргументом сценария, не в его тексте
        import types
        return types.SimpleNamespace(
            stdout=(confs[path] + awg._SEP + "PSK==").encode())

    monkeypatch.setattr(awg, "_exec_sh", fake_exec_sh)
    awg.invalidate_server_params()

    old = awg.read_server_params()
    new = awg.read_server_params(iface="awg1")
    assert old["listen_port"] == 42755 and new["listen_port"] == 443
    assert old["server_pubkey"] != new["server_pubkey"], "серверный ключ взят от чужого интерфейса"
    assert old["obfuscation"]["Jc"] == "4" and new["obfuscation"]["Jc"] == "9"

    # повторный вызов идёт из кэша своего интерфейса, не подменяя соседний
    assert awg.read_server_params()["listen_port"] == 42755
    awg.invalidate_server_params("awg1")
    assert awg.read_server_params()["listen_port"] == 42755, "сброс соседа затронул чужой кэш"
    awg.invalidate_server_params()


def test_remove_peer_touches_the_named_interface(monkeypatch):
    """Удаление идёт по conf УКАЗАННОГО интерфейса.

    Во время переезда старый пир живёт в конфиге старого интерфейса. Удаление по
    дефолтному пути оставило бы его работать: человек видит устройство удалённым,
    а доступ у него остался.
    """
    from awgbot.common import config
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", "/opt/awg")
    monkeypatch.setattr(config, "CONF_PATH", "/opt/awg/awg0.conf")
    files = {
        "/opt/awg/awg0.conf": f"[Interface]\nPrivateKey = X\n\n[Peer]\nPublicKey = {_VALID_PUB}\nAllowedIPs = 10.8.1.5/32\n",
        "/opt/awg/awg1.conf": f"[Interface]\nPrivateKey = Y\n\n[Peer]\nPublicKey = {_VALID_PUB}\nAllowedIPs = 10.9.1.5/32\n",
    }
    applied: list = []
    monkeypatch.setattr(awg, "read_file", lambda p: files[p])
    monkeypatch.setattr(awg, "write_file", lambda p, c: files.__setitem__(p, c))
    monkeypatch.setattr(awg, "_backup_conf", lambda iface=None: None)
    monkeypatch.setattr(awg, "apply_config", lambda iface=None: applied.append(iface))

    awg.remove_peer(_VALID_PUB, iface="awg1")
    assert _VALID_PUB not in files["/opt/awg/awg1.conf"]
    assert _VALID_PUB in files["/opt/awg/awg0.conf"], "снесли пира на чужом интерфейсе"
    assert applied == ["awg1"], "применили конфиг не того интерфейса"


def test_occupied_ips_come_from_the_zone_conf_file(monkeypatch):
    """Занятые адреса гость берёт из своего конфига прежним разбором: аллокатор
    резерва не видит пиров хоста и не выдаёт адрес, занятый в зоне."""
    seen = []
    conf = (f"[Interface]\nPrivateKey = X\nAddress = 10.8.1.1/24\n\n"
            f"[Peer]\nPublicKey = {_VALID_PUB}\nAllowedIPs = 10.8.1.5/32\n")
    monkeypatch.setattr(awg, "read_file", lambda p: seen.append(p) or conf)
    assert awg.read_occupied_ips() == {"10.8.1.5"}
    assert seen == [config.CONF_PATH], seen
