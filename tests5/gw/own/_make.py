"""Как тесты поднимают модуль `gw.own` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/own/{api,model}.py`, `wire/gwchan/ownlists.py`):
- пять операций (`state`, `items`, `edit`, `observe` — шаг такта монитора, `tick` — шаг после него: сверка файлов,
  отправка, отложенный канон, просьба повтора); долгая задача `gw.own.fill`; событий нет;
- часть канала (`gw.channel.Part`): исходящее `own_ev` (`run` — запуск шлюза, `ev` — `[номер, домен, vpn|ru|del,
  init?]`), входящее `own_set` (канон применяется, только когда все свои правки в нём учтены — `upto`), ответ
  `own_ack` (причина — `reasons.OwnWhy`), поле `hello.own_hash` (отпечаток `ownlists.digest`);
- нужды: `gw.host.reassert("own_lists", throttled)`, `env().lan_mode`; `gw.channel` (`state`,
  `server().standby`, `send`, `retry_note`, `retry_due`); сторона хоста — `lan.domain_edit` → `job.wait` →
  `lan.domain_result`, `lan.domain_list`, `lan.domain_sync`, `lan.domain_fill`, `lan.domain_print`,
  `lan.lists_state`.

Сборка — по докстроке `gw/own/build.py`:
- `build(base, *, host, gwhost, channel) -> Built`;
- сторона хоста — `gw.own._host.core.Core(host_client, monotonic=…)` (монотонные часы стенда — срок ожидания
  заданий);
- файлов своих списков нет — признаки наличия в ответе `lan.domain_print` (`OwnFiles.vpn`, `.ru`; отпечаток — «-» на
  месте каждого отсутствующего, `ABSENT_PRINT` для обоих); нет хотя бы одного — «файлов нет»: отсутствие файла
  удалением не считается;
- до первого канона (базы нет) правки серверу не идут: первый список уйдёт целиком правками `init` по первому
  канону (`synced()` — шлюз уже синхронизирован);
- просьба прислать канон снова — `own_ev` без правок, когда канал говорит, что пора (`retry_due("own")`);
- часть канала — `gw/own/serves.py::Part(own_api)`; слово разбирается в обработчике сразу; обработчику отдаётся тело,
  как его разобрал словарь;
- синхронизация включена — `Env.lan_mode`; «других шлюзов нет» — `Server.standby is False`;
- слова серверу — `channel.send` либо `channel.queue` (тест принимает оба пути);
- канон «применён» — `lan.domain_sync(vpn, ru)` полным списком канона (или без вызова, когда списки уже те же).

`Scene` — помощник своих списков на хосте: два файла (`vpn`, `ru`), их отпечаток, задания правки и полного списка.
"""
from __future__ import annotations

import hashlib
import importlib
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Env, Link, Plumbing, Probe, Reasserted, Stale, Uplink
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import kinds, ownlists
from awgbot.core.job.model import Job, Started
from awgbot.core.lan.model import DomainEdit, DomainItem, ListsState, OwnFiles, OwnLists
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand

JOB_EDIT = "00000000000000e1"
JOB_SYNC = "00000000000000e2"
JOB_FILL = "00000000000000e3"
GEN = "gen-1"


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))     # type: ignore[arg-type]


def print_of(vpn: dict[str, Any] | tuple[str, ...] | None, ru: dict[str, Any] | tuple[str, ...] | None) -> str:
    """Отпечаток файлов; `None` — файла нет («-» на его месте)."""
    text = ("vpn:" + ",".join(sorted(vpn)) if vpn is not None else "-") + \
        ("|ru:" + ",".join(sorted(ru)) if ru is not None else "|-")
    return hashlib.sha256(text.encode()).hexdigest()


EMPTY_PRINT = print_of((), ())
ABSENT_PRINT = hashlib.sha256(b"-\0-\0").hexdigest()      # оба файла отсутствуют: «-» на месте каждого


