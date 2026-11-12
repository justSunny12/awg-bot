"""Старт основной службы (runtime/main/client.py: main) при «висящем» Telegram: сокет агента
поднимается раньше первого запроса к Bot API, и команда терминала, ждущая службу (мастер
установщика `awg-bot firewall setup`), получает ответ, пока Telegram ещё не ответил.

Сборка — та же, что у теста порядка старта (`test_review_fixes_main_start`): база и сервисы
настоящие во временном каталоге, Telegram — двойник, у которого `getMe` висит, пока тест его
не отпустит; сокет агента — настоящий, во временном каталоге.

- команда, начавшая ждать до запуска службы, дожидается сокета (одна строка ожидания) и
  получает ответ модуля файервола, пока `getMe` ещё висит;
- до сокета служба не сделала ни одного запроса к Telegram;
- после ответа Telegram старт идёт дальше, как прежде, до поллинга.

Цена ошибки: на ВПС, с которого Telegram теряет пакеты, старт до сокета занимает
минуты, мастер установщика перестаёт ждать — и хост остаётся без фильтра входа.
"""
from __future__ import annotations

import asyncio
import os
import types

import pytest

from awgbot.agent import serve
from awgbot.runtime import main
from tests.protokit import sock_dir
from tests.unit.test_review_fixes_main_start import _Client
from tools import agentcli, firewall_trial

pytestmark = pytest.mark.unit


@pytest.fixture()
def start(monkeypatch, tmp_path, fake_awg, fake_routing):
    return _Client(monkeypatch, tmp_path)


async def test_the_agent_socket_answers_before_the_first_telegram_answer(start, monkeypatch, capsys):
    me = os.geteuid()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if cred.uid == me else None)
    monkeypatch.setattr(firewall_trial, "PAUSE", 0.05)
    released = asyncio.Event()
    order: list[str] = []
    base = main.Bot

    class _Hanging(base):                                   # type: ignore[misc, valid-type]
        async def get_me(self):
            order.append("telegram")
            await released.wait()                         # Telegram не отвечает до срока
            return types.SimpleNamespace(username="awg_test_bot", first_name="AWG", id=4242)
    monkeypatch.setattr(main, "Bot", _Hanging)

    from awgbot.runtime import agentsock
    real_ensure = agentsock.ensure

    async def ensure(services, path=None):
        got = await real_ensure(services, path)
        order.append("socket" if got else "socket-failed")
        return got
    monkeypatch.setattr(agentsock, "ensure", ensure)

    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        monkeypatch.setattr(serve, "SOCK", path)
        link = firewall_trial.Link(connect=lambda: agentcli.connect(path))
        command = asyncio.ensure_future(asyncio.to_thread(link.ready))   # ждёт службу до её запуска
        run = asyncio.ensure_future(start.run())
        try:
            done, _pending = await asyncio.wait({command}, timeout=30)
            assert command in done, f"сокет не ответил, пока Telegram молчит: {order}"
            command.result()                              # ответ модуля файервола, а не отказ
            assert not released.is_set() and order[:2] == ["socket", "telegram"], order
        finally:
            released.set()
        await asyncio.wait_for(run, 30)
    assert capsys.readouterr().out.count(firewall_trial.waiting()) == 1
    assert "after_start_done" in start.events and "start_polling" in start.events


async def test_the_socket_comes_before_any_telegram_request(start, monkeypatch):
    """Порядок старта: сокет агента — раньше `getMe` и всех прочих запросов к Telegram
    (подменённые шаги, которые ходят в Telegram, отмечают себя)."""
    order: list[str] = []
    from awgbot.runtime import agentsock

    async def ensure(services, path=None):
        order.append("socket")
        return False
    monkeypatch.setattr(agentsock, "ensure", ensure)
    base = main.Bot

    class _Seen(base):                                      # type: ignore[misc, valid-type]
        async def get_me(self):
            order.append("telegram")
            return await super().get_me()
    monkeypatch.setattr(main, "Bot", _Seen)

    async def menu(bot):
        order.append("telegram")
    monkeypatch.setattr(main, "_menu_command", menu)
    await start.run()
    assert order and order[0] == "socket" and order.count("socket") == 1, order
