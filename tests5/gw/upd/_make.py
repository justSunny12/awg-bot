"""Как тесты поднимают модуль `gw.upd` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/upd/{api,model}.py`, реестр `st_gw_upd`):
- одна операция `state() -> Upd` (нет команды — `idle`); своих тактов нет; долгая задача `gw.upd.run` ведёт
  ожидания внутри команды: пауза перед установкой `START_DELAY_S`, «установщик занят» — опрос `BUSY_POLL_S` до
  `BUSY_WAIT_S`;
- часть канала: входящие `upd`, `upd_commit`, `upd_revert`; ответ `upd_ack` — в очередь канала (`queue`); новый
  процесс доводит команду в `Part.opened` (метка отката — `updates.rolled_take()`);
- правила: `done` — только после снятия сторожа (`updates.install().guard` ложно); та же команда — текущий ответ;
  другая посреди — `refused{why: busy}`; `gw.rekey.busy()` — `busy`; цель — `updates.gate(target)`: `older`,
  `line` — `refused` с причиной; установка — `updates.apply(target, hold)`; `upd_commit` —
  `updates.commit()`, `upd_revert` — `updates.revert()`.

Сборка — по докстроке `gw/upd/build.py`:
1. `build(base, *, updates, rekey, channel, wait, jitter) -> Built[Api]`: `updates` — `updates.api.Api`,
   `rekey` — `gw.rekey.api.Api`, `channel` — `gw.channel.api.Api`; `wait(event, timeout_s) -> bool` — шов ожидания
   долгой задачи (как у `gw.channel`): событие поставлено — `True`, срок вышел — `False`; `jitter(lo, hi) -> float` —
   шов случайной паузы (ответ — секунды из `[lo, hi]`).
2. Исполнение порта — `gw/upd/serves.py::Part(upd_api)`; слово разбирается в обработчике сразу.
3. Ожидание стенда (`Waiter`): короткие сроки (не длиннее `BUSY_WAIT_S`) проходят мгновенно — часы стенда сдвигаются
   на срок, ответ — поставлено ли событие (решённый ответ будит ждущих фактов стенда); длинное ожидание (простой
   задачи) стоит, пока не поставлено событие тела или остановка задачи. Запрошенные сроки — `asked`.
4. Цель в `apply` — `ReleaseRef` выпуска цели из списка выпусков `updates` (тело освежает список `updates.check()`
   и берёт `updates.releases()`; сцена — `Scene.releases`: установленный, цель, выпуск другой линии), sha256
   сверяется с digest команды; `hold` — номер команды, если команда держит прежнее (`hold: true`), иначе пусто.
5. «Встал новый выпуск» — подмена `awgbot.proto.release.VERSION` (`release_as` обвязки) и ответ
   `updates.installed().version` (`installed_as`); перезапуск — сборка заново над той же базой (`restart`).
6. Отказ `apply` кодом `updates` (`fetch_failed`, `older`, …) уходит серверу кодом провода `UpdWhy`
   (`fetch_failed` → `fetch`).
7. Поле `cause` состояния — по причине команды: `why: fleet` → `fleet`; догон (`catchup`) — `retry` или `final`.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.upd import model as upd_model
from awgbot.agent.updates import model as updates_model
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Checked, Gate, Install, Installed, ReleaseRef, Rolled
from awgbot.agent.wire.gwchan import kinds, reasons
from awgbot.proto import release
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, Stand, fake, release_as, stand

NAME = "gw.upd"
TASK = "gw.upd.run"

LINE = release.LINE
STAND = LINE.rsplit(".", 1)[0] + "." + str(int(LINE.rsplit(".", 1)[1]) + 1)       # «5.0.1» при линии «5.0.0»
TARGET_V = LINE.rsplit(".", 1)[0] + "." + str(int(LINE.rsplit(".", 1)[1]) + 2)     # «5.0.2»
TARGET = "v" + TARGET_V
DIGEST = "ab" * 32
UPD_ID = "00112233"
UPD_ID2 = "44556677"
WAIT_S = 10.0                                    # предел ожидания факта от потока тела (не мера времени)


def bare(tag: str) -> str:
    return tag[1:] if tag.startswith("v") else tag


def server_word(kind: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
    return kinds.parse("server", {"t": kind, **body}).body                       # type: ignore[arg-type]


def upd_word(uid: str = UPD_ID, target: str = TARGET, *, hold: bool = True, tries: int = 0,
             why: str = "fleet", digest: str = DIGEST) -> Mapping[str, Any]:
    return server_word("upd", {"id": uid, "target": target, "digest": digest, "hold": hold, "tries": tries,
                               "why": why})


OTHER_LINE = "6.0.0"                             # выпуск другой линии в списке


def release_ref(version: str) -> ReleaseRef:
    """Выпуск списка `updates.releases()`: тег, адрес архива и подписи, sha256 (у цели — digest команды)."""
    url = f"https://github.com/example/awg-bot/releases/download/v{version}/awg-bot.tgz"
    return ReleaseRef(tag="v" + version, asset_url=url, sha256=DIGEST if version == TARGET_V else "cd" * 32,
                      sig_url=url + ".sig", generation=2)


SERVER = Server(role="active", standby=False, slot_name="gw-one", version=STAND,
                lan_virtual=())


class Scene:
    """Мир модуля: установка (`updates`), смена ключей (`gw.rekey`), канал. Каждый вызов соседа будит `changed`."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.changed = threading.Condition()
        self.version = STAND
        self.busy: list[bool | BaseException] = []     # ответы `install().busy` по порядку; пусто — свободен
        self.jobs: list[tuple[str, ...]] = []          # ответы `install().jobs` по порядку; пусто — заданий нет
        self.guard: bool | list[bool] = False         # сторож взведён; список — ответы по порядку, последний остаётся
        self.trail: list[str] = []                     # общий порядок: «guard:True», «ack:done» …
        self.gate: Gate | None = None
        self.apply_error: BaseException | None = None   # отказ установщика (`ApiError`) или сбой сверх его отказов
        self.revert_error: ApiError | None = None
        self.ready = True                              # ответ `revert_ready(to)`
        self.rolled: Rolled | None = None
        self.rk_busy = False
        self.spawned = False                           # установщик принял ступень и вот-вот заменит процесс
        self.gave_up = False                           # …а в первой половине отказал: процесс остаётся
        self.releases = [release_ref(v) for v in (STAND, TARGET_V, OTHER_LINE)]
        self.updates = fake(updates_api.Api, "updates.Api")
        u = self.updates
        u.answer_with("installed", lambda: self._seen(Installed(version=self.version, digest="", release_build=True,
                                                                generation=2)))
        u.answer_with("install", self._install)
        u.answer_with("gate", lambda target: self._seen(self.gate))
        u.answer_with("pick", lambda: self._seen(None))
        u.answer_with("check", lambda: self._seen(Checked(target=None, failed=False)))
        u.answer_with("releases", lambda: self._seen(list(self.releases)))
        u.answer_with("asset_url", lambda tag: self._seen(f"https://github.com/example/awg-bot/releases/download/"
                                                          f"v{bare(tag)}/awg-bot.tgz"))
        u.answer_with("apply", self._apply)
        u.answer_with("commit", lambda: self._seen(None))
        u.answer_with("revert", self._revert)
        u.answer_with("revert_ready", lambda to="": self._seen(self.ready))
        u.answer_with("rolled_take", self._rolled)
        self.rekey = fake(rekey_api.Api, "gw.rekey.Api")
        self.rekey.answer_with("busy", lambda: self.rk_busy)
        self.rekey.answer_with("state", lambda: None)
        self.channel = fake(channel_api.Api, "gw.channel.Api")
        c = self.channel
        c.answer_with("state", lambda: State(online=True, since=None, joining=False, need=None, need_here=False))
        c.answer_with("server", lambda: SERVER)
        c.answer_with("queue", lambda kind, body: self._seen(self._said(kind, body, None)))
        c.answer_with("send", lambda kind, body: self._seen(self._said(kind, body, True)))

    def _seen(self, value: Any) -> Any:
        with self.changed:
            self.changed.notify_all()
        return value

    def _said(self, kind: str, body: Mapping[str, Any], out: Any) -> Any:
        if kind == "upd_ack":
            self.trail.append(f"ack:{body.get('state')}")
        return out

    def _install(self) -> Install:
        nxt = self.busy.pop(0) if self.busy else False
        if isinstance(nxt, BaseException):
            self._seen(None)
            raise nxt
        if isinstance(self.guard, list):
            guard = self.guard.pop(0) if len(self.guard) > 1 else self.guard[0]
        else:
            guard = self.guard
        self.trail.append(f"guard:{guard}")
        jobs = self.jobs.pop(0) if self.jobs else ()
        return self._seen(Install(busy=bool(nxt), guard=guard, jobs=jobs))  # type: ignore[arg-type]

    def _apply(self, target: ReleaseRef, hold: str = "") -> None:
        if self.apply_error is not None:
            self._seen(None)
            raise self.apply_error
        self.taken()

    def taken(self) -> None:
        """Установщик принял ступень: дальше процесс ждёт замены (`Waiter` стоит), если тот не отказал сам."""
        self.spawned = not self.gave_up
        self._seen(None)

    def _revert(self, to: str = "") -> None:
        if self.revert_error is not None:
            self._seen(None)
            raise self.revert_error
        self._seen(None)

    def _rolled(self) -> Rolled | None:
        got, self.rolled = self.rolled, None
        return self._seen(got)

    # ── что видно ────────────────────────────────────────────────────────────
    def acks(self, uid: str | None = None) -> list[tuple[str, str, str]]:
        """Ответы `upd_ack` (очередь или отправка): (номер, состояние, код причины или пусто)."""
        out = []
        for call in self.channel.calls:
            if call.op in ("send", "queue") and call.args["kind"] == "upd_ack":
                b = kinds.parse("gateway", {"t": "upd_ack", **dict(call.args["body"])}).body
                why = reasons.parse_reason("upd", b["why"]).c if "why" in b else ""
                if uid is None or b["id"] == uid:
                    out.append((str(b["id"]), str(b["state"]), why))
        return out

    def ack_bodies(self) -> list[Mapping[str, Any]]:
        return [kinds.parse("gateway", {"t": "upd_ack", **dict(c.args["body"])}).body for c in self.channel.calls
                if c.op in ("send", "queue") and c.args["kind"] == "upd_ack"]

    def applies(self) -> list[Mapping[str, Any]]:
        return self.updates.calls_of("apply")

    def wait_for(self, cond: Callable[[], bool], timeout: float = WAIT_S) -> bool:
        with self.changed:
            return self.changed.wait_for(cond, timeout)


