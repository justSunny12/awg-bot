"""Разделы настроек над подставным агентом: ключи — словарь в памяти (`Held.stored`), прочие чтения экранов — ответами по
договору. Пишет и читает настройки сам бот операциями `settings.get` / `settings.set`.

    async with stand(sockdir) as h:
        await h.press(SetCB(sec="notify"))
        h.settings.refuse("set", "failed", {"why": "unwritable"})       # следующая запись — отказ
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import BackupsState
from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import AwgModule
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import FinishPlan, Generation, MigrationState
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Box, CheckMark, ResumeWhere
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Users
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Value
from awgbot.agent.slots import api as slots_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Rules
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Bonus
from awgbot.agent.updates import api as updates_api
from awgbot.agent.users import api as users_api
from awgbot.proto.types import Port
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Page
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
MIGRATION = ("state", "generation", "members", "orphans", "finish_plan")
NO_PLAN = FinishPlan(pairs=0, dropped=[], twinless=[], stay=[])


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
async def stand(sockdir: str, **stored: str) -> AsyncIterator[Held]:
    async with entry(sockdir) as s:
        make = s.agent.module
        mods = {
            "settings": make("settings", narrow(settings_api.Api, "get", "set")),
            "resolver": make("resolver", narrow(resolver_api.Api, "users", "decision_put")).answer("users", PUBLIC).answer(
                "decision_put"),
            "migration": make("migration", narrow(migration_api.Api, *MIGRATION)).answer(
                "state", MigrationState(stage="off")).answer("generation", Generation(applied=1, target=1, pending=False)),
            "devices": make("devices", narrow(devices_api.Api, "all")).answer("all", []),
            "users": make("users", narrow(users_api.Api, "list")).answer("list", Page(items=())),
            "peers": make("peers", narrow(peers_api.Api, "ifaces_strict")).answer("ifaces_strict", [MAIN]),
            "health": make("health", narrow(health_api.Api, "awg_module")).answer("awg_module", AwgModule("3.1", "s")),
            "traffic": make("traffic", narrow(traffic_api.Api, "bonus", "poll_now")).answer("bonus", Bonus("gb", gb=100)
                                                                               ).answer("poll_now"),
            "subscription": make("subscription", narrow(subscription_api.Api, "rules")).answer(
                "rules", Rules(pause_month_days=2, pause_total_days=28, grace_days=14)),
            "updates": make("updates", narrow(updates_api.Api, "installed", "state")),
            "firewall": make("firewall", narrow(firewall_api.Api, "filter")),
            "notify.mail": make("notify.mail", narrow(mail_api.Api, "box", "last_check", "resume_where", "check", "send_test",
                                                      "forget")).answer("box", MAILBOX).answer(
                "last_check", CheckMark("none", None, "")).answer("resume_where", ResumeWhere(False, "")),
            "backups": make("backups", narrow(backups_api.Api, "state", "phrase_set")).answer("state", COPIES).answer(
                "phrase_set"),
            "slots": make("slots", narrow(slots_api.Api, "list", "channel")),
        }
        mods["migration"].answer("members", []).answer("orphans", []).answer("finish_plan", NO_PLAN)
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


__all__ = ["COPIES", "Held", "MAILBOX", "MAIN", "MID", "NO_PLAN", "PUBLIC", "UID", "narrow", "stand"]
