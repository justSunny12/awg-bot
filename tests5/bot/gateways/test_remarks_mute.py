"""«🔕 Больше не показывать» под замечаниями при запуске: заглушает тот, кто их сказал, — сервер или названный шлюз — и ровно
набор этого сообщения; замечания сменились — так и сказано.

Цена ошибки: замечания шлюза глушатся на сервере и приходят снова; человек думает, что заглушил, а агент отказал.
"""
from __future__ import annotations

import pytest

from awgbot.agent.health import api as health_api
from awgbot.bot.callbacks import RemarksCB
from awgbot.render import notice
from tests5.bot.gateways._stand import relayed, stand

SERVED = {"health": (health_api.Api, ("remarks_mute",))}


@pytest.mark.parametrize("done, said", [(True, notice.REMARKS_MUTED), (False, notice.REMARKS_CHANGED)], ids=["muted", "changed"])
@pytest.mark.parametrize("slot", [0, 2], ids=["server", "gateway"])
async def test_the_one_who_said_them_mutes_them(sockdir, slot, done, said):
    async with stand(sockdir, served=SERVED, answers={"health": {"remarks_mute": done}}) as h:
        await h.press(RemarksCB(slot=slot, mark="0123456789ab"))
        assert [c["mark"] for c in h.modules["health"].calls_of("remarks_mute")] == ["0123456789ab"]
        assert relayed(h) == ([("health.remarks_mute", 2)] if slot else [])
        assert h.answers == [(said, False)]