class Waiter:
    """Шов ожидания долгой задачи (догадка 3): короткий срок проходит сразу (часы стенда сдвигаются), длинный — стоит
    до события тела или остановки задачи."""

    def __init__(self, clock: FakeClock, stop: threading.Event, seen: Callable[[], None] | None = None,
                 replaced: Callable[[], bool] = lambda: False) -> None:
        self.clock = clock
        self.replaced = replaced                     # установщик вот-вот остановит процесс: время стоит до остановки
        self.stop = stop
        self.seen = seen                             # будит ждущих фактов стенда — после того, как ответ решён
        self.asked: list[float] = []
        self.lock = threading.Lock()

    def __call__(self, event: threading.Event, timeout_s: float) -> bool:
        with self.lock:
            self.asked.append(float(timeout_s))
        if self.replaced():
            self.stop.wait(WAIT_S)
            return self.stop.is_set()
        if timeout_s <= updates_model.BUSY_WAIT_S:
            if not event.is_set():
                self.clock.shift(seconds=float(timeout_s))
            got = event.is_set()
            if self.seen is not None:
                self.seen()
            return got
        while not event.is_set() and not self.stop.is_set():
            event.wait(0.005)
        return event.is_set()


def jitter(lo: float, hi: float) -> float:
    return float(lo)


