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

Есть что сказать — одна строка в stdout; нечего (пары нет, второй сервер ещё не
назвал выпуск, действие ничего не меняет) — пусто. Код всегда 0: инструмент
предупреждает, а не решает. Читает только базу бота — ни сети, ни Telegram;
базы или таблицы пары нет, база прежней схемы (новый код до первого старта
службы), аргументы не версии — молча пусто.
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    version, floor = (args + ["", ""])[:2]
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
            # база прежней схемы (новый код до первого старта службы): выпуск второго
            # сервера не прочитать — предупреждение справочное, молчим, а не гадаем
            if db.state_former():
                return 0
            row = db.reserve_peer()
            raw = db.get_state("rsv_peer_state") or ""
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
        shift = compat_after.after_action({**peer, "name": str(row.get("name") or peer.get("name") or "")},
                                          version, floor, here_version=str(config.INSTALLED_VERSION))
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
