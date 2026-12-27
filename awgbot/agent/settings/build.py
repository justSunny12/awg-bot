"""build.py — сборка модуля settings (как его собирают роли — `roles/server.py`, `roles/gateway.py`).

Место порта `Owners` привязывается последней строкой функции роли: `settings_serves.Owners.of(built)` над всеми
собранными модулями.

Аргументы (договор сборки сверх общего вида):
- `declared` — таблица объявлений роли (`model.collect`: `SETTINGS` модулей и `KERNEL_SETTINGS`);
- `owners` — место порта `Owners`: берётся не раньше шагов старта (конструктор его не трогает);
- `table` — настройки процесса ядра (`kernel.conf.Files`): тот же объект, что `base.conf` модулей,
  с объявлениями роли (`Files.declare`). Модуль подписывается на его запись (`on_put`: сигнал
  `sig_settings_changed` и повод `changed` на каждую запись — `settings.set`, `fed_put`,
  своя запись владельца) и называет ему пояс показа (`zone_by` → `settings.zone`). Вход процесса на
  `on_put` сам планировщик не подписывает — о любом изменении ему говорит этот модуль;
- `root` — каталог частей (`/etc/awg-bot`): его каталоги с файлами раскладки наблюдает долгая задача
  `settings.watch`; не назван — наблюдателя нет (правка руками — при перезапуске);
- `changed` — кому сказать о принятых изменившихся ключах (`Sched.setting_changed`: пересчёт
  расписаний `rethink`, «разбудить такт» владельцев); не назван — никому;
- `fed` — ключи, которые на этом хосте задаёт сервер AWG (у шлюза — настройки наблюдения документа,
  `wire.gwchan.doc.WATCH_KEYS`): их пишет только `fed_put`, операция `set` отказывает; ключ, не объявленный
  ролью, — отказ сборки.

Шаг старта `settings.load` (первая сверка, событие `evt_service_settings_refused` варианта `start`);
долгая задача `settings.watch` (наблюдатель до остановки процесса; сверка после правки — вариант
`edit`). Тактов нет. Шаг слияния восстанавливаемой копии — файлы настроек по `Setting.restore` (`_merge.py`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Sequence

from awgbot.agent.kernel.conf import place
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built
from awgbot.agent.settings import _merge
from awgbot.agent.settings._files import Files
from awgbot.agent.settings._sweep import Sweeper
from awgbot.agent.settings.api import Api
from awgbot.agent.settings.needs import Owners
from awgbot.agent.settings.model import Setting
from awgbot.agent.settings.ops import Settings
from awgbot.agent.settings.starts import Steps
from awgbot.agent.settings.store import Store

NAME = "settings"


def build(base: Base, *, declared: Sequence[Setting[object]], owners: Bind[Owners], table: Files,
          root: str | Path | None = None,
          changed: Callable[[tuple[str, ...]], None] | None = None, fed: Iterable[str] = ()) -> Built[Api]:
    decls = {d.key: d for d in declared}
    fed_keys = frozenset(fed)
    unknown = sorted(k for k in fed_keys if k not in decls)
    if unknown:
        raise AssemblyError(f"настройки от сервера AWG не объявлены ролью: {', '.join(unknown)}")
    sweeper = Sweeper(decls, table, owners.get, Store(base.kernel, strict=base.strict))
    dirs = sorted({(Path(root) / place(d)[0]).parent for d in declared}) if root is not None else []
    steps = Steps(events=base.events, decls=decls, sweeper=sweeper, owners=owners.get, dirs=dirs,
                  busy=table.self_writing.is_set, changed=changed)
    ops = Settings(conf=base.conf, decls=decls, files=table, sweeper=sweeper, owners=owners.get, clock=base.clock,
                   swept=steps.took, fed=fed_keys)
    table.on_put(steps.heard)
    table.zone_by(lambda: ops.zone().name)
    return Built[Api](NAME, Api, ops, starts=steps.starts(), tasks=steps.tasks(),
                      merge={"main": lambda m: _merge.step(decls, table, m)})


__all__ = ["NAME", "build"]