class Proc:
    """Процесс агента над базой стенда: модуль, его часть канала и долгая задача в своём потоке."""

    def __init__(self, built: Built[Any], scene: Scene, stop: threading.Event, waiter: Waiter) -> None:
        from awgbot.agent.gw.upd import serves as upd_serves
        self.built = built
        self.api = built.api
        self.scene = scene
        self.part = upd_serves.Part(built.api)
        self.stop = stop
        self.waiter = waiter
        self.thread: threading.Thread | None = None

    def word(self, kind: str, body: Mapping[str, Any]) -> None:
        words = self.part.words()
        assert kind in words, f"часть gw.upd не разбирает слово {kind!r} (разбирает {sorted(words)})"
        words[kind](body)

    def run(self) -> None:
        """Поднять долгую задачу `gw.upd.run` в своём потоке (останавливает `halt`); уже поднята — ничего."""
        if self.thread is not None:
            return
        found = [t for t in self.built.tasks if t.name == TASK]
        assert found, f"долгой задачи {TASK} нет у сборки (есть {[t.name for t in self.built.tasks]})"
        task = found[0]
        self.thread = threading.Thread(target=task.run, args=(self.stop,), daemon=True)
        self.thread.start()

    def until(self, cond: Callable[[], bool]) -> bool:
        """Задача идёт, пока не случилось `cond` (факт по вызову соседа), не дольше предела ожидания."""
        if self.thread is None:
            self.run()
        return self.scene.wait_for(cond)

    def halt(self) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join(WAIT_S)
            assert not self.thread.is_alive(), "долгая задача не остановилась по сигналу остановки"


