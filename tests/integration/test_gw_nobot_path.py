"""Шлюз без адаптера — весь путь без BOT_TOKEN, сквозь обе стороны: сопряжение,
конец сопряжения по первому применённому документу, старт полным входом без бота,
применение документа на работающем шлюзе без бота; и смена режима на ходу в обе
стороны (раздел «без бота» шлюзу с ботом, токен шлюзу без бота).

Сервер — настоящие Services поверх модели скрипта линка; шлюз — настоящий
GatewayServices (сцена теста подключения командой): «Без бота» при выпуске
команды, код, смена ключей `auto=join`, новая форма канала, документ ровно тот,
что строит сервер. Вход шлюза без бота — настоящий `run_gateway_nobot` над базой
шлюза сцены: планировщик, приёмник уведомлений, сокет агента (команда `ask` на
живом сокете), конец сопряжения и `join_done` серверу. Подменены: перезапуск
процесса (окружение нового процесса выставляется так, как его прочёл бы он),
клиент канала (сообщения между сторонами — телами, без сокета), монитор, наблюдатель
конфигов.

Цена ошибки: шлюз, подключённый «Без бота», навсегда в режиме сопряжения — ни
планировщика, ни монитора, ни ответа `awg-bot ask`, а сервер ждёт `join_done` и
через сутки снимает подключение; выбор входа по токену, а не по сопряжению, —
шлюз без бота стартовал бы с ботом без токена и падал по кругу.
"""
from __future__ import annotations

import asyncio
import contextlib
import os

import pytest

from awgbot.agent import serve
from awgbot.common import config, idwire
from awgbot.common.gwchan import id1
from awgbot.domain.gateway import GatewayServices
from awgbot.domain.gateway import join as gwjoin
from awgbot.runtime import agentsock, gwmail, linkclient, poolprobe, preflight
from awgbot.runtime import main as pkg
from awgbot.runtime import scheduler as sched
from awgbot.util import joinsas
from tests.integration import _join_common as jc
from tests.integration import test_gw_agent_socket as live
from tests.integration import test_gw_id1_session as form
from tests.integration import test_join_end_to_end as e2e
from tests.protokit import sock_dir
from tools import agentcli, ask
from tools import join as tjoin
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration
admin, vps, pi = jc.admin, jc.vps, e2e.pi


@pytest.fixture()
def server(services, vps, tmp_path, monkeypatch):
    """Сервер AWG без токена бота слота: сборка документа читает /root/gw-<линк>.conf модели."""
    from awgbot.domain.services.gwchannel import cfg as cfgmod
    env = tmp_path / "srv.env"
    env.write_text("", encoding="utf-8")
    monkeypatch.setenv("AWG_BOT_ENV", str(env))
    real_open = open

    def _open(path, *a, **kw):
        p = str(path)
        if p.startswith("/root/"):
            p = str(vps.root / p[len("/root/"):])
        return real_open(p, *a, **kw)
    monkeypatch.setattr(cfgmod, "open", _open, raising=False)
    return services


@pytest.fixture()
def gateway(pi, monkeypatch):
    """Роль шлюза и пути сцены для нового процесса: файл сопряжения и файл хода — те
    же, что у сервисов сцены (их читает и выбор входа, и вход)."""
    monkeypatch.setattr(config, "ROLE", "gateway")
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(gwjoin, "JOIN_FILE", pi.s._join_file)
    monkeypatch.setattr(gwjoin, "STATUS_FILE", pi.s._join_status_file)
    monkeypatch.setattr(gwjoin.GatewayJoinMixin, "_join_file", pi.s._join_file)
    monkeypatch.setattr(gwjoin.GatewayJoinMixin, "_join_status_file", pi.s._join_status_file)
    return pi


def _new_form(srv, gw) -> None:
    """Сессия на постоянных ключах: шлюз называет новую форму, сервер — в ответ."""
    srv.gwlink_session_opened(1, "5.0.0", 2, list(id1.gateway_caps()))
    role = form._role(list(id1.gateway_caps()))
    gw.s.set_link_role(True, caps=role["caps"], bot=role["adapters"][0]["handle"])


def _doc(srv, gw) -> dict:
    form._snapshot(srv, gw.s)
    doc = srv.gwcfg_due(srv.db.gateway(1))
    assert doc is not None, "сервер не прислал документ шлюзу на постоянных ключах"
    return doc


def _paired_without_bot(srv, gw) -> None:
    """«Без бота» на сервере, команда, код, постоянные ключи, новая форма."""
    gw.join(srv.agent.join.issue(no_bot=True)["command"])
    code = e2e._pair(srv, gw)
    assert srv.agent.join.code(1, srv.gwjoin(1)["id"], joinsas.show(code))["result"] == "ok"
    e2e._keys(srv, gw)
    assert srv.gateway_bot_is_off(1) and gw.s.join_state()["state"] == "linked"
    _new_form(srv, gw)


