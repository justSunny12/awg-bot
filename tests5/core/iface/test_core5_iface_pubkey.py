"""Открытый ключ интерфейса из закрытого — в процессе службы хоста (`core/iface/pubkey.py`), без `awg pubkey`.

Векторы — RFC 7748, §6.1 (X25519 от базовой точки). Ключ, который программа не приняла бы, —
`failed{why: output, program: awg}`: слово договора, без её текста.

Цена ошибки: открытый ключ, разошедшийся с `awg pubkey`, — конфиги устройств и линков с чужим ключом сервера, ни
одно подключение не встаёт; ключ, который программа отвергла бы, принят — интерфейс с ключом, которого `awg` не
поставит; закрытый ключ во вводе чужого процесса каждым тактом монитора шлюза.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.core.iface.pubkey import pub_of
from awgbot.proto.errors import ApiError

from tests5.core.iface import _make as mk


def _b64(hexed: str) -> str:
    return base64.b64encode(bytes.fromhex(hexed)).decode()


RFC7748 = [
    ("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a",
     "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"),
    ("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb",
     "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"),
]


@pytest.mark.parametrize("priv, pub", RFC7748, ids=["alice", "bob"])
def test_the_public_key_is_x25519_of_the_base_point(priv, pub):
    assert pub_of(_b64(priv)) == _b64(pub)


def test_spaces_after_the_key_are_taken_as_the_program_takes_them():
    key = _b64(RFC7748[0][0])
    assert pub_of(key + " \t\r") == _b64(RFC7748[0][1])


GOOD = _b64(RFC7748[0][0])


@pytest.mark.parametrize("priv", [
    GOOD[:40],
    GOOD[:43],
    GOOD + "x",
    GOOD + " x",
    "!" + GOOD[1:],
    GOOD[:42] + "B=",      # лишние биты последнего знака не нули
    GOOD[:43] + "A",
], ids=["short", "no-pad", "trailing", "trailing-after-space", "alphabet", "noncanonical", "pad-missing"])
def test_a_key_the_program_would_refuse_is_refused(priv):
    with pytest.raises(ApiError) as e:
        pub_of(priv)
    assert e.value.name == "failed"
    assert e.value.data == {"why": "output", "program": "awg"}


def test_params_answer_the_key_without_running_awg_pubkey(core_system, core_as):
    mk.Kernel(core_system)
    text = f"[Interface]\nPrivateKey = {mk.priv(0x44)}\nAddress = 198.51.100.1/30\nListenPort = 51001\n"
    core_system.file(f"{mk.AWG_DIR}/awglink1.conf", text, 0o600)
    since = len(core_system.calls("awg"))
    got = core_as("agent").call("iface.params", iface="awglink1")
    assert got.pub == mk.pub_of(mk.priv(0x44)), "ключ разошёлся с X25519 подставного ядра"
    assert not [c for c in core_system.calls("awg")[since:] if "pubkey" in c.args], "открытый ключ — запуском awg"
