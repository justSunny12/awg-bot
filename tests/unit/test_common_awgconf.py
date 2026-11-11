"""Unit: common/awgconf — разбор текста конфига AmneziaWG без сервера.

Прежнее имя `awgbot.util.awgconf` — реэкспорт тех же объектов: подмена по
любому из имён видна вызывающим обоих."""
from __future__ import annotations

import pytest

from awgbot.common import awgconf
from awgbot.util import awgconf as old

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["OBFUSCATION_KEYS", "extract_param", "parse_interface_params", "split_conf"])
def test_the_old_names_are_the_common_objects(name):
    assert getattr(old, name) is getattr(awgconf, name)


def test_commented_params_are_read_and_peers_split():
    text = ("[Interface]\nListenPort = 51820\nJc = 4\n# I1 = <b 0xf6>\n\n"
            "[Peer]\nPublicKey = DUMMY1\n\nAllowedIPs = 192.0.2.2/32\n[Peer]\nPublicKey = DUMMY2\n")
    assert awgconf.parse_interface_params(text) == {"Jc": "4", "I1": "<b 0xf6>", "ListenPort": "51820"}
    header, peers = awgconf.split_conf(text)
    assert header.endswith("# I1 = <b 0xf6>")
    assert [p["pubkey"] for p in peers] == ["DUMMY1", "DUMMY2"]
    assert peers[0]["lines"] == ["[Peer]", "PublicKey = DUMMY1", "AllowedIPs = 192.0.2.2/32"]
