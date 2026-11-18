"""words42.py — слова переходного пути вне бота 5.0.0: строки терминала, записи формы 4.2.x (их показывает код 4.2.0
— живое сообщение хода сервера, панель шлюза) и сообщения кодом 4.2.0 (`say42.py`). Только стандартная библиотека:
модуль исполняет окружение 4.2.0 (второй половине до сборки окружения 5.0.0) и он же даёт `words42.json` копии
части установщика (`journal.RUN`), откуда слова берут `rec42.py`, `say42.py`, `back.sh`, `keeper.sh` после того,
как код 5.0.0 с хоста ушёл.

Шаблон — строка `str.format_map` с полями из `FIELDS[ключ]` (подстановка экранируется по месту: HTML Telegram —
у сообщений, как есть — у терминала и записей 4.2.x). Здесь —
закрытый перечень ключей и полей (сторож: каждый ключ есть в `TEXTS`, поля шаблона ⊆ `FIELDS[ключ]`, каждый код
`PreWhy`/`StepWhy`/`MemberWhy` имеет свой ключ; строки терминала однострочные и без точки в конце; записи
`fleet_target.reason` ≤ 300 знаков после подстановки самых длинных образцов, хвост приглашения ≤ 90).
"""
from __future__ import annotations

from typing import Final, Mapping

# ключ → поля шаблона. Группы ключей: `term.*` — строка терминала; `rec.*` — текст записи формы 4.2.x (`reason`
# хода сервера 4.2.0, `error` команды шлюза 4.2.0); `msg.*` — сообщение кодом 4.2.0 (заголовок и строки);
# `pre.<PreWhy>`, `step.<StepWhy>` — причина словами (вставляется в `term.*`, `rec.*`, `msg.*`)
FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    # причины отказа начать
    "pre.version": ("have",), "pre.moving_out": ("peer",), "pre.moving_in": ("peer",), "pre.reserve": ("peer",),
    "pre.joining": (), "pre.rekey": ("gateway",), "pre.fw_trial": (), "pre.awg_move": (),
    "pre.space": ("where", "free", "need"), "pre.unknown_data": ("name",), "pre.not_release": ("tag",),
    "pre.no_phrase": (), "pre.copy": ("os",), "pre.invite": ("left",), "pre.uplink": (), "pre.link_txn": (),
    "pre.server42": ("server",), "pre.server_unknown": (), "pre.reboot": (), "pre.internal": ("os",),
    # шаги после снимка
    "step.snap": ("os",), "step.env": (), "step.move": (), "step.start": (), "step.alive": (), "step.reboot": (),
    "step.agent_dead": (), "step.lease": (), "step.server42": (), "step.command": (), "step.hod": (),
    "step.back": (), "step.internal": ("os",),
    # терминал (сервер и шлюз)
    "term.refused": ("tag", "reason", "from_tag"),
    "term.copy": ("path",),
    "term.invite_told": ("peer",), "term.invite_silent": ("peer",), "term.invite_acceptor": ("peer",),
    "term.snap": ("path", "size"),
    "term.moved": ("profiles", "devices", "gateways", "blocks", "unknown"),
    "term.started": (),
    "term.ssh_gate": (), "term.ssh_gate_kept": (),
    "term.host42": (), "term.host42_kept": ("reason",),
    "term.server_up": (),
    "term.step_failed": ("step", "from_tag"),
    "term.gw_waiting": ("until",),
    "term.erased_new": ("from_tag",),
    "term.back_word": ("word",), "term.back_question": ("gateways", "at", "profiles", "devices"),
    "term.back_none": ("until",), "term.back_gw_none": ("gateway",), "term.back_cancelled": ("word",),
    "term.busy": (),
    "term.back_gw": ("gateway", "state"), "term.back_server": (), "term.back_done": ("from_tag", "report"),
    # записи формы 4.2.x
    "rec.server": ("reason", "invite"),          # `fleet_target.reason` (≤ 300; `invite` — хвост ≤ 90 или пусто)
    "rec.invite_inviter": (), "rec.invite_acceptor": ("peer",),
    "rec.gw_failed": ("reason",),                # `gw_upd.error` / `gwupd_N.error` отказавшего шлюза
    "rec.gw_unreturned": ("from_tag",),          # `gwupd_N.error` шлюза, не подтвердившего возврат
    # сообщения кодом 4.2.0 (`say42.py`)
    "msg.refused": ("tag", "reason", "tail"),    # отказ начать — путь терминала
    "msg.step_failed": ("tag", "reason", "from_tag", "tail"),  # отказ после снимка — путь терминала
    "msg.back_done": ("servers", "stray", "tail"),  # возврат кончился (путь терминала, ручной)
    "msg.gw_lease": ("from_tag",), "msg.gw_server42": ("from_tag",), "msg.gw_failed": ("tag", "reason", "from_tag"),
    "msg.gw_not_started": ("tag",),
}

# ключ → шаблон (здесь — договор ключей и полей; шаблоны заполняет тело)
TEXTS: Final[Mapping[str, str]] = {}

# своё `error` в базе шлюза 4.2.0 — по коду (обратный перевод — `reasons.member_why`)
GW_ERRORS: Final = ("rec.gw_failed",)


def text(key: str, **fields: str) -> str:
    """Строка по ключу. Незнакомый ключ или поле — `KeyError` (ошибка вызывающего)."""
    ...


def dump() -> str:
    """`words42.json`: `{"v": 1, "texts": TEXTS}` одной строкой."""
    ...


__all__ = ["FIELDS", "GW_ERRORS", "TEXTS", "dump", "text"]
