"""
rsvbusy.py — сторож для скриптов поставки: занят ли сервер резервом так, что
обновление, восстановление или откат сейчас невозможны. Код 0 — свободен; 3 — занят,
причина в stdout (одной строкой; при ожидании — теми же словами, что отказ
«⬆️ Обновить» в боте, journal/tail OWN_TAIL_REFUSED / C9_WAIT_REFUSED, с хвостом
«; <обновить|восстановить|откатить> немедленно — AWG_RESERVE_IGNORE_WAIT=1 перед командой
(<что при этом теряется>)»). Читает только базу бота — ни сети, ни Telegram.

    awg-bot update / restore / rollback зовут его до остановки сервиса
    (bot_tool tools.rsvbusy <обновление|восстановление|откат> [--kind]):
    аргумент — действие словами отказа («обновление станет возможным…», «обновить немедленно»).
    С --kind перед причиной отдельной строкой идёт её вид — away (отъезд), guest (гость),
    wait (ожидание): по нему `awg-bot rollback --force` говорит, что сломает откат занятого сервера.

Занят: мои пользователи у резерва или едут (leaving / away / returning) — код и
данные уедут из-под гостя при возврате; у меня пользователи и бот резерва (taking /
serving / releasing) — код в /opt меняется под работающим ботом основы; ждём
правки бота на резерве после «вернуть без резерва» или мой хвост не перенесён —
выпуск без этого пути их бы не принял (как отказ бота, journal/tail). Причина
одна, в этом порядке: отъезд, гость, ожидание.

Базы нет или таблицы пары нет (старая база) — свободен. База прежней схемы (новый
код до первого старта службы — шаги схемы исполняет только он) — те же ключи
читаются из прежней общей таблицы: ответ тот же, что дал бы прежний код. База
есть, а проверка хвоста упала не от старой схемы (замок, сбой диска) — занят («состояние
резерва не прочитано … — повтори через минуту»): пустить обновление поверх
непрочитанного хвоста нельзя. AWG_RESERVE_IGNORE_WAIT=1 в окружении снимает
только ожидание (хвост, правки после «вернуть без резерва», непрочитанное
состояние) — строкой в stderr «резерв: ожидание снято по AWG_RESERVE_IGNORE_WAIT=1 — …»
с тем, что при этом теряется (свой хвост — «изменения могут быть потеряны», иначе — «изменения с
резерва могут быть потеряны»); отъезд и гостя не снимает. Базу не открыть вовсе —
свободен, строкой в stderr «резерв: база не прочитана (…) — проверку резерва пропускаю».
stderr при кодах 0 и 3 reserve_busy_guard (install/lib/update.sh) показывает человеку.

Пара сопряжена, а состояние второй стороны агент после старта или потери связи ещё не
получил (`rsv_peer_state.st_stale` — тот же признак, что у правила роли): своя база может
не знать, что пользователи уже у второго сервера (разрез сети — резерв забрал их, пока
связи не было; свой «отъезд» агент узнаёт из первого `st`). Сторож ждёт этот `st` не
дольше PEER_WAIT_S, читая базу агента раз в секунду; получен — решает по своей базе и по
нему: вторая сторона несёт моих пользователей (её `st` после моего перехода домой говорит
`serving` — то же правило, что у агента для отъезда мимо меня) — занят, как в отъезде. Не
получен за срок — строкой в stderr «состояние второго сервера не получено за 20 с —
проверяю по своим данным» и дальше по своей базе (reserve_busy_guard кладёт строку и в
системный журнал). `--no-wait` (`awg-bot rollback --force`) — не ждать. Без пары — не ждёт.
"""
from __future__ import annotations

import json
import os
import sys
import time
import types


PEER_WAIT_S = 20                  # сколько ждать первого `st` второй стороны
PEER_POLL_S = 1.0                 # как часто перечитывать базу агента, пока ждём
PEER_WAIT_WORDS = "состояние второго сервера не получено за {s} с — проверяю по своим данным"
_sleep = time.sleep               # часы ожидания — подменяются в тестах
_now = time.monotonic

