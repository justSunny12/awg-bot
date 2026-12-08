"""build.py — сборка модуля backups (сервер; как его собирает роль — `roles/server.py`).

Исполнение порта нижнего: `slots.Rider` семейства `restore` — `serves.Rider`.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`:
  `export`, `restore`);
- `identity` — `admin` (привязки Telegram администратора: при снятии — в метку копии «чей это сервер», при
  осмотре — здешние для сверки «своя ли копия» из чата); `mail` — `box`, `send`;
  `telegram` — `ui_export`, `ui_put`; `slots` — `list`, `get`, `link`, `bot`, `keep_block`,
  `channel`, `channel_ports`, `joins`, `rekey_state`; `peers` — `ifaces`; `updates` — `installed`, `install`;
- `configs` — `server_host` (отпечаток адреса сервера); без умолчания, как и `words`: забытый в сборке, он молча
  оставил бы отпечатки без адреса;
- `words` — поставщик слов письма с копией (`_words.Words.copy_letter`, модуль слов писем `render/mail.py`);
  без него письмо с копией не пробуется (канал «почта» отвечает `mail_failed`, копия ждёт чата);
- `data` — каталог данных агента (маркеры итога восстановления, файл следов интерфейса восстановленной
  копии `restore-ui.json`); не назван — каталог файла базы ядра (`Kernel.path`);
- `copies` — каталог копий; не назван — `backups/` в каталоге данных;
- `conf_root` — каталог частей (`/etc/awg-bot`): файлы настроек агента и файл секретов агента едут в копию
  под их именами в нём (`agent/<файл>`); без умолчания: сборка сервера называет его всегда, `None` — копия
  без них;
- `routing` — `provision` (обвязка доступа через шлюзы после восстановления на новый сервер; `None` — не
  разворачивается);
- `monotonic` — монотонные часы ограничителей копии через канал шлюза; тестам — свои.
Исполнение порта нижнего (`serves.Rider`) строится над `Built.api` этой сборки.

Из `base`: ядро (снимок базы `Kernel.copy_to`, состояние `st_backups`), часы, настройки `model.SETTINGS`
(пояс показа — `base.conf.tz()`), выпуск событий `events.EMITS`, просьбы планировщику, актор вызова (из
чата или с терминала — у осмотра копии).

Модуль объявляет ядру: такты `backups.monthly`, `backups.catchup`, `backups.event`, `backups.restore_wait`,
`backups.sweep`, `backups.restore_provision` (`jobs.py`); шаг старта `backups.restore_done` (`starts.py`); действия «после доставки»
`backups.delivered`, `backups.refused`, `backups.missed_told` (`events.ACKS`); проверку владельца ключа
`app.scheduler.backup_channel` («почта» — только при настроенном ящике: `failed{why: no_mailbox}`).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Final, Sequence

from awgbot.agent.backups._ctx import Ctx, Paths
from awgbot.agent.backups._host import Host
from awgbot.agent.backups._words import Words
from awgbot.agent.backups.api import Api
from awgbot.agent.backups.events import DELIVERED, MISSED_TOLD, ONCE, REFUSED
from awgbot.agent.backups.jobs import jobs
from awgbot.agent.backups.model import CHANNEL
from awgbot.agent.backups.ops import Backups
from awgbot.agent.backups.starts import Steps, provision
from awgbot.agent.backups.store import MODULE, Store
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.events import Ack, Row
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import NO_MAILBOX
from awgbot.agent.peers import api as peers_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.proto.errors import ApiError

NAME: Final = MODULE
COPIES: Final = "backups"


def _channel_check(mail: mail_api.Api) -> Callable[[str], object]:
    """Канал копий: значение — из перечня объявления (его сверяет `settings`), «почта» — только при
    настроенном ящике: письму некуда уйти, а человек думал бы, что копии идут на почту."""
    def check(word: str) -> object:
        got = str(word).strip().lower()
        if got == "email" and mail.box() is None:
            raise ApiError("failed", {"why": NO_MAILBOX})
        return got
    return check


def build(base: Base, *, host: Host, identity: identity_api.Api,
          mail: mail_api.Api, telegram: telegram_api.Api, slots: slots_api.Api, peers: peers_api.Ifaces,
          updates: updates_api.Api, configs: configs_api.Api, words: Words,
          conf_root: str | Path | None, data: str | Path | None = None, copies: str | Path | None = None,
          monotonic: Callable[[], float] = time.monotonic, routing: routing_api.Api | None = None,
          schema: Sequence[str] = ()) -> Built[Api]:
    data_dir = Path(data) if data is not None else Path(base.kernel.path).parent
    paths = Paths(data=data_dir, copies=Path(copies) if copies is not None else data_dir / COPIES,
                  conf=Path(conf_root) if conf_root is not None else None)
    ctx = Ctx(store=Store(base.kernel, strict=base.strict), kernel=base.kernel, clock=base.clock, conf=base.conf,
              events=base.events, timer=base.timer, host=host, identity=identity, mail=mail,
              telegram=telegram, slots=slots, peers=peers, updates=updates,
              configs=configs, words=words, paths=paths, monotonic=monotonic, actor=base.actor,
              routing=routing, schema=tuple(schema))
    ops = Backups(ctx)

    def acked(row: Row) -> None:
        ops._acked(row, refused=False)

    def refused(row: Row) -> None:
        ops._acked(row, refused=True)

    return Built[Api](NAME, Api, ops,
                      jobs=jobs(base.conf, monthly=ops._monthly, catchup=ops._catchup, event=ops._event,
                                wait=ops._wait, sweep=ops._sweep, provision=lambda: provision(ctx)),
                      starts=Steps(ctx).starts(),
                      acks={DELIVERED: Ack(acked), REFUSED: Ack(refused), MISSED_TOLD: Ack(ops._missed_told)},
                      once=ONCE, setting_checks={CHANNEL.key: _channel_check(mail)})


__all__ = ["NAME", "build"]
