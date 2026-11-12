"""Интерфейс гостевого экземпляра: прежний путь (infra/awg/iface_zone.py).

Гостевой экземпляр к core хоста не ходит — пиров, параметры и состояние
своего клона он читает и правит сам, прежними командами — исполнителем зоны
(`infra/zonexec.py`), файлы — кодом. Здесь те же проверки, что были у этих
функций до переезда на core (подменён запуск программ зоны и чтение файлов),
но в гостевом режиме, и сторож: ни одного вызова core из гостя.

Цена ошибки: гость, ушедший в core, правит конфиг и ядро самого хоста —
пиры основы ложатся на интерфейс резерва (или наоборот), параметры для
конфигов устройств берутся с чужого интерфейса.
"""
import pytest

from awgbot.common import config
from awgbot.infra import awg
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit

_VALID_PUB = "A" * 43 + "="            # проходит _RE_PUBKEY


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
    ZoneRuns(monkeypatch).on(("awg", "show"), (0, dump.encode(), b""))
    peers = awg.show_dump()
    assert peers and peers[0]["rx"] == 100 and peers[0]["tx"] == 200


def test_awg_responding(monkeypatch):
    zone = ZoneRuns(monkeypatch)
    assert awg.awg_responding() is True
    zone.on(("awg", "show"), (1, b"", b"Unable to access interface: No such device"))
    assert awg.awg_responding() is False
    zone.on(("awg", "show"), FileNotFoundError(2, "awg"))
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
def _files(monkeypatch, files):
    """Файлы зоны гостя в памяти: путь → текст; чтение — журналом."""
    seen = []

    def read(path):
        seen.append(path)
        if path not in files:
            raise awg.AwgError(f"Файл не читается: {path}")
        return files[path]
    monkeypatch.setattr(awg, "read_file", read)
    return seen


def test_read_server_params_caches_and_invalidates(monkeypatch):
    seen = _files(monkeypatch, {str(config.CONF_PATH): "[Interface]\nListenPort = 51820\nPrivateKey = SRVPRIV==\n",
                                str(config.PSK_PATH): "PSK=="})
    calls = {"n": 0}
    real = awg.read_file

    def counting(path):
        calls["n"] += path == str(config.CONF_PATH)
        return real(path)
    monkeypatch.setattr(awg, "read_file", counting)
    monkeypatch.setattr(awg, "pubkey_of", lambda priv: "SRVPUB==")
    awg.invalidate_server_params()
    r1 = awg.read_server_params()
    assert r1["listen_port"] == 51820 and r1["server_pubkey"] == "SRVPUB=="
    awg.read_server_params()                                # в пределах TTL → кэш
    assert calls["n"] == 1
    awg.read_server_params(force=True)                      # форс → новое чтение
    assert calls["n"] == 2
    awg.invalidate_server_params()
    awg.read_server_params()
    assert calls["n"] == 3
    assert seen.count(str(config.PSK_PATH)) == 3, "общий ключ читается вместе с конфигом"
    awg.invalidate_server_params()


def test_server_pubkey_is_derived_not_read_from_a_file(monkeypatch):
    """Публичный ключ сервера обязан выводиться из PrivateKey живого конфига.

    Пока его брали из wireguard_server_public_key.key (отдельного файла),
    файл и конфиг могли разойтись: смена серверного ключа без правки
    файла разослала бы всем конфиги с ЧУЖИМ публичным ключом, и заметили бы это
    только при первом переподключении.
    """
    _files(monkeypatch, {str(config.CONF_PATH): "[Interface]\nPrivateKey = THEPRIV==\nListenPort = 443\n",
                         str(config.PSK_PATH): "PSK=="})
    monkeypatch.setattr(awg, "pubkey_of",
                        lambda priv: "DERIVED" if priv == "THEPRIV==" else "WRONG")
    awg.invalidate_server_params()
    assert awg.read_server_params()["server_pubkey"] == "DERIVED"
    awg.invalidate_server_params()


def test_server_params_refuse_conf_without_private_key(monkeypatch):
    """Нет PrivateKey — отказ, а не пустой публичный ключ в конфигах пользователей."""
    _files(monkeypatch, {str(config.CONF_PATH): "[Interface]\nListenPort = 443\n", str(config.PSK_PATH): "PSK=="})
    awg.invalidate_server_params()
    with pytest.raises(awg.AwgError, match="PrivateKey"):
        awg.read_server_params()
    awg.invalidate_server_params()


def test_an_unreadable_conf_is_refused_by_the_key_and_an_unreadable_psk_by_the_read(monkeypatch):
    """Как при чтении обоих файлов одним сценарием оболочки: нечитаемый конфиг —
    пустой (отказ словами о закрытом ключе), нечитаемый общий ключ — отказ чтения."""
    _files(monkeypatch, {str(config.PSK_PATH): "PSK=="})
    awg.invalidate_server_params()
    with pytest.raises(awg.AwgError, match="PrivateKey"):
        awg.read_server_params()
    _files(monkeypatch, {str(config.CONF_PATH): "[Interface]\nPrivateKey = THEPRIV==\n"})
    monkeypatch.setattr(awg, "pubkey_of", lambda priv: "DERIVED")
    with pytest.raises(awg.AwgError) as ei:
        awg.read_server_params()
    assert str(config.PSK_PATH) in str(ei.value) and "PrivateKey" not in str(ei.value)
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

    _files(monkeypatch, {**confs, "/opt/awg/psk": "PSK=="})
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
