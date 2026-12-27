"""Фид доменов шлюза пересобирается при правке «напрямую» по скачанному исходнику — тем же правилом, что сборка.

Цена ошибки: строка чужого фида на `#` (у dnsmasq — «все домены»), которую сборка выбросила, возвращается с первой же
правкой списка «напрямую», и весь трафик локальной сети уходит в туннель.
"""
from __future__ import annotations

import re

from tests5.kit.shcases.lan import DIGS, DOM, IN, LISTS, SNAPSET, SYNC_IN, vpn_line
from tests5.kit.shkit import Case, run_case
from tests5.scripts.links._gw_setup_common import SCRIPT

FEED, SRC = "/etc/awg-gw/dns/conf.d/awg-gw-vpn-feed.conf", "/var/lib/awg-gw/vpn-feed.src"
GOOD = vpn_line("video.example.net")


def _feed(tmp_path, src: str) -> str:
    case = Case(DOM[0], "sync", ("sync", IN), helper=DOM[1], unordered=("dig",),
                seed={IN: SYNC_IN, **LISTS, SRC: src}, rules=(*DIGS, SNAPSET))
    got = run_case(case, tmp_path)
    assert got["rc"] == 0, got["stderr"]
    found, = tmp_path.rglob(FEED.rpartition("/")[2])
    return found.read_text(encoding="utf-8")


def test_a_rebuilt_feed_has_only_domain_names(tmp_path):
    bad = [vpn_line(d) for d in ("#", ".", "video.example.net/#", "localhost", "-a.example.net", "*.example.net")]
    assert _feed(tmp_path, "# feed\n" + "".join(bad) + GOOD) == "# feed\n" + GOOD


def test_a_rebuilt_feed_keeps_what_the_build_keeps(tmp_path):
    good = "# feed\n" + GOOD + vpn_line("a.example.net/B-1.Example.NET/xn--e1afmkfd.xn--p1ai")
    assert _feed(tmp_path, good) == good


def test_both_writers_of_the_feed_have_one_rule():
    found = re.findall(r"grep -\S+ '(\^\(#\.\*\|nftset=.*)' \"\$TMP", SCRIPT.read_text(encoding="utf-8"))
    assert len(found) == 2 and found[0] == found[1]
