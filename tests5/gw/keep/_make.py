"""Как тесты поднимают модуль `gw.keep` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/keep/{api,model}.py`; каталог событий, владелец `agent.gw.keep`):
- две операции (`state`, `tick`); тактов нет — `tick` зовёт такт монитора (счёт линка, перевыставление и правка
  SSH-доступа идут им);
- часть канала (`gw/keep/serves.py::Part`): исходящее `keep`, входящие `keep_ok`, `keep_none`, `keep_back`, поля
  `hello.keep_hash`, `keep_new`, `keep_fresh`; порт вопросов `gw.ask.Asker` (`keep_dev`, `keep_same`);
- блок — `wire/gwchan/keep.py` (`Items` — только SSH-доступ, `block`, `clean`, `print_`, `Traffic`); нужды:
  `gw.sshaccess.saved`/`saved_put`, `gw.cfg.document`, `gw.host` (`reassert("keep_fw")`, `link`, `month_merge`),
  `gw.join.first_start`, `gw.ask`, `gw.channel`;
- события `evt_backup_gateway_settings_returned{groups, at}`, `evt_backup_gateway_settings_not_returned{reason, os}`.

Сборка — по докстроке `gw/keep/build.py` (договор сборки):
1. `build(base, *, host, ssh, cfg, join, ask, channel[, jitter]) -> Built[Api]` (сосед SSH-доступа —
   `gw.sshaccess.Api`); стенд — `stand(..., neighbours=…)`; разброс срока счёта линка —
   `jitter(0,6, 1,4)` (стенду — середина).
2. Порты — `gw/keep/serves.py::Part(api)` и `serves.Asker(api)` над исполнителем модуля; обработчику слова отдаётся
   тело, как его разобрал словарь стороны шлюза (`kinds.parse("server", …)`); сессия — как её ведёт канал: поля
   `Part.hello()`, `Part.opened(server)` … `Part.closed()`; «сервер ответил на hello» — первое из `keep_ok`,
   `keep_none`, `keep_back` в этой сессии.
3. Блок серверу — `channel.send("keep", тело)` (стенд принимает и `queue`).
4. «Чистая установка», как в выпуске 4.2: отметка первого запуска есть (`gw.join.first_start`), блок ни разу не уходил
   и не применялся (`keep_new`), и блок тот, что был при первом запуске (`keep_fresh`: мерило пишет шаг старта
   `gw.keep.base` сразу за отметкой первого запуска; запасной путь — первый привет или такт). Стенд поднимает модуль
   с отметкой первого запуска (`Rig(first_start=None)` — агент обновлён, а не поставлен) и исполняет шаги старта при
   каждой сборке: правка человека в тесте идёт после старта.
5. «Своё» и «с сервера» различает SSH-доступ: `OWN_SAVED` (стоит) и `SRV_SAVED` (блок сервера, `SRV_FW`).
6. Правила SSH-доступа в блоке — форма `keep.Items.fw`; тесты сверяют «туда и обратно» (блок, ушедший от `Saved` S,
   вернувшись, даёт `saved_put(S)`), а не строки.
7. Перезапуск агента — новая сборка над той же базой (`Rig.restart`), шаги старта — снова.
8. Имя сервера-источника в вопросе — `gw.cfg.document().server_name`; фаза сопряжения — `gw.join.phase()` (в
   сопряжении полей привета нет).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.cfg.model import Document
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import Link, Reasserted
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.sshaccess import api as gwssh_api
from awgbot.agent.gw.sshaccess.model import Saved
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.wire.gwchan import keep, kinds
from tests5.kit import FakeClock, Stand, fake, stand
from tests5.kit.conf import DictConf
from tests5.kit.db import module_def
from tests5.kit.events import EventLog
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

MODULE = "gw.keep"
RETURNED = "evt_backup_gateway_settings_returned"
NOT_RETURNED = "evt_backup_gateway_settings_not_returned"
AT = "2026-01-10T03:00:00+03:00"
FIRST_START = "2026-01-09T12:00:00+03:00"
MONTH = "2026-01"

DEFAULT_SAVED = Saved(admin_extra=(), filter=False, allow=())
OWN_SAVED = Saved(admin_extra=("192.0.2.7",), filter=True, allow=("198.51.100.0/24",))   # type: ignore[arg-type]
SRV_SAVED = Saved(admin_extra=("192.0.2.9",), filter=False, allow=("203.0.113.0/24",))   # type: ignore[arg-type]
TOUCHED = Saved(admin_extra=("192.0.2.8",), filter=False, allow=())     # type: ignore[arg-type]  # правка до сессии


def fw_of(saved: Saved) -> dict[str, str]:
    """SSH-доступ `Saved` в форме блока (`keep.FW_KEYS`)."""
    return {"ADMIN_IPS_EXTRA": " ".join(saved.admin_extra), "SSH_FILTER": "1" if saved.filter else "0",
            "SSH_ALLOW": " ".join(saved.allow)}


OWN_FW = fw_of(OWN_SAVED)
SRV_FW = fw_of(SRV_SAVED)


def items(fw: Mapping[str, str] | None = None) -> keep.Items:
    return keep.clean({"fw": dict(fw or {})})


def back_body(it: keep.Items, *, why: str, traffic: keep.Traffic | None = None, at: str = AT) -> Mapping[str, Any]:
    """Тело `keep_back`, как его разобрал словарь стороны шлюза."""
    blk = keep.block(it, at=at, traffic=traffic)
    raw: dict[str, Any] = {"t": "keep_back", "hash": blk["hash"], "at": at, "items": blk["items"], "why": why}
    if traffic is not None:
        raw["traffic"] = blk["traffic"]
    return kinds.parse("server", raw).body


# ── соседи ────────────────────────────────────────────────────────────────────
class Scene:
    """Шлюз вокруг `gw.keep`: SSH-доступ, документ сервера, счёт линка; соседи по договорам, их записи меняют
    стоящее; провал записи — `fail["сосед.операция"]`."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.args: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[str, BaseException] = {}
        self.saved: Saved = DEFAULT_SAVED
        self.month, self.rx, self.tx = MONTH, 1_000, 2_000
        self.reasserted: Reasserted = Reasserted(state="done")
        self.first_start: str | None = FIRST_START      # отметка первого запуска (установщик); `None` — её нет
        self.phase: str | None = None             # фаза сопряжения (`gw.join.phase`); `None` — не в сопряжении
        self.server_name = "srv-one"
        self.build_fakes()

    def _on(self, f: Any, who: str, op: str, fn: Callable[..., Any]) -> None:
        name = f"{who}.{op}"

        def run(**args: Any) -> Any:
            self.args.append((name, dict(args)))
            err = self.fail.get(name)
            if err is not None:
                raise err
            return fn(**args)
        f.answer_with(op, run)

    def calls(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.args if n == name]

    def build_fakes(self) -> None:
        g = self.gwssh = fake(gwssh_api.Api)
        self._on(g, "gwssh", "saved", lambda: self.saved)
        self._on(g, "gwssh", "saved_put", self._saved_put)
        c = self.cfg = fake(cfg_api.Api)
        c.answer_with("document", lambda: Document(gen=3, digest="0123456789abcdef", server_name=self.server_name,
                                                   sections=(), at=None))
        h = self.gwhost = fake(gwhost_api.Api)
        h.answer_with("link", self._link)
        self._on(h, "gwhost", "month_merge", self._month_merge)
        self._on(h, "gwhost", "reassert", lambda why, throttled=False: self.reasserted)
        j = self.join = fake(join_api.Api)
        j.answer_with("first_start", lambda: self.first_start)
        j.answer_with("phase", lambda: self.phase)
        a = self.ask = fake(ask_api.Api)
        self._on(a, "ask", "asked", lambda section: None)
        self._on(a, "ask", "closed", lambda section, how: None)
        ch = self.channel = fake(channel_api.Api)
        self._on(ch, "channel", "send", lambda kind, body: True)
        self._on(ch, "channel", "queue", lambda kind, body: None)
        ch.answer_with("state", lambda: State(online=True, since=None, joining=False, need=None, need_here=False))
        ch.answer_with("server", lambda: server())

    # ── записи соседей ───────────────────────────────────────────────────────
    def _saved_put(self, saved: Saved) -> bool:
        changed = saved != self.saved
        self.saved = saved
        return changed

    def _month_merge(self, month: str, rx: int, tx: int) -> bool:
        if month != self.month:
            return False
        self.rx, self.tx = self.rx + rx, self.tx + tx
        return True

    def _link(self) -> Link:
        return Link(up=True, alive=True, handshake="fresh", rx=self.rx, tx=self.tx, addr="10.99.0.2/30",  # type: ignore[arg-type]
                    peer="203.0.113.10", month=self.month, month_rx=self.rx, month_tx=self.tx,                   # type: ignore[arg-type]
                    at=self.clock.moment(), handshake_at=self.clock.moment())                                                                # type: ignore[arg-type]

    # ── выборки ──────────────────────────────────────────────────────────────
    def blocks(self) -> list[Mapping[str, Any]]:
        """Тела слов `keep`, ушедших серверу (`send` или `queue`), — разобранные словарём стороны шлюза."""
        out: list[Mapping[str, Any]] = []
        for name, a in self.args:
            if name in ("channel.send", "channel.queue") and a["kind"] == "keep":
                out.append(kinds.parse("gateway", {"t": "keep", **dict(a["body"])}).body)
        return out

    def asked(self) -> list[str]:
        return [a["section"] for a in self.calls("ask.asked")]

    def closed(self) -> list[tuple[str, str]]:
        return [(a["section"], a["how"]) for a in self.calls("ask.closed")]