class Scene:
    """Хост шлюза для своих списков, канал и обвязка."""

    def __init__(self, *, lan_mode: bool = True, online: bool = True, standby: bool | None = True,
                 vpn: tuple[str, ...] = (), ru: tuple[str, ...] = ()) -> None:
        self.host = FakeHost()
        self.lan_mode = lan_mode
        self.online = online
        self.standby = standby
        self.vpn: set[str] = set(vpn)
        self.ru: set[str] = set(ru)
        self.files = True                       # ложь — файлов своих списков нет: отпечаток отсутствующих, список пуст
        self.own_sync = True                    # ложь — помощник старого образца: полного списка не умеет
        self.absent: set[str] = set()           # каких из двух файлов нет («vpn», «ru»): помощник видит остальные
        self.ends: dict[str, tuple[str, str | None]] = {}   # вид задания → (end, why)
        self.warns: dict[str, tuple[str, ...]] = {}         # вид задания → предупреждения удачного исхода
        self.last: DomainEdit | None = None
        self.started: dict[str, str] = {}       # номер задания → вид
        self.fail: dict[str, HostRefused] = {}
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.in_tx: Callable[[], bool] | None = None        # «идёт ли транзакция базы» — тест ставит над стендом
        self.under_tx: list[str] = []                       # вызовы службы хоста и обвязки внутри транзакции
        h = self.host
        for op, fn in {
            "lan.domain_edit": self._edit,
            "lan.domain_sync": self._sync,
            "lan.domain_fill": lambda domains: self._start(JOB_FILL, "lanfill"),
            "job.wait": self._wait,
            "lan.domain_result": lambda job: self.last,
            "lan.domain_list": lambda: OwnLists(vpn=tuple(sorted(self.vpn)) if self._has("vpn") else (),
                                                ru=tuple(sorted(self.ru)) if self._has("ru") else ()),
            "lan.domain_print": self._print,
            "lan.lists_state": lambda: ListsState(updated_at=None, domains=0, nets=0, ok=True, source=None,
                                                  own_vpn=len(self.vpn) if self.files else 0,
                                                  own_ru=len(self.ru) if self.files else 0, own_sync=self.own_sync,
                                                  lists_helper=True),
        }.items():
            h.answer_with(op, self._logged(op, fn))
        self.gw_host = fake(gw_host_api.Api)
        g = self.gw_host
        g.answer_with("env", self.env)
        g.answer_with("plumbing", lambda: Plumbing(unit="active", enabled=True, mark="confirmed",       # type: ignore[arg-type]
                                                   lan_addr="192.168.50.2", router="192.168.50.1",    # type: ignore[arg-type]
                                                   installed=True))
        g.answer_with("reassert", self._logged("gw.host.reassert",
                                               lambda why, throttled=False: Reasserted(state="done")))
        self.channel = fake(channel_api.Api)
        c = self.channel
        c.answer_with("state", lambda: State(online=self.online, since=None, joining=False, need=None,
                                             need_here=False))
        c.answer_with("server", lambda: Server(role="active", carries=True, standby=self.standby, slot_name="gw-one",
                                               version=None, bot="", bot_name="", lan_virtual=()))
        c.answer_with("send", lambda kind, body: self.online)
        c.answer_with("queue", lambda kind, body: None)
        c.answer_with("retry_note", lambda delivery, broken: None)
        c.answer_with("retry_due", lambda delivery: False)

    # ── обстановка ───────────────────────────────────────────────────────────
    def env(self) -> Env:
        """Строки юнита обвязки (`gw.host.env`) — по обстановке."""
        return Env(client_subnet="10.8.0.0/24", link_if="awg-gw", admin_ips=(),     # type: ignore[arg-type]
                   lan_mode=self.lan_mode, lan_subnets=("192.168.50.0/24",),        # type: ignore[arg-type]
                   peer_lan_nets=(), resolver="10.8.0.1", channel_port=8787)      # type: ignore[arg-type]

    def probe(self) -> Probe:
        """Обход такта для шага монитора: строки юнита — то, что сейчас отвечает подставной `gw.host.env` (отказ —
        обход их не прочитал, `None`); прочее модулю не нужно."""
        try:
            env: Env | None = self.gw_host.env()
        except (HostRefused, ApiError):
            env = None
        link = Link(up=True, alive=True, handshake="fresh", rx=0, tx=0, addr="10.99.0.2/30",       # type: ignore[arg-type]
                    peer=None, month="2026-01", month_rx=0, month_tx=0,                                # type: ignore[arg-type]
                    at="2026-01-15T12:00:00+03:00", handshake_at="2026-01-15T12:00:00+03:00")          # type: ignore[arg-type]
        uplink = Uplink(iface=None, handshake="absent", endpoint="", endpoint_is_ip=False, device="",
                        rule=None, route=None)
        return Probe(link=link, uplink=uplink, table=None, plumbing=self.gw_host.plumbing(), checks=(),
                     stale=Stale(), env=env, peer=None)

    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            if self.in_tx is not None and self.in_tx():
                self.under_tx.append(op)
            err = self.fail.get(op)
            if err is not None:
                raise err
            return fn(**args)
        return run

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = refusal(op, code, why)

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def _has(self, name: str) -> bool:
        return self.files and name not in self.absent

    def _print(self) -> OwnFiles:
        if not self.files:
            return OwnFiles(digest=ABSENT_PRINT, vpn=False, ru=False)
        vpn, ru = self._has("vpn"), self._has("ru")
        return OwnFiles(digest=print_of(tuple(self.vpn) if vpn else None, tuple(self.ru) if ru else None),
                        vpn=vpn, ru=ru)

    def _start(self, job: str, kind: str) -> Started:
        self.started[job] = kind
        return Started(job=job)                                                     # type: ignore[arg-type]

    def _edit(self, cmd: str, domains: tuple[str, ...]) -> Started:
        end, _ = self.ends.get("landomain", ("ok", None))
        items: list[DomainItem] = []
        changed = False
        for d in domains:
            if end != "ok":
                break
            if cmd == "del":
                hit = d in self.vpn or d in self.ru
                self.vpn.discard(d)
                self.ru.discard(d)
                items.append(DomainItem(domain=d, outcome="removed" if hit else "absent"))
            else:
                want, other = (self.vpn, self.ru) if cmd == "add" else (self.ru, self.vpn)
                hit = d in want
                want.add(d)
                other.discard(d)
                items.append(DomainItem(domain=d, outcome="present" if hit else "added"))
            changed = changed or not hit
        self.last = DomainEdit(items=tuple(items), vpn=len(self.vpn), ru=len(self.ru), filled=(), changed=changed)
        return self._start(JOB_EDIT, "landomain")

    def _sync(self, vpn: tuple[str, ...], ru: tuple[str, ...]) -> Started:
        end, _ = self.ends.get("landomain", ("ok", None))
        if end == "ok":
            self.vpn, self.ru = set(vpn), set(ru)
            self.files = True
            self.absent = set()
        return self._start(JOB_SYNC, "landomain")

    def _wait(self, id: str, seconds: int) -> Job:
        kind = self.started.get(id, "landomain")
        end, why = self.ends.get(kind, ("ok", None))
        how = ("done" if kind == "lanfill" else "done") if end == "ok" else None
        ran = Ran(end=end, how=how, why=why, text="" if end == "ok" else "DUMMY",   # type: ignore[arg-type]
                  warns=self.warns.get(kind, ()) if end == "ok" else ())            # type: ignore[arg-type]
        return Job(id=id, kind=kind, ran=ran)                                       # type: ignore[arg-type]

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self) -> list[str]:
        return [op for op, _ in self.journal]

    def calls(self, op: str) -> list[dict[str, Any]]:
        return [a for o, a in self.journal if o == op]

    def said(self, kind: str) -> list[Mapping[str, Any]]:
        """Тела слов `kind`, ушедших серверу (`send` или `queue`), — разобранные словарём стороны шлюза."""
        out: list[Mapping[str, Any]] = []
        for call in self.channel.calls:
            if call.op in ("send", "queue") and call.args["kind"] == kind:
                out.append(kinds.parse("gateway", {"t": kind, **dict(call.args["body"])}).body)
        return out

    def events(self) -> list[tuple[str, int, str, str]]:
        """Все правки, ушедшие серверу: (run, номер, домен, вид)."""
        out: list[tuple[str, int, str, str]] = []
        for body in self.said("own_ev"):
            for ev in body["ev"]:                                                    # type: ignore[union-attr]
                out.append((str(body["run"]), int(ev[0]), str(ev[1]), str(ev[2])))  # type: ignore[index]
        return out

    def notes(self) -> list[str]:
        """Отметки поломки доставки «own» по порядку."""
        return [str(c.args["broken"]) for c in self.channel.calls
                if c.op == "retry_note" and c.args["delivery"] == "own"]


