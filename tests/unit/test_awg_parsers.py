"""Unit: чистые парсеры awgbot.infra.awg — разбор awg0.conf / dump / валидация.

Сервер не нужен: тестируем только текстовые парсеры (код сам помечает их как
«тестируются без сервера»).
"""
import pytest

from awgbot.infra import awg

pytestmark = pytest.mark.unit

# 43 base64-символа + '=' — валидный WG-pubkey по формату _RE_PUBKEY.
PUB1 = "A" * 43 + "="
PUB2 = "B" * 43 + "="

_INTERFACE = """\
[Interface]
Address = 10.8.1.0/24
ListenPort = 43125
PrivateKey = SERVERPRIV
Jc = 4
Jmin = 40
Jmax = 70
S1 = 0
S2 = 0
# I1 = <b 0x...>
# I2 =
"""

_CONF = _INTERFACE + """\

[Peer]
PublicKey = {p1}
PresharedKey = PSK1
AllowedIPs = 10.8.1.1/32

[Peer]
PublicKey = {p2}
PresharedKey = PSK2
AllowedIPs = 10.8.1.2/32
""".format(p1=PUB1, p2=PUB2)


# ── _extract_param ───────────────────────────────────────────────────────────
def test_extract_param_plain_and_commented_and_missing():
    assert awg._extract_param(_INTERFACE, "Jc") == "4"
    assert awg._extract_param(_INTERFACE, "ListenPort") == "43125"
    assert awg._extract_param(_INTERFACE, "I1") == "<b 0x...>"   # закомментированный — берём значение
    assert awg._extract_param(_INTERFACE, "I2") == ""            # закомментированный пустой
    assert awg._extract_param(_INTERFACE, "Nonexistent") is None


def test_parse_interface_params():
    p = awg.parse_interface_params(_INTERFACE)
    assert p["Jc"] == "4" and p["Jmin"] == "40" and p["Jmax"] == "70"
    assert p["ListenPort"] == "43125"
    assert "S1" in p and "S2" in p


# ── parse_occupied_ips ───────────────────────────────────────────────────────
def test_parse_occupied_ips():
    assert awg.parse_occupied_ips(_CONF) == {"10.8.1.1", "10.8.1.2"}


def test_parse_occupied_ips_empty_conf():
    assert awg.parse_occupied_ips(_INTERFACE) == set()


# ── parse_dump ───────────────────────────────────────────────────────────────
def test_parse_dump_full_and_short():
    dump = "\t".join(["IFACE_PRIV", "IFACE_PUB", "43125", "off"]) + "\n"
    # полный: pub psk endpoint allowed handshake rx tx keepalive
    dump += "\t".join([PUB1, "PSK1", "1.2.3.4:51820", "10.8.1.1/32",
                       "1720000000", "1000", "2000", "25"]) + "\n"
    # краткий: не подключался — endpoint (none), нет handshake/rx/tx
    dump += "\t".join([PUB2, "PSK2", "(none)", "10.8.1.2/32", "0"]) + "\n"
    peers = awg.parse_dump(dump)
    assert len(peers) == 2
    a, b = peers
    assert a["public_key"] == PUB1 and a["address"] == "10.8.1.1"
    assert a["endpoint"] == "1.2.3.4:51820"
    assert a["last_handshake"] == 1720000000 and a["rx"] == 1000 and a["tx"] == 2000
    assert b["endpoint"] is None
    assert b["last_handshake"] is None and b["rx"] == 0 and b["tx"] == 0


def test_parse_dump_zero_handshake_is_none():
    dump = "IFACE\n" + "\t".join([PUB1, "PSK", "1.2.3.4:5", "10.8.1.1/32",
                                  "0", "0", "0", "25"]) + "\n"
    assert awg.parse_dump(dump)[0]["last_handshake"] is None


def test_parse_dump_skips_interface_line_and_blanks():
    assert awg.parse_dump("IFACE_ONLY\n\n") == []


# ── _split_conf / _build_conf (round-trip) ───────────────────────────────────
def test_split_conf_header_and_peers():
    header, peers = awg._split_conf(_CONF)
    assert header.startswith("[Interface]")
    assert "[Peer]" not in header
    assert [p["pubkey"] for p in peers] == [PUB1, PUB2]
    assert peers[0]["lines"][0] == "[Peer]"


def test_split_conf_no_peers():
    header, peers = awg._split_conf(_INTERFACE)
    assert peers == []
    assert header.startswith("[Interface]")


def test_build_conf_roundtrip_normalized():
    header, peers = awg._split_conf(_CONF)
    rebuilt = awg._build_conf(header, peers)
    # повторный разбор даёт те же пиры (нормализация пустых строк устойчива)
    h2, p2 = awg._split_conf(rebuilt)
    assert [p["pubkey"] for p in p2] == [PUB1, PUB2]
    assert rebuilt.endswith("\n") and "\n\n\n" not in rebuilt   # без тройных пустот


def test_build_conf_no_peers():
    assert awg._build_conf(_INTERFACE, []).endswith("\n")


def test_peer_block_shape():
    blk = awg._peer_block(PUB1, "PSKX", "10.8.1.9")
    assert blk["pubkey"] == PUB1
    assert blk["lines"][0] == "[Peer]"
    assert "AllowedIPs = 10.8.1.9/32" in blk["lines"]


# ── валидаторы ───────────────────────────────────────────────────────────────
def test_validate_key():
    assert awg._validate_key(PUB1) == PUB1
    with pytest.raises(awg.AwgError):
        awg._validate_key("too-short")
    with pytest.raises(awg.AwgError):
        awg._validate_key("A" * 44)          # нет '=' в конце


