"""
rsvafter.py — предупреждение для скриптов поставки: что перестанет работать в
паре серверов, когда этот сервер сменит выпуск. Пара после обновления или
отката остаётся сопряжённой, но направления резерва требуют выпуск
принимающего не младше и одну линию совместимости — см.
awgbot/domain/services/reserve/compat_after.py (то же правило и те же слова,
что строка диалога «⬆️ Обновить» в боте).

    awg-bot update / rollback зовут его до остановки сервиса:
    bot_tool tools.rsvafter <версия после действия> <линия совместимости после действия>
    (версия и COMPAT_FLOOR кода, который встанет: из архива либо из снимка прежней версии).

    Вторая половина обновления, когда первую исполняла версия без этого
    предупреждения, зовёт его уже новым кодом, до первого старта службы:
    bot_tool tools.rsvafter <новая версия> <её линия> <прежняя версия> <её линия>
    — «откуда» тогда не установленный код (он уже новый), а прежний.

Есть что сказать — одна строка в stdout; нечего (пары нет, второй сервер ещё не
назвал выпуск, действие ничего не меняет) — пусто. Код всегда 0: инструмент
предупреждает, а не решает. Читает только базу бота — ни сети, ни Telegram;
базы или таблицы пары нет, аргументы не версии — молча пусто. База прежней
схемы (новый код до первого старта службы — шаги схемы исполняет только он):
сторона второго сервера — из прежней общей таблицы, только чтение (как у
tools/rsvbusy.py): ответ по существу, а не молчание.
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    version, floor, here, here_floor = (args + ["", "", "", ""])[:4]
    try:
        from awgbot.common import config
        path = config.DATA_DIR / "bot.db"
        if not path.is_file():                            # базы нет: пары нет, и файла не создаём (как rsvbusy)
            return 0
        from awgbot.infra.db import Database
        db = Database(str(path))
    except Exception:                                     # noqa: BLE001 — базы нет: пары нет
        return 0
    try:
        try:
            row = db.reserve_peer()
            # база прежней схемы (окно между подменой кода и первым стартом службы):
            # таблиц владельцев ещё нет, сторона второго сервера — в прежней общей
            get = db.get_state_former if db.state_former() else db.get_state
            raw = get("rsv_peer_state") or ""
        except Exception:                                 # noqa: BLE001 — таблицы нет (старая база)
            return 0
        if row is None:
            return 0
        try:
            peer = json.loads(raw) if raw.startswith("{") else {}
        except ValueError:
            peer = {}
        if not isinstance(peer, dict):
            peer = {}
        from awgbot.domain.services.reserve import compat_after
        side = {**peer, "name": str(row.get("name") or peer.get("name") or "")}
        if here:                                          # вторая половина: откуда — прежняя версия, не установленная
            shift = compat_after.after_action(side, version, floor, here_version=here, here_floor=here_floor)
        else:
            shift = compat_after.after_action(side, version, floor, here_version=str(config.INSTALLED_VERSION))
        if shift:
            print(compat_after.text(shift))
    except Exception:                                     # noqa: BLE001 — предупреждение не повод ронять действие
        return 0
    finally:
        try:
            db.close()
        except Exception:                                 # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