def own_set(items: Mapping[str, str], *, ver: int, upto: tuple[str, int], rej: tuple[tuple[str, str], ...] = (),
            gen: str = GEN, raw_items: list[list[str]] | None = None) -> Mapping[str, Any]:
    """Тело канона `own_set`, как его разобрал словарь; отпечаток — `ownlists.digest`."""
    clean = ownlists.clean(dict(items))
    body = {"t": "own_set", "gen": gen, "ver": ver, "hash": ownlists.digest(gen, ver, clean, upto),
            "items": raw_items if raw_items is not None else [[d, k] for d, k in sorted(clean.items())],
            "upto": [upto[0], upto[1]], "rej": [list(r) for r in rej]}
    return kinds.parse("server", body).body                                       # type: ignore[arg-type]


def server_now() -> Server:
    return Server(role="active", carries=True, standby=True, slot_name="gw-one", version=None, bot="",
                  bot_name="", lan_virtual=())


def _host_side(pkg: str, client: FakeHost, clock: FakeClock) -> Any:
    return importlib.import_module(pkg + "._host.core").Core(client, monotonic=clock.monotonic)


def own_stand(tmp_path: str | Path, scene: Scene | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, Scene, Any]:
    """Модуль `gw.own` своей сборкой над `Scene` и его часть канала (`serves.Part`)."""
    from awgbot.agent.gw.own import build as own_build
    from awgbot.agent.gw.own import serves as own_serves
    scene = scene or Scene()
    clock = clock or FakeClock()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(own_build.build, "gw.own", tmp_path, role="gateway", clock=clock,
               host=_host_side("awgbot.agent.gw.own", scene.host, clock), gwhost=scene.gw_host, channel=scene.channel)
    return st, scene, own_serves.Part(st.api)


