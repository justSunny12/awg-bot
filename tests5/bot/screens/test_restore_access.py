"""Восстановление на новый сервер с просьбой развернуть обвязку доступа через шлюзы — на собранной роли сервера:
такт `backups.restore_provision` принимает развёртывание обвязки, такт `routing.provision` его доводит, выключатель доступа и файл настроек остаются такими, какими
пришли из копии; включённый доступ получает наборы и правила тем же ходом.

Цена ошибки: копия с выключенным доступом после восстановления включает его сама (в прежнем выпуске — нет);
включённый доступ после развёртывания не работает до следующего такта сверки.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tests5.bot.screens.kit.agent import down, up


def _restored(tmp_path: Path, on: bool) -> Path:
    etc = Path(tmp_path) / "etc" / "agent"
    etc.mkdir(parents=True, exist_ok=True)
    conf = etc / "routing.yaml"
    conf.write_text(f"routing:\n  enabled: {'true' if on else 'false'}\n  gw_interface: awglink\n")
    data = Path(tmp_path) / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "restore-done.json").write_text(json.dumps({
        "created_at": "2026-01-10 09:00",
        "merge": {"line": "clean", "empty": True, "created_at": "2026-01-10 09:00", "slots": [], "lost": [],
                  "provision": True}}))
    return conf


@pytest.mark.parametrize("on", [False, True])
async def test_the_restore_provision_keeps_the_switch_of_the_copy(tmp_path, monkeypatch, sockdir, on):
    conf = _restored(tmp_path, on)
    agent = await up(tmp_path, monkeypatch, sockdir)
    try:
        rt = agent.api("routing")
        assert rt.engine().enabled is on
        text = conf.read_text()
        n0 = len(agent.host.calls)
        await asyncio.to_thread(agent.tick, "backups.restore_provision")
        await asyncio.to_thread(agent.tick, "routing.provision")     # исход принятого развёртывания доводит такт
        ops = [c.op for c in agent.host.calls[n0:]]
        got = rt.engine()
        assert "route.provision_result" in ops, "обвязка не развёрнута"
        assert got.enabled is on
        assert conf.read_text() == text
        after = ops[ops.index("route.provision_result") + 1:]
        if on:
            assert "route.src_put" in after and "route.rules_put" in after, "правила не поставлены этим тактом"
        else:
            assert got.why == "disabled" and "route.src_put" not in after
    finally:
        await down(agent)
