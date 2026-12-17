"""Как тесты поднимают модуль `gw.cfg` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/cfg/{api,model}.py`; каталог событий, владелец `agent.gw.cfg`):
- пять операций (`document`, `prints`, `declined`, `declined_put`, `tick`); своего расписания нет — `tick` зовёт такт
  монитора; действие после доставки `gw.cfg.token_note_shown`;
- часть канала (`gw/cfg/serves.py::Part`): входящее `cfg`, ответ `cfg_ack` — в очередь канала (`gw.channel.queue`),
  полей `hello` нет; порт вопросов `gw.ask.Asker` (`gw/cfg/serves.py`) для разделов `uplink`, `admin`;
- нужды: `gw.host` (`apply`, `uplink_put`, `uplink_keys_put`, `uplink_recover`, `uplink`, `uplink_conf`, `link_conf`,
  `env`, `reassert("first_uplink")`, `owed`), `gw.join` (`phase`,
  `fresh_uplink`, `doc_applied`), `gw.ask`, `gw.channel` (`queue`, `server`), `identity` (`admin`, `admin_put`),
  `notify.mail` (`secret`, `put`, `check`, `forget`), `settings` (`values`, `fed_put` — действующие значения
  настроек наблюдения `Scene.watch`), `channels.telegram` (`probe`, `adapter_lay`, `adapter`);
  провод — `wire/gwchan/{doc,check,check_conf,prints}.py`.

Сборка — по докстроке `gw/cfg/build.py` (договор сборки):
1. `build(base, *, host, join, ask, channel, identity, mail, settings_api, telegram[, monotonic]) -> Built[Api]`; стенд
   отдаёт сборке только те аргументы, что есть в её подписи (`_deps`).
2. Порты — `gw/cfg/serves.py::Part(api)` и `serves.Asker(api)` над исполнителем модуля (`st.api`); обработчику слова
   `cfg` отдаётся тело, как его разобрал словарь (`kinds.parse`).
3. Ответ серверу — `channel.queue("cfg_ack", тело ack_build)`; стенд разбирает его `kinds.parse` + `doc.ack_parse`.
4. «Аплинк мёртв» — по `gw.host.uplink()` последнего такта (`handshake` `stale`/`never`/`absent` — без рукопожатия,
   `unknown` — «не узнать»), время — монотонные часы `FakeClock`: окно `UPLINK_DEAD_S` отсчитывают такты `tick` (и без
   вопроса) и приход документа. «Конфиг этого шлюза» — ключ устройства присланного аплинка равен его `pubkey` либо
   `prev_pubkey` (двойник — `same_device=False`).
5. Граница `link` документа — /30 и свой адрес из `Address` установленного конфига (`gw.host.link_conf()`), оттуда же
   неизменяемое (ключи, PSK, обфускация); правило `AllowedIPs` шлюза пропускает подсеть пользователей и /30 линка;
   подсети интерфейса по умолчанию — `gw.host.plumbing().lan_nets` (сцена: `Scene.lan_nets`).
6. «Стоящее» для «молча или вопрос»: аплинк — `gw.host.uplink_conf()`, почта — `notify.mail.secret()`,
   администратор — привязки Telegram `identity.admin()`, бот — `channels.telegram.adapter()` и памятка применённого
   раздела; проба `probe(token)` называет номер бота, он обязан совпасть с номером в токене; env — `gw.host.env()`.
   Итог положенного токена (`adapter_lay`) сцена выносит по правилу модуля канала — `Scene.accept()` / `late_refusal()`:
   до итога адаптер `waiting`, номер — из токена.
7. Перезапуск агента — новая сборка над той же базой (`Rig.restart`), соседи те же.
8. Порядок действий снимается журналом вызовов соседей (`Scene.journal`): запись — «сосед.операция».
9. `gw.host.apply` сравнивает со стоящим сам и зовётся на каждом документе; сцена отвечает «без изменений»,
   если стоящее то же.

Образцы (ключи, разделы, документ, факты такта) — `_docs.py`, отсюда же и реэкспорт для тестов.
"""
from __future__ import annotations

