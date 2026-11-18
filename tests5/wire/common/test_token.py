"""Кадр строковых токенов (`agent/wire/token.py`): `<префикс><base64url>` с суммой BLAKE2b-4, общие куски тела.

Цена ошибки: другой кадр или другие смещения — установщик на bash (`join_parse`) не читает команду
подключения, шлюз не ставится; повреждённый токен, принятый за целый, — линк на чужих ключах; токен
следующей версии формата, разобранный как свой, — мусор в полях вместо отказа «обнови установщик».
"""
from __future__ import annotations

import base64
import hashlib

import pytest

from awgbot.agent.wire import token as tw
from tests5.wire import _vectors as V

OBF = tw.Obf(jc=4, jmin=40, jmax=70, s=(10, 20, 30, 40), h=((100, 200), (300, 400), (500, 600), (700, 800)))


def test_frame_constants():
    assert (tw.FORMAT, tw.SUM, tw.OBF_LEN, tw.HOST_MAX) == (1, 4, 39, 63)


@pytest.mark.parametrize("version,raw", [("5.0.0.1", "05000001"), ("5.0.0", "05000000"), ("4.12.255", "040cff00"),
                                         ("255.255.255.255", "ffffffff")])
def test_version_bytes_and_back(version, raw):
    assert tw.version_bytes(version).hex() == raw
    assert tw.version_str(bytes.fromhex(raw)) == version


def test_version_bytes_of_5001_is_the_42_record():
    assert tw.version_bytes("5.0.0.1").hex() == V.VERSION_BYTES_5001


@pytest.mark.parametrize("bad", ["", "5", "5.0", "5.0.0.0.1", "5.0.x", "256.0.0", "-1.0.0", "v5.0.0", "5.0.0 ",
                                 " 5.0.0", "5.0.+1", "5..0", "1000.0.0", None, 5])
def test_version_not_of_the_form_is_refused_by_code(bad):
    with pytest.raises(tw.TokenError) as e:
        tw.version_bytes(bad)
    assert e.value.why == "version"


@pytest.mark.parametrize("host", ["vpn.example.org", "203.0.113.7", "a", "a-b.c", "x" * 63])
def test_host_round_trip(host):
    assert tw.host_ok(host)
    raw = tw.pack_host(host)
    assert raw[0] == len(host) and raw[1:] == host.encode()
    assert tw.unpack_host(b"\x00\x00" + raw + b"tail", 2) == (host, 2 + len(raw))


@pytest.mark.parametrize("host", ["", "x" * 64, "a b", "ё.example.org", "a_b", "a:1", None, 5])
def test_host_not_of_the_form(host):
    assert not tw.host_ok(host)
    if isinstance(host, str):
        with pytest.raises(tw.TokenError) as e:
            tw.pack_host(host)
        assert e.value.why == "host"


def test_unpack_host_beyond_the_body_is_damaged():
    with pytest.raises(tw.TokenError) as e:
        tw.unpack_host(b"\x05abc", 0)
    assert e.value.why == "damaged"


def test_obfuscation_round_trip_and_layout():
    raw = tw.pack_obf(OBF)
    assert len(raw) == tw.OBF_LEN
    assert raw[:3] == bytes([4, 40, 70]) and raw[3:7] == bytes([10, 20, 30, 40])
    assert raw[7:11] == (100).to_bytes(4, "big"), "H1 нижняя граница — uint32 big-endian"
    obf, p = tw.unpack_obf(b"\xff" + raw, 1)
    assert obf == OBF and p == 1 + tw.OBF_LEN


def test_obfuscation_strings_as_the_link_script_writes_them():
    got = tw.obfuscation(OBF)
    assert got == {"Jc": "4", "Jmin": "40", "Jmax": "70", "S1": "10", "S2": "20", "S3": "30", "S4": "40",
                   "H1": "100-200", "H2": "300-400", "H3": "500-600", "H4": "700-800"}


def _sum(body: bytes) -> bytes:
    return hashlib.blake2b(body, digest_size=4).digest()


PAYLOAD = b"payload-long-enough-for-a-frame"          # кадр — от 40 знаков base64


def test_wrap_is_prefix_base64url_of_body_and_its_blake2b4_sum():
    body = bytes([1]) + PAYLOAD
    got = tw.wrap("ZZ1.", body)
    raw = base64.urlsafe_b64decode(got[4:] + "=" * (-len(got[4:]) % 4))
    assert got.startswith("ZZ1.") and "=" not in got
    assert raw == body + _sum(body), "кадр не «тело + BLAKE2b-4 тела» (так его читает b2sum -l 32 установщика)"
    assert tw.unwrap("ZZ1.", got, min_body=1) == body


def test_unwrap_refusals_by_code():
    body = bytes([1]) + PAYLOAD
    good = tw.wrap("ZZ1.", body)
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("YY1.", good, min_body=1)
    assert e.value.why == "not_ours"
    damaged = good[:-2] + ("AA" if good[-2:] != "AA" else "BB")
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("ZZ1.", damaged, min_body=1)
    assert e.value.why == "damaged"
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("ZZ1.", good, min_body=100)
    assert e.value.why == "damaged", "тело короче обязательного — порча"
    newer = tw.wrap("ZZ1.", bytes([2]) + PAYLOAD)
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("ZZ1.", newer, min_body=1)
    assert e.value.why == "newer"
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("ZZ1.", "ZZ1.!!!", min_body=1)
    assert e.value.why == "damaged"
    short = tw.wrap("ZZ1.", bytes([1]) + b"x")
    with pytest.raises(tw.TokenError) as e:
        tw.unwrap("ZZ1.", short, min_body=1)
    assert e.value.why == "damaged", "кадр короче 40 знаков base64 — порча"


def test_find_takes_the_first_token_out_of_a_command():
    tok = tw.wrap("ZZ1.", bytes([1]) + PAYLOAD)
    text = f"curl -sSL https://example.org/i.sh | sudo bash -s -- --join {tok} --yes\n"
    assert tw.find("ZZ1.", text) == tok
    assert tw.find("ZZ1.", "nothing here") == ""
    assert tw.find("ZZ1.", tw.wrap("ZZ1.", bytes([1]) + b"x")) == "", "кадр короче 40 знаков — не токен"


def test_token_error_carries_a_code():
    e = tw.TokenError("newer")
    assert isinstance(e, ValueError) and e.why == "newer"