class _Entries:
    """Какой вход выбрал старт процесса (`main()`): подмены трёх входов роли шлюза."""

    def __init__(self, monkeypatch) -> None:
        self.chosen: list[str] = []
        for name in ("run_join", "run_gateway", "run_gateway_nobot"):
            async def entry(_n=name) -> None:
                self.chosen.append(_n)
            monkeypatch.setattr(pkg, name, entry)
        monkeypatch.setattr(preflight, "check_fatal", lambda: None)
        monkeypatch.setattr(pkg.settings, "init", lambda conf_dir: None)

    async def start(self) -> str:
        self.chosen.clear()
        await pkg.main()
        assert len(self.chosen) == 1, self.chosen
        return self.chosen[0]


@pytest.fixture()
def entries(monkeypatch):
    return _Entries(monkeypatch)


class _Watcher:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def stop(self):
        pass


@contextlib.asynccontextmanager
async def _running_without_bot(gw, monkeypatch):
    """Настоящий вход шлюза без бота над базой сцены — до подъёма сокета агента.
    Отдаёт (путь сокета, планировщик и его доставки)."""
    me = os.geteuid()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if cred.uid == me else None)
    monkeypatch.setattr(agentcli, "hostname", lambda: live.HOST)
    monkeypatch.setattr(config, "DB_PATH", str(gw.root / "pi.db"))
    monkeypatch.setattr(pkg, "ConfWatcher", _Watcher)
    monkeypatch.setattr(preflight, "collect_warnings_gateway", lambda s: [])

    async def idle(*a, **k):
        return None
    monkeypatch.setattr(poolprobe, "run", idle)
    monkeypatch.setattr(GatewayServices, "monitor_tick", lambda self: [])
    monkeypatch.setattr(linkclient, "on_tick", idle)
    monkeypatch.setattr(linkclient, "shutdown", idle)
    channel: list = []
    monkeypatch.setattr(linkclient, "ensure", lambda services: channel.append(services))
    built: dict = {}
    real_sched = sched.setup_gateway_scheduler

    def setup(services, bot, **kw):
        built.update(kw, bot=bot, scheduler=real_sched(services, bot, **kw))
        return built["scheduler"]
    monkeypatch.setattr(sched, "setup_gateway_scheduler", setup)
    up = asyncio.Event()
    real_ensure = agentsock.ensure
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        monkeypatch.setattr(serve, "SOCK", path)

        async def ensure(services, p=None):
            got = await real_ensure(services, p)
            up.set()
            return got
        monkeypatch.setattr(agentsock, "ensure", ensure)
        task = asyncio.ensure_future(pkg.run_gateway_nobot())
        try:
            await asyncio.wait_for(up.wait(), 20)
            assert not task.done(), task.exception() if task.done() else ""
            yield path, built, channel
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait_for(task, 20)
            assert agentsock._server is None, "сокет остановленного входа остался"


# ── пути без BOT_TOKEN ───────────────────────────────────────────────────────

async def test_pairing_without_a_token_starts_the_pairing_mode(server, gateway, entries):
    gateway.join(server.agent.join.issue(no_bot=True)["command"])
    assert await entries.start() == "run_join"
    code = e2e._pair(server, gateway)
    assert server.agent.join.code(1, server.gwjoin(1)["id"], joinsas.show(code))["result"] == "ok"
    e2e._keys(server, gateway)
    assert gateway.s.join_state()["state"] == "linked"
    assert await entries.start() == "run_join", "линк на постоянных ключах, документа ещё нет — сопряжение не доведено"


async def test_the_first_applied_document_ends_the_pairing_without_a_token(server, gateway, entries):
    _paired_without_bot(server, gateway)
    doc = _doc(server, gateway)
    assert doc["bot"] == {"p": ""} and "token" not in doc
    res = gateway.s.apply_cfg(doc)
    assert {"env", "link", "bot"} <= set(res["ack"]["applied"]), res["ack"]
    assert res["restart"], "первый документ без токена не перезапускает агента — шлюз остаётся в сопряжении"
    assert e2e._env_token(gateway) == "" and config.BOT_TOKEN == ""
    assert gateway.s.join_state()["state"] == "linked", "конец сопряжения — у полного старта, не у документа"
    chan(server).cfg.ack_in(1, res["ack"])
    assert await entries.start() == "run_gateway_nobot"
    again = gateway.s.apply_cfg(_doc(server, gateway))
    assert again["restart"], "агент не перезапустился, а документ пришёл снова — перезапуск повторяется"


