"""facts.py — факты последнего такта: запись после обхода и чтения без обращения к хосту.

До первого такта факты не известны: линк и аплинк — «не узнать» (`unknown`), юнит — `unknown`, автозапуск и
несекретные факты обхода (интерфейс локальной сети, подсети, штамп договора линка) — `None`; момент снятия —
«сейчас». Живость линка для `peers.alive` (итог, момент замера, «лежит с») — своим ключом рядом с фактами; ведётся
только по прочитанному: служба хоста молчала (`unknown`) — прежний итог остаётся, простой не начинается. Факты
меняются каждым тактом (момент снятия, счётчики), но сторож канала читает из них только штамп и отпечаток конфига
линка, а из строк юнита — порт канала: будит его запись этой выжимки (`store.conf_seen`), и только когда она
сменилась. Иначе каждый такт монитора поднимал бы сторожа и тот ходил бы к службе хоста за строками юнита впустую.

Отпечатки стоящих конфигов линка и аплинка (`Plumbing.link_print`, `.uplink_print`) правит и транзакция, сменившая
конфиг: снимок берёт их отсюда, и до следующего такта он вёз бы прежний отпечаток — сервер слал бы документ снова.
Такта ещё не было — править нечего: до него отпечатки и так «не узнать». Запись не прошла в базу — строка журнала,
исход транзакции тот же (на хосте всё уже сделано); прежний отпечаток поправит следующий такт.

Слова скрипта обвязки (`StateTold`: пометка, адрес в локальной сети, роутер) правит и удачная транзакция строк юнита: её
прогон их сменил, а снимок после неё везёт новый отпечаток `env` — с адресом прошлого такта сервер счёл бы документ
применённым, а адреса шлюза не знал бы до следующего такта монитора.

Так же счёт месяца линка после переноса с сервера (`month_merge`): в запомненном линке — накопитель, иначе до
следующего замера читатели `link()` видели бы счёт без перенесённого (копия настроек отправила бы его серверу поверх
сохранённого). Прочие поля линка не трогаются; такта не было — пустые факты и так читают накопитель; запись не
прошла — строка журнала, перенос остаётся сделанным (следующий такт досчитает). По той же причине такт с
непрочитанными счётчиками пишет счёт месяца из накопителя под своим замком, а не снятый в начале обхода: обход,
начатый до переноса и записанный после, иначе вернул бы в факты счёт без перенесённого.

Обход такта идёт без замка применения: такт посреди транзакции прочитал бы промежуточный конфиг (исходы «прежний» —
откат линка, `reverted` аплинка — факты не трогают и рассчитывают на отпечаток до транзакции), а обход, начатый до
транзакции и записанный после, лёг бы поверх её отпечатка прежним — сервер слал бы документ ещё раз. Поэтому
отпечатки и слова скрипта из обхода пишутся, только если за весь обход (от его начала до записи) замок применения ни разу не брался
и не был занят; иначе остаются записанные (до первого такта — «не узнать»). Прочие факты обхода пишутся всегда.
Проверка и чтение записанного — под замком записи базы с первой строки: правка отпечатка транзакцией, пришедшая
между ними и записью обхода, иначе легла бы раньше и была бы затёрта; так она либо уже видна, либо встаёт за записью
обхода и правит поверх.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Callable, Final

from awgbot.agent.gw.host.model import ConfSeen, Link, Plumbing, Probe, StateTold, Uplink
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.store import Alive, Seen, Store, WriteFailed
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.wire.gwchan.vocab import Print
from awgbot.proto.types import Bytes, Moment

log = logging.getLogger("awgbot.gateway")


class Facts:
    def __init__(self, *, store: Store, month: Month, clock: Clock) -> None:
        self._store: Final = store
        self._month: Final = month
        self._clock: Final = clock

    def blank(self) -> Seen:
        mon, rx, tx = self._month.current()
        link = Link(up=False, alive=False, handshake="unknown", rx=Bytes(0), tx=Bytes(0), addr=None,
                    peer=None, month=mon, month_rx=Bytes(rx), month_tx=Bytes(tx), at=self._clock.moment())
        up = Uplink(iface=None, handshake="unknown", endpoint="", endpoint_is_ip=False, device="",
                    rule=None, route=None)
        plumb = Plumbing(unit="unknown", enabled=None, mark="unknown", lan_addr=None, router=None,
                         installed=False)
        return Seen(link=link, uplink=up, plumbing=plumb)

    def seen(self) -> Seen:
        with self._store.snapshot():
            got = self._store.seen()
        return got if got is not None else self.blank()

    def conf_seen(self) -> ConfSeen:
        with self._store.snapshot():
            return self._store.conf_seen()

    def observed(self, probe: Probe, calm: Callable[[], bool] = lambda: True) -> Link:
        """Запомнить факты такта, досчитать месячный счёт линка по его счётчикам, живость и «лежит с». Пишет в
        транзакции вызывающего (такт монитора); вне её — своей. `calm` — не шла ли за обход транзакция применения:
        шла — отпечатки конфигов остаются записанными (см. шапку); спрашивается перед самой записью."""
        link = probe.link
        plumb = probe.plumbing
        with self._store.tx(immediate=True):
            if not calm():
                had = self._store.seen()
                kept = (had or self.blank()).plumbing
                plumb = dataclasses.replace(plumb, link_print=kept.link_print, uplink_print=kept.uplink_print)
                if had is not None:                  # такта ещё не было — слова обхода лучше, чем никаких
                    plumb = dataclasses.replace(plumb, **{f: getattr(kept, f) for f in StateTold._fields})
            was = self._store.alive()
            ok, at, down = was.ok, was.at, was.down_since
            if link.handshake != "unknown":
                # счётчики не прочитаны — не нули: замер пропускается, иначе следующий досчитал бы их дважды
                mon, rx, tx = self._month.count(int(link.rx), int(link.tx))
                link = dataclasses.replace(link, month=mon, month_rx=Bytes(rx), month_tx=Bytes(tx))
                ok, at = link.up, link.at
                down = None if link.up else (down or link.at)
            else:
                # счёт обхода снят в его начале — перенос с сервера, пришедший за обход, в нём не виден
                mon, rx, tx = self._month.current()
                link = dataclasses.replace(link, month=mon, month_rx=Bytes(rx), month_tx=Bytes(tx))
            self._store.seen_put(Seen(link=link, uplink=probe.uplink, plumbing=plumb), env=probe.env)
            self._store.alive_put(Alive(ok=ok, at=at, down_since=down))
        return link

    def link_printed(self, value: Print | None) -> None:
        """Отпечаток стоящего конфига линка после транзакции; `None` — исход не узнан."""
        self._printed(lambda p: dataclasses.replace(p, link_print=value))

    def uplink_printed(self, value: Print | None) -> None:
        """Отпечаток стоящего аплинка после транзакции; `None` — исход не узнан."""
        self._printed(lambda p: dataclasses.replace(p, uplink_print=value))

    def state_told(self, got: StateTold | None) -> None:
        """Слова скрипта обвязки после удачной транзакции строк юнита; `None` — не прочитаны: их обновит такт."""
        if got is not None:
            self._printed(lambda p: dataclasses.replace(p, **got._asdict()))

    def month_merged(self) -> None:
        """Счёт месяца перенесён с сервера: в запомненном линке — накопитель (см. шапку)."""
        def change(got: Seen) -> Seen:
            mon, rx, tx = self._month.current()
            return dataclasses.replace(got, link=dataclasses.replace(got.link, month=mon, month_rx=Bytes(rx),
                                                                     month_tx=Bytes(tx)))
        try:
            self._store.seen_change(change)
        except WriteFailed as e:
            log.warning("gateway: перенесённый счёт месяца в фактах такта не обновлён: %s", e)

    def _printed(self, change: Callable[[Plumbing], Plumbing]) -> None:
        try:
            self._store.seen_change(lambda got: dataclasses.replace(got, plumbing=change(got.plumbing)))
        except WriteFailed as e:
            log.warning("gateway: обвязка в фактах такта после применения не обновлена: %s", e)

    def alive_mark(self, ok: bool, at: Moment) -> None:
        """Замер живости вне такта: итог и момент; скачка и счёта простоя не ведёт."""
        with self._store.tx():
            self._store.alive_put(dataclasses.replace(self._store.alive(), ok=ok, at=at))

    def alive(self) -> Alive:
        """Живость линка по последнему замеру; не мерили — все поля `None`."""
        with self._store.snapshot():
            return self._store.alive()


__all__ = ["Facts"]
