"""Печать пакета и снимка базы гостя ключами пары (`Seal`): запись, заголовок без ключей, открытие `K` под `M`,
конверта DNS под `M`, частей и базы под `K`, конверт `K` к разовому ключу процесса открытия, снимок `rep.bin`.

Цена ошибки: пакет, который открывается чужим ключом или ключом прежнего поколения, — второй сервер (или кто угодно с
диском) читает базу и ключи пользователей; порча, не пойманная отпечатком, — гость поднимается из мусора или из
подменённого пакета; размер шифротекста, выдающий содержимое, — наблюдатель канала видит, когда и насколько менялась
база; отказ с байтами ключа или содержимого в тексте — секрет в журнале и на экране; конверт `K`, который открывается
не тем разовым ключом или для другого поколения и номера открытия, — повтор старого слова `go` отдаёт ключ.
"""
from __future__ import annotations

import os

import pytest

from awgbot.agent.reserve.package.model import STEP, PkgFailed
from awgbot.agent.wire.pair.pkg import VpnIface, VpnPart, VpnPeer, vpn_encode
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import ALIEN, ALIEN_M, DNS, K1, K2, M1, M2

DB = b"SQLite format 3\x00" + b"\x01" * 4000


def parts(**over: object) -> dict[str, object]:
    peer = VpnPeer(pub=M.PEER_PUB, psk=None, ip="198.51.100.10")                          # type: ignore[arg-type]
    iface = VpnIface(name="awg0", addr="198.51.100.1/24", port=51820, priv=M.IFACE_PRIV,  # type: ignore[arg-type]
                     obf=(), peers=(peer,))
    vpn = VpnPart(ifaces=(iface,), admin=("198.51.100.2",), dns=("198.51.100.53",),        # type: ignore[arg-type]
                  upstreams=(), tz="Europe/Moscow")
    out: dict[str, object] = {"vpn": vpn_encode(vpn), "conf.agent": {"reserve.pkg_minutes": 30},
                              "conf.bot": {"bot.lang": "ru"}, "app_guest": {"x": 1}, "lists": {"ru": []}}
    out.update(over)
    return out


@pytest.fixture
def seal():
    return M.seal()


def sealed(seal, *, k=K1, m=M1, gen=3, m_gen=2, dns=DNS, db=DB, **over):
    return seal.seal(parts(**over), {"db": db}, k=k, m=m, gen=gen, m_gen=m_gen, dns=dns)


def fails(fn, *args, **kwargs) -> PkgFailed:
    with pytest.raises(PkgFailed) as e:
        fn(*args, **kwargs)
    return e.value


def no_secret(e: PkgFailed, *extra: str) -> None:
    text = f"{e!r} {e} {e.detail}"
    for s in M.secret_texts() + list(extra):
        assert s not in text, "в отказе печати — секрет"


# ── запись и открытие ────────────────────────────────────────────────────────

def test_a_sealed_package_opens_back_with_m_and_k(seal):
    blob = sealed(seal)
    assert seal.open_k(blob, M1) == K1, "`K` под `M` не открылся тем же `M`"
    assert seal.open_dns(blob, M1) == DNS, "конверт DNS под `M` не открылся"
    got = seal.open_parts(blob, K1)
    for name in ("vpn", "conf.agent", "conf.bot", "app_guest", "lists"):
        assert got[name] == parts()[name], f"часть {name} пришла не той"
    assert seal.open_blob(blob, K1) == DB, "реплика базы пришла не той"


def test_the_header_opens_without_any_key_and_names_both_generations(seal):
    blob = sealed(seal, gen=7, m_gen=4)
    gen, m_gen, fp, has_dns = seal.header(blob)
    assert (gen, m_gen, has_dns) == (7, 4, True), "заголовок назвал не те поколения или конверт DNS"
    assert fp and len(fp) <= 64 and all(c in "0123456789abcdef" for c in fp.lower()), \
        "отпечаток не BLAKE2b в hex"


