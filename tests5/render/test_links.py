"""Грамматика параметра `/start` (`awgbot/render/links.py`): ссылки экрана «весь список»
`list-<вид>[-<ref>|-<ключ>][-n]` и параметры экранов ролей `<слово>[-<id>[-t]]`.

Слова экранов ролей сверяются с исходником тега `v4.2.0` — читаются из тега, а не цитируются.

Цена ошибки: параметр `/start` — ввод человека и одновременно то, что бот сам вписал в ссылку. Ссылка, которую
build собрал, а parse не узнал, открывает главную вместо списка («нажал — не то»); мусор, который parse
принял, — чужое число слота или ключ снимка, пролезший мимо строгой грамматики. Параметр длиннее 64 знаков или
вне алфавита Telegram в ссылку не возьмётся — хвост перестанет быть ссылкой у всех. Слово экрана, сменившееся
после обновления, — ссылки в уже отправленных сообщениях ведут на главную.
"""
from __future__ import annotations

import ast
import html
import re
import subprocess
from functools import cache
from types import SimpleNamespace

import pytest

from awgbot.render import links
from awgbot.render.textfmt import admin_device_link
from tests5.kit.arch import ROOT

TAG = "v4.2.0"
KINDS = ["gwnets", "gwpeers", "peernets", "fwunres", "drift", "migdrop", "sshfrom", "sshunres", "tunaddr", "snap"]
TG_PAYLOAD = re.compile(r"[A-Za-z0-9_-]{1,64}")


@cache
def _tag_tree(path: str) -> ast.Module:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip(f"нет исходника тега {TAG}: {path}")
    return ast.parse(done.stdout)


def _const(path: str, name: str) -> str:
    for node in _tag_tree(path).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            assert isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            return node.value.value
    raise AssertionError(f"{path}: нет {name}")


# ── список экрана «весь список» ─────────────────────────────────────────────

@pytest.mark.parametrize("new", [False, True])
@pytest.mark.parametrize("ref", [0, 1, links.REF_MAX])
@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_builds_and_parses_back(kind, ref, new):
    """Что бот вписал в хвост, то и откроется: вид, слот и метка «-n» доходят до экрана без потерь."""
    p = links.build(kind, ref, new=new)
    assert TG_PAYLOAD.fullmatch(p), p
    assert links.parse(p) == links.Link(kind=kind, ref=ref, key="", new=new), p
    assert links.is_list(p)


@pytest.mark.parametrize("new", [False, True])
def test_a_snapshot_key_builds_and_parses_back(new):
    p = links.build("snap", key="k3x9a2bq7d", new=new)
    assert p == "list-snap-k3x9a2bq7d" + ("-n" if new else ""), p
    assert links.parse(p) == links.Link(kind="snap", ref=0, key="k3x9a2bq7d", new=new)


def test_the_documented_examples_parse():
    assert links.parse("list-gwnets-2") == links.Link("gwnets", 2)
    assert links.parse("list-peernets") == links.Link("peernets")
    assert links.parse("list-drift-2-n") == links.Link("drift", 2, new=True)


def test_the_longest_parameter_fits_telegram():
    """Самый длинный вид (10 букв), ключ снимка и метка — в 64 знаках."""
    longest = links.build("abcdefghij", key="z" * 10, new=True)
    assert len(longest) <= 64 and TG_PAYLOAD.fullmatch(longest), longest
    assert links.parse(longest) == links.Link("abcdefghij", key="z" * 10, new=True)
    widest_slot = links.build("abcdefghij", links.REF_MAX, new=True)
    assert len(widest_slot) <= 64 and links.parse(widest_slot) is not None, widest_slot


@pytest.mark.parametrize("junk", [
    "list-", "list", "list-gwnets-x", "list-snap-ABC", "list-gwnets-99999999999", "list-gwnets-2-n-n",
    "list-gwnets-0", f"list-gwnets-{links.REF_MAX + 1}", "list-gwnets-12345678", "list-GWNETS",
    "list-g", "list-abcdefghijk", "list-gwnets-2-t", "list-gwnets--2", "list-gwnets-2-", " list-gwnets-2",
    "list-gwnets-2\n", "list-snap-k3x9a2bq7", "list-snap-k3x9a2bq7d1", "cl-5", "gw-2-n", "", None,
])
def test_junk_is_not_a_list_link(junk):
    assert links.parse(junk) is None, junk
    assert not links.is_list(junk or "")