def restart(st: Stand, scene: Scene) -> tuple[Any, Any]:
    """Перезапуск агента: модуль собран заново над той же базой, хостом, обвязкой и каналом; ответ — исполнитель и
    его часть канала."""
    from awgbot.agent.gw.own import build as own_build
    from awgbot.agent.gw.own import serves as own_serves
    made = own_build.build(st.base, host=_host_side("awgbot.agent.gw.own", scene.host, st.clock), gwhost=scene.gw_host,
                           channel=scene.channel)
    built = made[0] if isinstance(made, tuple) else made
    return built.api, own_serves.Part(built.api)


def watch_tx(st: Stand, scene: Scene) -> None:
    """Отмечать вызовы службы хоста и перевыставления обвязки, сделанные внутри транзакции базы потока."""
    scene.in_tx = lambda: getattr(st.kernel._txl, "depth", 0) > 0                   # noqa: SLF001


def handler(part: Any, kind: str) -> Callable[[Mapping[str, Any]], None]:
    words = part.words()
    assert kind in words, f"часть gw.own не разбирает слово {kind!r} (разбирает {sorted(words)})"
    return words[kind]                                                              # type: ignore[no-any-return]


def synced(st: Stand, scene: Scene, part: Any, items: Mapping[str, str], ver: int = 1) -> None:
    """Шлюз синхронизирован: первый канон пришёл и применён — база есть, правок в очереди нет. Свои списки не пусты —
    первый канон забирает их правками `init`, и применяется следующий канон, который их учёл."""
    before = len(scene.events())
    handler(part, "own_set")(own_set(items, ver=ver, upto=("", 0)))
    sent = scene.events()[before:]
    if sent:
        run, n = sent[-1][0], sent[-1][1]
        handler(part, "own_set")(own_set(items, ver=ver + 1, upto=(run, n)))
    scene.vpn = {d for d, k in items.items() if k == "vpn"}
    scene.ru = {d for d, k in items.items() if k == "ru"}


__all__ = ["ABSENT_PRINT", "EMPTY_PRINT", "GEN", "JOB_EDIT", "Scene", "handler", "own_set", "own_stand", "print_of", "refusal",
           "restart", "server_now", "synced", "watch_tx"]
