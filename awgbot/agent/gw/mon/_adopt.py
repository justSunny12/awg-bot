"""_adopt.py — отметки серий, оставленные выпуском 4.2.0, приводятся один раз, на первом такте монитора.

В 4.2.0 проверка «выход наружу» стояла и в перечне неисправностей обвязки: шлюз, у которого не
выходил наружу один канал, взводил тревогу обвязки той же причиной. Теперь у выхода наружу своя
серия, и обвязка его не называет. Шлюз, обновлённый с тревогой обвязки, взведённой только выходом
наружу, на первом хорошем такте сказал бы, что обвязка снова в порядке, — о том, что и не ломалось
(про выход наружу скажет его серия).

Какие проверки не прошли, видно по снимку последнего такта (`gw_status`: его пишут и 4.2.0, и
нынешний монитор, перечень проверок — с именем, вердиктом и группой). Единственная непрошедшая
проверка — выход наружу: отметка обвязки снимается молча, серия выхода наружу получает «взведено»
(тревога уже сказана словами обвязки, второй раз не говорить). Есть другая непрошедшая проверка —
тревога настоящая, отметка остаётся, отбой будет правдой. Все проверки снимка прошли — причина
уже ушла (и выход наружу тоже есть): отметка остаётся, отбой той тревоги, что была сказана, — правда,
серия доведёт его своими тактами. Причин не видно (снимка нет или он не читается) — отметка
снимается молча: настоящая неисправность взведётся заново своей серией тактов и скажется ещё раз,
это честнее ложного отбоя; серия выхода наружу тогда идёт своими тактами. Снятая отметка снимает и
счётчики серии: плохие такты 4.2.0 считались с выходом наружу, а он в серию обвязки больше не входит.

Отметка «приведено» (`gw_mon_adopted`) ставится тем же шагом — и на новой установке, где приводить
нечего: следующие старты ничего не трогают.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.mon.keys import _SNAPSHOT_KEY
from awgbot.common.gwchan.gwchecks import CHECK_EGRESS, CHECK_GROUPS_SOFT

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon

ADOPTED_KEY: Final = "gw_mon_adopted"          # отметки серий 4.2.0 приведены (значение — "1")


def adopt(m: "Mon") -> None:
    """Привести отметку тревоги обвязки, если это ещё не сделано; зовёт такт внутри своей
    транзакции, до снимка этого такта (он перепишет снимок, по которому видно причины)."""
    db = m.p.db
    if db.get_state(ADOPTED_KEY) == "1":
        return
    if db.get_state("gwst_armed_plumbing") == "1":
        failing = _failing(db.get_state(_SNAPSHOT_KEY))
        if failing and any(name != CHECK_EGRESS for name in failing):
            log.info("gateway: тревога обвязки с прошлого выпуска — по своим проверкам, остаётся")
        elif failing is not None and not failing:
            log.info("gateway: тревога обвязки с прошлого выпуска — проверки уже проходят, остаётся до отбоя")
        else:
            db.set_state("gwst_armed_plumbing", "0")
            db.set_state("gwst_hi_plumbing", "0")
            db.set_state("gwst_lo_plumbing", "0")
            if failing:
                db.set_state("gwst_armed_egress", "1")
                log.info("gateway: тревога обвязки с прошлого выпуска — из-за выхода наружу: снята молча, "
                         "тревога выхода наружу — взведена")
            else:
                log.info("gateway: тревога обвязки с прошлого выпуска — причина не видна: снята молча")
    db.set_state(ADOPTED_KEY, "1")


def _failing(raw: str | None) -> list[str] | None:
    """Имена непрошедших проверок обвязки в снимке (мягкие группы — не обвязка, как в серии);
    `None` — снимка нет или он не читается."""
    if not raw:
        return None
    try:
        checks = json.loads(raw).get("checks")
    except (ValueError, AttributeError):
        return None
    if not isinstance(checks, list):
        return None
    return [str(c.get("name") or "") for c in checks
            if isinstance(c, dict) and c.get("ok") is False and c.get("group") not in CHECK_GROUPS_SOFT]
