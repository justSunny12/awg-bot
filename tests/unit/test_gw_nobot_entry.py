"""Вход шлюза без бота (runtime/main/gwnobot.py, выбор входа в client.py): процесс
без BOT_TOKEN собирается целиком без aiogram и без пакета бота; уведомления канала —
приёмнику, правки сообщений нет, вопрос документа ждёт терминала; остановка — в
порядке входа с ботом. Обязательные секреты — по роли (`config.validate`).

Цена ошибки: aiogram, подтянутый цепочкой импортов, — шлюз без бота ломается
вместе с ботом (и в отдельном процессе агента его не будет вовсе); вопрос,
показанный «в чат», которого нет, — молча потерянный; секреты, обязательные шлюзу,
— шлюз без бота не стартует полным входом никогда.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.domain.gateway import join as gwjoin
from awgbot.runtime import agentsock, guestlink, gwmail, gwrelay, linkclient, poolprobe, preflight, quorum
from awgbot.runtime import main as pkg
from awgbot.runtime import scheduler as sched
from awgbot.runtime.main import common, join as mjoin
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# Свежий процесс: сеть закрыта тем же сторожем, что у тестов; служба хоста — сокет,
# которого нет (каждый вызов — отказ сразу); сокет агента — во временном каталоге.
# Вход собирается до подъёма сокета агента (последний шаг перед ожиданием), затем —
# какие модули в процессе.
_PROBE = r"""
import asyncio, json, sys
from tests import netguard
netguard.install()
from awgbot.agent import serve
from awgbot.runtime import agentsock, preflight
from awgbot.runtime import main as pkg
serve.SOCK = sys.argv[1]
preflight.check_fatal = lambda: None
up = asyncio.Event()
real = agentsock.ensure


async def ensure(services, path=None):
    try:
        return await real(services, path)
    finally:
        up.set()
agentsock.ensure = ensure


async def go():
    task = asyncio.ensure_future(pkg.main())
    waiter = asyncio.ensure_future(up.wait())
    await asyncio.wait({task, waiter}, timeout=60, return_when=asyncio.FIRST_COMPLETED)
    out = {"up": up.is_set(), "ended": task.done() and repr(task.exception()),
           "aiogram": sorted(m for m in sys.modules if m.split(".")[0] == "aiogram"),
           "bot": sorted(m for m in sys.modules if m == "awgbot.bot" or m.startswith("awgbot.bot.")),
           "entry": sorted(m for m in sys.modules if m.startswith("awgbot.runtime.main."))}
    task.cancel(); waiter.cancel()
    await asyncio.gather(task, waiter, return_exceptions=True)
    print("PROBE " + json.dumps(out))