def server() -> Server:
    return Server(role="active", carries=True, standby=False, slot_name="gw-one", version="5.0.0", bot="srv_bot",
                  bot_name="Srv", lan_virtual=())


def _spread(lo: float, hi: float) -> float:
    return (lo + hi) / 2


# ── стенд ─────────────────────────────────────────────────────────────────────
class Rig:
    """Модуль `gw.keep` своей сборкой над `Scene`; часть канала и порт вопросов — его `serves`."""

    def __init__(self, tmp_path: str | Path, *, clock: FakeClock | None = None,
                 first_start: str | None = FIRST_START) -> None:
        """`first_start` — отметка первого запуска к моменту старта агента (установщик); `None` — её нет (агент
        обновлён, а не поставлен)."""
        self.tmp = Path(tmp_path)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.clock = clock or FakeClock()
        self.scene = Scene(self.clock)
        self.scene.first_start = first_start
        self.st: Stand = self._build(fresh=True)
        self.st.start()                                  # процесс поднят: шаги старта модуля

    def _deps(self) -> dict[str, Any]:
        s = self.scene
        return {"host": s.gwhost, "ssh": s.gwssh, "cfg": s.cfg, "join": s.join, "ask": s.ask, "channel": s.channel,
                "jitter": _spread}

    def _build(self, *, fresh: bool) -> Stand:
        """Свежая сборка — `stand(...)` (соседи словарём `neighbours`); перезапуск — та же сборка над той же базой
        (схема уже стоит), память процесса заново."""
        from awgbot.agent.gw.keep import build as keep_build
        deps = self._deps()
        if fresh:
            return stand(keep_build.build, MODULE, self.tmp, role="gateway", clock=self.clock, neighbours=deps)
        definition = module_def(MODULE)
        conf = DictConf(tuple(getattr(definition.model, "SETTINGS", ())), {})
        kernel = Kernel(self.tmp / "agent.db")
        kernel.rehook()
        events = EventLog(MODULE, kernel=kernel, strict=True)
        sched = ManualSched(MODULE, role="gateway", order=_order("gateway"))
        actor: list[str | None] = [None]
        base = Base(role="gateway", kernel=kernel, clock=self.clock.clock, events=events, conf=conf,
                    timer=sched.timer(), actor=lambda: actor[0], strict=True)
        built = keep_build.build(base, **deps)
        own = built[0] if isinstance(built, tuple) else built
        if not isinstance(own, Built) or own.name != MODULE:
            raise AssertionError(f"{MODULE}: build отдал не Built под своим именем: {own!r}")
        sched.add_all(own.jobs)
        kernel.on_commit(sched.committed)
        conf.on_change = sched.setting_changed
        return Stand(own, (), base, kernel, self.clock, events, conf, sched, definition, actor)

    def restart(self) -> "Rig":
        self.st = self._build(fresh=False)
        self.st.start()
        return self

    @property
    def api(self) -> Any:
        return self.st.api

    @property
    def events(self) -> EventLog:
        return self.st.events                                         # type: ignore[return-value]

    def part(self) -> Any:
        from awgbot.agent.gw.keep import serves as keep_serves
        return keep_serves.Part(self.st.api)

    def asker(self) -> Any:
        from awgbot.agent.gw.keep import serves as keep_serves
        return keep_serves.Asker(self.st.api)

    # ── сессия канала ────────────────────────────────────────────────────────
    def open(self) -> None:
        """Новая сессия, как её ведёт канал: поля `hello` частей, затем первое подписанное слово сервера."""
        p = self.part()
        p.hello()
        p.opened(server())

    def close(self) -> None:
        self.part().closed()

    def word(self, kind: str, body: Mapping[str, Any] | None = None) -> None:
        words = self.part().words()
        assert kind in words, f"часть gw.keep не разбирает слово {kind!r} (разбирает {sorted(words)})"
        words[kind](kinds.parse("server", {"t": kind, **dict(body or {})}).body)

    def ok(self, hash_: str = "") -> None:
        self.word("keep_ok", {"hash": hash_})

    def none(self) -> None:
        self.word("keep_none", {})

    def back(self, it: keep.Items, *, why: str, traffic: keep.Traffic | None = None, at: str = AT) -> None:
        self.part().words()["keep_back"](back_body(it, why=why, traffic=traffic, at=at))

    def session(self, reply: str = "ok", hash_: str = "") -> None:
        """Новая сессия и ответ сервера на `hello`: `ok` с отпечатком либо `none`."""
        self.open()
        if reply == "none":
            self.none()
        else:
            self.ok(hash_)

    def tick(self, seconds: float = 0) -> None:
        if seconds:
            self.clock.shift(seconds=seconds)
        self.st.api.tick()

    def synced(self) -> keep.Items:
        """Шлюз в обычной жизни: сессия, сервер ответил, свой блок ушёл и подтверждён. Ответ — ушедший блок."""
        self.session("ok", "")
        self.tick()
        got = self.scene.blocks()
        assert got, "после ответа сервера свой блок не ушёл"
        last = got[-1]
        self.ok(str(last["hash"]))
        return keep.clean(last["items"])

    def answer(self, section: str, server_print: str, accept: bool) -> Any:
        return self.asker().answer(section, server_print, accept)

    def pending(self) -> list[tuple[str, str]]:
        return [(q.section, q.server_print) for q in self.asker().pending()]


__all__ = ["AT", "DEFAULT_SAVED", "FIRST_START", "MONTH", "NOT_RETURNED", "OWN_FW", "OWN_SAVED", "RETURNED", "Rig",
           "SRV_FW", "SRV_SAVED", "Scene", "TOUCHED", "back_body", "fw_of", "items", "server"]
