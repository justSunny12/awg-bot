"""Маскарад и MSS-кламп таблицы защиты шлюза — на каждом туннеле, куда обвязка сама направляет трафик.

Метку Telegram и GitHub цепочка output ставит всегда, а правило «метка → таблица» и маршрут в ней — строки политики,
которые обвязка дописывает в конфиг аплинка. Шлюз без ключа признания (переустановлен, аплинк стоит) метит трафик
агента в такой туннель так же; без маскарада пакеты уходят с чужим адресом, сервер их отбрасывает, и ответов агенту нет —
а новый аплинк шлюз ставит только после ответа человека в этом самом боте.

Цена ошибки в другую сторону: маскарад на чужом туннеле человека (без строк обвязки, со строками другой таблицы,
копия конфига) меняет его работу; набор в статусе или в признании подделал бы признание шлюза (шаг 1б, VPN-транзит);
два правила на одно имя у признанного шлюза меняют таблицу, которую сверяет агент.

Настоящий `routing-gw-setup.sh --apply` под подставными программами (`tests5/kit/shkit.py`).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shcases.gw import GWE, HC, HOST, IN, UNIT_ENV, link_conf, uplink_conf
from tests5.kit.shcases._common import key
from tests5.kit.shkit import Case, rule, run_case
from tests5.kit.shell import SH
from tests5.scripts.links._gw_setup_common import SCRIPT, render_uplink

pytestmark = pytest.mark.unit

STEERED = render_uplink(uplink_conf())
UNMARKED = {"ADMIN_IPS": ""}


def _apply(tmp_path: Path, env: dict[str, str], confs: dict[str, str], links=("eth0",),
           rules=()) -> tuple[dict, Path]:
    seed = {IN: link_conf(), **{f"{HC}/{name}": (text, 0o600) for name, text in confs.items()}}
    snap = run_case(Case("routing-gw-setup.sh", "nat-steered", ("--apply", IN), env=env, seed=seed,
                         links=links, rules=(*rules, *HOST)), tmp_path / "sh")
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    return snap, Path(os.path.realpath(tmp_path / "sh")) / "fs"


def _read(root: Path, path: str) -> str:
    return (root / path.lstrip("/")).read_text("utf-8")


def _guard(root: Path) -> str:
    """Таблица защиты без корня прогона: пути хоста в ней — под каталогом своего прогона."""
    return _read(root, f"{GWE}/guard.nft").replace(str(root.parent), "<T>")


def _nat(root: Path) -> list[tuple[str, str, bool]]:
    """Правила по имени выхода в порядке таблицы: (имя, masquerade | mss, только помеченный трафик)."""
    out = []
    for ln in _read(root, f"{GWE}/guard.nft").splitlines():
        ln = ln.strip()
        if ln.startswith('oifname "') and (ln.endswith("masquerade") or "maxseg" in ln):
            out.append((ln.split('"')[1], "masquerade" if ln.endswith("masquerade") else "mss",
                        "meta mark 0x1 " in ln))
    return out


def _status(root: Path) -> dict[str, str]:
    return dict(ln.split("=", 1) for ln in _read(root, f"{GWE}/gateway.status").splitlines() if "=" in ln)


def _rules_for(*names: str, marked: tuple[str, ...] = ()) -> list[tuple[str, str, bool]]:
    """Ожидаемые правила: признанному аплинку (names) — без условия, направленным туннелям (marked) — по метке."""
    every = [(n, False) for n in names] + [(n, True) for n in marked]
    return [(n, "mss", m) for n, m in every] + [(n, "masquerade", m) for n, m in every]


def _step2(snap: dict) -> list[str]:
    """Вывод шага 2 (таблица защиты) — строки от его заголовка до следующего."""
    lines = snap["stdout"]
    start = next(i for i, ln in enumerate(lines) if ln.startswith("── 2."))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("── "))
    return lines[start:end]


# ── непризнанный шлюз со стоящим аплинком обвязки ───────────────────────────
def test_an_unmarked_gateway_with_a_standing_uplink_masquerades_into_it(tmp_path):
    snap, root = _apply(tmp_path, UNMARKED, {"awg0.conf": STEERED}, links=("awg0", "eth0"))
    assert _nat(root) == _rules_for(marked=("awg0",))
    st = _status(root)
    assert (st["GW_STATUS"], st["UPLINK_IF"]) == ("unmarked", ""), st
    cmds = [c["cmd"] for c in snap["calls"]]
    assert not [c for c in cmds if "ip rule add" in c or " table 100" in c], "шаг 1б признал шлюз без ключа"


def test_vpn_transit_still_needs_the_recognized_uplink(tmp_path):
    env = {**UNMARKED, "LAN_MODE": "1", "LAN_SUBNETS": "192.168.1.0/24"}
    _, root = _apply(tmp_path, env, {"awg0.conf": STEERED}, links=("awg0", "eth0"))
    assert _nat(root) == _rules_for(marked=("awg0",))
    assert _status(root)["LAN_ERROR"] == "lan_no_uplink"


# ── туннели, в которые обвязка трафик не направляет ─────────────────────────
@pytest.mark.parametrize("confs", [
    {"awg0.conf": uplink_conf()},
    {"awg0.conf": render_uplink(uplink_conf(), table="1000")},
    {"awg0.conf": render_uplink(uplink_conf(), table="10")},
    {"awg0.conf": uplink_conf(), "awg0.conf.before": STEERED, "awg0.conf.bak-20261210": STEERED},
    {"awglink2.conf": STEERED},
    {"-awg.conf": STEERED, "awg0123456789abcd.conf": STEERED, "awg 0.conf": STEERED, 'awg"0.conf': STEERED},
], ids=["no_steering_lines", "other_table_longer", "other_table_shorter", "copies", "link", "names_out_of_shape"])
def test_a_tunnel_the_gateway_does_not_steer_into_gets_no_rules(tmp_path, confs):
    _, root = _apply(tmp_path / "t", UNMARKED, confs, links=("awg0", "eth0"))
    _, bare = _apply(tmp_path / "bare", UNMARKED, {}, links=("awg0", "eth0"))
    assert _nat(root) == []
    assert _guard(root) == _guard(bare)


def test_a_steered_tunnel_is_found_under_a_non_default_table_and_name(tmp_path):
    env = {**UNMARKED, "UPLINK_TABLE": "120"}
    snap, root = _apply(tmp_path / "t", env, {"wg_up.1-a.conf": render_uplink(uplink_conf(), table="120"),
                                              "awg0123456789ab.conf": render_uplink(uplink_conf(), table="120"),
                                              "awg0.conf": STEERED})
    assert _nat(root) == _rules_for(marked=("awg0123456789ab", "wg_up.1-a"))
    bare, _ = _apply(tmp_path / "bare", env, {"awg0.conf": STEERED})
    extra = [ln for ln in _step2(snap) if ln not in _step2(bare)]
    assert len(extra) == 1 and "awg0123456789ab" in extra[0] and "wg_up.1-a" in extra[0], extra


# ── признанный шлюз ─────────────────────────────────────────────────────────
def test_a_recognized_gateway_table_is_byte_for_byte_the_previous_one(tmp_path):
    """Аплинк, признанный по ключу, и есть туннель со строками обвязки: одно правило на имя, таблица прежняя."""
    links = ("awg0", "awglink", "eth0")
    s_snap, steered = _apply(tmp_path / "s", UNIT_ENV, {"awg0.conf": STEERED}, links=links)
    p_snap, plain = _apply(tmp_path / "p", UNIT_ENV, {"awg0.conf": uplink_conf()}, links=links)
    assert _nat(steered) == _rules_for("awg0")
    assert _guard(steered) == _guard(plain)
    assert _step2(s_snap) == _step2(p_snap)
    assert _status(steered)["GW_STATUS"] == "confirmed"


def test_a_recognized_gateway_also_covers_another_steered_tunnel_but_recognizes_only_its_uplink(tmp_path):
    links = ("awg0", "awg1", "awglink", "eth0")
    snap, root = _apply(tmp_path, UNIT_ENV, {"awg0.conf": STEERED, "awg1.conf": render_uplink(uplink_conf("b"))},
                        links=links, rules=(rule("awg show awg1 public-key", out=key("otherdev") + "\n"),))
    assert _nat(root) == _rules_for("awg0", marked=("awg1",))
    st = _status(root)
    assert (st["GW_STATUS"], st["UPLINK_IF"]) == ("confirmed", "awg0"), st
    assert not [c["cmd"] for c in snap["calls"] if "dev awg1 table" in c["cmd"]]


# ── метка ───────────────────────────────────────────────────────────────────
def _nat_block(tg_mark: str) -> list[str]:
    """Кусок шага 2, собирающий правила, — под sh: признанный awg0, направленные awg0 и awg1."""
    script = SCRIPT.read_text(encoding="utf-8")
    start = script.index('NAT_IFS="${UPLINK_IF:-}"')
    end = script.index("\n", script.index('[ -z "$_extra" ] || say', start)) + 1
    prog = ("say() { :; }\nsteered_ifs() { printf 'awg0\\nawg1\\n'; }\n"
            f"UPLINK_IF=awg0; UPLINK_TABLE=100; TG_MARK='{tg_mark}'\n" + script[start:end]
            + 'printf \'%s\\n\' "$UPLINK_MASQ" "$UPLINK_MSS"\n')
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


@pytest.mark.parametrize("tg_mark", ["", "0x1;x", "0x1 0x2"], ids=["empty", "injection", "two_words"])
def test_without_a_mark_in_shape_only_the_recognized_uplink_gets_rules(tg_mark):
    """Метку скрипт проверяет на входе (пустая — умолчание, не по форме — отказ); здесь сторож самого набора:
    без метки нечем выделить трафик агента, и направленный туннель правил не получает."""
    got = _nat_block(tg_mark)
    assert len(got) == 2 and all(ln.startswith('oifname "awg0" ') and "mark" not in ln for ln in got), got


def test_a_mark_in_shape_limits_the_rules_of_a_steered_tunnel_to_it():
    got = _nat_block("0x2")
    assert [ln.split('"')[1] for ln in got] == ["awg0", "awg1", "awg0", "awg1"], got
    assert ["meta mark 0x2 " in ln for ln in got] == [False, True, False, True], got
