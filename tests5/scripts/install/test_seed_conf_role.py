"""Досев шаблонов настроек (awg-bot.sh `seed_conf`) по роли установки.

Шлюзу — только шаблоны, все ключи которых объявляют модули роли шлюза: шаблон сервера AWG дал бы агенту шлюза
строку «не принято» на каждый незнакомый ключ на каждом старте. На стоящем шлюзе шаблоны сервера прежних
установок снимаются, если такие же, как в поставке; правленный руками остаётся. Копия «если нет» — без `cp -n`
(coreutils 9.4+ предупреждает о нём строкой на каждый файл), поверх стоящего не пишет.

Набор шлюза сверяется с объявлениями ролей в коде: файл раскладки — шлюзу, если ключи шлюза в нём есть и совпадают
с ключами сервера AWG в нём же.

Функция гоняется bash'ем из настоящего скрипта над настоящими шаблонами `conf/`; `runuser` — подставной (журнал и
исполнение команды), владелец и режим каталога не меняются.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from awgbot.agent.roles import _models, defs
from awgbot.agent.settings import model as settings_model
from awgbot.common import conflayout
from tests5.kit.shell import fake_cmd, flat, sh_func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SRC = flat()
TPL = ROOT / "conf"
AGENT, BOT = "awg-agent", "awg-bot"


def _files_of(role: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for d in settings_model.collect(_models(defs(role))):
        if d.secret:
            continue
        try:
            name, _ = conflayout.locate(d.key)
        except KeyError:
            continue
        out.setdefault(name, set()).add(d.key)
    return out


def _gateway_set() -> set[str]:
    gw, srv = _files_of("gateway"), _files_of("server")
    return {n.removeprefix("agent/") for n, keys in gw.items() if keys == srv.get(n)}


def _script_set() -> set[str]:
    m = re.search(r'^GW_AGENT_CONF="([^"]*)"$', SRC, re.M)
    assert m, "нет перечня шаблонов шлюза"
    return set(m.group(1).split())


def _templates(part: str) -> set[str]:
    return {p.name for p in (TPL / part).glob("*.yaml")}


def _seed(tmp_path: Path, *args: str) -> tuple[subprocess.CompletedProcess, Path, Path]:
    agent, bot = tmp_path / "etc/agent", tmp_path / "etc/bot"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_cmd(bin_dir / "runuser", 'shift 3\nexec "$@"\n')
    prog = "\n".join([
        "set -euo pipefail",
        f'AGENT_CONF="{agent}"; BOT_CONF="{bot}"; INSTALL_DIR="{ROOT}"; AGENT_USER={AGENT}; BOT_USER={BOT}',
        'chown() { :; }; log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }',
        re.search(r'^GW_AGENT_CONF=.*$', SRC, re.M).group(0),          # type: ignore[union-attr]
        sh_func(SRC, "seed_conf"),
        "seed_conf " + " ".join(args),
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    return r, agent, bot


def _names(d: Path) -> set[str]:
    return {p.name for p in d.iterdir()} if d.is_dir() else set()


def test_the_gateway_list_of_the_script_is_the_one_of_the_declarations():
    want = _gateway_set()
    assert want and want <= _templates("agent"), want
    assert _script_set() == want


def test_the_first_run_of_a_gateway_seeds_only_the_gateway_settings(tmp_path):
    r, agent, bot = _seed(tmp_path, "gateway")
    assert r.returncode == 0 and not r.stderr, r.stdout + r.stderr
    assert _names(agent) == _gateway_set()
    assert _names(bot) == _templates("bot")
    for p in (*agent.iterdir(), *bot.iterdir()):
        assert p.read_bytes() == (TPL / p.parent.name / p.name).read_bytes()
        assert oct(p.stat().st_mode)[-3:] == "600", p


def test_a_server_seeds_every_template(tmp_path):
    r, agent, bot = _seed(tmp_path, "server")
    assert r.returncode == 0 and not r.stderr, r.stdout + r.stderr
    assert _names(agent) == _templates("agent") and _names(bot) == _templates("bot")


def test_a_standing_gateway_loses_untouched_server_templates_only(tmp_path):
    agent = tmp_path / "etc/agent"
    agent.mkdir(parents=True)
    server_only = sorted(_templates("agent") - _gateway_set())
    for n in server_only:
        (agent / n).write_bytes((TPL / "agent" / n).read_bytes())
    edited, linked = server_only[0], server_only[1]
    (agent / edited).write_text("DUMMY: by-hand\n", encoding="utf-8")
    (agent / linked).unlink()
    outside = tmp_path / "outside.yaml"
    outside.write_bytes((TPL / "agent" / linked).read_bytes())
    (agent / linked).symlink_to(outside)
    mine = sorted(_gateway_set())[0]
    (agent / mine).write_text("DUMMY: gateway\n", encoding="utf-8")
    r, agent, _ = _seed(tmp_path, "gateway")
    assert r.returncode == 0 and not r.stderr, r.stdout + r.stderr
    assert _names(agent) == _gateway_set() | {edited, linked}
    assert (agent / edited).read_text(encoding="utf-8") == "DUMMY: by-hand\n", "правленное руками снято"
    assert (agent / linked).is_symlink() and outside.exists(), "ссылку на месте файла тронули"
    assert (agent / mine).read_text(encoding="utf-8") == "DUMMY: gateway\n", "стоящий файл переписан"


def test_a_server_keeps_its_standing_files_and_says_nothing_on_stderr(tmp_path):
    agent = tmp_path / "etc/agent"
    agent.mkdir(parents=True)
    first = sorted(_templates("agent"))[0]
    (agent / first).write_text("DUMMY: by-hand\n", encoding="utf-8")
    r, agent, _ = _seed(tmp_path, "server")
    assert r.returncode == 0 and not r.stderr, r.stdout + r.stderr
    assert (agent / first).read_text(encoding="utf-8") == "DUMMY: by-hand\n"


def test_the_copy_does_not_use_cp_no_clobber():
    body = "\n".join(ln for ln in sh_func(SRC, "seed_conf").splitlines() if not ln.lstrip().startswith("#"))
    assert not re.search(r"\bcp\s+-[a-zA-Z]*n", body), "cp -n: coreutils 9.4+ пишет предупреждение на каждый файл"
