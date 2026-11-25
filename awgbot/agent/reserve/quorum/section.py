"""section.py — раздел `quorum` документа шлюза своей линии: состав, порог, порт ответчика, эпоха, зонды, точка
ключа кворума, цифры лидера и отпечаток раздела.

Ответ `None` значит «ключа раздела нет — шлюз держит то, что стоит», поэтому и «раздела нет», и «не узнать» — `None`:
сбой любого источника раздел у шлюза не снимает. Состав — действующий, а пока его нет — предложенный. Выключенный
кворум раздел не снимает: голосующие продолжают смотреть. Пригодность слота здесь не сверяется — порт зовут только
для пригодного.

Секреты (точка `y`, ключи и текст конфигов зондов) живут только в ответе: в строках журнала и памяти тела их нет.
Память — два эпизода на слот: идущий сбой источника и идущий пустой отпечаток; строка о каждом одна на эпизод
слота. Ничего не пишет, транзакций не открывает; под замком памяти соседей и журнала нет.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Literal

from awgbot.agent.quorum.model import Members
from awgbot.agent.reserve.quorum.model import QuoSection
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.probe_side import probe_text
from awgbot.agent.reserve.quorum.serve_model import LeadReads, PointOf, ProbeFor
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import QuorumPoint, QuorumSection
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import gateway_node, server_node

log = logging.getLogger("awgbot.agent.reserve")


class QuoSections:
    def __init__(self, lead: LeadReads, probes: ProbeFor, point: PointOf, slots: slots_api.Api,
                 epoch: Callable[[], int]) -> None:
        self._lead = lead
        self._probes = probes
        self._point = point
        self._slots = slots
        self._epoch = epoch
        self._lock = threading.Lock()
        self._failing: set[int] = set()
        self._blank: set[int] = set()

    def of(self, slot: SlotId) -> QuoSection | None:
        """Раздел шлюза `slot`; `None` — раздела нет либо его не собрать. Исключений наружу нет."""
        n = int(slot)
        try:
            body = self._build(slot)
            mark = prints.quorum_print(body) if body is not None else ""
            # тело без отпечатка шлюзу не сверить: раздел не отдаётся, прежний у шлюза стоит
            sec = QuoSection(body, mark) if body is not None and mark else None
        except Exception as e:
            with self._lock:
                first = n not in self._failing
                self._failing.add(n)
                self._blank.discard(n)
            if first:
                log.warning("%s slot=%s err=%s", "section_failed", n, err(e))
            return None
        blank = body is not None and sec is None
        with self._lock:
            self._failing.discard(n)
            first = blank and n not in self._blank
            if blank:
                self._blank.add(n)
            else:
                self._blank.discard(n)
        if first:
            # стойко неразбираемый текст зонда повторяется на каждый документ слота: строка — раз на эпизод
            log.warning("%s slot=%s", "section_print", n)
        return sec

    def _build(self, slot: SlotId) -> QuorumSection | None:
        """Тело раздела без отпечатка; `None` — раздела нет."""
        st = self._lead.st_part()
        if st is None:
            return None
        if st.members:
            form = MembersForm(st.l, st.g, tuple(st.members))
        else:
            proposed = self._lead.proposed()
            if proposed is None or proposed.l != st.l:
                return None
            form = proposed
        try:
            node = gateway_node(st.l, int(slot))
        except ValueError:
            return None
        if node not in form.members:
            return None
        # хоста нет — сторона зондов подставит собственный адрес сервера сама
        host = self._slots.channel(slot).srv_ep
        h = self._probes.probe_for(node, "h", host)
        if h is None:
            return None
        probes: dict[Literal["h", "r"], str] = {"h": probe_text(h)}
        r = self._probes.probe_for(node, "r")
        if r is not None:
            probes["r"] = probe_text(r)
        point = self._point(int(slot))
        if point is None:
            point = QuorumPoint(x=0, y="", q_gen=0, qf="")
        return QuorumSection(l=st.l, g=form.g, members=form.members, t=Members(form).t(server_node(st.l)),
                             port=st.port, e=int(self._epoch()), probes=probes, point=point,
                             timing=st.tm.to_dict())


__all__ = ["QuoSections"]
