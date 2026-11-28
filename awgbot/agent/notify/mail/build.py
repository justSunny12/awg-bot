"""build.py — сборка модуля notify.mail.

    egress: Bind[mail_needs.Egress] = Bind("notify.mail.egress")
    mail = mail_build.build(base, net=mail_net.Smtp(), egress=egress, words=render_mail, copies=paths.backups)
    …
    mailer.put(mail_serves.Mailer(mail.api, egress, render_mail))   # порт `notify.eventq.Mailer`
    egress.put(mail_serves.Always())                                 # сервер; шлюз — gw/mon/serves.py::Egress

Аргументы (договор сборки сверх общего вида):
- `net` — сеть модуля (`_net.Smtp()`; тестам — подставная по протоколу `_net.Net`);
- `egress` — место своего порта: его берёт почтальон очереди (`serves.Mailer`), модуль сам — нет;
- `words` — поставщик слов писем модуля (`_words.Words`: пробное письмо, тема и тело письма по
  событию) — модуль слов `render/mail.py`; тот же объект получает почтальон;
- `copies` — каталог резервных копий: вложения `send` — только его файлы; не назван — вложений нет
  (`failed{why: no_file}`).

Проверка владельца ключа `notifications.email_fallback` (`Built.setting_checks`): без ящика аварии
на e-mail не включаются — `failed{why: no_mailbox}`. Замечание при запуске (`Built.remarks`):
`mail_resume_broken` (данные `check`, `said`) — выход из приостановки письмом включён, а вход в ящик
не прошёл; это и есть автопроверка ящика на старте (итог запоминается). Тактов и шагов старта нет;
событий модуль не выпускает.
"""
from __future__ import annotations

from pathlib import Path
from typing import Final

from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark
from awgbot.agent.notify.mail._net import Net
from awgbot.agent.notify.mail._words import Words
from awgbot.agent.notify.mail.api import Api
from awgbot.agent.notify.mail.needs import Egress
from awgbot.agent.notify.mail.model import FALLBACK
from awgbot.agent.notify.mail.ops import Mail
from awgbot.agent.notify.mail.store import Store

NAME = "notify.mail"
RESUME_BROKEN: Final = "mail_resume_broken"
# место строки в перечне замечаний при запуске: числа раздаются одной таблицей по порядку замечаний
# выпуска 4.2 (у сервера и у шлюза свой) — здесь до неё стоит порядок «в конце»
RESUME_BROKEN_RANK: Final = 1000


def build(base: Base, *, net: Net, egress: Bind[Egress], words: Words, copies: str | Path | None = None) -> Built[Api]:
    ops = Mail(store=Store(base.kernel, strict=base.strict), conf=base.conf, clock=base.clock, net=net, words=words,
               copies=Path(copies) if copies is not None else None)

    def remarks() -> tuple[Remark, ...]:
        if not ops.resume_where().enabled:
            return ()
        got = ops.check()
        if got.ok:
            return ()
        return (Remark(RESUME_BROKEN, RESUME_BROKEN_RANK, {"check": got.why, "said": got.said}),)

    return Built[Api](NAME, Api, ops, remarks=remarks, setting_checks={FALLBACK.key: ops._fallback_check})


__all__ = ["NAME", "RESUME_BROKEN", "RESUME_BROKEN_RANK", "build"]
