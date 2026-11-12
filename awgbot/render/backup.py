"""backup.py — тексты событий резервных копий.

Слова те же, что у прежних функций текста (`domain/notices/backup`): там они
теперь берутся отсюда.
"""
from __future__ import annotations

import html

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template


def _e(s: object) -> str:
    return html.escape(str(s or ""), quote=False)


def missed_text(has_gateways: bool) -> str:
    keys = "ключи линков шлюзов" if has_gateways else "ключи устройств"
    return (f"⚠️ Плановая резервная копия сервера AWG не сделана: ключевая фраза шифрования не задана, а в резервной копии "
            f"{keys}. Задай ключевую фразу в «💾 Бэкапы» → «🔐 Шифрование»")


def refused_text(reason: str) -> str:
    """Копия по расписанию или по событию: интерфейс отверг сам файл — повтор
    того же впустую, человеку — что делать."""
    return (f"⚠️ Резервная копия сервера AWG не отправлена: {_e(reason)} — попробуй вручную в «⚙️ Настройки → 💾 Бэкапы» "
            "или забери из терминала: <code>sudo awg-bot backup</code>")


@template(ev.evt_backup_missed)
def _missed(s: Shown) -> str:
    return missed_text(bool(s.fields["has_gateways"]))


@template(ev.evt_backup_refused)
def _refused(s: Shown) -> str:
    return refused_text(str(s.fields["reason"]))