def test_validate_ip():
    assert awg._validate_ip("10.8.1.5") == "10.8.1.5"
    for bad in ("999.1.1.1", "10.8.1", "10.8.1.1.1", "abc"):
        with pytest.raises(awg.AwgError):
            awg._validate_ip(bad)


# ── detect_topology: автодетект порта/подсети из живого конфига ──────────────
def _mock_conf(monkeypatch, tmp_path, *, conf=None):
    """Конфиг интерфейса — файлом (его читают без программы); `conf=None` — файла нет."""
    from awgbot.common import config as _config
    path = tmp_path / "awg0.conf"
    if conf is not None:
        path.write_text(conf, encoding="utf-8")
    monkeypatch.setattr(_config, "CONF_PATH", str(path))


def test_detect_topology_reads_port_and_subnet(monkeypatch, tmp_path):
    _mock_conf(monkeypatch, tmp_path, conf=(
        "[Interface]\nPrivateKey = X\nAddress = 10.66.66.0/24\nListenPort = 51899\n\n"
        "[Peer]\nAllowedIPs = 10.66.66.7/32\n"))
    t = awg.detect_topology()
    assert t == {"listen_port": 51899,
                 "subnet_prefix": "10.66.66",
                 "subnet_cidr": "10.66.66.0/24"}


def test_detect_topology_standard_values(monkeypatch, tmp_path):
    _mock_conf(monkeypatch, tmp_path, conf="[Interface]\nAddress = 10.8.1.0/24\nListenPort = 43125\n")
    t = awg.detect_topology()
    assert t["listen_port"] == 43125 and t["subnet_prefix"] == "10.8.1"


def test_detect_topology_unreadable_conf_all_none(monkeypatch, tmp_path):
    _mock_conf(monkeypatch, tmp_path)
    assert awg.detect_topology() == {
        "listen_port": None, "subnet_prefix": None, "subnet_cidr": None}


def test_detect_topology_missing_keys(monkeypatch, tmp_path):
    # конфиг есть, но без ListenPort/Address (бот ставится до полной настройки)
    _mock_conf(monkeypatch, tmp_path, conf="[Interface]\nPrivateKey = X\n")
    assert awg.detect_topology() == {
        "listen_port": None, "subnet_prefix": None, "subnet_cidr": None}


def test_detect_topology_address_with_v6_list(monkeypatch, tmp_path):
    # Address может быть списком "v4, v6" — берём первый (v4)
    _mock_conf(monkeypatch, tmp_path, conf=(
        "[Interface]\nAddress = 10.20.30.0/24, fd00::1/64\nListenPort = 40000\n"))
    t = awg.detect_topology()
    assert t["subnet_prefix"] == "10.20.30" and t["subnet_cidr"] == "10.20.30.0/24"


def test_detect_topology_conf_that_cannot_be_read(monkeypatch, tmp_path):
    # на месте файла — не файл (как и при закрытых правах): ошибка чтения → мягкий None по всем полям
    from awgbot.common import config as _config
    monkeypatch.setattr(_config, "CONF_PATH", str(tmp_path))
    assert awg.detect_topology() == {
        "listen_port": None, "subnet_prefix": None, "subnet_cidr": None}


def test_detect_topology_starts_no_program(monkeypatch, tmp_path):
    """Установщик зовёт это до запуска служб: ни программы, ни службы хоста."""
    import subprocess
    from awgbot.infra import coreclient

    def boom(*_a, **_k):
        raise AssertionError("детект топологии запустил программу или пошёл к службе хоста")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(coreclient, "caller", boom)
    _mock_conf(monkeypatch, tmp_path, conf="[Interface]\nAddress = 10.8.1.0/24\nListenPort = 43125\n")
    assert awg.detect_topology()["listen_port"] == 43125


# Выпуск с кворумом добавляет интерфейсу второй адрес из блока зондов
# 169.254.88.0/24. Установщик (обновление, переустановка) не должен принять
# его за подсеть пользователей: app.yaml получил бы префикс 169.254.88, и
# новые устройства — адреса вне awg0, то есть без сети.
@pytest.mark.parametrize("address", [
    "Address = 169.254.88.1/26\nAddress = 10.8.1.1/24",
    "Address = 10.8.1.1/24\nAddress = 169.254.88.1/26",
    "Address = 169.254.88.65/26, 10.8.1.1/24",
    "Address = 169.254.88.1/26 # кворум\nAddress = 10.8.1.1/24 # основной",
])
def test_detect_topology_never_takes_the_probe_block_for_the_users_subnet(monkeypatch, tmp_path, address):
    _mock_conf(monkeypatch, tmp_path, conf=f"[Interface]\nPrivateKey = X\n{address}\nListenPort = 43125\n")
    t = awg.detect_topology()
    assert (t["subnet_prefix"], t["subnet_cidr"]) == ("10.8.1", "10.8.1.0/24"), \
        f"подсеть пользователей взята из блока зондов: {t}"
    assert t["listen_port"] == 43125


def test_detect_topology_falls_back_to_a_block_address_when_it_is_the_only_one(monkeypatch, tmp_path):
    """Подсеть пользователей 169.254.88.0/24 — экзотика, но законная: других
    адресов нет — берётся адрес блока, а не «не знаю» (установщик спросил бы
    заново и мог бы записать подсеть, не совпадающую с awg0)."""
    _mock_conf(monkeypatch, tmp_path, conf="[Interface]\nAddress = 169.254.88.1/24\nListenPort = 43125\n")
    t = awg.detect_topology()
    assert (t["subnet_prefix"], t["subnet_cidr"]) == ("169.254.88", "169.254.88.0/24")