def test_without_a_dns_setting_the_header_says_so_and_there_is_no_envelope(seal):
    blob = sealed(seal, dns=None)
    assert seal.header(blob)[3] is False, "конверта DNS нет, а заголовок его называет"
    assert seal.open_dns(blob, M1) is None


def test_the_record_starts_with_its_mark(seal):
    assert sealed(seal)[:4] == b"AWGK", "запись пакета не начинается меткой AWGK"


def test_two_seals_of_the_same_content_differ(seal):
    """Повтор того же содержимого не узнаётся по шифротексту и отпечатку."""
    one, two = sealed(seal), sealed(seal)
    assert one != two, "два пакета одного содержимого совпали байт в байт"
    assert seal.header(one)[2] != seal.header(two)[2]


def test_the_size_does_not_tell_how_big_the_content_is(seal):
    """Добивка до ступени: база в 100 байт и в 30 КБ дают пакет одной длины."""
    small = sealed(seal, db=b"\x01" * 100, lists={"ru": []})
    big = sealed(seal, db=bytes(range(256)) * 120, lists={"ru": ["198.51.100.0/24"] * 50})
    assert len(small) == len(big), "размер пакета выдаёт размер содержимого"
    assert len(small) < 2 * STEP + 1024


@pytest.mark.parametrize("n", [0, 1, 1000, 70_000, 200_000])
def test_the_whole_record_is_a_multiple_of_the_step_and_at_least_one_step(seal, n):
    """Длина записи вместе с открытым отпечатком — ступенями, самая малая — одна ступень."""
    blob = sealed(seal, db=os.urandom(n))
    assert len(blob) % STEP == 0, f"содержимое {n} байт дало длину не ступенью: {len(blob)}"
    assert len(blob) >= STEP
    if n <= 1000:
        assert len(blob) == STEP, "малое содержимое заняло больше одной ступени"


def test_a_binary_part_above_the_ceiling_is_size(seal, monkeypatch):
    """Предел `MAX_DB` распаковки: двоичная часть больше — `size`, без распаковки целиком (здесь предел понижен,
    чтобы не собирать гигабайты)."""
    blob = sealed(seal)
    monkeypatch.setattr("awgbot.agent.reserve.package.seal.MAX_DB", len(DB) - 1)
    no_secret(e := fails(seal.open_blob, blob, K1))
    assert e.fault == "size", f"часть больше предела названа {e.fault}"
    snap = seal.snapshot_seal(K1, {"at": "2026-01-15T12:00:00+03:00"}, DB)
    assert fails(seal.snapshot_open, K1, snap).fault == "size", "снимок базы больше предела назван не `size`"


def test_a_missing_binary_part_is_parts(seal):
    assert fails(seal.open_blob, sealed(seal), K1, "ui").fault == "parts"


def test_json_parts_travel_compressed(seal):
    """Список на 2 МБ одинаковых строк ложится в пакет в разы меньше."""
    blob = sealed(seal, lists={"ru": ["198.51.100.0/24"] * 120_000})
    assert len(blob) < 1024 * 1024, "части JSON легли несжатыми"
    assert len(seal.open_parts(blob, K1)["lists"]["ru"]) == 120_000


# ── чужой ключ, прежнее поколение, порча ─────────────────────────────────────

@pytest.mark.parametrize("other", [ALIEN_M, M2], ids=["alien", "next_generation"])
def test_another_m_opens_neither_the_key_nor_the_dns_envelope(seal, other):
    blob = sealed(seal)
    no_secret(e := fails(seal.open_k, blob, other))
    assert e.fault == "seal"
    assert fails(seal.open_dns, blob, other).fault == "seal"


def test_k_does_not_open_the_dns_envelope_and_another_k_does_not_open_the_parts(seal):
    blob = sealed(seal)
    assert fails(seal.open_dns, blob, K1).fault == "seal", "конверт DNS открылся ключом пакета"
    for other in (ALIEN, K2):
        no_secret(e := fails(seal.open_parts, blob, other))
        assert e.fault == "seal"
        assert fails(seal.open_blob, blob, other).fault == "seal"


