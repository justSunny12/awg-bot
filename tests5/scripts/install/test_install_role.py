"""Роль установки читается одним правилом (awg-bot.sh `install_role`): файл
настроек прочитан, ключа role нет — это сервер AWG (client), молча; файла нет
или он не читается — код 1, и только тогда снятие предупреждает «роль
установки не прочитана». Все места скрипта и его частей, которым нужна роль,
спрашивают её через `install_role` / `is_gateway_role`.

Цена ошибки: у сервера ключа role в app.yaml нет по устройству (в шаблоне он
только комментарием), и каждое снятие сервера печатало ложное «роль установки
не прочитана … — снимаю обвязку сервера AWG»; разные способы чтения роли в
разных местах расходятся на первом же непривычном файле.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import LIB_DIR, SCRIPT, flat
from tests5.scripts._parts import _func
from tests5.scripts.install.test_uninstall_tail_copy import _uninstall

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
# Частей, где роль читается своим способом, не осталось. Перечень закрыт в обе стороны.
PENDING: set[str] = set()


def _role(tmp: Path, text: str | None, *, mode: int | None = None) -> subprocess.CompletedProcess:
    app = tmp / "app.yaml"
    if text is not None:
        app.write_text(text, encoding="utf-8")
        if mode is not None:
            app.chmod(mode)
    src = flat()
    prog = "\n".join(["set -euo pipefail", f'CONF_DIR="{tmp}"', _func(src, "yaml_get"), _func(src, "install_role"),
                      _func(src, "is_gateway_role"),
                      'rc=0; r="$(install_role)" || rc=$?; echo "role=[$r] rc=$rc"',
                      'if is_gateway_role; then echo gw=1; else echo gw=0; fi'])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.mark.parametrize("text,want,gw", [
    ('# role: "gateway"\nawg:\n  interface: "awg0"\n', "client", 0),
    ('role: "gateway"\ngateway:\n  conf_dir: "/etc/amnezia/amneziawg"\n', "gateway", 1),
    ("role: gateway   # шлюз\n", "gateway", 1),
    ('role: "client"\n', "client", 0),
    ("role:\n", "client", 0),
], ids=["server-no-key", "gateway", "gateway-bare", "client", "empty-value"])
def test_the_role_of_a_readable_file(tmp_path, text, want, gw):
    r = _role(tmp_path, text)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"role=[{want}] rc=0" in r.stdout and f"gw={gw}" in r.stdout, r.stdout


def test_no_file_is_not_a_role(tmp_path):
    r = _role(tmp_path, None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "role=[] rc=1" in r.stdout and "gw=0" in r.stdout, r.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="root читает файл и без прав")
def test_an_unreadable_file_is_not_a_role(tmp_path):
    r = _role(tmp_path, 'role: "gateway"\n', mode=0)
    assert "role=[] rc=1" in r.stdout and "gw=0" in r.stdout, r.stdout


def test_a_server_without_the_role_key_is_removed_without_a_warning(tmp_path, monkeypatch):
    import tests5.scripts.install.test_uninstall_tail_copy as tc

    def stage(tmp: Path, *, role):
        inst = orig(tmp, role=None)
        (tmp / "etc" / "conf" / "app.yaml").write_text('# role: "gateway"\nawg:\n  interface: "awg0"\n',
                                                        encoding="utf-8")
        return inst
    orig = tc._stage
    monkeypatch.setattr(tc, "_stage", stage)
    r, got = _uninstall(tmp_path, role=None)
    assert r.returncode == 0, r.stderr
    assert got.get("role") == "client", got
    assert "роль установки не прочитана" not in r.stderr, r.stderr


def _role_reads(text: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        code = "" if line.lstrip().startswith("#") else line
        # `yaml_get "<файл>" role` и прежний разбор sed `role: *"?(…)`
        if re.search(r'yaml_get\s+"[^"]*"\s+role\b|role: \*"\?', code):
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


def test_the_pending_list_is_closed_both_ways():
    clean = sorted(f for f in PENDING if not _role_reads((ROOT / f).read_text(encoding="utf-8")))
    assert clean == [], f"роль там больше не читается своим способом — сними из PENDING: {clean}"