async def test_the_full_start_without_a_bot_finishes_the_pairing_and_answers_on_the_socket(
        server, gateway, monkeypatch, capsys):
    _paired_without_bot(server, gateway)
    res = gateway.s.apply_cfg(_doc(server, gateway))
    chan(server).cfg.ack_in(1, res["ack"])
    async with _running_without_bot(gateway, monkeypatch) as (path, built, channel):
        listed = await asyncio.to_thread(ask.main, [], caller=live._link(path))
        out = capsys.readouterr()
        assert listed == agentcli.RC_OK and out.out.strip() == ask.listing([]), out.err
        assert channel, "клиент канала не поднят"
        assert built["bot"] is None and isinstance(getattr(built["send"], "__self__", None), gwmail.Mailbox)
        assert built["resend"].__self__ is built["send"].__self__
        jobs = {j.id for j in built["scheduler"].get_jobs()}
        assert {"gw_monitor", "gw_lan_lists", "gw_reserve_tick", "gw_quorum_tick", "prev_data_sweep",
                "kernel.actions_purge", "kernel.idem_purge", "kernel.events_escalate",
                "kernel.events_purge"} <= jobs, jobs
        assert not any("listsnap" in j for j in jobs), "снимки списков сообщений без бота"
    st = gateway.s.join_state()
    assert st["state"] == "done" and st.get("name"), st
    assert tjoin._follow(0, once=True) == 0
    assert tjoin.DONE_NOBOT.format(name=st["name"]) in capsys.readouterr().out, "итог терминала — не итог без бота"
    body = gateway.s.join_done_pending()
    assert body, "join_done серверу не собран"
    assert server.gwjoin_installed(1, body["id"])
    gateway.s.join_done_sent()
    assert server.gwjoin(1) == {} and gateway.s.join_state() == {}


async def test_a_document_on_a_running_gateway_without_a_bot_needs_no_restart(server, gateway, entries):
    _paired_without_bot(server, gateway)
    chan(server).cfg.ack_in(1, gateway.s.apply_cfg(_doc(server, gateway))["ack"])
    assert gateway.s.join_finish_start("") is True                  # полный старт без бота
    body = gateway.s.join_done_pending()
    server.gwjoin_installed(1, body["id"])
    gateway.s.join_done_sent()
    server.gateway_bot_off(1)                                          # решение «без бота» ещё раз — документ снова
    res = gateway.s.apply_cfg(_doc(server, gateway))
    assert "bot" in res["ack"]["applied"] and not res["ack"]["failed"], res["ack"]
    assert not res["restart"], "документ на работающем шлюзе без бота перезапускает его"
    assert await entries.start() == "run_gateway_nobot"


# ── смена режима на ходу ─────────────────────────────────────────────────────

def _finished_without_bot(srv, gw) -> None:
    _paired_without_bot(srv, gw)
    chan(srv).cfg.ack_in(1, gw.s.apply_cfg(_doc(srv, gw))["ack"])
    assert gw.s.join_finish_start("")
    srv.gwjoin_installed(1, gw.s.join_done_pending()["id"])
    gw.s.join_done_sent()


async def test_a_token_from_the_server_brings_the_bot_up_on_restart(server, gateway, entries, monkeypatch):
    _finished_without_bot(server, gateway)
    server.agent.token.replace(1, e2e.TOKEN)
    doc = _doc(server, gateway)
    assert doc["bot"] == {"p": idwire.PROVIDER, "token": e2e.TOKEN}
    res = gateway.s.apply_cfg(doc)
    assert "bot" in res["ack"]["applied"] and res["restart"], res["ack"]
    assert e2e._env_token(gateway) == e2e.TOKEN, "токен не записан в окружение шлюза"
    monkeypatch.setattr(config, "BOT_TOKEN", e2e._env_token(gateway))   # новый процесс прочёл окружение
    assert await entries.start() == "run_gateway"


async def test_no_bot_for_a_gateway_with_a_bot_restarts_it_without_one(server, gateway, entries, monkeypatch):
    _finished_without_bot(server, gateway)
    server.agent.token.replace(1, e2e.TOKEN)
    gateway.s.apply_cfg(_doc(server, gateway))
    monkeypatch.setattr(config, "BOT_TOKEN", e2e._env_token(gateway))
    server.gateway_bot_off(1)
    res = gateway.s.apply_cfg(_doc(server, gateway))
    assert "bot" in res["ack"]["applied"] and res["restart"], res["ack"]
    assert e2e._env_token(gateway) == "", "BOT_TOKEN остался в окружении шлюза"
    monkeypatch.setattr(config, "BOT_TOKEN", e2e._env_token(gateway))
    assert await entries.start() == "run_gateway_nobot"
