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
    assert got == (ConfPeer(K1, ("10.8.1.2/32", "192.168.5.0/24", "10.8.2.0/24"),
                            ("10.8.1.2/32, fd00::2/128,192.168.5.0/24", "10.8.2.0/24")),), got


def test_peers_of_cuts_host_bits_and_drops_duplicates():
    got = conf.peers_of(_blocks(f"PublicKey = {K1}\nAllowedIPs = 10.8.1.5/24, 10.8.1.0/24, 10.8.1.7/32"))
    assert got == (ConfPeer(K1, ("10.8.1.0/24", "10.8.1.7/32"), ("10.8.1.5/24, 10.8.1.0/24, 10.8.1.7/32",)),), got


def test_peers_of_skips_bad_entries_and_blocks_without_a_key():
    got = conf.peers_of(_blocks(
        "AllowedIPs = 10.8.1.9/32",                                   # нет ключа
        "PublicKey = not-a-key\nAllowedIPs = 10.8.1.8/32",            # ключ не по форме
        f"PublicKey = {K2}\nAllowedIPs = garbage, 10.8.1.300/32, , 10.8.1.3/32",
        f"PublicKey = {K3}\n# AllowedIPs = 10.8.1.4/32",              # закомментировано
    ))
    assert got == (ConfPeer(K2, ("10.8.1.3/32",), ("garbage, 10.8.1.300/32, , 10.8.1.3/32",)),
                   ConfPeer(K3, (), ())), got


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


def test_scrub_hides_a_key_cut_short_where_awg_names_it():
    """Ключ, обрезанный правкой руками, короче формы ключа — по форме его не
    узнать. Вычищается по месту: значение, которое `awg` назвал негодным ключом,
    и то, что стоит за именем ключа в напечатанной строке конфига."""
    cut = PRIV[:30]
    out = conf.scrub(f"Key is not the correct length or format: `{cut}'\nLine unrecognized: `PresharedKey={cut}'")
    assert out == "Key is not the correct length or format: `<key>'\nLine unrecognized: `PresharedKey=<key>'", out


def test_scrub_by_place_leaves_ordinary_words_and_paths_alone():
    """Вычистка по месту не трогает ни пути, ни слова, ни прочие значения в
    кавычках `awg`, ни имя ключа без значения."""
    text = ("Unable to parse IP address: `10.8.1.300'\nInvalid endpoint: `vpn.example.org'\n"
            "PrivateKey is missing in /etc/amnezia/amneziawg/awg0.conf\n/usr/local/sbin/awg-gw-setup")
    assert conf.scrub(text) == text


def test_scrub_leaves_a_line_without_keys_alone():
    text = "Warning: `/etc/amnezia/amneziawg/awg0.conf' is world accessible\nRTNETLINK answers: File exists"
    assert conf.scrub(text) == text


# ── поле allowed: строки AllowedIPs как записаны ─────────────────────────────
def test_allowed_keeps_every_line_as_written_one_value_per_line():
    """Сверка берёт адрес пира из последней строки, а зонд — из всех: строки
    нельзя склеивать, переставлять и чистить от IPv6 и мусора."""
    got = conf.peers_of(_blocks(
        f"PublicKey = {K1}\nAllowedIPs =   10.8.1.2/32 ,fd00::2/128  \nAllowedIPs = garbage\n"
        "AllowedIPs=169.254.88.4/32"))
    assert got[0].allowed == ("10.8.1.2/32 ,fd00::2/128", "garbage", "169.254.88.4/32"), got
    assert got[0].ips == ("10.8.1.2/32", "169.254.88.4/32"), got


def test_a_tail_comment_of_allowed_stays_in_allowed_but_not_in_ips():
    """`AllowedIPs = 10.8.1.2/32 # телефон`: в адреса комментарий не идёт (иначе
    пир без адреса — сверка теряет устройство), а в строке как записана — остаётся."""
    got = conf.peers_of(_blocks(f"PublicKey = {K1}\nAllowedIPs = 10.8.1.2/32, 10.8.1.3/32 # телефон, 10.8.1.4/32"))
    assert got[0].ips == ("10.8.1.2/32", "10.8.1.3/32"), f"адрес из комментария или комментарий в адресах: {got}"
    assert got[0].allowed == ("10.8.1.2/32, 10.8.1.3/32 # телефон, 10.8.1.4/32",), got


def test_a_commented_allowed_line_is_neither_in_ips_nor_in_allowed():
    got = conf.peers_of(_blocks(f"PublicKey = {K1}\n# AllowedIPs = 10.8.1.9/32\nAllowedIPs = 10.8.1.2/32"))
    assert got[0].allowed == ("10.8.1.2/32",) and got[0].ips == ("10.8.1.2/32",), got


