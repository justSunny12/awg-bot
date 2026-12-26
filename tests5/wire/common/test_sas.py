"""Код подтверждения сопряжения и ящик сопряжения (`agent/wire/sas.py`): домены 4.2.0, код у обеих сторон один,
ввод прощает руки, ящик открывается только своим ключом.

Цена ошибки: другой код у сервера и у шлюза — администратор вводит верный код и получает отказ, сопряжение
невозможно; код, не зависящий от слота или от домена, — код подключения шлюза годится под чужим тегом; ввод,
не прощающий «О» вместо «0», — лишняя попытка из трёх в час; ящик, открывшийся чужим ключом, — секреты линка
чужой стороне.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire import sas
from tests5.wire import _vectors as V

OTHER_TAG = b"awgbot-other-v1"                  # любой тег, кроме своего: разделение доменов


def test_tags_and_alphabet_are_the_42_ones():
    assert sas.JOIN_SAS_TAG == b"awgbot-join-sas-v1" and sas.JOIN_KEY_TAG == b"awgbot-join-key-v1"
    assert sas.ALPHABET == "0123456789ABCDEFGHJKMNPQRSTVWXYZ" and sas.LENGTH == 6


def test_join_code_is_the_42_code():
    got = sas.code(V.JOIN_ID, 3, V.SAS_GW_EPH, V.SAS_SRV_EPH, V.SAS_K)
    assert got == V.SAS_JOIN, "код подключения шлюза разошёлся с util/joinsas.code 4.2.0"


def test_join_code_without_slot_is_the_42_code():
    assert sas.code(V.JOIN_ID, None, V.SAS_GW_EPH, V.SAS_SRV_EPH, V.SAS_K) == V.SAS_JOIN_NO_SLOT


def test_another_tag_gives_another_code_and_key():
    """Домены разделены тегом: вход тот же, тег другой — и код, и ключ ящика другие."""
    assert sas.code(V.JOIN_ID, None, V.SAS_GW_EPH, V.SAS_SRV_EPH, V.SAS_K, OTHER_TAG) != V.SAS_JOIN_NO_SLOT
    assert sas.pair_key(V.JOIN_ID, V.SAS_K, OTHER_TAG).hex() != V.KP_JOIN


def test_box_keys_are_the_42_keys():
    assert sas.pair_key(V.JOIN_ID, V.SAS_K).hex() == V.KP_JOIN


def test_shared_secret_is_x25519_and_the_same_on_both_sides():
    pub_a, pub_b = bytes.fromhex(V.X_PUB_A), bytes.fromhex(V.X_PUB_B)
    assert sas.shared(V.X_PRIV_A, pub_b).hex() == V.X_SHARED
    assert sas.shared(V.X_PRIV_B, pub_a).hex() == V.X_SHARED


def test_a_42_box_opens_with_the_same_key():
    """Ящик, запечатанный 4.2.0 (`util/joinsas.seal`), открывается новым телом тем же ключом."""
    assert sas.unseal(bytes.fromhex(V.KP_JOIN), V.SEALED) == V.SEALED_DATA


def test_both_sides_of_a_fresh_exchange_show_one_code():
    gw_priv, gw_pub = sas.new_pair()
    srv_priv, srv_pub = sas.new_pair()
    assert len(gw_priv) == len(gw_pub) == 32 and gw_pub != srv_pub
    k_gw = sas.shared(gw_priv, srv_pub)
    k_srv = sas.shared(srv_priv, gw_pub)
    assert k_gw == k_srv
    c_gw = sas.code(V.JOIN_ID, 5, gw_pub, srv_pub, k_gw)
    c_srv = sas.code(V.JOIN_ID, 5, gw_pub, srv_pub, k_srv)
    assert c_gw == c_srv and len(c_gw) == sas.LENGTH and set(c_gw) <= set(sas.ALPHABET)


@pytest.mark.parametrize("change", ["id", "slot", "gw_eph", "srv_eph", "k", "tag"])
def test_every_input_changes_the_code(change):
    base = dict(join_id=V.JOIN_ID, slot=3, gw_eph=V.SAS_GW_EPH, srv_eph=V.SAS_SRV_EPH, k=V.SAS_K,
                tag=sas.JOIN_SAS_TAG)
    other = dict(base)
    other[{"id": "join_id"}.get(change, change)] = {
        "id": "fedcba9876543210", "slot": 4, "gw_eph": b"\x09" * 32, "srv_eph": b"\x08" * 32, "k": b"\x07" * 32,
        "tag": OTHER_TAG}[change]
    assert sas.code(**base) != sas.code(**other), f"код не зависит от {change}"


def test_shared_refuses_keys_not_of_32_bytes():
    with pytest.raises(ValueError):
        sas.shared(b"\x01" * 31, bytes.fromhex(V.X_PUB_B))
    with pytest.raises(ValueError):
        sas.shared(V.X_PRIV_A, b"\x01" * 33)


@pytest.mark.parametrize("typed,want", [
    ("NQX0TY", "NQX0TY"), ("nqx0ty", "NQX0TY"), ("NQX-0TY", "NQX0TY"), (" nqx 0ty ", "NQX0TY"),
    ("NQX.0TY", "NQX0TY"), ("NQX_0TY", "NQX0TY"), ("NQXOTY", "NQX0TY"), ("I1L000", "111000"),
    ("\tNQX0TY", "NQX0TY")])
def test_normalize_forgives_the_hands(typed, want):
    assert sas.normalize(typed) == want


@pytest.mark.parametrize("typed", ["", "NQX0T", "NQX0TYY", "NQX0TU", "NQX0T!", "ЖQX0TY"])
def test_normalize_of_a_wrong_format_is_none_not_an_attempt(typed):
    assert sas.normalize(typed) is None


def test_show_groups_by_three():
    assert sas.show("K7F2QX") == "K7F-2QX"


def test_same_compares_codes():
    assert sas.same("NQX0TY", "NQX0TY") and not sas.same("NQX0TY", "NQX0TZ") and not sas.same("NQX0TY", "")


def test_seal_round_trip_and_randomized():
    key = sas.pair_key(V.JOIN_ID, V.SAS_K, OTHER_TAG)
    data = {"conf": "[Interface]\n", "n": 3, "l": [1, None, True], "u": "ё"}
    a, b = sas.seal(key, data), sas.seal(key, data)
    assert a != b, "ящик без случайного нонса"
    assert all(c in "0123456789abcdef" for c in a), "ящик — не hex"
    assert sas.unseal(key, a) == data and sas.unseal(key, b) == data


def test_a_box_under_another_key_or_damaged_is_key_refusal():
    blob = sas.seal(bytes.fromhex(V.KP_JOIN), {"a": 1})
    with pytest.raises(sas.SealError) as e:
        sas.unseal(sas.pair_key(V.JOIN_ID, V.SAS_K, OTHER_TAG), blob)
    assert e.value.why == "key"
    damaged = blob[:-2] + ("00" if blob[-2:] != "00" else "11")
    with pytest.raises(sas.SealError) as e:
        sas.unseal(bytes.fromhex(V.KP_JOIN), damaged)
    assert e.value.why == "key"
    for bad in ("", "zz", blob[:10]):
        with pytest.raises(sas.SealError):
            sas.unseal(bytes.fromhex(V.KP_JOIN), bad)


def test_a_box_that_opens_to_not_a_dict_is_form_refusal():
    """Ящик, открывшийся не словарём (своим ключом запечатан список), — `form`, не `key`."""
    import json
    from nacl.secret import SecretBox
    key = bytes.fromhex(V.KP_JOIN)
    blob = SecretBox(key).encrypt(json.dumps([1, 2]).encode()).hex()
    with pytest.raises(sas.SealError) as e:
        sas.unseal(key, blob)
    assert e.value.why == "form"


@pytest.mark.parametrize("point", [bytes(32), b"\x01" + bytes(31), bytes(31), bytes(33)], ids=["zero", "one", "short", "long"])
def test_a_key_that_gives_no_secret_is_a_value_error(point):
    """Точка малого порядка дала бы общий секрет, известный заранее; отказ — той же формой, что у ключа не по длине."""
    priv, _pub = sas.new_pair()
    with pytest.raises(ValueError):
        sas.shared(priv, point)
