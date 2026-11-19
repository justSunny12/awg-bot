"""Новые ключи WireGuard (`kernel/wgkeys.py`): пара ключей и общий ключ.

Цена ошибки: открытый ключ, не отвечающий закрытому, — пир, который никогда не подключится; повторяющийся или
короткий ключ — чужой трафик читается.
"""
from __future__ import annotations

import base64

from nacl.bindings import crypto_scalarmult_base

from awgbot.agent.kernel import wgkeys
from awgbot.proto.types import SHAPES, WgKey, WgPriv


def test_the_public_key_is_the_one_of_the_private_key():
    private, public = wgkeys.keypair()
    assert SHAPES[WgPriv](private) and SHAPES[WgKey](public), "ключ не по форме провода"
    assert base64.b64encode(crypto_scalarmult_base(base64.b64decode(private))).decode() == public


def test_every_call_gives_new_keys():
    pairs = {wgkeys.keypair() for _ in range(8)}
    shared = {wgkeys.psk() for _ in range(8)}
    assert len(pairs) == 8 and len(shared) == 8, "ключи повторились"
    assert len({p for p, _ in pairs} & shared) == 0


def test_the_shared_key_is_thirty_two_bytes_in_the_wire_form():
    key = wgkeys.psk()
    assert SHAPES[WgPriv](key) and len(base64.b64decode(key)) == wgkeys.KEY_BYTES == 32


# ── параметры протокола нового интерфейса ────────────────────────────────────
# Цена ошибки: S1 + 56 = S2 — пакеты двух видов одной длины, обфускация узнаваема; пересекающиеся диапазоны H —
# интерфейс путает виды пакетов и не поднимается; параметр вне пределов скриптов поставки — конфиг, который другая
# сторона не примет.
def _ranges(obf: dict[str, str]) -> list[tuple[int, int]]:
    out = []
    for k in ("H1", "H2", "H3", "H4"):
        lo, _, hi = obf[k].partition("-")
        out.append((int(lo), int(hi)))
    return out


def test_obfuscation_names_every_parameter_in_order_within_the_limits_of_the_install_scripts():
    for _ in range(50):
        pairs = wgkeys.obfuscation()
        assert tuple(k for k, _v in pairs) == wgkeys.OBF_KEYS
        obf = dict(pairs)
        assert 3 <= int(obf["Jc"]) <= 10 and 8 <= int(obf["Jmin"]) <= 15 and 40 <= int(obf["Jmax"]) <= 70
        assert all(15 <= int(obf[k]) <= 150 for k in ("S1", "S2", "S3", "S4"))
        assert int(obf["S1"]) + 56 != int(obf["S2"])
        quarters = [(5, 500000000), (500000001, 1000000000), (1000000001, 1500000000), (1500000001, 2000000000)]
        for (lo, hi), (qlo, qhi) in zip(_ranges(obf), quarters):
            assert qlo <= lo < hi <= qhi, "диапазон H вышел из своей четверти — пересечётся с соседним"
            assert 50000 <= hi - lo <= 150000


def test_obfuscation_draws_s2_again_while_it_equals_s1_plus_56():
    """Шов случайности: первая выборка даёт S1 = 15, S2 = 71 — S2 выбирается заново."""
    seq = iter([0, 56, 7] + [0] * 40)           # S1 и S2 выбираются первыми: S1=15, S2=71 → заново 22
    pairs = dict(wgkeys.obfuscation(lambda n: next(seq) % n))
    assert (pairs["S1"], pairs["S2"]) == ("15", "22")


def test_obfuscation_is_new_every_call():
    assert len({wgkeys.obfuscation() for _ in range(8)}) == 8