def test_a_long_allowed_line_is_cut_to_the_line_limit():
    """Строка длиннее предела договора не должна валить ответ core целиком (тогда
    сверка не видит ни одного пира интерфейса): значение обрезано до предела."""
    from awgbot.core.iface.model import LINE_VALUE
    long = ", ".join(f"10.{i // 256}.{i % 256}.0/24" for i in range(200))
    assert len(long) > LINE_VALUE
    got = conf.peers_of(_blocks(f"PublicKey = {K1}\nAllowedIPs = {long}"))
    assert got[0].allowed == (long[:LINE_VALUE],), len(got[0].allowed[0])


def test_a_peer_with_a_key_not_in_form_is_not_given_at_all():
    """Осознанное отличие от прежнего разбора: пир с ключом не по форме core не
    отдаёт (прежняя сверка видела его чужим пиром)."""
    got = conf.peers_of(_blocks("PublicKey = DUMMY-stranger\nAllowedIPs = 10.8.1.77/32",
                                f"PublicKey = {K1}\nAllowedIPs = 10.8.1.2/32"))
    assert [p.pub for p in got] == [K1], got


# ── строки Address ───────────────────────────────────────────────────────────
def test_addr_lines_are_the_values_of_every_address_line_as_written():
    text = ("[Interface]\nPrivateKey = x\nAddress = 10.8.1.1/24, fd00::1/64\n# Address = 10.9.9.1/24\n"
            "  Address\t=\t169.254.88.1/26 # кворум  \nListenPort = 443\nAddress=10.7.0.1/24\r\n"
            f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n")
    assert conf.addr_lines(text) == ("10.8.1.1/24, fd00::1/64", "169.254.88.1/26 # кворум", "10.7.0.1/24"), \
        conf.addr_lines(text)


def test_addr_lines_of_a_config_without_address_are_empty():
    assert conf.addr_lines("[Interface]\nPrivateKey = x\n# Address = 10.8.1.1/24\n") == ()
    assert conf.addr_lines("") == ()


def test_addr_lines_feed_the_same_values_as_the_previous_reader():
    """Правило зондов считается по значениям адресов: из строк core через
    `probenet.values` — то же, что прежний `probenet.iface_addrs` по тексту."""
    from awgbot.util import probenet
    for text in [*CONFIGS.values(), *ADDR_CONFIGS.values()]:
        assert probenet.values(list(conf.addr_lines(text))) == probenet.iface_addrs(text), text


def test_a_long_address_line_is_cut_to_the_line_limit():
    from awgbot.core.iface.model import LINE_VALUE
    long = ", ".join(f"10.{i // 256}.{i % 256}.1/24" for i in range(200))
    assert conf.addr_lines(f"[Interface]\nAddress = {long}\n") == (long[:LINE_VALUE],)


# ── второй адрес: эталон — прежние with_second / without ─────────────────────
RESP = "169.254.88.1/26"
_TAIL = f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n"
ADDR_CONFIGS = {
    "no_address": f"[Interface]\nPrivateKey = {PRIV}\nListenPort = 443\n" + _TAIL,
    "one": HEADER + _TAIL,
    "two": HEADER.replace("Address = 10.8.1.1/24\n", "Address = 10.8.1.1/24\nAddress = fd00::1/64\n") + _TAIL,
    "already_with_comment": HEADER.replace("Address = 10.8.1.1/24\n",
                                           f"Address = 10.8.1.1/24\nAddress = {RESP} # кворум\n") + _TAIL,
    "already_with_spaces_and_tabs": HEADER.replace("Address = 10.8.1.1/24\n",
                                                   f"Address = 10.8.1.1/24\n \tAddress\t= \t{RESP}  \t\n") + _TAIL,
    "already_first": HEADER.replace("Address = 10.8.1.1/24\n", f"Address = {RESP}\nAddress = 10.8.1.1/24\n"),
    "crlf": (HEADER + _TAIL).replace("\n", "\r\n"),
    "crlf_already": (HEADER.replace("Address = 10.8.1.1/24\n", f"Address = 10.8.1.1/24\nAddress = {RESP}\n")
                     + _TAIL).replace("\n", "\r\n"),
    "address_mid_header": (f"[Interface]\nPrivateKey = {PRIV}\nListenPort = 443\nJc = 4\n"
                           "Address = 10.8.1.1/24\nJmin = 10\nH1 = 100-200\n" + _TAIL),
    "several_values_in_one_line": HEADER.replace("Address = 10.8.1.1/24", f"Address = 10.8.1.1/24, {RESP}") + _TAIL,
    "commented_address_only": f"[Interface]\nPrivateKey = {PRIV}\n# Address = {RESP}\n" + _TAIL,
    "no_final_newline": (HEADER + _TAIL).rstrip("\n"),
    "empty": "",
}


@pytest.mark.parametrize("name", list(ADDR_CONFIGS))
def test_with_addr_is_byte_for_byte_the_previous_with_second(name):
    """Инвариант записи: второй адрес — своей строкой сразу после первой
    `Address`; уже есть — текст как был. Расхождение с прежней сборкой —
    гость и основа пишут разные конфиги, вотчдог видит «внешнее изменение»."""
    from awgbot.infra.awg import addrs
    text = ADDR_CONFIGS[name]
    assert conf.with_addr(text, RESP) == addrs.with_second(text, RESP), name


@pytest.mark.parametrize("name", list(ADDR_CONFIGS))
def test_without_addr_is_byte_for_byte_the_previous_without(name):
    from awgbot.infra.awg import addrs
    text = ADDR_CONFIGS[name]
    assert conf.without_addr(text, RESP) == addrs.without(text, RESP), name
    added = addrs.with_second(text, RESP)[0]
    assert conf.without_addr(added, RESP) == addrs.without(added, RESP), name


def test_with_addr_puts_its_own_line_right_after_the_first_address():
    out, added = conf.with_addr(ADDR_CONFIGS["address_mid_header"], RESP)
    lines = out.split("\n")
    assert added and lines[lines.index("Address = 10.8.1.1/24") + 1] == f"Address = {RESP}", out
    assert out.replace(f"Address = {RESP}\n", "", 1) == ADDR_CONFIGS["address_mid_header"]


@pytest.mark.parametrize("name, added", [("no_address", False), ("one", True), ("already_with_comment", False),
                                         ("already_with_spaces_and_tabs", False), ("crlf_already", False),
                                         ("several_values_in_one_line", True), ("commented_address_only", False)])
def test_with_addr_says_whether_the_line_was_added(name, added):
    """Значение в строке с несколькими адресами строкой второго адреса не
    считается (как и у прежнего); нет ни одной `Address` — не добавляется."""
    text = ADDR_CONFIGS[name]
    out, got = conf.with_addr(text, RESP)
    assert got is added and (out != text) is added, (name, out)


def test_with_addr_twice_changes_nothing():
    once, _ = conf.with_addr(ADDR_CONFIGS["one"], RESP)
    assert conf.with_addr(once, RESP) == (once, False)


def test_without_addr_of_an_absent_line_changes_nothing():
    for name in ("no_address", "one", "two", "several_values_in_one_line", "commented_address_only", "empty"):
        text = ADDR_CONFIGS[name]
        assert conf.without_addr(text, RESP) == (text, False), name


def test_without_addr_drops_the_line_with_a_comment_and_keeps_the_first():
    out, dropped = conf.without_addr(ADDR_CONFIGS["already_with_comment"], RESP)
    assert dropped and out == HEADER + _TAIL, out


# ── строка PublicKey без «=» ─────────────────────────────────────────────────
BARE_KEY_LINE = HEADER + f"\n[Peer]\nPublicKey\nAllowedIPs = 10.8.1.4/32\n\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.8.1.2/32\n"


def test_a_public_key_line_without_equals_is_a_block_without_key_not_a_crash():
    """`PublicKey` без значения (правили руками) — блок без ключа, а не
    `IndexError`: прежде разбор падал, и любая операция над интерфейсом
    отвечала `internal` вместо дела. Пир без ключа не отдаётся, соседи — да."""
    header, blocks = conf.split(BARE_KEY_LINE)
    assert [b.pub for b in blocks] == [None, K1], blocks
    assert blocks[0].lines == ["[Peer]", "PublicKey", "AllowedIPs = 10.8.1.4/32"], blocks[0].lines
    assert conf.peers_of(blocks) == (ConfPeer(K1, ("10.8.1.2/32",), ("10.8.1.2/32",)),)


def test_a_block_with_a_bare_public_key_line_is_carried_as_written():
    """Правка соседнего пира не трогает испорченный блок: он переносится
    строка в строку, как любой чужой."""
    header, blocks = conf.split(BARE_KEY_LINE)
    kept = [b for b in blocks if b.pub != K1]
    assert conf.build(header, kept) == HEADER.rstrip() + "\n\n[Peer]\nPublicKey\nAllowedIPs = 10.8.1.4/32\n"


def test_conf_peers_over_a_config_with_a_bare_public_key_line_answer():
    """Сквозь core: пиры конфига над таким конфигом — ответ с годными пирами,
    а не `internal`. (Правку пира над ним ядро не примет — `awg` сам отвергнет
    строку без значения; это уже отказ программы, а не сбой разбора.)"""
    from tests.corekit import Awg, FakeHost, core_over
    from awgbot.core.iface import api as iface_api
    from awgbot.proto.client import remote
    from awgbot.proto.transport.inproc import InProc
    host = FakeHost()
    awg = Awg(host).put("awg0", BARE_KEY_LINE, up=False)          # ядро такой конфиг не примет — интерфейс опущен
    ip = InProc(core_over(host).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    stub = remote(iface_api.Api, "iface", ip)
    assert [p.pub for p in stub.conf_peers("awg0")] == [K1]
    assert awg.text() == BARE_KEY_LINE, "чтение тронуло конфиг"
