"""Разделы настроек над подставным агентом: ключи — словарь в памяти (`Held.stored`), прочие чтения экранов — ответами по
договору. Пишет и читает настройки сам бот операциями `settings.get` / `settings.set`.

    async with stand(sockdir) as h:
        await h.press(SetCB(sec="notify"))
        h.settings.refuse("set", "failed", {"why": "unwritable"})       # следующая запись — отказ
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import BackupsState
from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Added, Filter, HostTable, Off, Removed, Resolved, Rivals
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import AwgModule
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import FinishPlan, Generation, MigrationState, Progress, StartPlan
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Box, CheckMark, ResumeWhere
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive, Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Users
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, Engine, Lists, Monitor, SlotHealth, Source
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Value, Zone
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import PeerNets, Slot
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Rules
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Bonus
from awgbot.agent.updates import api as updates_api
from awgbot.agent.users import api as users_api
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Addr4, Net4, Page, Port
from tests5.bot._agent import until
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID = 7, 500
PUBLIC = Users(dns1="1.1.1.1", dns2="1.0.0.1", own="10.8.1.1", mode="public", decision="none", installed=False, listen=[],
               active=None)
MAILBOX = Box(login="admin@example.org", imap_host="imap.example.org", imap_port=Port(993), smtp_host="smtp.example.org",
              smtp_port=Port(465))
MAIN = Iface(name="awg0", role="main", subnet="10.8.1.0/24", port=43125, declared=None)
COPIES = BackupsState(encryption=True, channel="telegram", has_slots=False, last_month="", slots=[], busy=None,
                      event_at=None)
NO_PLAN = FinishPlan(pairs=0, dropped=[], twinless=[], stay=[])
PLAN = StartPlan(profiles=2, devices=3, gateways=0, create=3)
HOST_ZONE = Zone(name="Etc/UTC", source="host", host="Etc/UTC")
NOT_MOVING = Progress(0, 0, 0, 0, 0, 0, 0, True)
MEASURED = Alive(ok=True, at="2026-11-01T11:58:00+00:00", down_since=None)
# вход на хост: фильтр выключен, список пуст, sshd слушает порт таблицы, конфиг sshd ведёт бот, одно устройство администратора
FILTER = Filter(enabled=False, allow=[], ssh_port=Port(22), open_tcp=[], open_udp=[])
RESOLVED = Resolved(allow4=[], tunnel4=[], unresolved=[], held=[], open_to_all=False)
TABLE = HostTable(present=True, current=True, in_file=True, nat=True, admins=[Addr4("10.8.1.2")], admins_live=None, tunnel4=[],
                  tunnel_ports=[Port(22)], tunnel_nets4=[Net4("10.8.1.0/24")], udp_ports=[])
PORT = PortFact(table=Port(22), sshd="listening", listening=[Port(22)], why=None, drift=False)
OWNER = SshdOwner(kind="none", port=Port(22), files=[], effective=[Port(22)])
# доступ через шлюзы: числа автомата по умолчаниям ключей, два источника общих списков, списки ещё не качались
MONITOR = Monitor(probe=30, window=10, need=5, auto=True, min_interval=600, standby_probe=300, idle_probe=300)
FEEDS = ("https://lists.example.org/a.lst", "https://lists.example.org/b.lst")
NO_LISTS = Lists(count=0, updated_at=None, sources=[Source(url=u, count=0, bad=None) for u in FEEDS])
# доступ через шлюзы развёрнут и работает на двух шлюзах: корень «🛰 Шлюзы» показывает все свои строки и тумблеры
GATEWAYS = [Slot(id=n, device=10 + n, name=f"gw{n}", label="", link=f"awg-link-gw{n}", lan_mode=False, lan_subnets=[],
                 replacing=False, usable=True, created_at="2026-11-01T11:58:00+00:00") for n in (1, 2)]
ROUTING = Engine(provisioned=True, awake=True, enabled=True, working=True, why=None, layer=None, net=None, passing=True)
# модуль → договор и операции, которые экраны раздела зовут; операция не отвечена — её отвечает тест
SERVED: dict[str, tuple[type, tuple[str, ...]]] = {
    "settings": (settings_api.Api, ("get", "set", "zone")),
    "resolver": (resolver_api.Api, ("users", "decision_put")),
    "migration": (migration_api.Api, ("state", "generation", "progress", "members", "orphans", "start_plan", "finish_plan",
                                      "prepare", "start", "cancel", "finish")),
    "devices": (devices_api.Api, ("all",)),
    "users": (users_api.Api, ("list",)),
    "peers": (peers_api.Api, ("ifaces_strict", "alive", "alive_refresh", "restart")),
    "slots": (slots_api.Api, ("list", "channel", "rekey_slots", "old_uplink", "joins", "links", "peer_nets")),
    "routing": (routing_api.Api, ("engine", "active", "slots", "monitor", "lists", "lists_refresh", "enabled_put")),
    "health": (health_api.Api, ("awg_module",)),
    "traffic": (traffic_api.Api, ("bonus", "poll_now")),
    "subscription": (subscription_api.Api, ("rules",)),
    "updates": (updates_api.Api, ("installed", "state", "restart")),
    "firewall": (firewall_api.Api, ("filter", "resolved", "rivals", "table", "enable", "disable", "allow_add", "allow_remove")),
    "sshaccess": (sshaccess_api.Api, ("port", "owner", "port_change")),
    "notify.mail": (mail_api.Api, ("box", "last_check", "resume_where", "check", "send_test", "forget", "put",
                                    "provider")),
    "backups": (backups_api.Api, ("state", "phrase_set", "make", "open", "delivered", "inspect", "restore_ready", "restore",
                                  "restore_drop")),
    "routing": (routing_api.Api, ("monitor", "lists", "lists_refresh", "enabled_put", "grants")),
}
# чем отвечает операция, пока тест не сказал иного
ANSWERS: dict[str, dict[str, Any]] = {
    "settings": {"zone": HOST_ZONE},
    "resolver": {"users": PUBLIC, "decision_put": None},
    "migration": {"state": MigrationState(stage="off"), "generation": Generation(applied=1, target=1, pending=False),
                  "progress": NOT_MOVING, "members": [], "orphans": [], "start_plan": PLAN, "finish_plan": NO_PLAN},
    "devices": {"all": []},
    "users": {"list": Page(items=())},
    "peers": {"ifaces_strict": [MAIN], "alive": MEASURED, "alive_refresh": MEASURED, "restart": None},
    "slots": {"rekey_slots": [], "old_uplink": [], "list": GATEWAYS, "joins": [], "links": [],
              "peer_nets": PeerNets(state="few", slots=[])},
    "routing": {"engine": ROUTING, "active": Active(slot=1, switched_at=None, hold=None), "enabled_put": ROUTING,
                "slots": [SlotHealth(slot=n, standing="alive", verdict="ok", bad_for=0, down_since=None, up_streak=9,
                                     stable=True) for n in (1, 2)],
                "monitor": MONITOR, "lists": NO_LISTS},
    "health": {"awg_module": AwgModule("3.1", "s")},
    "traffic": {"bonus": Bonus("gb", gb=100), "poll_now": None},
    "subscription": {"rules": Rules(pause_month_days=2, pause_total_days=28, grace_days=14)},
    "updates": {"restart": None},
    "firewall": {"filter": FILTER, "resolved": RESOLVED, "rivals": Rivals(ufw=False, firewalld=False), "table": TABLE,
                 "enable": None, "disable": Off(applied=True)},
    "sshaccess": {"port": PORT, "owner": OWNER, "port_change": PORT},
    "notify.mail": {"box": MAILBOX, "last_check": CheckMark("none", None, ""), "resume_where": ResumeWhere(False, "")},
    "backups": {"state": COPIES, "phrase_set": None},
    "routing": {"monitor": MONITOR, "lists": NO_LISTS, "grants": []},
}


def narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: getattr(api, n) for n in names}})


@dataclass
class Held:
    s: Any
    dp: Any
    settings: Any
    modules: dict[str, Any]
    stored: dict[str, str] = field(default_factory=dict)

    async def press(self, data: Any, mid: int = MID) -> None:
        await self.dp.feed_update(self.s.bot, self.s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))

    async def say(self, text: str) -> None:
        await self.dp.feed_update(self.s.bot, self.s.says(UID, text))

    @property
    def written(self) -> list[tuple[str, str]]:
        return [(c["key"], c["value"]) for c in self.settings.calls_of("set")]

    @property
    def shown(self) -> str:
        """Последний показанный экран."""
        return _card.bodies(self.s)[-1]

    @property
    def answers(self) -> list[tuple[str, bool]]:
        return [(m.text or "", bool(m.show_alert)) for m in self.s.tg.sent if m.__api_method__ == "answerCallbackQuery"]

    async def waiting(self) -> bool:
        """Открыт ли ввод."""
        ctx = self.dp.fsm.get_context(bot=self.s.bot, chat_id=UID, user_id=UID)
        return await ctx.get_state() is not None


@contextlib.asynccontextmanager
async def stand(sockdir: str, *, served: Mapping[str, tuple[type, tuple[str, ...]]] = MappingProxyType({}),
                answers: Mapping[str, Mapping[str, Any]] = MappingProxyType({}), **stored: str) -> AsyncIterator[Held]:
    """`served` и `answers` — модули сверх общих и их ответы: операции названного здесь модуля добавляются к общим."""
    async with entry(sockdir) as s:
        ops = {name: (api, dict.fromkeys(names)) for name, (api, names) in SERVED.items()}
        for name, (api, names) in served.items():
            ops.setdefault(name, (api, {}))[1].update(dict.fromkeys(names))
        mods = {name: s.agent.module(name, narrow(api, *names)) for name, (api, names) in ops.items()}
        # ответ, названный вызывающим, заменяет общий: иначе он встал бы в очередь за ним
        for name in dict.fromkeys((*ANSWERS, *answers)):
            for op, value_ in {**ANSWERS.get(name, {}), **answers.get(name, {})}.items():
                mods[name].answer(op, value_)
        mods["firewall"].answer_with("allow_add", lambda entries: Added(entries=list(entries), applied=True)).answer_with(
            "allow_remove", lambda entries: Removed(allow=[], applied=True))
        h = Held(s, None, mods["settings"], mods, dict(stored))

        def value(key: str) -> Value:
            word = h.stored.get(key)
            return Value(key, "absent", "") if word is None else Value(key, "str", word)

        def put(key: str, value_: str) -> Value:
            h.stored[key] = value_
            return value(key)
        h.settings.answer_with("get", lambda keys: [value(k) for k in keys])
        h.settings.answer_with("set", lambda key, value: put(key, value))
        s.tg.on("editMessageText", ok(True))
        await s.db.run(nav.touch, Place(UID), MID)
        old = s.link.held()
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: s.link.held() not in (None, old))
        h.dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
        yield h


__all__ = ["COPIES", "FEEDS", "FILTER", "GATEWAYS", "HOST_ZONE", "Held", "MAILBOX", "MAIN", "MEASURED", "MID",
           "MONITOR", "NOT_MOVING", "NO_LISTS", "NO_PLAN", "OWNER", "PLAN", "PORT", "PUBLIC", "RESOLVED",
           "ROUTING", "TABLE", "UID", "narrow", "stand"]