def test_a_package_of_a_previous_generation_is_not_opened_by_the_new_keys(seal):
    """Пакет поколения 1 (`M1`, `K1`) после смены ключей на поколение 2 новыми ключами не читается."""
    old = sealed(seal, k=K1, m=M1, gen=1, m_gen=1)
    assert fails(seal.open_k, old, M2).fault == "seal"
    assert fails(seal.open_parts, old, K2).fault == "seal"


@pytest.mark.parametrize("where", ["middle", "last"])
def test_any_damaged_byte_is_caught_by_the_print(seal, where):
    blob = bytearray(sealed(seal))
    i = len(blob) // 2 if where == "middle" else len(blob) - 1
    blob[i] ^= 0x01
    e = fails(seal.header, bytes(blob))
    assert e.fault == "print", f"порча байта {where} не поймана отпечатком: {e.fault}"
    no_secret(e)
    with pytest.raises(PkgFailed):
        seal.open_parts(bytes(blob), K1)


@pytest.mark.parametrize("raw", [b"", b"garbage" * 40, b"AWGS" + b"\x00" * 200], ids=["empty", "garbage", "snapshot"])
def test_not_a_package_is_format(seal, raw):
    e = fails(seal.header, raw)
    assert e.fault == "format", "не пакет назван иначе, чем format"


def test_a_snapshot_is_not_opened_as_a_package_and_back(seal):
    snap = seal.snapshot_seal(K1, {"at": "2026-01-15T12:00:00+03:00"}, DB)
    assert fails(seal.header, snap).fault == "format"
    assert fails(seal.snapshot_open, K1, sealed(seal)).fault == "format"


# ── конверт `K` к разовому ключу процесса открытия ───────────────────────────

def test_the_key_sealed_to_the_ephemeral_key_opens_only_with_its_private_part(seal):
    priv, pub = M.eph_pair()
    env = seal.seal_k_to(pub, K1, 5, "DUMMYopen0000001")
    assert seal.open_sealed_k(priv, env, 5, "DUMMYopen0000001") == K1
    other_priv, _ = M.eph_pair()
    no_secret(e := fails(seal.open_sealed_k, other_priv, env, 5, "DUMMYopen0000001"))
    assert e.fault == "seal"


@pytest.mark.parametrize("gen, oid", [(6, "DUMMYopen0000001"), (5, "DUMMYopen0000002")], ids=["gen", "oid"])
def test_the_envelope_is_bound_to_the_package_generation_and_the_opening_id(seal, gen, oid):
    """Слово `go` прежнего открытия или прежнего пакета ключа не отдаёт."""
    priv, pub = M.eph_pair()
    env = seal.seal_k_to(pub, K1, 5, "DUMMYopen0000001")
    assert fails(seal.open_sealed_k, priv, env, gen, oid).fault == "seal"


def test_a_damaged_envelope_does_not_open_and_two_envelopes_differ(seal):
    priv, pub = M.eph_pair()
    one = seal.seal_k_to(pub, K1, 5, "DUMMYopen0000001")
    assert one != seal.seal_k_to(pub, K1, 5, "DUMMYopen0000001"), "два конверта одного ключа совпали"
    bad = bytearray(one)
    bad[len(bad) // 2] ^= 0x01
    assert fails(seal.open_sealed_k, priv, bytes(bad), 5, "DUMMYopen0000001").fault == "seal"


# ── снимок базы гостя `rep.bin` ──────────────────────────────────────────────

def test_the_snapshot_opens_only_with_its_k(seal):
    meta = {"at": "2026-01-15T12:00:00+03:00", "e": 3}
    snap = seal.snapshot_seal(K1, meta, DB)
    assert snap[:4] == b"AWGS", "снимок не начинается своей меткой"
    got_meta, got_db = seal.snapshot_open(K1, snap)
    assert got_db == DB and got_meta["e"] == 3
    no_secret(e := fails(seal.snapshot_open, K2, snap))
    assert e.fault == "seal"