def _deps(scene: Scene, waiter: Waiter) -> dict[str, Any]:
    return {"updates": scene.updates, "rekey": scene.rekey, "channel": scene.channel, "wait": waiter,
            "jitter": jitter}


def installed_as(monkeypatch: Any, scene: Scene, version: str) -> None:
    """Встал выпуск `version` (догадка 5)."""
    scene.version = version
    release_as(monkeypatch, version)


def upd_stand(tmp_path: str | Path, scene: Scene | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, Scene, Proc]:
    from awgbot.agent.gw.upd import build as upd_build
    clock = clock or (scene.clock if scene is not None else FakeClock())
    scene = scene or Scene(clock)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    waiter = Waiter(clock, stop, lambda: scene._seen(None), lambda: scene.spawned)
    st = stand(upd_build.build, NAME, tmp_path, role="gateway", clock=clock, **_deps(scene, waiter))
    return st, scene, Proc(st.built, scene, stop, waiter)


def restart(st: Stand, scene: Scene, old: Proc) -> Proc:
    """Перезапуск агента: прежняя задача остановлена, модуль собран заново над той же базой."""
    from awgbot.agent.gw.upd import build as upd_build
    old.halt()
    scene.spawned = False
    stop = threading.Event()
    waiter = Waiter(st.clock, stop, lambda: scene._seen(None), lambda: scene.spawned)
    made = upd_build.build(st.base, **_deps(scene, waiter))
    return Proc(made[0] if isinstance(made, tuple) else made, scene, stop, waiter)


def applied(st: Stand, scene: Scene, p: Proc, **word: Any) -> None:
    """Команда принята, задача дошла до установки (служба хоста заменила бы процесс)."""
    p.word("upd", upd_word(**word))
    assert p.until(lambda: bool(scene.applies())), "установка не началась"


__all__ = ["DIGEST", "LINE", "NAME", "OTHER_LINE", "Proc", "SERVER", "STAND", "Scene", "TARGET",
           "TARGET_V", "TASK", "UPD_ID", "UPD_ID2", "WAIT_S", "Waiter", "applied", "bare", "installed_as", "jitter",
           "release_ref", "restart", "server_word", "upd_stand", "upd_word"]
