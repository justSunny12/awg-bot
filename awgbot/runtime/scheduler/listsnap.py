"""listsnap.py — прежнее место такта снимков списков и кнопки «Скрыть»: задание живёт
у бота (awgbot/bot/jobs.py). Планировщики основного бота, шлюза и гостя ставят его
отсюда; пакет бота берётся только в момент постановки — планировщик шлюза без бота
его не тянет. Числа такта — те же, что у задания (сверяет тест хранилища бота)."""
from __future__ import annotations

LISTSNAP_JITTER = 300          # до 5 минут после 00:01
STARTUP_DELAY = (30, 120)      # догон на старте, секунд


def add_listsnap_nightly(scheduler, services, bot) -> None:
    """Такт после полуночи по поясу показа и разовый догон на старте (bot/jobs)."""
    from awgbot.bot import jobs
    jobs.add_listsnap_nightly(scheduler, services, bot)


__all__ = ["LISTSNAP_JITTER", "STARTUP_DELAY", "add_listsnap_nightly"]
