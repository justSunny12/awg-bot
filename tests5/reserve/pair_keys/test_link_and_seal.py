"""Ключ канала пары и отпечаток ключей линка (`channel_key`, `link_print` — над ключами линка у службы хоста),
конверты под `M` (`seal`, `open`) и источник `K` гостевого экземпляра.

Цена ошибки: отказ службы хоста, прочитанный как «линка нет», — сессия пары молча не подписывает слова, а экран
говорит «пары нет» при живой паре («не узнать ≠ нет»); ключ канала не из того ключа линка — подписи двух сторон не
сходятся, сессия не встаёт; конверт, открывшийся чужим `M`, или отказ с подробностями — пакет второго сервера
читается не тем ключом, секрет в журнале; гость, берущий `K` из базы, а не из своего хранилища, — не открывает записи
журнала основы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.keys.model import KeysError, M_LEN
from awgbot.agent.wire.keys import pair_key
from awgbot.core.link.model import PairSecret
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


# ── ключ канала пары ─────────────────────────────────────────────────────────

def test_the_channel_key_comes_from_the_shared_link_key(paired):
    assert paired.keys.channel_key() == pair_key(M.PSK), "ключ канала не из общего ключа линка"
    assert paired.host.calls_of("keys") and paired.host.calls_of("keys")[-1]["iface"] == M.LINK, \
        "ключи спрошены не у линка пары"


def test_before_the_rekey_the_channel_key_comes_from_the_own_private_key(paired):
    """До смены ключей после кода общего ключа нет — ключ канала из закрытого ключа своей стороны."""
    paired.host.reset("keys").answer("keys", PairSecret(psk=None, priv=M.PRIV))
    assert paired.keys.channel_key() == pair_key(M.PRIV)


def test_without_a_link_there_is_no_channel_key_and_no_host_call(tmp_path):
    rig = M.make(tmp_path, link=None)
    assert rig.keys.channel_key() is None
    assert rig.keys.link_print() == "", "линка нет, а отпечаток не пуст"
    assert not rig.host.calls_of("keys"), "без линка служба хоста всё равно спрошена"


def test_a_host_refusal_is_unknown_not_no_link(paired):
    paired.host.reset("keys").raises("keys", M.refusal())
    with pytest.raises(KeysError) as e:
        paired.keys.channel_key()
    assert e.value.fault == "link", "отказ службы хоста прочитан не как «не узнать»"
    with pytest.raises(KeysError) as e:
        paired.keys.link_print()
    assert e.value.fault == "link"


def test_a_link_unknown_to_the_host_is_unknown_too(paired):
    """Есть ли линк, решает строка пары (`store.link()`); служба хоста, не знающая этого линка (конфига нет), —
    тоже «не узнать», а не «линка нет»: строка пары есть, значит, пара есть."""
    paired.host.reset("keys").raises("keys", M.refusal(code="invalid", why="unknown"))
    for read in (paired.keys.channel_key, paired.keys.link_print):
        with pytest.raises(KeysError) as e:
            read()
        assert e.value.fault == "link", "неизвестный службе хоста линк прочитан как «линка нет»"


# ── отпечаток ключей линка ───────────────────────────────────────────────────

def test_the_link_print_is_short_stable_and_follows_the_link_keys(paired):
    first = paired.keys.link_print()
    assert 0 < len(first) <= 16, f"отпечаток не ≤ 16 знаков: {first!r}"
    assert paired.keys.link_print() == first, "отпечаток одних ключей разный"
    assert M.PSK not in first and M.PRIV not in first
    paired.host.reset("keys").answer("keys", PairSecret(psk=M.PSK2, priv=M.PRIV))
    assert paired.keys.link_print() != first, "смена ключей линка не сменила отпечаток"


# ── конверты под M ───────────────────────────────────────────────────────────

def test_a_sealed_envelope_opens_under_the_same_m(paired):
    blob = paired.keys.seal(b"DUMMY-k-in-package")
    assert b"DUMMY-k-in-package" not in blob, "конверт несёт открытый текст"
    assert paired.keys.open(blob) == b"DUMMY-k-in-package"


def test_an_envelope_under_a_named_m_opens_only_under_that_m(paired):
    other_m = bytes(range(M_LEN))
    blob = paired.keys.seal(b"DUMMY-dns", other_m)
    assert paired.keys.open(blob, other_m) == b"DUMMY-dns"
    with pytest.raises(KeysError) as e:
        paired.keys.open(blob)
    assert e.value.fault == "seal", "конверт под чужим M открылся нынешним"


def test_an_envelope_of_the_previous_generation_does_not_open(paired):
    blob = paired.keys.seal(b"DUMMY-old")
    paired.keys.renew("gateway_removed", code=False)
    with pytest.raises(KeysError) as e:
        paired.keys.open(blob)
    assert e.value.fault == "seal"


@pytest.mark.parametrize("blob", [b"", b"DUMMY", b"\x00" * 64], ids=["empty", "short", "zeros"])
def test_garbage_does_not_open(paired, blob):
    with pytest.raises(KeysError) as e:
        paired.keys.open(blob)
    assert e.value.fault == "seal"


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def test_the_guest_takes_k_from_its_own_store(tmp_path):
    guest_k = b"DUMMY-guest-K-from-store-32bytes"
    rig = M.make(tmp_path, guest_k=lambda: guest_k)
    assert rig.keys.k() == guest_k, "гостевой экземпляр взял K не из своего хранилища"
