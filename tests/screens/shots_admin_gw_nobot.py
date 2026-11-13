"""Снимки админа: шлюз без бота — «Без бота» при подключении, «🚫 Убрать бота
шлюза» в «🔧 Сервис», строки карточки слота, диалогов и итогов, которые у шлюза
с ботом отправляют в чат бота шлюза, а у шлюза без бота — к команде на шлюзе.

Шлюз без бота: решение администратора (gateway_bot_off) или шлюз новой формы
канала (возможность id1) со снимком без адаптера. Прежние снимки тех же
экранов у шлюза с ботом — в соседних модулях, без изменений.
"""
from __future__ import annotations

import json

from awgbot.bot.callbacks import GwJoinCB, GwMarkCB, GwSlotCB, SetCB
from awgbot.common.gwchan import id1

from tests.screens.base import Shot
from tests.screens.shots_admin_common_gw import _card, _ch_base, _gw
from tests.screens.shots_admin_gw_channel import _PEER_MISSING
from tests.screens.shots_admin_gw_cards import _keep
from tests.screens.shots_admin_gw_keys import (_cfg, _cfg_ack, _cfg_base, _cfg_mail, _old_uplink,
                                               _real_uplink_keys, _rekey, _stage_ok, _online_listener,
                                               _token_online)
from tests.screens.shots_admin_join import CODE, J1, _done, _joined

# шлюз новой формы умеет и команду набора обновлений: строки «обнови в чате бота шлюза» у него не бывает
CAPS_ID1 = ("cfg1", "confirm1", "token1", "keep1", "upd1", id1.CAP)


def _id1(slot: int = 1):
    """Сессия слота открыта шлюзом новой формы канала."""
    def step(services, mp):
        services.gwlink_session_opened(slot, "3.3.0", 2, list(CAPS_ID1))
    return step


def _bot_off(slot: int = 1):
    """Администратор решил: шлюз слота — без бота."""
    def step(services, mp):
        services.gateway_bot_off(slot)
    return step


def _nb(*steps, n: int = 1, off: bool = True, wait=(), declined=(), failed=None, **cfg):
    """Слот 1 — шлюз новой формы без бота (off — решением администратора);
    документ со всеми разделами новой формы доехал (кроме названных в wait,
    declined и failed), поверх — шаги."""
    return _gw(n, _ch_base, _cfg_base, _cfg_mail, _id1(), _real_uplink_keys, *([_bot_off()] if off else []),
               _cfg(online=False, **cfg), _cfg_ack(applied=("server", "env", "uplink"), wait=wait,
                                                   declined=declined, failed=failed),
               *steps, lan=True)


def _attn(n: int):
    """Шлюз без своего канала прислал в снимке счётчик непрочитанного: поле кладётся в принятый
    снимок как есть (так его хранит сервер после приёма)."""
    def step(services, mp):
        snap = {**services.gwlink_snapshot(1), "attn": n}
        services.db.set_state(services._gwlink_key(services._GWLINK_SNAP_KEY, 1), json.dumps(snap, ensure_ascii=False))
    return step


def _snap_no_adapters(services, mp):
    """Снимок новой формы: адаптеров нет — бота у шлюза нет; на шлюзе нет подсетей соседа."""
    services.gwlink_snapshot_in(1, {"adapters": [], "peer_nets": _PEER_MISSING, "rev": 2}, 2, False)


CARDS = [
    _card(1, _nb(_rekey("asked")), "без бота: ключи линка ждут подтверждения командой на шлюзе, «Бот шлюза: нет»",
          "adm.gw.card.nobot.rekey"),
    _card(1, _nb(wait=("uplink", "mail"), uplink="0" * 16, mail="ab" * 8),
          "без бота: аплинк и почта ждут решения командой на шлюзе", "adm.gw.card.nobot.wait"),
    _card(1, _nb(failed={"env": "юнит обвязки не отработал за 600 с"}, env="0" * 16),
          "без бота: шлюз не применил документ — подробности в журнале шлюза", "adm.gw.card.nobot.refused"),
    _card(1, _nb(declined=("mail",), mail="ab" * 8),
          "без бота: «подробнее» — своя почта решена на шлюзе", "adm.gw.card.nobot.more"),
    _card(1, _nb(_snap_no_adapters, off=False),
          "шлюз новой формы без адаптера в снимке: восстановление — командой на шлюзе", "adm.gw.card.nobot.snap"),
    _card(2, _gw(2, _keep("device"), _id1(2), _bot_off(2)), "без бота: копия настроек ждёт решения командой на шлюзе",
          "adm.gw.card.nobot.keep"),
    _card(1, _nb(_attn(3)), "без бота: на шлюзе ждут прочтения уведомления — строка с командой на шлюзе",
          "adm.gw.card.nobot.attn"),
    Shot("adm.gw.router.nobot", role="admin", press=[GwSlotCB(action="router", slot=1)],
         data=_gw(1, _bot_off(), lan=True), title="без бота: адрес шлюза для рецепта роутера — на самом шлюзе"),
]