asyncio.run(go())
"""


def test_the_entry_without_a_token_assembles_without_aiogram(tmp_path):
    conf, data = tmp_path / "conf", tmp_path / "data"
    conf.mkdir()
    data.mkdir()
    (conf / "app.yaml").write_text('role: "gateway"\n', encoding="utf-8")
    env_file = tmp_path / "env"
    env_file.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("BOT_TOKEN", "ADMIN_ID")}
    env.update(AWG_BOT_CONF_DIR=str(conf), AWG_BOT_DATA_DIR=str(data), AWG_BOT_ENV=str(env_file),
               AWG_CORE_SOCK=str(tmp_path / "no-core.sock"), PYTHONDONTWRITEBYTECODE="1")
    with sock_dir() as d:
        proc = subprocess.run([sys.executable, "-c", _PROBE, os.path.join(d, "agent.sock")], cwd=ROOT,
                              capture_output=True, text=True, timeout=120, env=env)
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("PROBE ")), "")
    assert proc.returncode == 0 and line, proc.stdout[-2000:] + proc.stderr[-3000:]
    got = json.loads(line[len("PROBE "):])
    assert got["up"] and got["ended"] is False, (got, proc.stderr[-3000:])
    assert "awgbot.runtime.main.gwnobot" in got["entry"] and "awgbot.runtime.main.gateway" not in got["entry"], got
    assert got["aiogram"] == [], f"вход без бота затянул aiogram: {got['aiogram'][:10]}"
    assert got["bot"] == [], f"вход без бота затянул пакет бота: {got['bot'][:10]}"


# ── обязательные секреты — по роли ──────────────────────────────────────────

@pytest.mark.parametrize("token, admin", [("", 0), ("42:DUMMY", 0), ("", 7)])
def test_a_gateway_needs_neither_a_token_nor_an_admin(monkeypatch, token, admin):
    monkeypatch.setattr(config, "ROLE", "gateway")
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    monkeypatch.setattr(config, "ADMIN_ID", admin)
    config.validate()


@pytest.mark.parametrize("token, admin, missing", [("", 7, ["BOT_TOKEN"]), ("42:DUMMY", 0, ["ADMIN_ID"]),
                                                   ("", 0, ["BOT_TOKEN", "ADMIN_ID"])])
@pytest.mark.parametrize("role", ["client", "gatewy"])
def test_the_server_and_an_unknown_role_need_both_as_before(monkeypatch, role, token, admin, missing):
    monkeypatch.setattr(config, "ROLE", role)
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    monkeypatch.setattr(config, "ADMIN_ID", admin)
    with pytest.raises(RuntimeError) as e:
        config.validate()
    named = [n for n in ("BOT_TOKEN", "ADMIN_ID") if n in str(e.value)]
    assert named == missing, str(e.value)


# ── режим сопряжения или полный вход ────────────────────────────────────────

@pytest.mark.parametrize("state, doc, want", [
    ("pairing", False, True), ("accepted", False, True), ("linked", False, True), ("refused", False, True),
    ("linked", True, False), ("done", False, False), ("", False, False)])
def test_the_pairing_mode_ends_with_the_first_document_mark(tmp_path, monkeypatch, state, doc, want):
    path = tmp_path / "join.json"
    if state:
        path.write_text(json.dumps({"id": "DUMMY", "state": state, **({"doc": 1} if doc else {})}),
                        encoding="utf-8")
    monkeypatch.setattr(gwjoin, "JOIN_FILE", str(path))
    monkeypatch.setattr(config, "ROLE", "gateway")
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    assert mjoin.join_pending() is want
    monkeypatch.setattr(config, "BOT_TOKEN", "42:DUMMY")
    assert mjoin.join_pending() is False, "с токеном режима сопряжения нет — как прежде"


@pytest.mark.parametrize("token, want", [("", "run_gateway_nobot"), ("42:DUMMY", "run_gateway")])
async def test_the_full_entry_of_a_gateway_is_chosen_by_the_token(monkeypatch, tmp_path, token, want):
    chosen: list[str] = []
    for name in ("run_join", "run_gateway", "run_gateway_nobot", "run_guest"):
        async def entry(_n=name) -> None:
            chosen.append(_n)
        monkeypatch.setattr(pkg, name, entry)
    monkeypatch.setattr(gwjoin, "JOIN_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(preflight, "check_fatal", lambda: None)
    monkeypatch.setattr(pkg.settings, "init", lambda conf_dir: None)
    monkeypatch.setattr(config, "ROLE", "gateway")
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    await pkg.main()
    assert chosen == [want]


# ── сборка: крючки канала, планировщик, остановка ───────────────────────────

class _Watcher:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def stop(self):
        pass


class _Sched:
    def shutdown(self, wait=False):
        pass


class _Run:
    """Вход шлюза без бота до ожидания: подменены хост, канал, сокет и планировщик."""

    def __init__(self, monkeypatch, tmp_path):
        self.events: list = []
        self.sched_kw: dict = {}
        self.up = asyncio.Event()
        monkeypatch.setattr(common, "SHUTDOWN_STEP_S", 0.05)
        monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "gw.db"))
        monkeypatch.setattr(pkg, "ConfWatcher", _Watcher)
        monkeypatch.setattr(preflight, "collect_warnings_gateway", lambda s: [])

        async def idle(*a, **k):
            return None
        monkeypatch.setattr(poolprobe, "run", idle)

        def setup(services, bot, **kw):
            self.events.append("scheduler")
            self.sched_kw = {"bot": bot, **kw}
            return _Sched()
        monkeypatch.setattr(sched, "setup_gateway_scheduler", setup)
        monkeypatch.setattr(linkclient, "ensure", lambda s: self.events.append("channel"))

        async def ensure(services, path=None):
            self.events.append(("socket", gwrelay._loop is asyncio.get_running_loop()))
            self.up.set()
            return True
        monkeypatch.setattr(agentsock, "ensure", ensure)
        for module, name in ((agentsock, "agentsock"), (quorum, "quorum"), (guestlink, "guestlink"),
                             (linkclient, "linkclient")):
            async def stop(_n=name):
                self.events.append(("stop", _n))
            monkeypatch.setattr(module, "shutdown", stop)

    async def __aenter__(self):
        self.task = asyncio.ensure_future(pkg.run_gateway_nobot())
        await asyncio.wait_for(self.up.wait(), 10)
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await self.task


async def test_the_channel_hooks_go_to_the_receiver_and_the_question_waits(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.gwmail")
    monkeypatch.setattr(linkclient, "_edit", None)             # крючок процесса: чужой тест мог его оставить
    async with _Run(monkeypatch, tmp_path) as run:
        box = run.sched_kw["send"].__self__
        assert isinstance(box, gwmail.Mailbox) and run.sched_kw["bot"] is None
        assert run.sched_kw["resend"] == box.resend
        assert linkclient._notify == box.say, "уведомления канала — не приёмнику"
        assert linkclient._edit is None, "у шлюза без бота поставлен крючок правки сообщений — править нечего"
        await linkclient._ask("mail")                      # вопрос ждёт терминала: ничего не падает и не шлёт
        await linkclient._notify("DUMMY <b>note</b>")
        assert any(r.name == "awgbot.gwmail" and r.levelno == logging.INFO and "DUMMY note" in r.getMessage()
                   for r in caplog.records), "уведомление канала не дошло до журнала"
    order = [e if isinstance(e, str) else e[0] for e in run.events]
    assert order.index("scheduler") < order.index("channel") < order.index("socket"), run.events
    assert ("socket", True) in run.events, "сокет поднят без цикла процесса для ответа серверу"
    assert [e[1] for e in run.events if isinstance(e, tuple) and e[0] == "stop"] == \
        ["agentsock", "quorum", "guestlink", "linkclient"]
    assert gwrelay._loop is None, "цикл остановленного процесса остался названным"


async def test_the_start_finishes_a_pairing_left_after_the_first_document(monkeypatch, tmp_path):
    from awgbot.domain.gateway import GatewayServices
    seen: list[str] = []
    monkeypatch.setattr(GatewayServices, "join_finish_start", lambda self, bot="": seen.append(bot) or True)
    async with _Run(monkeypatch, tmp_path):
        pass
    assert seen == [""], "полный старт без бота не довёл сопряжение"
