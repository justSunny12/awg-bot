"""Перенастройка шлюза без бота (`awg-bot reconfigure`, ветка шлюза в awg-bot.sh) и её
признак «шлюз подключён» (tools/gwjoined.py); итог `awg-bot join` у шлюза без бота
(tools/join.py).

Без BOT_TOKEN шлюз подключён, если в базе агента есть участник-администратор (его
назвало сопряжение): перенастройка идёт, токен и администратор не спрашиваются —
токен ведёт только сервер AWG. Не подключён — прежний отказ «нет команды
подключения», до первого действия; не узнать (база не читается) — отказ, но не
«нет»: не узнать ≠ нет. С токеном — всё как прежде. Признак читает базу только на
чтение: файла базы не заводит и в неё не пишет.

Цена ошибки: перенастройка шлюза без бота, спросившая токен, — у шлюза появляется
бот мимо сервера (или установщик зависает на вопросе); отказ подключённому шлюзу —
его не перенастроить вовсе; признак, заводящий базу, — следующий старт примет
пустую базу за свежую установку.
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
from pathlib import Path

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.common import config
from awgbot.domain.gateway import GatewayServices
from awgbot.infra.db import Database
from tests.botscript import flat
from tools import gwjoined
from tools import join as tjoin

pytestmark = pytest.mark.unit

STUBS = ("require_root", "ensure_awg_kernel", "ensure_python", "ensure_resolver_sets", "ensure_venv_ready", "seed_conf",
         "configure_gateway", "install_unit", "core_start", "systemctl", "cleanup_delivery", "warn", "log", "sleep")


def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


class _Gw:
    """Ветка шлюза `cmd_reconfigure` под bash: python окружения подставной — пишет argv и
    отвечает кодом признака; шаги, у которых есть последствия, пишут своё имя."""

    def __init__(self, tmp_path: Path, *, token: str = "", joined: int = 0, venv: bool = True) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        (self.inst / "awgbot").mkdir(parents=True)
        (self.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
        self.log = tmp_path / "steps.log"
        if venv:
            (self.inst / "venv" / "bin").mkdir(parents=True)
            py = self.inst / "venv" / "bin" / "python"
            py.write_text(f'#!/bin/sh\necho "python $*" >> "{self.log}"\nexit {joined}\n', encoding="utf-8")
            py.chmod(0o755)
        (tmp_path / "etc").mkdir()
        self.conf = tmp_path / "etc" / "conf"
        self.conf.mkdir()
        (self.conf / "app.yaml").write_text('role: "gateway"\n', encoding="utf-8")
        (tmp_path / "etc" / "env").write_text(f"BOT_TOKEN={token}\n" if token else "", encoding="utf-8")

    def run(self) -> subprocess.CompletedProcess:
        src = flat()
        stubs = "".join(f"{n}() {{ :; }}\n" for n in STUBS)
        steps = "".join(f'{n}() {{ echo "{n}" >> "{self.log}"; }}\n'
                        for n in ("build_venv", "setup_secrets", "validate_config"))
        prog = ("set -euo pipefail\n"
                f'INSTALL_DIR="{self.inst}"; ETC_DIR="{self.tmp / "etc"}"; CONF_DIR="{self.conf}"\n'
                f'ENV_FILE="{self.tmp / "etc" / "env"}"; DATA_DIR="{self.tmp / "data"}"; SERVICE=awg-bot; GW_JOIN=""\n'
                'die() { echo "DIE $*" >&2; exit 1; }\nok() { echo "OK $*"; }\n' + stubs + steps
                + "\n".join(_func(src, n) for n in ("env_get", "yaml_get", "install_role", "is_gateway_role",
                                                     "bot_tool", "cmd_reconfigure"))
                + "\ncmd_reconfigure --role gateway\n")
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                              env={"PATH": "/usr/bin:/bin"})

    def steps(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


def test_a_joined_gateway_without_a_token_is_reconfigured_without_secrets(tmp_path):
    gw = _Gw(tmp_path, joined=gwjoined.RC_JOINED)
    r = gw.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert gw.steps() == ["python -m tools.gwjoined", "build_venv", "validate_config"], gw.steps()
    done = [ln for ln in r.stdout.splitlines() if ln.startswith("OK ")][-1]
    assert "sudo awg-bot ask" in done, done


def test_a_gateway_with_a_token_is_reconfigured_as_before(tmp_path):
    gw = _Gw(tmp_path, token="42:DUMMY", joined=gwjoined.RC_NOT)
    r = gw.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert gw.steps() == ["build_venv", "setup_secrets", "validate_config"], "с токеном признак не нужен"
    done = [ln for ln in r.stdout.splitlines() if ln.startswith("OK ")][-1]
    assert "awg-bot ask" not in done, done


def _refusal(tmp_path: Path, name: str, **kw) -> tuple[str, list[str]]:
    gw = _Gw(tmp_path / name, **kw)
    r = gw.run()
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    return r.stderr.strip().splitlines()[0], gw.steps()


def test_a_gateway_that_is_not_joined_is_refused_before_any_step(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "c").mkdir()
    not_joined, steps = _refusal(tmp_path, "a", joined=gwjoined.RC_NOT)
    assert steps == ["python -m tools.gwjoined"], steps
    without_venv, steps = _refusal(tmp_path, "b", venv=False)
    assert steps == [] and without_venv == not_joined, "без окружения Python — прежний отказ"
    unknown, steps = _refusal(tmp_path, "c", joined=gwjoined.RC_UNKNOWN)
    assert steps == ["python -m tools.gwjoined"] and unknown != not_joined, "не узнать — это не «не подключён»"


# ── признак: администратор в базе агента ─────────────────────────────────────

@pytest.fixture()
def base(tmp_path, monkeypatch):
    path = tmp_path / "data" / "bot.db"
    path.parent.mkdir()
    monkeypatch.setattr(config, "DB_PATH", path)
    return path


def _gateway_db(path: Path, *, admin: bool) -> None:
    d = Database(str(path))
    d.init_schema()
    if admin:
        GatewayServices(d).agent.identity.admin_put([BindingRef(provider="cli", subject="root", label="", handle="")])
    d.close()


def _stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size


def test_the_sign_is_an_admin_in_the_base(base):
    _gateway_db(base, admin=True)
    before = _stamp(base)
    assert gwjoined.main([]) == gwjoined.RC_JOINED
    # читатель базы в режиме WAL заводит служебные файлы журнала — сама база не меняется
    assert _stamp(base) == before, "признак записал в базу"


def test_a_base_without_an_admin_is_not_joined(base):
    _gateway_db(base, admin=False)
    assert gwjoined.main([]) == gwjoined.RC_NOT


def test_no_base_is_not_joined_and_no_file_appears(base):
    assert gwjoined.main([]) == gwjoined.RC_NOT
    assert not base.exists(), "признак завёл файл базы"


@pytest.mark.parametrize("content", [b"DUMMY not a base", b""])
def test_an_unreadable_base_is_unknown(base, capsys, content):
    base.write_bytes(content)
    assert gwjoined.main([]) == gwjoined.RC_UNKNOWN
    assert capsys.readouterr().err.strip(), "причина не названа"


def test_a_base_without_identity_tables_is_unknown(base, capsys):
    with sqlite3.connect(base) as con:
        con.execute("CREATE TABLE dummy (x INTEGER)")
    assert gwjoined.main([]) == gwjoined.RC_UNKNOWN


# ── итог `awg-bot join` ──────────────────────────────────────────────────────

def test_the_join_result_without_a_bot_names_the_command_not_the_chat(monkeypatch, capsys):
    monkeypatch.setattr(tjoin, "_status", lambda: {"state": "done", "bot": "", "name": "DUMMY-gw", "nobot": True})
    assert tjoin._follow(0) == 0
    out = capsys.readouterr().out.strip()
    assert out == tjoin.DONE_NOBOT.format(name="DUMMY-gw") and "@" not in out


def test_the_join_result_with_a_bot_is_unchanged(monkeypatch, capsys):
    monkeypatch.setattr(tjoin, "_status", lambda: {"state": "done", "bot": "DUMMY_gw_bot", "name": "DUMMY-gw"})
    assert tjoin._follow(0) == 0
    out = capsys.readouterr().out
    assert "@DUMMY_gw_bot" in out and out.strip() != tjoin.DONE_NOBOT.format(name="DUMMY-gw")


def test_the_terminal_reads_the_mark_written_by_the_agent(tmp_path):
    from tests.gwdocstand import Stand, join
    j, files, _session, _svc = join(Stand())
    files.data = {"id": "DUMMY", "slot": 2, "state": "linked"}
    assert j.finish_start("") is True
    assert files.status.get("nobot") is True, "агент без токена не отметил итог без бота"
    files.data = {"id": "DUMMY", "slot": 2, "state": "linked"}
    files.bot_token = lambda: "42:DUMMY"                           # type: ignore[method-assign]
    assert j.finish_start("DUMMY_gw_bot") is True
    assert "nobot" not in files.status, "у шлюза с ботом итог — прежний"


def test_the_first_document_mark_is_set_once_and_only_on_the_permanent_keys():
    from tests.gwdocstand import Stand, join
    j, files, _session, _svc = join(Stand())
    for state in ("pairing", "accepted", "done", "refused"):
        files.data = {"id": "DUMMY", "state": state}
        assert j.doc_applied() is False and "doc" not in files.data, state
    files.data = {"id": "DUMMY", "state": "linked"}
    assert j.doc_applied() is True and files.data["doc"] == 1
    assert j.doc_applied() is True, "агент не перезапустился — следующий документ снова просит перезапуск"
    assert files.data["state"] == "linked", "конец сопряжения — у полного старта"
