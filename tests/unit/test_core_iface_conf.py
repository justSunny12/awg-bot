"""core/iface/conf.py — разбор и сборка текста конфига интерфейса AWG, без хоста.

Сборка конфига переехала из прежнего слоя (`util/awgconf.split_conf`,
`infra/awg/parsers._build_conf`/`_peer_block`) в core. Эталон — прежний код:
на одном и том же наборе конфигов новая сборка обязана давать тот же текст
байт в байт — после добавления пира и после удаления каждого.

Цена ошибки: расхождение в один перевод строки или пробел — правка пира
переписывает чужие блоки, вотчдог видит «внешнее изменение» конфига на
каждом добавлении устройства, а потерянная строка чужого пира (комментарий,
`PersistentKeepalive`, адрес IPv6) молча меняет его поведение. Разошедшийся
перечень параметров протокола — конфиг устройства без нужного `I1`/`H1`,
который молча не подключается. Ключ в выводе программы, не замазанный в
отказе, — закрытый ключ сервера в журнале агента и дальше.
"""
from __future__ import annotations

import pytest

from awgbot.core.iface import conf
from awgbot.core.iface.model import ConfPeer, Peer
from awgbot.infra.awg import parsers
from awgbot.util import awgconf

pytestmark = pytest.mark.unit

PRIV = "P" * 43 + "="
K1, K2, K3, NEW = ("A" * 43 + "=", "B" * 43 + "=", "C" * 43 + "=", "D" * 43 + "=")
PSK = "E" * 43 + "="

HEADER = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\nListenPort = 443\n"
          "Jc = 4\nJmin = 10\nJmax = 50\nH1 = 100-200\n")

CONFIGS = {
    "no_peers": HEADER,
    "peers": HEADER + f"\n[Peer]\nPublicKey = {K1}\nPresharedKey = {PSK}\nAllowedIPs = 10.8.1.2/32\n"
                      f"\n[Peer]\nPublicKey = {K2}\nPresharedKey = {PSK}\nAllowedIPs = 10.8.1.3/32\n",
    "foreign_peer": HEADER + (
        f"\n[Peer]\n# телефон, поставлен руками\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, fd00::2/128\n"
        "PersistentKeepalive = 25\nEndpoint = 203.0.113.9:51820\n# конец\n"
        f"\n[Peer]\nPublicKey = {K2}\nAllowedIPs = 10.8.1.3/32\n"),
    "blank_lines_and_trailing_spaces": (
        f"[Interface]   \nPrivateKey = {PRIV}  \n\nAddress = 10.8.1.1/24\t\n\n\n"
        f"[Peer]  \n\nPublicKey = {K1}   \n\n\nAllowedIPs = 10.8.1.2/32  \n\n\n\n"
        f"  [Peer]\nPublicKey = {K2}\nAllowedIPs = 10.8.1.3/32\n\n\n\n"),
    "crlf": HEADER.replace("\n", "\r\n") + f"\r\n[Peer]\r\nPublicKey = {K1}\r\nAllowedIPs = 10.8.1.2/32\r\n",
    "commented_i1_i5": HEADER + "# I1 = <b 0xdeadbeef>\n#I2 =\n# I3 = <r 16>\n#   I4 = <t>\n# I5 =   \n"
                       f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n",
    "no_final_newline": HEADER + f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32",
    "header_only_no_newline": HEADER.rstrip("\n"),
    "comment_between_blocks": HEADER + f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n# между блоками\n"
                              f"\n[Peer]\nPublicKey = {K3}\nAllowedIPs = 10.8.1.4/32\n",
    "empty": "",
}


def _old_split(text):
    return awgconf.split_conf(text)


def _new_split(text):
    header, blocks = conf.split(text)
    return header, [{"pubkey": b.pub, "lines": list(b.lines)} for b in blocks]


def _keys(text):
    return [p["pubkey"] for p in _old_split(text)[1]]


# ── эталон: прежняя сборка ───────────────────────────────────────────────────
@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_split_matches_the_previous_split_exactly(name):
    text = CONFIGS[name]
    assert _new_split(text) == _old_split(text), f"{name}: разбор разошёлся с прежним"


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_adding_a_peer_gives_the_previous_text_byte_for_byte(name):
    """Новый пир в конец — текст тот же, что собирала прежняя правка пира."""
    text = CONFIGS[name]
    old_header, old_peers = _old_split(text)
    want = parsers._build_conf(old_header, [*old_peers, parsers._peer_block(NEW, PSK, "10.8.1.9")])
    header, blocks = conf.split(text)
    got = conf.build(header, [*blocks, conf.block_of(Peer(NEW, PSK, ("10.8.1.9/32",)))])
    assert got.encode() == want.encode(), f"{name}:\n{got!r}\n!=\n{want!r}"


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_removing_each_peer_gives_the_previous_text_byte_for_byte(name):
    text = CONFIGS[name]
    for pub in _keys(text):
        old_header, old_peers = _old_split(text)
        want = parsers._build_conf(old_header, [p for p in old_peers if p["pubkey"] != pub])
        header, blocks = conf.split(text)
        got = conf.build(header, [b for b in blocks if b.pub != pub])
        assert got.encode() == want.encode(), f"{name}, без {pub[:4]}:\n{got!r}\n!=\n{want!r}"


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_rebuilding_without_changes_gives_the_previous_normal_form(name):
    old_header, old_peers = _old_split(text := CONFIGS[name])
    assert conf.build(*conf.split(text)) == parsers._build_conf(old_header, old_peers)


