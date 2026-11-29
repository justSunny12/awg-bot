"""
Шов «скрипт линка → core»: сторона шлюза, которую пишет install/routing-link-setup.sh на ВПС, читается
core (`link.slot_side`) видом `link` — `allow.lines_of(text, "link")`, где из комментариев допустим только
штамп. Проверяется вывод настоящего скрипта в каждом режиме, который пишет сторону шлюза: первичная
(`--apply`, `--join-stage`) и `.next` смены ключей (`--rekey-stage`, с I1 и без).

Цена ошибки: лишняя строка в файле — и `slots.join_issue` на хосте всегда отказывает «не прочитать», команду
подключения шлюза не выпустить; в `.next` — смена ключей слота не доходит до шлюза.

Скрипт гоняется целиком под sh с подставными `awg`, `awg-quick`, `ip`, `iptables`, `ss`, `systemctl`.
"""
from __future__ import annotations

import pytest

from awgbot.core.link import allow
from tests5.scripts.links.test_link_script_join import JID, _Vps

pytestmark = pytest.mark.unit

I1 = "<b 0xDUMMY01>"


def _side(text: str):
    conf = allow.lines_of(text, "link")
    keys = {ln.key for ln in conf.lines}
    assert {"PrivateKey", "PublicKey", "Endpoint", "AllowedIPs"} <= keys, keys
    return conf


@pytest.mark.parametrize("mode, env", [("--apply", {}), ("--join-stage", {"JOIN_ID": JID})], ids=["apply", "join-stage"])
def test_the_live_gateway_side_passes_the_link_whitelist(tmp_path, mode, env):
    vps = _Vps(tmp_path, live=False)
    r = vps.run(mode, **env)
    assert r.returncode == 0, r.stdout + r.stderr
    _side(vps.gw.read_text(encoding="utf-8"))


@pytest.mark.parametrize("i1", ["", I1], ids=["plain", "with-i1"])
def test_the_next_gateway_side_of_a_rekey_passes_the_link_whitelist(tmp_path, i1):
    vps = _Vps(tmp_path, live=True)
    r = vps.run("--rekey-stage", LINK_I1=i1)
    assert r.returncode == 0, r.stdout + r.stderr
    conf = _side(vps.p(vps.gw, ".next").read_text(encoding="utf-8"))
    assert ("I1" in {ln.key for ln in conf.lines}) is bool(i1)


def test_the_gateway_side_has_no_comment_at_all(tmp_path):
    """Ни штампа сопряжения (он — стороне ВПС), ни иных комментариев: сторона шлюза едет в токен и документ."""
    vps = _Vps(tmp_path, live=False)
    assert vps.run("--join-stage", JOIN_ID=JID).returncode == 0
    assert vps.run("--rekey-stage").returncode == 0
    for path in (vps.gw, vps.p(vps.gw, ".next")):
        assert not [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.lstrip().startswith("#")], path