# ── «🔑 Ключи линка» и финал переезда у шлюза без бота ─────────────────────

def _old_uplink_off(services, mp):
    who = _old_uplink(False)(services, mp)
    _id1()(services, mp)                                 # «без бота» бывает только у шлюза новой формы
    services.gateway_bot_off(1)
    return who


KEYS = [
    Shot("adm.lk.ask.nobot", role="admin", press=[SetCB(sec="lk", act="do", key="ask", val="1")], data=_nb(),
         title="без бота: смена ключей — подтвердить командой на шлюзе"),
    Shot("adm.lk.yes.nobot", role="admin", press=[SetCB(sec="lk", act="do", key="yes", val="1")],
         data=_nb(_stage_ok, _online_listener), title="без бота: ключи ушли — подтвердить командой на шлюзе"),
    Shot("adm.lk.yes.nobot.offline", role="admin", press=[SetCB(sec="lk", act="do", key="yes", val="1")],
         data=_nb(_stage_ok), title="без бота, шлюз не на связи: ключи ждут подключения"),
    Shot("adm.set.mig.finish.old_uplink.off", role="admin", press=[SetCB(sec="mig", act="do", key="finish")],
         data=_old_uplink_off, title="завершить переезд? шлюз без бота на прежнем аплинке — команда на шлюзе"),
]


# ── «🔧 Сервис» → «🤖 Токен бота» → «🚫 Убрать бота шлюза» ─────────────────

_ASK = SetCB(sec="gtk", act="do", key="ask", val="1")
_OFF_ASK = SetCB(sec="gtk", act="do", key="off_ask", val="1")
_OFF = SetCB(sec="gtk", act="do", key="off", val="1")


def _with_bot(*steps):
    """Слот 1 — шлюз новой формы с ботом."""
    return _gw(1, _id1(), *steps)


TOKEN_OFF = [
    Shot("adm.gtk.ask.id1", role="admin", press=[_ASK], data=_with_bot(),
         title="шлюз новой формы — приглашение к токену и «🚫 Убрать бота шлюза»"),
    Shot("adm.gtk.ask.id1.off", role="admin", press=[_ASK], data=_with_bot(_bot_off()),
         title="бот уже убран — приглашение к токену без «🚫 Убрать бота шлюза»"),
    Shot("adm.gtk.off_ask", role="admin", press=[_ASK, _OFF_ASK], data=_with_bot(),
         title="«🚫 Убрать бота шлюза» — подтверждение, «Отмена» первой"),
    Shot("adm.gtk.off_ask.cancel", role="admin", press=[_ASK, _OFF_ASK, SetCB(sec="svc")], data=_with_bot(),
         title="«⬅️ Отмена» диалога — «🔧 Сервис», бот на месте"),
    Shot("adm.gtk.off", role="admin", press=[_ASK, _OFF_ASK, _OFF], data=_with_bot(_token_online),
         title="«🚫 Убрать», шлюз на связи — «🔧 Сервис» с итогом первой строкой"),
    Shot("adm.gtk.off.offline", role="admin", press=[_ASK, _OFF_ASK, _OFF], data=_with_bot(),
         title="«🚫 Убрать», шлюза нет на связи — уберётся при подключении"),
    Shot("adm.gtk.off.prior", role="admin", press=[_OFF_ASK],
         data=_gw(1, lambda s, m: s.gwlink_session_opened(1, "3.3.0", 2, ["cfg1", "confirm1", "token1"])),
         title="шлюз прежней формы — кнопка устарела, всплывашка"),
]


# ── «🛰 Подключить шлюз» без бота ───────────────────────────────────────────

NEW = GwMarkCB(action="new_yes", slot=0)
NO_BOT = GwMarkCB(action="no_bot", slot=0)


def _nobot_join(*steps, title: str, sid: str):
    return Shot(sid, role="admin", steps=[("press", NEW), ("press", NO_BOT), *steps], data=_gw(1), title=title)


JOIN = [
    _nobot_join(title="«Без бота» под приглашением к токену — команда подключения сразу", sid="adm.join.nobot"),
    _nobot_join(("call", _joined(2, "203.0.113.50"), "подключился"), ("press", GwJoinCB(action="code", slot=2, jid=J1)),
                ("text", CODE), title="без бота: код верный — бота шлюза не обещаем", sid="adm.join.nobot.code.ok"),
    _nobot_join(("call", _joined(2, "203.0.113.50"), "подключился"), ("press", GwJoinCB(action="code", slot=2, jid=J1)),
                ("text", CODE), ("call", _done(2), "агент установлен"),
                title="без бота: шлюз подключён — без ссылки на бота, вопросы шлюза командой", sid="adm.join.nobot.done"),
]

SHOTS = [*CARDS, *KEYS, *TOKEN_OFF, *JOIN]
