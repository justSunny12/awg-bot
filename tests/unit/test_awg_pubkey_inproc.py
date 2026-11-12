"""Открытый ключ сервера у гостевого экземпляра — в самом процессе (`infra/awg/params.pubkey_of`).

Ключ считается тем же модулем, что пара ключей (`util/wgkeys`, Curve25519 с
прижатием, как у `awg pubkey`): значение — то же, что у программы (векторы
RFC 7748 и пары, выданные модулем), программа не запускается, закрытый ключ не
уходит в другой процесс. Края строки ключа не важны (прежде их срезал вызов). Не
ключ — `AwgError`, как прежде отказ программы. Параметры сервера гостя берут ключ
этим путём, без запуска.

Цена ошибки: другой открытый ключ в параметрах сервера — всем пользователям на
резерве уходят конфиги с чужим ключом, и не подключается никто; лишний процесс с
закрытым ключом в stdin на каждый промах кэша.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.common import config
from awgbot.infra import awg
from awgbot.util import wgkeys
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit

# RFC 7748 §6.1: закрытый и открытый ключ X25519 (Алиса и Боб) — опубликованные векторы
VECTORS = [
    ("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a",
     "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"),
    ("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb",
     "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"),
]


def _b64(hexstr: str) -> str:
    return base64.b64encode(bytes.fromhex(hexstr)).decode()


@pytest.mark.parametrize("priv, pub", VECTORS, ids=["alice", "bob"])
def test_the_key_matches_the_published_vectors_without_a_program(monkeypatch, priv, pub):
    zone = ZoneRuns(monkeypatch)
    assert awg.pubkey_of(_b64(priv)) == _b64(pub)
    assert awg.pubkey_of(f"  {_b64(priv)}\n") == _b64(pub), "края строки ключа снова важны"
    assert zone.runs == []


def test_the_key_matches_pairs_from_the_same_module(monkeypatch):
    zone = ZoneRuns(monkeypatch)
    for _ in range(8):
        priv, pub = wgkeys.keypair()
        assert awg.pubkey_of(priv) == pub
    assert zone.runs == []


@pytest.mark.parametrize("bad", ["", "DUMMY", "A" * 43, base64.b64encode(b"\xab" * 31).decode()],
                         ids=["empty", "word", "no-padding", "short"])
def test_not_a_key_is_an_awg_error_and_nothing_runs(monkeypatch, bad):
    zone = ZoneRuns(monkeypatch)
    with pytest.raises(awg.AwgError):
        awg.pubkey_of(bad)
    assert zone.runs == []


def test_the_guest_server_params_take_the_key_without_a_program(monkeypatch, tmp_path):
    priv, pub = VECTORS[0]
    conf = tmp_path / "awg0.conf"
    conf.write_text(f"[Interface]\nPrivateKey = {_b64(priv)}\nListenPort = 45877\n", encoding="utf-8")
    psk = tmp_path / "psk"
    psk.write_text(base64.b64encode(b"\xab" * 32).decode() + "\n", encoding="utf-8")
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", str(conf))
    monkeypatch.setattr(config, "PSK_PATH", str(psk))
    zone = ZoneRuns(monkeypatch)
    awg.invalidate_server_params()
    try:
        got = awg.read_server_params(force=True)
    finally:
        awg.invalidate_server_params()
    assert got["server_pubkey"] == _b64(pub) and got["listen_port"] == 45877
    assert zone.runs == [], "параметры сервера гостя запускают программу"