def test_ten_digits_are_a_key_and_up_to_seven_a_slot():
    """Десять знаков [a-z0-9] — ключ снимка, и десять цифр подряд тоже; третьего разбора нет."""
    assert links.parse("list-snap-1234567890") == links.Link("snap", 0, "1234567890", False)
    assert links.parse("list-gwnets-1000000") == links.Link("gwnets", 10 ** 6, "", False)
    assert links.parse("list-gwnets-1000001") is None
    assert links.parse("list-gwnets-15-n") == links.Link("gwnets", 15, "", True)


def test_build_without_ref_has_no_dangling_dash():
    assert links.build("peernets") == "list-peernets"
    assert links.build("peernets", 0, new=True) == "list-peernets-n"


# ── параметры экранов ролей ─────────────────────────────────────────────────

@pytest.mark.parametrize("ours, path, name", [
    ("ONLINE", "awgbot/bot/texts/admin/common.py", "ONLINE_PAYLOAD"),
    ("EXPIRING", "awgbot/bot/texts/admin/common.py", "EXPIRING_PAYLOAD"),
    ("UNASSIGNED", "awgbot/bot/texts/admin/common.py", "UNASSIGNED_PAYLOAD"),
    ("UPD", "awgbot/bot/texts/admin/common.py", "UPD_PAYLOAD"),
    ("TRAFFIC", "awgbot/bot/texts/admin/common.py", "TRAFFIC_PAYLOAD"),
    ("TRAFFIC_LOCAL", "awgbot/bot/texts/admin/common.py", "RF_PAYLOAD"),
    ("REFRESH", "awgbot/bot/texts/admin/common.py", "REFRESH_PAYLOAD"),
    ("REFRESH", "awgbot/bot/texts/gateway/panel.py", "REFRESH_PAYLOAD"),
    ("MIGRATION", "awgbot/bot/texts/admin/panel.py", "MIGRATION_PAYLOAD"),
    ("GW", "awgbot/bot/texts/routing/access.py", "GW_CARD_PAYLOAD"),
    ("SUB", "awgbot/bot/texts/client/common.py", "SUB_PAYLOAD"),
    ("RF", "awgbot/bot/texts/client/common.py", "RF_PAYLOAD_CLIENT"),
    ("DEV", "awgbot/bot/texts/client/common.py", "DEV_PAYLOAD"),
])
def test_screen_words_are_the_release_words(ours, path, name):
    assert getattr(links, ours) == _const(path, name)


@pytest.mark.parametrize("ours", ["EXTEND", "CL", "DEV"])
def test_heads_written_inline_in_the_release_parser_are_the_same(ours):
    """«extend», «cl», «dev» стояли литералами в разборщике администратора тега."""
    fn = next(n for n in ast.walk(_tag_tree("awgbot/bot/links.py"))
              if isinstance(n, ast.FunctionDef) and n.name == "parse_admin")
    literals = {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert getattr(links, ours) in literals


@pytest.mark.parametrize("word, ref, t", [("online", None, False), ("traffic", 3, True), ("traffic_local", 4, False),
                                          ("cl", 999_999_999, False), ("dev", 0, False)])
def test_a_screen_parameter_builds_and_parses_back(word, ref, t):
    p = links.param(word, ref, t)
    assert TG_PAYLOAD.fullmatch(p), p
    assert links.parse_param(p) == links.Param(word, ref, t)


def test_t_without_an_id_is_dropped_at_build():
    """Хвост «-t» бывает только за id: слово без id строится словом."""
    assert links.param("online", None, True) == "online"


@pytest.mark.parametrize("junk", ["", None, "cl-", "cl-x", "cl-²", "dev-٣", "cl-1234567890", "online-t", "cl-5-t-t",
                                  "Cabcdefghijk", "cl-5-n", "-5", "gw--2", "dev12", "CL-5"])
def test_junk_is_not_a_screen_parameter(junk):
    """Цифры Юникода, число без предела, хвост не по форме и заглавные — не параметр экрана."""
    assert links.parse_param(junk) is None, junk


def test_a_plain_word_parses_as_a_word_without_an_id():
    """Слово без id разбирается словом: какое слово — экран, решает бот (коды приглашений тут же отсеиваются)."""
    assert links.parse_param("dev12") is None
    assert links.parse_param("whatever") == links.Param("whatever")


def test_the_device_link_takes_its_word_from_the_grammar():
    dev = SimpleNamespace(id=7, name="Тел &")
    got = admin_device_link(dev, "alpha_bot")
    assert f"?start={links.param(links.DEV, 7)}\"" in got and html.escape(dev.name) in got, got
    assert links.parse_param(links.param(links.DEV, 7)) == links.Param(links.DEV, 7)
