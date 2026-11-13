"""resets.py — месячные сбросы лимитов: прежнее имя над модулем трафика агента
(сброс и слова о нём — у него)."""
from __future__ import annotations

from awgbot.util import timeutil


class ResetsMixin:
    # ── Сбросы ───────────────────────────────────────────────────────────────

    def reset_monthly_traffic(self, ym: str | None = None) -> list | None:
        """1-е число: обнулить месячные счётчики + доп.квоту + трафик-метки, и
        снять причину TRAFFIC со всех пользователей и устройств (разблокировать, если
        не осталось других причин). Причину EXPIRY НЕ трогаем — подписка живёт
        своим циклом. О сбросе — событиями модуля трафика (профилям и друзьям):
        безлимитные позиции не показываем, пустых не выпускаем; ответ — пустой список.

        ym — месяц сброса (задание): отметка last_monthly_reset проверяется в
        той же транзакции, что сброс и запись отметки; месяц уже сброшен (крон
        и догон на старте сошлись) — None, второго сброса и событий нет. Без
        ym — прямой сброс без проверки, отметка — текущий месяц."""
        traffic = self.agent.traffic
        reset = traffic.month_reset_direct if ym is None else traffic.month_reset
        report = reset(ym or timeutil.now().strftime("%Y-%m"))
        if report is None:
            return None
        return []
