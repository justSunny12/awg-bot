"""Как тесты поднимают модуль `settings` — все догадки о том, чего договор не называет, в одном месте.

Модулю `settings` сборка даёт не настройки из словаря, а настоящее ядро настроек процесса: `base.conf`
и аргумент `table` его `build` — один объект `kernel.conf.Files` над каталогом части (то же ядро настроек,
что `base.conf`). Поэтому стенд здесь свой, а не `tests5.kit.stand`
(у того `base.conf` — словарь объявлений одного модуля).

Сборка — по докстроке `settings/build.py`:
- `settings.build.build(base, *, declared, owners, table, root, changed)`; `root` — каталог частей (его
  каталоги с файлами раскладки наблюдает долгая задача `settings.watch`), `changed` — повод планировщику о
  принятых изменившихся ключах (здесь — `ManualSched.setting_changed` стенда);
- `declared` — таблица объявлений роли кортежем `Setting` (то, что отдаёт `settings.model.collect`);
- вход процесса зовёт `Files.declare(declared)` до сборки (`_make.conf` тестов ядра делает так же);
- `settings.serves.Owners.of(built)` — исполнение порта `Owners` над `Built.setting_checks/_reacts`;
- шаг старта модуля — `settings.load`, долгая задача — `settings.watch`; поднятую тестом задачу стенд
  останавливает после теста (`stop_watches`): иначе наблюдатели копились бы на воркере, и отложенная сверка
  шла бы над базой следующего теста.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, cast

from awgbot.agent.kernel.conf import Files, place
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.sched import Task
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings import needs as settings_needs
from awgbot.agent.settings.model import Limits, Setting
from tests5.kit import EventLog, FakeClock, ManualSched, bound, fake, kernel_db, module_def

LOAD = "settings.load"
WATCH = "settings.watch"

# ── игрушечные объявления под основой `app.health` (файл части `agent/health.yaml`) ─────────────────
# Реальные объявления области берутся из `model.py` владельцев; эти — для форм, которых в области нет:
# тумблер без `settable`, слово с формой.
_H = "agent/health.yaml"
STEP = Setting("app.health.step", 60, Limits("int", 10, 600, unit="s"), _H, settable=True)
RATIO = Setting("app.health.ratio", 5, Limits("int", 0, 100, unit="pct"), _H, settable=True)
FLAG = Setting("app.health.flag", False, Limits("bool"), _H)                       # без `settable`: только тумблер
COUNT = Setting("app.health.count", 3, Limits("int", 1), _H)                       # без `settable`, не тумблер
MODE = Setting("app.health.mode", "fast", Limits("str", choices=("fast", "slow")), _H, settable=True)
PEER = Setting("app.health.peer", "", Limits("str", form="ip_or_empty"), _H, settable=True)
TARGET = Setting("app.health.target", "", Limits("str", form="host", max=64), _H, settable=True)
LABEL = Setting("app.health.label", "", Limits("str", max=8), _H, settable=True)
COLD = Setting("app.health.cold", 4, Limits("int", 0, 23), _H, settable=True, hot=False)
LIST = Setting("app.health.list", (64496, 64497), Limits("list"), _H)               # список: в файле — JSON
NOTE = Setting("app.health.note", "", Limits("str"), _H)                             # без `settable`, слово
TOYS: tuple[Setting[Any], ...] = (STEP, RATIO, FLAG, COUNT, MODE, PEER, TARGET, LABEL, COLD, LIST, NOTE)


def declared() -> tuple[Setting[Any], ...]:
    """Таблица роли для тестов: объявления области «сервис» (как их собрала бы сборка) и игрушки."""
    from awgbot.agent.notify.eventq import model as eventq_model
    from awgbot.agent.notify.mail import model as mail_model
    from awgbot.agent.settings import model as settings_model
    return cast("tuple[Setting[Any], ...]", tuple(settings_model.KERNEL_SETTINGS) + tuple(eventq_model.SETTINGS)
                + tuple(mail_model.SETTINGS) + TOYS)


# ── файлы каталога части ──────────────────────────────────────────────────────────────────────────

def _yaml(value: object, indent: int) -> list[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        out: list[str] = []
        for k, v in value.items():
            if isinstance(v, dict):
                out.append(f"{pad}{k}:")
                out += _yaml(v, indent + 1)
            else:
                out.append(f"{pad}{k}: {_scalar(v)}")
        return out
    return [f"{pad}{_scalar(value)}"]


def _scalar(v: object) -> str:
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_scalar(x) for x in v) + "]"
    if isinstance(v, str):
        return '"' + v.replace('"', '\\"') + '"'
    return str(v)


def tree_of(values: Mapping[Setting[Any], object]) -> dict[str, dict[str, Any]]:
    """Содержимое файлов части: файл → вложенный словарь. Путь ключа в файле — по раскладке ядра
    (`kernel.conf.place`)."""
    files: dict[str, dict[str, Any]] = {}
    for decl, value in values.items():
        name, inner = place(decl)
        cur = files.setdefault(name, {})
        *head, last = inner.split(".")
        for seg in head:
            cur = cur.setdefault(seg, {})
        cur[last] = value
    return files


def write(root: Path, values: Mapping[Setting[Any], object], *, extra: Mapping[str, Mapping[str, object]] | None = None,
          comment: str = "") -> None:
    """Записать файлы части с этими значениями (каждый файл — целиком заново). `extra` — файл →
    «путь в файле» → значение (ключи, под которыми нет объявления). `comment` — строка-комментарий
    человека в начале каждого файла."""
    files = tree_of(values)
    for name, paths in dict(extra or {}).items():
        cur_root = files.setdefault(name, {})
        for inner, value in paths.items():
            cur = cur_root
            *head, last = inner.split(".")
            for seg in head:
                cur = cur.setdefault(seg, {})
            cur[last] = value
    for name, doc in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        head = [f"# {comment}"] if comment else []
        path.write_text("\n".join(head + _yaml(doc, 0)) + "\n", encoding="utf-8")


def path_of(root: Path, decl: Setting[Any]) -> Path:
    return root / place(decl)[0]


# ── стенд ─────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class SettingsStand:
    built: Built[Any]
    base: Base
    kernel: Kernel
    files: Files
    root: Path
    events: EventLog
    owners: Any
    clock: FakeClock
    sched: ManualSched
    changed: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)          # ключи, названные планировщику (`changed`)
    heard: threading.Condition = field(default_factory=threading.Condition)
    _actor: list[str | None] = field(default_factory=lambda: [None])

    @property
    def api(self) -> Any:
        return self.built.api

    def act_as(self, actor: str | None) -> None:
        self._actor[0] = actor

    def step(self, name: str) -> Start:
        found = [s for s in self.built.starts if s.name == name]
        assert found, f"у модуля нет шага старта {name!r} (есть {[s.name for s in self.built.starts]})"
        return found[0]

    def load(self) -> None:
        """Первая сверка каталога — шаг старта `settings.load`."""
        self.step(LOAD).run()

    def task(self, name: str) -> Task:
        found = [t for t in self.built.tasks if t.name == name]
        assert found, f"у модуля нет долгой задачи {name!r} (есть {[t.name for t in self.built.tasks]})"
        return found[0]

    def watch(self) -> None:
        """Наблюдатель каталога — долгая задача `settings.watch` в своём потоке; ответ — когда задача дошла до
        ожидания остановки (наблюдатель уже поднят)."""
        from tests5.roles._make import LIMIT_S, Stop
        stop = Stop()
        thread = threading.Thread(target=self.task(WATCH).run, args=(stop,), daemon=True)
        _WATCHING.append((stop, thread))
        thread.start()
        assert stop.looked.wait(LIMIT_S), "наблюдатель настроек не дошёл до ожидания остановки"

    def wait_changed(self, key: str, timeout: float = 10.0) -> bool:
        """Дождаться реакции владельца на ключ (`Owners.changed`) — событием, а не паузой."""
        with self.heard:
            return self.heard.wait_for(lambda: key in self.changed, timeout=timeout)

    def wait_refused(self, variant: str, timeout: float = 10.0) -> bool:
        with self.heard:
            return self.heard.wait_for(lambda: any(e.variant == variant for e in self.events.of(REFUSED)),
                                       timeout=timeout)


_WATCHING: list[tuple[threading.Event, threading.Thread]] = []


def stop_watches() -> None:
    """Остановить наблюдатели, поднятые тестом (`SettingsStand.watch`), и дождаться конца их задач: каталог теста
    удаляется следом, и наблюдатель, ещё стоящий над ним, падал бы в своём потоке на пропавшем каталоге."""
    from tests5.roles._make import LIMIT_S
    while _WATCHING:
        stop, thread = _WATCHING.pop()
        stop.set()
        thread.join(LIMIT_S)
        assert not thread.is_alive(), "наблюдатель настроек не остановился"


REFUSED = "evt_service_settings_refused"
CHANGED = "sig_settings_changed"


def owners_fake(*, checks: Mapping[str, Callable[[str], object]] | None = None,
                stand_ref: list[SettingsStand] | None = None) -> Any:
    """Подставной порт `Owners`: проверка ключа — функция `checks[key](text)` (отказ — её `ApiError`),
    нет — `None`; `changed` пишет ключ в журнал стенда и будит ожидающих."""
    owners = fake(settings_needs.Owners)
    table = dict(checks or {})

    def checked(key: str, text: str) -> object | None:
        fn = table.get(key)
        return None if fn is None else fn(text)

    def changed(key: str) -> None:
        if stand_ref:
            st = stand_ref[0]
            with st.heard:
                st.changed.append(key)
                st.heard.notify_all()

    owners.answer_with("checked", checked)
    owners.answer_with("changed", changed)
    return owners


def stand(tmp_path: Path, *, values: Mapping[Setting[Any], object] | None = None,
          extra: Mapping[str, Mapping[str, object]] | None = None, decls: Sequence[Setting[Any]] | None = None,
          checks: Mapping[str, Callable[[str], object]] | None = None, role: str = "server",
          load: bool = True, comment: str = "", fed: Sequence[str] = (), kernel: Kernel | None = None) -> SettingsStand:
    """Модуль `settings` его сборкой над каталогом части `tmp_path/etc`; `values` и `extra` — что лежит
    в файлах до старта; `load` — исполнить первую сверку (шаг `settings.load`); `fed` — ключи, которые на этом
    хосте задаёт сервер AWG (`build(fed=…)`); `kernel` — база прошлого процесса (`restart`)."""
    from awgbot.agent.settings import build as settings_build
    root = tmp_path / "etc"
    (root / "agent").mkdir(parents=True, exist_ok=True)
    if values or extra:
        write(root, values or {}, extra=extra or {}, comment=comment)
    table = tuple(decls if decls is not None else declared())
    files = Files(root)
    files.declare(table)
    kernel = kernel or kernel_db(tmp_path / "agent.db", (module_def("settings"),))
    events = EventLog("settings", kernel=kernel)
    sched = ManualSched("settings", role=role, order=SERVER_ORDER)
    clock = FakeClock()
    actor: list[str | None] = [None]
    ref: list[SettingsStand] = []
    owners = owners_fake(checks=checks, stand_ref=ref)
    base = Base(role=role, kernel=kernel, clock=clock.clock, events=events, conf=files,   # type: ignore[arg-type]
                timer=sched.timer(), actor=lambda: actor[0], strict=True)
    place_: Bind[Any] = bound(owners, "settings.owners")
    planned: list[str] = []

    def changed(keys: Sequence[str]) -> None:
        planned.extend(keys)
        sched.setting_changed(keys)

    built = settings_build.build(base, declared=table, owners=place_, table=files, root=root, changed=changed,
                                 fed=fed)
    assert isinstance(built, Built) and built.name == "settings", "сборка settings отдала не свой Built"
    st = SettingsStand(built, base, kernel, files, root, events, owners, clock, sched, planned=planned,
                       _actor=actor)
    ref.append(st)
    _heard_events(st)
    if load:
        st.load()
    return st


def restart(st: SettingsStand, **kw: Any) -> SettingsStand:
    """Новый процесс над той же базой и теми же файлами."""
    return stand(st.root.parent, kernel=st.kernel, **kw)


def _heard_events(st: SettingsStand) -> None:
    """Выпуск события настроек будит ждущих `wait_refused` (наблюдатель каталога — свой поток)."""
    emit = st.events.emit

    def emitting(*args: Any, **kw: Any) -> Any:
        out = emit(*args, **kw)
        with st.heard:
            st.heard.notify_all()
        return out

    st.events.emit = emitting           # type: ignore[method-assign]


def items(st: SettingsStand, variant: str | None = None) -> list[Mapping[str, object]]:
    """Строки последнего события «значение не принято» (варианта `variant`, если назван)."""
    found = [e for e in st.events.of(REFUSED) if variant is None or e.variant == variant]
    assert found, "события «значение в файле не принято» нет"
    got = found[-1].fields["items"]
    assert isinstance(got, list)
    return got


def owners_of(built: Sequence[Built[Any]]) -> Any:
    """Исполнение порта `Owners` над собранными модулями роли (`settings/serves.py::Owners.of`)."""
    from awgbot.agent.settings import serves as settings_serves
    return settings_serves.Owners.of(tuple(built))


__all__ = ["CHANGED", "COLD", "COUNT", "FLAG", "LABEL", "LOAD", "MODE", "NOTE", "PEER", "RATIO", "REFUSED", "STEP",
           "SettingsStand", "TARGET", "TOYS", "LIST", "WATCH", "declared", "items", "owners_fake", "owners_of",
           "path_of", "restart", "stand", "tree_of", "write"]
