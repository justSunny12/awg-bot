"""gateways.py — экран «🛰 Шлюзы» с главной: состояние доступа через шлюзы и слоты.

Что знает модуль маршрутизации (развёрнута ли обвязка, включён ли доступ, работает ли он и почему
нет, когда трафик переложен автоматом, общие списки), и что о слотах даёт договор слотов (связь
подсетей, тумблер «SMB в туннеле»), — чтения агента; выключатель автопереключения — модуль
настроек. Строки слотов (`gateway_states`: несёт ли слот трафик, живость, смена ключей, пинг из
памяти, сопряжение) и новые слоты в сопряжении договор слотов одним чтением без карточки слота пока
не отдаёт — их даёт вызывающий (`rows`), тем же словарём прежней сборки, что читают тексты.

Обходы агента. Первая пачка — состояние доступа и выключатель автопереключения; доступ включён —
строки слотов у вызывающего и вторая пачка: списки, связь подсетей (слотов больше одного) и
тумблер SMB (слоты есть) — что из этого нужно, до строк слотов не знать.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Final

from awgbot.agent.slots.model import PeerNets
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.screens import rfaccess as rf
from awgbot.bot.sections import conf
from awgbot.common import config

FAILOVER: Final = "app.routing.failover.enabled"

# строки слотов и новые слоты в сопряжении — словарями прежней сборки, их даёт вызывающий
Rows = Callable[[], Awaitable[tuple[list[dict[str, Any]], list[dict[str, Any]]]]]


def peer_info(got: PeerNets, bot_username: str) -> dict[str, Any]:
    """Связь подсетей (`slots.peer_nets`) прежним словарём строки «🔗 Связь подсетей»."""
    if got.state != "ok":
        return {"state": got.state}
    return {"state": "ok", "bot_username": bot_username,
            "pairs_named": [(p.name, p.label, list(p.nets)) for p in got.pairs]}


async def screen(agent: Any, rows: Rows, *, chat_id: int, bot_username: str) -> tuple[str, Any]:
    """(текст, клавиатура) «🛰 Шлюзы»: не развёрнуто / спит до перезапуска / выключено / слоты со
    строками состояния (см. шапку); `chat_id` — чат, чью страницу списка слотов показать."""
    state, held = await agent.batch(agent.routing.state.call(), agent.settings.get.call([FAILOVER]))
    if not config.ROUTING_ENABLED and not state.provisioned:
        return texts.ROUTING_PROVISION_INTRO, kb.gateways_kb((), provisioned=False)
    if not config.ROUTING_ENABLED:
        # обвязка есть, интерфейс линка читается при старте — до перезапуска функция спит;
        # колбэк приходит и из старого сообщения
        return texts.SETTINGS_ROUTING_ABSENT, kb.gateways_kb((), awake=False)
    if not state.enabled:
        return texts.GATEWAYS_OFF, kb.gateways_kb((), enabled=False)
    states, joins = await rows()
    # ключа в файле нет — автопереключение включено (умолчание прежнего экрана)
    auto = conf.Conf({v.key: conf.decode(v) for v in held}).get_bool(FAILOVER, True)
    calls = [agent.routing.params.call()] if states else []
    if len(states) > 1:
        calls.append(agent.slots.peer_nets.call())
    if states:
        calls.append(agent.slots.smb_tunnel.call())
    got = list(await agent.batch(*calls)) if calls else []
    lists = rf.params_dicts(got.pop(0))[1] if states else None
    peer = peer_info(got.pop(0), bot_username) if len(states) > 1 else None
    smb = bool(got.pop(0).on) if states else None
    text = texts.gateways_text(states, status=(bool(state.working), state.why),
                               switched_at=str(state.switched_at or ""), auto_on=auto, peer_info=peer, lists=lists,
                               joins=joins)
    # тумблер SMB — только при слотах (снятие последнего его выключает); живая команда подключения
    # занимает номер слота — и в «➕ Резерв» тоже
    return text, kb.gateways_kb(states, can_add=len(states) + len(joins) < config.ROUTING_GATEWAYS_MAX,
                                failover_on=auto, smb_on=smb, joins=joins,
                                page=paging.page_of(chat_id, "rt_gw"))


__all__ = ["FAILOVER", "Rows", "peer_info", "screen"]