import inspect
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter, BotIdentity
from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import Applied, Plumbing, Reasserted, UplinkPut
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding as IdBinding
from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Row
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Box, Checked, Draft
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import FedPut, Held, Key
from awgbot.agent.wire.gwchan import doc, kinds, prints
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, Stand, fake, stand
from tests5.kit.conf import DictConf
from tests5.kit.db import module_def
from tests5.kit.events import EventLog
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._docs import (ADMIN, ADMIN2, DEAD, DEV_PUB, ENV, LINK_ADDR, LINK_PRIV, MAIL_PASSWORD, MOVED_UPLINK, NEW_BOT,
                    OLD_BOT, OTHER_PUB, STANDING_UPLINK, THIRD_BOT, TOKEN, TOKEN2, TWIN_PUB, UNKNOWN, body_of,
                    checked, document, draft_of, env_fact, link_conf, link_fact, mail, note_codes,
                    refusal, section_prints, uplink, uplink_conf, uplink_fact)

MODULE = "gw.cfg"
ACK_NOTE = "gw.cfg.token_note_shown"
APPLIED = "evt_gateway_cfg_applied"
REJECTED = "evt_gateway_cfg_rejected"
SWITCHED = "evt_gateway_bot_token_switched"
UP_FAILED = "evt_gateway_uplink_apply_failed"
EMERGENCY = "evt_gateway_uplink_emergency_applied"
ROLLED_BACK = "evt_gateway_uplink_rolled_back"
ROLLBACK_FAILED = "evt_gateway_uplink_rollback_failed"


# ── соседи ────────────────────────────────────────────────────────────────────
# настройки наблюдения шлюза по умолчанию объявлений (`doc.WATCH_KEYS`)
WATCH_DEFAULTS: Mapping[str, Any] = {
    "app.gateway.monitor_minutes": 3, "app.monitoring.alert_streak": 5, "app.gateway.link_alert_loud": True,
    "resource_alerts.enabled": True, "resource_alerts.thresholds_percent.cpu": 80,
    "resource_alerts.thresholds_percent.ram": 80, "resource_alerts.thresholds_percent.disk": 80,
    "app.gateway.temp_alert_c": 75, "notifications.email_fallback": False, "app.timezone": ""}


