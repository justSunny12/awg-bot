"""Окна, в которых линк шлюза стоит без своей защиты или его ключи лежат не там.

Карантин сопряжения (`join.nft`): повторное подключение стоящего шлюза или перезагрузка до ввода кода — юнит
поднимает линк на ключах токена. Раньше карантин грузился только после подъёма: секунды линк стоял под прежней
таблицей защиты, без запрета пересылки сопряжения. Конец сопряжения (JOIN_FINISH=1) карантин снимает — грузить его
перед подъёмом незачем.

Срез конфига линка для `awg syncconf` несёт PrivateKey и PSK: раньше он ложился в /tmp, и снятие прогона по сроку
(SIGTERM) оставляло его там — ловушка выхода его не знала.

Настоящий `routing-gw-setup.sh` под подставными программами (`tests5/kit/shkit.py`).
"""
from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

from tests5.kit.shcases.gw import GWE, HOST, IN, JOIN_NFT, LINK, UNIT_ENV, UP, link_conf, uplink_conf
from tests5.kit.shkit import Case, Run, run_case

pytestmark = pytest.mark.unit

S = "routing-gw-setup.sh"
JOIN_LOAD = shlex.join(["nft", "-f", f"<R>{GWE}/join.nft"])     # строка вызова — как её пишет журнал подмен


def _cmds(snap: dict) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def _unit_run(tmp, env: dict) -> dict:
    """Прогон, каким его зовёт юнит на загрузке: копия скрипта в /usr/local/sbin, конфиг линка — с диска, линк
    лежит, шлюз помечен и его аплинк стоит."""
    snap = run_case(Case(S, "unit-run", ("--apply", f"<R>{LINK}"), env={**UNIT_ENV, "AWG_GW_UNIT_RUN": "1", **env},
                         seed={LINK: (link_conf("j"), 0o600), UP: (uplink_conf(), 0o600), f"{GWE}/join.nft": JOIN_NFT},
                         links=("awg0", "eth0"), rules=HOST, place="sbin"), tmp)
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    return snap


def test_the_join_quarantine_is_loaded_before_the_link_comes_up(tmp_path):
    cmds = _cmds(_unit_run(tmp_path, {}))
    up = cmds.index("awg-quick up awglink")
    assert JOIN_LOAD in cmds[:up], f"линк поднят до карантина сопряжения: {cmds[:up + 1]}"


def test_at_the_end_of_the_join_the_quarantine_is_not_loaded_before_the_link(tmp_path):
    cmds = _cmds(_unit_run(tmp_path, {"JOIN_FINISH": "1"}))
    up = cmds.index("awg-quick up awglink")
    assert JOIN_LOAD not in cmds, f"конец сопряжения грузит карантин, который снимает: {cmds}"
    assert "nft delete table inet awg_gw_join" in cmds[up:], cmds


def test_without_a_join_there_is_nothing_to_load_before_the_link(tmp_path):
    snap = run_case(Case(S, "unit-run", ("--apply", f"<R>{LINK}"), env={**UNIT_ENV, "AWG_GW_UNIT_RUN": "1"},
                         seed={LINK: (link_conf(), 0o600), UP: (uplink_conf(), 0o600)},
                         links=("awg0", "eth0"), rules=HOST, place="sbin"), tmp_path)
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    assert not [c for c in _cmds(snap) if "join.nft" in c], _cmds(snap)


# ── срез конфига линка ──────────────────────────────────────────────────────

def _syncconf(tmp: Path, monkeypatch, *, term: bool) -> tuple[dict, Path, Path]:
    """`--link-apply` с теми же ключами (syncconf). Подставной `awg syncconf` запоминает, где лежит срез и с каким
    режимом, а с `term` — шлёт SIGTERM самому прогону, как служба хоста по сроку."""
    seen = Path(os.path.realpath(tmp)) / "seen"
    orig = Run.tools

    def tools(self, absent):
        orig(self, absent)
        body = (self.fake / "awg.body").read_text(encoding="utf-8")
        hook = ('if [ "$1" = syncconf ]; then\n'
                f'  {{ printf "%s\\n" "$3"; ls -l "$3" | cut -c1-10; }} > "{seen}"\n'
                + ('  kill -TERM "$PPID"\n' if term else "") + "fi\n")
        (self.fake / "awg.body").write_text(hook + body, encoding="utf-8")

    monkeypatch.setattr(Run, "tools", tools)
    snap = run_case(Case(S, "syncconf", ("--link-apply", IN),
                         env={**UNIT_ENV, "PEER_LAN_NETS": "192.168.50.0/24", "IFACE_NETS": "192.168.1.0/24"},
                         seed={IN: link_conf(allowed="10.8.1.0/24, 10.99.99.0/30, 192.168.50.0/24"),
                               LINK: (link_conf(keepalive="25"), 0o600)},
                         links=("awglink",), rules=HOST), tmp)
    assert seen.is_file(), f"syncconf не позван: {_cmds(snap)}"
    path = seen.read_text(encoding="utf-8").splitlines()[0]
    return snap, Path(path), Path(os.path.realpath(tmp)) / "fs"


def test_the_strip_of_the_link_conf_is_beside_the_other_copies_not_in_tmp(tmp_path, monkeypatch):
    snap, strip, root = _syncconf(tmp_path, monkeypatch, term=False)
    assert snap["rc"] == 0 and "link: syncconf" in snap["stdout"], snap["stdout"] + snap["stderr"]
    assert strip.parent == root / GWE.lstrip("/"), f"срез с ключами линка лёг в {strip}"
    assert not strip.exists(), "срез с ключами линка остался после применения"


def test_the_strip_is_readable_by_root_only(tmp_path, monkeypatch):
    _syncconf(tmp_path, monkeypatch, term=False)
    mode = (Path(os.path.realpath(tmp_path)) / "seen").read_text(encoding="utf-8").splitlines()[1]
    assert mode == "-rw-------", f"срез с ключами линка с режимом {mode}"


def test_a_run_stopped_by_term_during_syncconf_leaves_no_strip(tmp_path, monkeypatch):
    snap, strip, root = _syncconf(tmp_path, monkeypatch, term=True)
    assert snap["rc"] == 143, f"прогон не снят сигналом: код {snap['rc']}: {snap['stdout']}"
    assert not strip.exists(), f"после снятия по сроку срез с ключами линка остался: {strip}"
    leftovers = sorted(p.name for p in (root / GWE.lstrip("/")).glob(".conf-in.*")) + \
        sorted(p.name for p in (root / "tmp").iterdir())
    assert leftovers == [], f"после снятия по сроку остались временные копии: {leftovers}"