ACTS ={"обновление": "обновить", "восстановление": "восстановить", "откат": "откатить"}
# Состояние пары — словами экрана «🛟 Резерв» (bot/texts/reserve/section/card.py: «переезжают на»,
# «на «…»», «возвращаются с», «здесь — принимаю», «здесь», «здесь — возвращаю»), а не внутренним
# именем: человеку в терминале «(leaving)» ничего не говорит
AWAY_WORDS = {
    "leaving": "пользователи этого сервера сейчас переезжают на резерв «{name}» — сначала их возврат",
    "away": "пользователи этого сервера сейчас у резерва «{name}» — сначала их возврат",
    "returning": "пользователи этого сервера сейчас возвращаются с резерва «{name}» — дождись конца возврата",
}
GUEST_WORDS = {
    "taking": "сюда сейчас переезжают пользователи и бот «{name}» — сначала их возврат к нему",
    "serving": "здесь сейчас пользователи и бот «{name}» — сначала их возврат к нему",
    "releasing": "пользователи и бот «{name}» сейчас возвращаются отсюда к нему — дождись конца возврата",
}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    what = (args[0] if args else "").strip() or "обновление"
    verb = ACTS.get(what, "продолжить")
    with_kind = "--kind" in args[1:]
    no_wait = "--no-wait" in args[1:]

    def busy(kind: str, why: str) -> int:
        if with_kind:
            print(kind)
        print(why)
        return 3
    try:
        from awgbot.common import config
        path = config.DATA_DIR / "bot.db"
        # Базы нет — свободен, и файла не создаём: слой базы завёл бы пустой файл ещё до
        # снимка данных, и обновление уже не отличило бы «базы нет» от базы прежнего кода
        if not path.is_file():
            return 0
        from awgbot.infra.db import Database
        db = Database(str(path))
    except Exception as e:                                # noqa: BLE001 — базы нет: не занят
        print(f"резерв: база не прочитана ({e}) — проверку резерва пропускаю", file=sys.stderr)
        return 0
    try:
        try:
            paired = db.reserve_peer() is not None
        except Exception:                                 # noqa: BLE001 — таблицы нет (старая база)
            return 0
        if not paired:
            return 0
        # База прежней схемы — окно между подменой кода и первым стартом службы
        # (шаг схемы сорвался, и человек откатывает или обновляет заново): таблиц
        # владельцев ещё нет, и их «пусто» значило бы «свободен» при живом
        # переезде. Те же ключи — из прежней общей таблицы, только чтение.
        src = db
        if db.state_former():
            src = types.SimpleNamespace(get_state=db.get_state_former, jrn_tail_rows=db.jrn_tail_rows)

        def st(key: str) -> dict:
            raw = src.get_state(key) or ""
            try:
                data = json.loads(raw) if raw.startswith("{") else {}
            except ValueError:
                data = {}
            return data if isinstance(data, dict) else {}
        if not no_wait and not _peer_wait(lambda: st("rsv_peer_state")):
            print(PEER_WAIT_WORDS.format(s=PEER_WAIT_S), file=sys.stderr)
        out_rec, peer = st("rsv_out"), st("rsv_peer_state")
        out, inn = str(out_rec.get("state") or ""), str(st("rsv_in").get("state") or "")
        peer_hosts = out not in AWAY_WORDS and _peer_hosts_mine(out_rec, peer)
        # порядок и правила — как у бота (reserve_refuse_update_if_waiting): свой хвост, потом С9
        waiting, lose = "", ""
        peer = db.reserve_peer() or {}
        name = str(peer.get("name") or "резерв")
        try:
            from awgbot.domain.services.reserve.journal.tail import (C9_WAIT_REFUSED, OWN_TAIL_REFUSED, c9_wait_raw,
                                                                     own_tail_blocks_raw)
            from awgbot.util.rsvjrn import schema_too_old
            if own_tail_blocks_raw(src):                   # те же слова, что у отказа «⬆️ Обновить» в боте
                waiting = OWN_TAIL_REFUSED.format(name=name, what=what)
                lose = "изменения могут быть потеряны"
            elif c9_wait_raw(src):
                waiting = C9_WAIT_REFUSED.format(name=name, what=what)
                lose = "изменения с резерва могут быть потеряны"
        except Exception as e:                            # noqa: BLE001
            if not schema_too_old(e):                     # старая база — не ждём; ошибка базы — не пускать
                waiting = f"состояние резерва не прочитано ({e}) — повтори через минуту"
                lose = "изменения с резерва могут быть потеряны"
        if waiting and os.environ.get("AWG_RESERVE_IGNORE_WAIT") == "1":
            print(f"резерв: ожидание снято по AWG_RESERVE_IGNORE_WAIT=1 — {lose}", file=sys.stderr)
            waiting = ""
    finally:
        try:
            db.close()
        except Exception:                                 # noqa: BLE001
            pass
    if out in AWAY_WORDS:
        return busy("away", AWAY_WORDS[out].format(name=name))
    if inn in GUEST_WORDS:                                 # state.HOSTING (импорт домена — только под try выше)
        return busy("guest", GUEST_WORDS[inn].format(name=name))
    if peer_hosts:                                         # отъезд мимо меня: своя база ещё «дома»
        return busy("away", AWAY_WORDS["away"].format(name=name))
    if waiting:
        return busy("wait", f"{waiting}; {verb} немедленно — AWG_RESERVE_IGNORE_WAIT=1 перед командой ({lose})")
    return 0


def _peer_wait(read_peer) -> bool:
    """Ждать `st` второй стороны, если агент его после старта или потери связи ещё не получил:
    True — получен (или ждать нечего), False — не получен за PEER_WAIT_S."""
    end = _now() + PEER_WAIT_S
    while read_peer().get("st_stale"):
        if _now() >= end:
            return False
        _sleep(PEER_POLL_S)
    return True


def _peer_hosts_mine(out: dict, peer: dict) -> bool:
    """Вторая сторона несёт моих пользователей, а своя база ещё «дома» (переезд мимо меня): её `st`,
    полученный после потери связи, говорит `serving` и принят строго после моего перехода домой;
    пока после «вернуть без резерва» ждётся слияние — нет. То же правило, что у агента
    (journal/epoch `_peer_serving_after_home`)."""
    if out.get("await_merge") or peer.get("st_stale") or str(peer.get("inn") or "") != "serving":
        return False
    try:
        if peer.get("at_ts") is not None and out.get("at_ts") is not None:
            return float(peer["at_ts"]) > float(out["at_ts"])
    except (TypeError, ValueError):
        return False
    return str(peer.get("at") or "") > str(out.get("since") or "")


if __name__ == "__main__":
    sys.exit(main())