class Scene:
    """Шлюз вокруг `gw.cfg`: стоящее (env, линк, аплинк, почта, администратор, бот) и соседи по договорам.
    Каждый вызов, меняющий мир, ложится в `journal` строкой «сосед.операция» — по нему сверяется порядок."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.journal: list[str] = []
        self.args: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[str, BaseException] = {}
        self.txn_seen: dict[str, bool] = {}              # «сосед.операция» → была ли открыта транзакция базы
        self.kernel: Kernel | None = None
        # стоящее
        self.env = dict(ENV)
        self.link_text = link_conf()
        self.up: doc.UplinkConf | None = STANDING_UPLINK
        self.up_fact = uplink_fact()
        self.box: Draft | None = None
        # действующие настройки наблюдения шлюза (`settings.values`); `fed_refuse` — ключ, на котором `fed_put`
        # откажет (ничего не записано), `fed_why` — почему
        self.watch: dict[str, Any] = dict(WATCH_DEFAULTS)
        self.fed_refuse = ""
        self.fed_why = "value"
        self.admin_subjects: tuple[str, ...] = ("100000001",)
        self.adapter = Adapter(on=True, number=OLD_BOT, handle="gw_old_bot", name="Old")
        self.phase: str | None = None
        self.fresh = False
        self.lan_nets: tuple[str, ...] | None = ("192.168.50.0/24",)   # подсети интерфейса; None — не узнать
        self.link_read = True                        # обход прочитал конфиг линка (`Plumbing.link_print`)
        self.uplink_read = True                      # обход прочитал аплинк (`Plumbing.uplink_print`)
        # исходы действий
        self.applied = Applied(state="ok", changed=(), how="unchanged")
        self.up_put = UplinkPut(state="applied")
        self.keys_put = UplinkPut(state="applied")
        self.recovered: Any = None
        self.checked = Checked(ok=True, why="", said="")
        self.probe_id: int | None = None             # номер, который назовёт проба; не задан — номер из токена
        self.owed = False                            # долг перевыставления обвязки (`gw.host.owed()`)
        self.txn_open = False                        # журнал отката аплинка стоит (`gw.host.uplink_pending()`)
        self.build_fakes()

    # ── обвязка журнала ──────────────────────────────────────────────────────
    def _on(self, f: Any, who: str, op: str, fn: Callable[..., Any]) -> None:
        name = f"{who}.{op}"

        def run(**args: Any) -> Any:
            self.journal.append(name)
            self.args.append((name, dict(args)))
            if self.kernel is not None:
                self.txn_seen[name] = in_tx(self.kernel)
            err = self.fail.get(name)
            if err is not None:
                raise err
            return fn(**args)
        f.answer_with(op, run)

    def calls(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.args if n == name]

    def build_fakes(self) -> None:
        g = self.gwhost = fake(gwhost_api.Api)
        g.answer_with("link", lambda: link_fact(self.clock))
        g.answer_with("uplink", lambda: self.up_fact)
        g.answer_with("env", lambda: env_fact(self.env))
        g.answer_with("link_conf", lambda: doc.LinkConf(conf=self.link_text))
        g.answer_with("uplink_conf", lambda: self.up)
        g.answer_with("plumbing", lambda: plumbing_fact(
            self.lan_nets, link_print=prints.link_print(self.link_text) if self.link_read else None,
            uplink_print=self._uplink_print()))
        self._on(g, "gwhost", "apply", self._apply)
        self._on(g, "gwhost", "uplink_put", self._uplink_put)
        self._on(g, "gwhost", "uplink_keys_put", self._keys_put)
        self._on(g, "gwhost", "uplink_recover", lambda: self.recovered)
        self._on(g, "gwhost", "reassert", lambda why, throttled=False: Reasserted(state="done"))
        self._on(g, "gwhost", "owed", lambda: self.owed)
        g.answer_with("uplink_pending", lambda: self.txn_open)
        j = self.join = fake(join_api.Api)
        j.answer_with("phase", lambda: self.phase)
        j.answer_with("fresh_uplink", lambda: self.fresh)
        self._on(j, "join", "doc_applied", lambda: self.phase == "linked")
        a = self.ask = fake(ask_api.Api)
        self._on(a, "ask", "asked", lambda section: None)
        self._on(a, "ask", "closed", lambda section, how: None)
        self._on(a, "ask", "announce", lambda again=False: [])
        c = self.channel = fake(channel_api.Api)
        self._on(c, "channel", "queue", lambda kind, body: None)
        self._on(c, "channel", "send", lambda kind, body: True)
        c.answer_with("server", lambda: Server(role="active", carries=True, standby=False, slot_name="gw-one",
                                               version="5.0.0", bot="srv_bot", bot_name="Srv", lan_virtual=()))
        c.answer_with("state", lambda: State(online=True, since=None, joining=False, need=None, need_here=False))
        i = self.identity = fake(identity_api.Api)
        i.answer_with("admin", self._admin)
        self._on(i, "identity", "admin_put", self._admin_put)
        m = self.mail = fake(mail_api.Api)
        m.answer_with("secret", lambda: self.box)
        self._on(m, "mail", "put", self._mail_put)
        self._on(m, "mail", "check", lambda draft=None: self.checked)
        self._on(m, "mail", "forget", self._mail_forget)
        g = self.sets = fake(settings_api.Api)
        g.answer_with("values", lambda keys: [Held(key=Key(k), value=json.dumps(self.watch[k])) for k in keys
                                             if k in self.watch])
        self._on(g, "settings", "fed_put", self._fed_put)
        t = self.telegram = fake(telegram_api.Api)
        t.answer_with("adapter", lambda: self.adapter)
        self._on(t, "telegram", "probe", lambda token: BotIdentity(id=self._bot_id(token), username="gw_new_bot",
                                                                   name="New"))
        self._on(t, "telegram", "adapter_lay", self._adapter_lay)

    def _uplink_print(self) -> str | None:
        """Отпечаток аплинка в фактах обхода: транзакции аплинка правят его сами — он следует за стоящим."""
        if not self.uplink_read:
            return None
        return prints.uplink_print(self.up) if self.up is not None else ""

    # ── исполнение действий соседей ──────────────────────────────────────────
    def _apply(self, env: Mapping[str, str], link: doc.LinkConf | None) -> Applied:
        if self.applied.state == "ok":
            self.env = dict(env)
            if link is not None:
                self.link_text = link.conf
        return self.applied

    def _uplink_put(self, up: doc.UplinkConf, fresh: bool = False, wait: int = 20) -> UplinkPut:
        if self.up_put.state == "applied":
            self.up = up
        return self.up_put

    def _keys_put(self, up: doc.UplinkConf) -> UplinkPut:
        if self.keys_put.state == "applied" and self.up is not None:
            self.up = replace(self.up, pubkey=up.pubkey, prev_pubkey=up.prev_pubkey)
        return self.keys_put

    def _admin(self) -> Participant | None:
        at = self.clock.moment()
        binds = [IdBinding(provider="cli", subject="root", label="", handle="", seen_at=None, seen_by=None,  # type: ignore[arg-type]
                           created_at=at)]
        binds += [IdBinding(provider="telegram", subject=s, label="", handle="", seen_at=None, seen_by=None,  # type: ignore[arg-type]
                            created_at=at) for s in self.admin_subjects]
        return Participant(id=1, name="", roles=["admin"], bindings=binds, chat=binds[1] if len(binds) > 1 else None)  # type: ignore[arg-type]

    def _admin_put(self, bindings: list[Any]) -> Participant:
        self.admin_subjects = tuple(b.subject for b in bindings if b.provider == "telegram")
        p = self._admin()
        assert p is not None
        return p

    def _mail_put(self, draft: Draft) -> Box:
        self.box = draft
        return Box(login=draft.login, imap_host=draft.imap_host, imap_port=draft.imap_port,
                   smtp_host=draft.smtp_host, smtp_port=draft.smtp_port)

    def _mail_forget(self) -> bool:
        was, self.box = self.box is not None, None
        return was

    def _fed_put(self, items: list[Held]) -> FedPut:
        if self.fed_refuse and any(i.key == self.fed_refuse for i in items):
            return FedPut(written=(), failed=self.fed_refuse, why=self.fed_why)  # type: ignore[arg-type]
        for i in items:
            self.watch[str(i.key)] = json.loads(i.value)
        return FedPut(written=tuple(i.key for i in items))

    def _bot_id(self, token: str) -> int:
        return self.probe_id if self.probe_id is not None else int(token.split(":", 1)[0])

    def _adapter_lay(self, token: str) -> Adapter:
        number = int(token.split(":", 1)[0])
        same = self.adapter.on and self.adapter.number == number
        self.adapter = Adapter(on=True, number=number, handle=self.adapter.handle if same else "",
                               name=self.adapter.name if same else "", waiting=True)
        return self.adapter

    def accept(self) -> None:
        """Бот на положенном токене назвал себя этим номером — итог «принят»."""
        assert self.adapter.waiting, "итога никто не ждёт"
        self.adapter = Adapter(on=True, number=self.adapter.number, handle="gw_new_bot", name="New")

    def late_refusal(self, *, restored: bool = True) -> None:
        """Бот на положенном токене сказал, что Telegram токен не принял: прежний на месте (номер ещё не назван) или
        адаптер выключен."""
        assert self.adapter.waiting, "итога никто не ждёт"
        self.adapter = Adapter(on=True, refused=True) if restored else Adapter(on=False, refused=True)

    # ── выборки журнала ──────────────────────────────────────────────────────
    def acks(self) -> list[doc.Ack]:
        """Ответы `cfg_ack`, поставленные в очередь канала, — разобранные словарём и `doc.ack_parse`."""
        out: list[doc.Ack] = []
        for name, a in self.args:
            if name == "channel.queue" and a["kind"] == "cfg_ack":
                body = kinds.parse("gateway", {"t": "cfg_ack", **dict(a["body"])}).body
                out.append(doc.ack_parse(body))
        return out

    def sent_acks(self) -> list[Mapping[str, Any]]:
        """Тела `cfg_ack`, ушедшие мимо очереди (`send`) — их быть не должно."""
        return [a["body"] for n, a in self.args if n == "channel.send" and a["kind"] == "cfg_ack"]

    def asked(self) -> list[str]:
        return [a["section"] for a in self.calls("ask.asked")]

    def closed(self) -> list[tuple[str, str]]:
        return [(a["section"], a["how"]) for a in self.calls("ask.closed")]

    def writes(self) -> list[str]:
        """Действия, меняющие шлюз (без чтений и без вопросов/ответов серверу)."""
        keep = {"gwhost.apply", "gwhost.uplink_put", "gwhost.uplink_keys_put", "gwhost.reassert", "mail.put",
                "mail.forget", "settings.fed_put", "identity.admin_put", "telegram.adapter_lay"}
        return [n for n in self.journal if n in keep]


def plumbing_fact(lan_nets: tuple[str, ...] | None, *, link_print: str | None = None,
                  uplink_print: str | None = None) -> Plumbing:
    """Обвязка по последнему такту: юнит стоит, подсети интерфейса по умолчанию — `lan_nets`, отпечатки стоящих
    конфигов линка и аплинка — `link_print`, `uplink_print` (`None` — обход не прочитал)."""
    return Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr="192.168.50.2",   # type: ignore[arg-type]
                    router="192.168.50.1", installed=True, lan_nets=lan_nets,  # type: ignore[arg-type]
                    link_print=link_print, uplink_print=uplink_print)


def in_tx(kernel: Kernel) -> bool:
    """Открыта ли транзакция базы в этом потоке: глубина рамки `Kernel.tx` или признак соединения."""
    depth = getattr(getattr(kernel, "_txl", None), "depth", 0) or 0
    return bool(depth) or bool(kernel.conn().in_transaction)


# ── стенд ─────────────────────────────────────────────────────────────────────
class Rig:
    """Модуль `gw.cfg` своей сборкой над `Scene`; часть канала и порт вопросов — его `serves`."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None,
                 clock: FakeClock | None = None) -> None:
        self.tmp = Path(tmp_path)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.settings = dict(settings or {})
        self.clock = clock or FakeClock()
        self.scene = Scene(self.clock)
        self.st: Stand = self._build(fresh=True)

    def _deps(self, build: Callable[..., Any]) -> dict[str, Any]:
        s = self.scene
        every = dict(host=s.gwhost, join=s.join, ask=s.ask, channel=s.channel,
                     identity=s.identity, mail=s.mail, settings_api=s.sets, telegram=s.telegram,
                     monotonic=self.clock.monotonic)
        params = inspect.signature(build).parameters
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return every
        return {k: v for k, v in every.items() if k in params}

    def _build(self, *, fresh: bool) -> Stand:
        from awgbot.agent.gw.cfg import build as cfg_build
        deps = self._deps(cfg_build.build)
        if fresh:
            st = stand(cfg_build.build, MODULE, self.tmp, role="gateway", settings=self.settings, clock=self.clock,
                       **deps)
            self.scene.kernel = st.kernel
            return st
        definition = module_def(MODULE)
        conf = DictConf(tuple(getattr(definition.model, "SETTINGS", ())), self.settings)
        kernel = Kernel(self.tmp / "agent.db")
        kernel.rehook()
        events = EventLog(MODULE, kernel=kernel, strict=True)
        sched = ManualSched(MODULE, role="gateway", order=_order("gateway"))
        actor: list[str | None] = [None]
        base = Base(role="gateway", kernel=kernel, clock=self.clock.clock, events=events, conf=conf,
                    timer=sched.timer(), actor=lambda: actor[0], strict=True)
        built = cfg_build.build(base, **deps)
        own = built[0] if isinstance(built, tuple) else built
        sched.add_all(own.jobs)
        kernel.on_commit(sched.committed)
        conf.on_change = sched.setting_changed
        self.scene.kernel = kernel
        return Stand(own, (), base, kernel, self.clock, events, conf, sched, definition, actor)

    def restart(self) -> "Rig":
        """Агент перезапущен: та же база и те же соседи, память процесса — заново."""
        self.st = self._build(fresh=False)
        return self

    # ── операции и порты ─────────────────────────────────────────────────────
    @property
    def api(self) -> Any:
        return self.st.api

    @property
    def events(self) -> EventLog:
        return self.st.events                                         # type: ignore[return-value]

    def part(self) -> Any:
        from awgbot.agent.gw.cfg import serves as cfg_serves
        return cfg_serves.Part(self.st.api)

    def asker(self) -> Any:
        from awgbot.agent.gw.cfg import serves as cfg_serves
        return cfg_serves.Asker(self.st.api)

    def send(self, d: doc.Doc) -> doc.Ack | None:
        """Документ сервера словом `cfg` через часть канала; ответ — последний `cfg_ack`, поставленный этим словом
        (`None` — не поставлен)."""
        before = len(self.scene.acks())
        words = self.part().words()
        assert "cfg" in words, f"часть gw.cfg не разбирает слово cfg (разбирает {sorted(words)})"
        words["cfg"](body_of(d))
        got = self.scene.acks()[before:]
        return got[-1] if got else None

    def answer(self, section: str, server_print: str, accept: bool) -> Any:
        return self.asker().answer(section, server_print, accept)

    def declined(self, section: str) -> str:
        """Памятка «оставить своё» раздела в хранилище модуля (договор её не отдаёт): отпечаток серверного значения,
        пусто — памятки нет."""
        from awgbot.agent.gw.cfg.store import Store
        return Store(self.st.kernel, clock=self.clock.clock, strict=True).declined().get(section, "")

    def tick(self, seconds: float = 0) -> None:
        if seconds:
            self.clock.shift(seconds=seconds)
        self.st.api.tick()

    def ack_action(self, emitted: Any) -> None:
        """Исполнить действие «после доставки» `gw.cfg.token_note_shown` над доставленным событием."""
        row = Row(seq=1, eid=1, at=self.clock.moment(), kind=emitted.kind, variant=emitted.variant, to=To("admin"),
                  urgency="normal", fields=dict(emitted.fields))
        self.st.built.acks[ACK_NOTE].run(row)


__all__ = ["LINK_PRIV", "WATCH_DEFAULTS", "ACK_NOTE", "ADMIN", "ADMIN2", "APPLIED", "DEAD", "DEV_PUB", "EMERGENCY", "ENV", "LINK_ADDR", "MAIL_PASSWORD",
           "MOVED_UPLINK", "NEW_BOT", "OLD_BOT", "OTHER_PUB", "REJECTED", "ROLLBACK_FAILED", "ROLLED_BACK", "Rig",
           "STANDING_UPLINK", "SWITCHED", "Scene", "THIRD_BOT", "TOKEN", "TOKEN2", "TWIN_PUB", "UNKNOWN", "UP_FAILED", "body_of",
           "checked", "document", "draft_of", "env_fact", "in_tx", "plumbing_fact", "link_conf", "link_fact", "mail", "note_codes",
           "refusal", "section_prints", "uplink", "uplink_conf", "uplink_fact"]
