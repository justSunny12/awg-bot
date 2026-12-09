"""store.py — хранилище модуля gw.cfg (ключи `st_gw_cfg`).

- `doc` — последний применённый документ: `{"gen", "hash", "at"}` — поколение, отпечаток и момент документа,
  применённого без отказов (их называет снимок серверу); `"server"` — имя сервера из документа; `"sections"` —
  что с разделами последнего документа (`[[раздел, состояние], …]`); `"bot"` — отпечаток раздела `bot`,
  применённого с токеном, и номер бота при этом (`{"print", "number", "tell"?}`): токена агент не держит, а отпечаток
  стоящего раздела снимку нужен; `tell` — событие о новом боте ждёт итога «принят» (такт); `"owed"` — памятка
  «ответ ждёт долга» (`{"gen", "hash", "link", "failed", "changed"}`, `gw/cfg/owed.py`): итог env + link этого
  документа сложится, когда снят долг перевыставления обвязки;
- `declined` — памятки «оставить своё»: `{раздел: отпечаток серверного значения}`;
- `pending` — присланное значение висящего вопроса: `{раздел: значение}` (секрет: пароль ящика, конфиг аплинка);
- `wait` — что ждёт человека: `{раздел: {"mine", "server", "gen", "hash"}}` — отпечаток стоящего и серверного при
  вопросе и документ, который спросил; у аплинка ещё `"back": "reread"` — откат исполнен, а стоящее не прочиталось:
  отпечаток перечитает такт, до того вопрос правкой руками не снимается;
- `token_note` — «1»: бот сменился, событие о новом боте ещё не показано.

Запись — только в своей транзакции (`tx`): коммит под именем модуля будит такт копии настроек (`gw.keep` читает
памятку «оставить своё»).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.gw.cfg"
MODULE: Final = "gw.cfg"
DOC: Final = "doc"
DECLINED: Final = "declined"
PENDING: Final = "pending"
WAIT: Final = "wait"
TOKEN_NOTE: Final = "token_note"

Rec = dict[str, object]


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        """Прочитал — решил — записал: замок записи с первой строки (вопрос вешает поток канала, снимает — ответ
        человека из другого потока)."""
        return self._kernel.tx(immediate=True, owner=MODULE)

    def _obj(self, key: str) -> Rec:
        with self._kernel.snapshot():
            raw = self._state.get(key) or ""
        try:
            got = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def _put(self, key: str, rec: Mapping[str, object] | None) -> None:
        self._state.put(key, json.dumps(dict(rec), ensure_ascii=False, sort_keys=True) if rec else "",
                        skip_same=True)

    # ── документ ─────────────────────────────────────────────────────────────
    def doc(self) -> Rec:
        return self._obj(DOC)

    def doc_put(self, rec: Mapping[str, object]) -> None:
        self._put(DOC, rec)

    # ── памятки «оставить своё» ──────────────────────────────────────────────
    def declined(self) -> dict[str, str]:
        return {str(k): str(v) for k, v in self._obj(DECLINED).items() if isinstance(v, str) and v}

    def declined_put(self, rec: Mapping[str, str]) -> None:
        self._put(DECLINED, {k: v for k, v in rec.items() if v})

    # ── висящие вопросы ──────────────────────────────────────────────────────
    def pending(self) -> Rec:
        return self._obj(PENDING)

    def pending_put(self, rec: Mapping[str, object]) -> None:
        self._put(PENDING, rec)

    def wait(self) -> dict[str, Rec]:
        return {str(k): dict(v) for k, v in self._obj(WAIT).items() if isinstance(v, dict)}

    def wait_put(self, rec: Mapping[str, Mapping[str, object]]) -> None:
        self._put(WAIT, {k: dict(v) for k, v in rec.items()})

    # ── «бот сменился» ───────────────────────────────────────────────────────
    def token_note(self) -> bool:
        with self._kernel.snapshot():
            return bool(self._state.get(TOKEN_NOTE))

    def token_note_put(self, on: bool) -> None:
        self._state.put(TOKEN_NOTE, "1" if on else "", skip_same=True)


__all__ = ["DECLINED", "DOC", "MODULE", "OWNER", "PENDING", "Store", "TOKEN_NOTE", "WAIT"]
