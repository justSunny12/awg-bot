"""Роль установки читается одним правилом (awg-bot.sh `install_role`): ключ
`AWG_CORE_ROLE` файла окружения службы хоста (`core/core.env`) — `server` или
`gateway`; файла нет, он не читается, ключа нет или слово не то — код 1 и пусто,
и только тогда снятие предупреждает «роль установки не прочитана». Все места
скрипта и его частей, которым нужна роль, спрашивают её через `install_role` /
`is_gateway_role`.

Цена ошибки: у службы хоста роли по умолчанию нет — угаданная неверно, роль
сняла бы чужую обвязку или поставила юнит не той роли; разные способы чтения
роли в разных местах расходятся на первом же непривычном файле.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import LIB_DIR, SCRIPT, core_funcs, etc_globals, flat
from tests5.scripts._parts import _func
from tests5.scripts.install.test_uninstall_tail_copy import _uninstall

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
# Частей, где роль читается своим способом, не осталось. Перечень закрыт в обе стороны.
PENDING: set[str] = set()


def _role(tmp: Path, text: str | None, *, mode: int | None = None) -> subprocess.CompletedProcess:
    env = tmp / "etc" / "core" / "core.env"
    if text is not None:
        env.parent.mkdir(parents=True)
        env.write_text(text, encoding="utf-8")
        if mode is not None:
            env.chmod(mode)
    src = flat()
    prog = "\n".join(["set -euo pipefail", etc_globals(tmp, etc=tmp / "etc"), core_funcs(src),
                      _func(src, "install_role"), _func(src, "is_gateway_role"),
                      'rc=0; r="$(install_role)" || rc=$?; echo "role=[$r] rc=$rc"',
                      'if is_gateway_role; then echo gw=1; else echo gw=0; fi'])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.mark.parametrize("text,want,gw", [
    ("AWG_CORE_ROLE=server\n", "server", 0),
    ("# DUMMY\nAWG_CORE_AWG_DIR=/etc/amnezia/amneziawg\nAWG_CORE_ROLE=gateway\n", "gateway", 1),
    ('AWG_CORE_ROLE="gateway"\n', "gateway", 1),
    ("# AWG_CORE_ROLE=gateway\nAWG_CORE_ROLE=server\n", "server", 0),
    ("AWG_CORE_ROLE=server\nAWG_CORE_ROLE=gateway\n", "server", 0),
], ids=["server", "gateway", "gateway-quoted", "commented-line", "first-line-wins"])
def test_the_role_of_a_readable_file(tmp_path, text, want, gw):
    r = _role(tmp_path, text)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"role=[{want}] rc=0" in r.stdout and f"gw={gw}" in r.stdout, r.stdout


@pytest.mark.parametrize("text", [None, "AWG_CORE_AWG_DIR=/etc/amnezia/amneziawg\n", "AWG_CORE_ROLE=client\n",
                                  "AWG_CORE_ROLE=\n", "AWG_CORE_ROLE=gateways\n"],
                         ids=["no-file", "no-key", "old-word", "empty", "other-word"])
def test_no_role_is_not_a_role(tmp_path, text):
    """Умолчания нет: ни отсутствие файла или ключа, ни слово вне `server|gateway` сервером
    не считаются."""
    r = _role(tmp_path, text)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "role=[] rc=1" in r.stdout and "gw=0" in r.stdout, r.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="root читает файл и без прав")
def test_an_unreadable_file_is_not_a_role(tmp_path):
    r = _role(tmp_path, "AWG_CORE_ROLE=gateway\n", mode=0)
    assert "role=[] rc=1" in r.stdout and "gw=0" in r.stdout, r.stdout


def test_a_server_with_its_role_is_removed_without_a_warning(tmp_path):
    r, got = _uninstall(tmp_path, role="server")
    assert r.returncode == 0, r.stderr
    assert got.get("role") == "server", got
    assert "роль установки не прочитана" not in r.stderr, r.stderr


def _role_reads(text: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        code = "" if line.lstrip().startswith("#") else line
        # роль из файла мимо install_role: core_get ключа роли, разбор файла grep/sed/awk по ключу,
        # прежние `yaml_get "<файл>" role` и sed `role: *"?(…)`
        if re.search(r'core_get\s+AWG_CORE_ROLE|(?:grep|sed|awk)\b[^\n]*AWG_CORE_ROLE'
                     r'|yaml_get\s+"[^"]*"\s+role\b|role: \*"\?', code):
            out.append(f"{n}: {line.strip()}")
    return out


def test_the_role_is_read_in_one_place():
    hits = {}
    for path in [SCRIPT, *sorted(LIB_DIR.glob("*.sh"))]:
        rel = str(path.relative_to(ROOT))
        found = _role_reads(path.read_text(encoding="utf-8"))
        if rel == "awg-bot.sh":
            body = _func(path.read_text(encoding="utf-8"), "install_role")
            found = [h for h in found if h.split(": ", 1)[1] not in body]
        if found and rel not in PENDING:
            hits[rel] = found
    assert hits == {}, f"роль читается мимо install_role: {hits}"
    assert _role_reads(_func(SCRIPT.read_text(encoding="utf-8"), "install_role")), "сторож не видит самого чтения"


def test_the_pending_list_is_closed_both_ways():
    clean = sorted(f for f in PENDING if not _role_reads((ROOT / f).read_text(encoding="utf-8")))
    assert clean == [], f"роль там больше не читается своим способом — сними из PENDING: {clean}"
