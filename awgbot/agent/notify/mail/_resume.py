"""_resume.py — такт писем с кодом выхода из приостановки.

Пользователь, у которого Telegram доступен только через этот VPN, приостановил
подписку и остался без связи: он присылает код выхода темой письма на ящик
установки. Такт читает непрочитанные письма, тема каждого — код, код — модулю
подписок. Отправителю письма не верим (его подделать легко): секрет — только
код, одноразовый и живой, пока идёт приостановка.

Ящик читается, только когда есть кому прислать код: TLS, вход и обход папок
раз в минуту ради пустого ящика — лишняя нагрузка и лишний след в сети.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.notify.mail.api import Resumer
from awgbot.agent.notify.mail.model import Draft, ResumeReport

if TYPE_CHECKING:
    from awgbot.agent.notify.mail.ops import Transport

NOTHING = ResumeReport(read=0, resumed=0)


def tick(box: Draft | None, enabled: bool, resumer: Resumer | None,
         transport: "Transport") -> tuple[ResumeReport, str | None]:
    """Один проход по ящику: (итог, почему ящик не прочитан — `None`, если прочитан
    или читать было незачем). Письмо, чей код не принят (или модуль подписок на
    нём упал), — прочитано и без ответа; ответ на принятый код шлёт транспорт."""
    if box is None or not enabled or resumer is None or not resumer.code_live():
        return NOTHING, None
    seen = [0, 0]

    def on_code(code: str) -> bool:
        seen[0] += 1
        resumed = resumer.resume_by_code(code) is not None
        seen[1] += int(resumed)
        return resumed

    why = transport.poll(box, on_code)
    return ResumeReport(read=seen[0], resumed=seen[1]), why