def test_foreign_peer_lines_are_carried_line_for_line():
    """Блок чужого пира после добавления нового — те же строки в том же порядке:
    комментарий, IPv6 в AllowedIPs, PersistentKeepalive, Endpoint."""
    header, blocks = conf.split(CONFIGS["foreign_peer"])
    out = conf.build(header, [*blocks, conf.block_of(Peer(NEW, PSK, ("10.8.1.9/32",)))])
    want = (f"[Peer]\n# телефон, поставлен руками\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, fd00::2/128\n"
            "PersistentKeepalive = 25\nEndpoint = 203.0.113.9:51820\n# конец\n")
    assert want in out, out
    assert out.startswith(HEADER.rstrip("\n") + "\n\n[Peer]\n"), "заголовок [Interface] изменился"


def test_block_of_peer_without_shared_key_has_no_preshared_line():
    b = conf.block_of(Peer(NEW, None, ("10.8.1.9/32", "192.168.5.0/24")))
    assert b.pub == NEW
    assert b.lines == ["[Peer]", f"PublicKey = {NEW}", "AllowedIPs = 10.8.1.9/32, 192.168.5.0/24"], b.lines


def test_build_ends_with_exactly_one_newline_and_one_blank_between_blocks():
    out = conf.build(*conf.split(CONFIGS["blank_lines_and_trailing_spaces"]))
    assert out.endswith("\n") and not out.endswith("\n\n"), repr(out[-10:])
    assert "\n\n\n" not in out, "между блоками больше одной пустой строки"


# ── параметры ────────────────────────────────────────────────────────────────
def test_protocol_key_list_is_the_same_as_the_previous_one():
    """Сторож: перечень параметров протокола у core и у прежнего слоя один и
    тот же, в том же порядке. Разойдутся — конфиги устройств получат не те
    параметры, что читает core (или наоборот)."""
    assert list(conf.OBF_KEYS) == list(awgconf.OBFUSCATION_KEYS)


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_param_matches_the_previous_extract_param(name):
    text = CONFIGS[name]
    for key in (*conf.OBF_KEYS, "ListenPort", "PrivateKey", "Address", "PublicKey", "Nope"):
        assert conf.param(text, key) == awgconf.extract_param(text, key), f"{name}: {key}"


def test_param_reads_commented_protocol_values_and_keeps_empty_ones():
    text = CONFIGS["commented_i1_i5"]
    assert [conf.param(text, k) for k in ("I1", "I2", "I3", "I4", "I5")] == \
        ["<b 0xdeadbeef>", "", "<r 16>", "<t>", ""]
    assert conf.param(text, "S1") is None


def test_param_not_commented_skips_commented_lines():
    """`ListenPort` и `PrivateKey` — только из действующих строк: закомментированный
    прежний ключ не должен стать ключом сервера в конфигах устройств."""
    text = f"[Interface]\n# PrivateKey = {K1}\n#ListenPort = 1111\nPrivateKey = {PRIV}\n"
    assert conf.param(text, "PrivateKey", commented=False) == PRIV
    assert conf.param(text, "ListenPort", commented=False) is None
    assert conf.param(text, "ListenPort") == "1111", "закомментированное по умолчанию читается"


# ── пиры конфига ─────────────────────────────────────────────────────────────
def _blocks(*bodies):
    return conf.split("[Interface]\nPrivateKey = x\n" + "".join(f"\n[Peer]\n{b}\n" for b in bodies))[1]


def test_peers_of_takes_ipv4_from_every_allowed_line_and_item():
    got = conf.peers_of(_blocks(
        f"PublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, fd00::2/128,192.168.5.0/24\nAllowedIPs = 10.8.2.0/24",
    ))
    assert got == (ConfPeer(K1, ("10.8.1.2/32", "192.168.5.0/24", "10.8.2.0/24")),), got


def test_peers_of_cuts_host_bits_and_drops_duplicates():
    got = conf.peers_of(_blocks(f"PublicKey = {K1}\nAllowedIPs = 10.8.1.5/24, 10.8.1.0/24, 10.8.1.7/32"))
    assert got == (ConfPeer(K1, ("10.8.1.0/24", "10.8.1.7/32")),), got


def test_peers_of_skips_bad_entries_and_blocks_without_a_key():
    got = conf.peers_of(_blocks(
        "AllowedIPs = 10.8.1.9/32",                                   # нет ключа
        "PublicKey = not-a-key\nAllowedIPs = 10.8.1.8/32",            # ключ не по форме
        f"PublicKey = {K2}\nAllowedIPs = garbage, 10.8.1.300/32, , 10.8.1.3/32",
        f"PublicKey = {K3}\n# AllowedIPs = 10.8.1.4/32",              # закомментировано
    ))
    assert got == (ConfPeer(K2, ("10.8.1.3/32",)), ConfPeer(K3, ())), got


def test_peers_of_no_peers_is_empty():
    assert conf.peers_of(conf.split(HEADER)[1]) == ()
    assert conf.peers_of([]) == ()


# ── ключи в выводе ───────────────────────────────────────────────────────────
def test_is_key():
    assert conf.is_key(K1)
    for bad in ("", K1[:-1], K1 + "=", "!" * 43 + "=", K1 + "\n", " " + K1):
        assert not conf.is_key(bad), bad


def test_scrub_hides_a_key_in_the_middle_of_a_line():
    out = conf.scrub(f"Line unrecognized: `PrivateKey = {PRIV}' at line 2")
    assert out == "Line unrecognized: `PrivateKey = <key>' at line 2", out


def test_scrub_hides_two_keys():
    out = conf.scrub(f"{K1} and {K2}\n{PRIV}")
    assert out == "<key> and <key>\n<key>", out
    assert all(k not in out for k in (K1, K2, PRIV))


def test_scrub_leaves_a_line_without_keys_alone():
    text = "Warning: `/etc/amnezia/amneziawg/awg0.conf' is world accessible\nRTNETLINK answers: File exists"
    assert conf.scrub(text) == text
