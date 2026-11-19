"""api.py — внутренний договор совместимости сторон пары (`pair/compat`): `Compat`.

Матрица направлений: готово ли «мои пользователи → ко второму серверу» (`out`) и «его → ко мне» (`inn`) и почему
нет — кодом `res.model.DirWhy` с данными (`Direction`). Правило (порядок — `model.ORDER`): второй сервер не назвал
выпуск — `version_unread`; линии совместимости разные — `release{side, need}` (`need` — старшая из двух линий,
`side = me`, если старшая не своя: выпуск нужен этому серверу; иначе `peer`); у отдающей или принимающей стороны
выключено «Готов быть резервом» — `not_ready{side}`; гостевой зоне принимающей не хватает — `zone{side, zone,
need_mb, free_mb}`; у отдающей нет шлюза своей линии — `no_gateway`; принимающая младше отдающей по X.Y.Z —
`older_reserve{version, other}` (`version` — выпуск принимающей, `other` — отдающей); поколения AmneziaWG разные —
`awg_gen`; порт AWG пользователей занят на обеих — `port_clash{port}` (совпало несколько — меньший); данные для
переезда у принимающей устарели — `pkg_stale`. Иначе `Direction(ok=True)`.

Пара при разных линиях (5.x) ждёт, не рвётся: строка пары, роли и линк остаются, сессия закрыта словом
`need_release`, `st`, журнал и пакет не ходят, оба направления — `release` с одной и той же `need` у обеих сторон
(у младшей — `side = me`, у старшей — `peer`); событие `evt_reservePair_direction_off` (`reason = release`) — по разу
на направление (его выпускает автомат `pair` по смене ответа); первая сессия одной линии снимает расхождение —
`evt_reservePair_direction_on`.

Прежней формы нет: возможностей сторон, пола пары, урезанного `st`, «молчащих видов» и своей линии сверх
`proto.release.LINE` подпакет не знает и не отдаёт.

Не занимается: тем, что делать с неготовым направлением (автоматы `out`, `in`, `quorum_cand`; ресурсы экранов),
памятью «о каком направлении уже сказано» (строка автомата `pair`), свежестью пакета (её считает вызывающий по
`package.sent` и `st.pkg` второй стороны и передаёт `pkg_fresh`).

Зовут: автомат `pair` (факты: оба направления по `st` — события `direction_off/on`), `out` (`MoveRefusal.direction`),
`take` (`TakeBlock.direction`), `quorum` (`no_gateway`, линия), сессия (часть `st.zone`, `zone_need`, `zone_free` —
`zone_lack` по размеру базы второй стороны из её пакета), чтения экранов (`Pair.out`, `Pair.inn`,
`Backing.inn`, `MainLine.why`), `ops` (`after_version` — `after`), сторож обновления (`after`, терминал).

Сборка (`build.py` подпакета): `build(settings, zone, health, slots, configs, peers, migration, monotonic)` —
`settings` (`reserve.ready`), `zone: zone.api.Zone` (`lack` — план зоны), `health: health.api.Api` (`memory` —
доступная память, читается вместе с планом), `slots: slots.api.Api` (`list` — есть ли шлюз `Slot.usable`), `configs:
configs.api.Api` (`server_name`), `peers: peers.api.Api` (`ifaces` — порты AWG пользователей: основного интерфейса и
окна переезда профилей), `migration: migration.api.Api` (`generation().target` — поколение AmneziaWG поставки; не
узнать — 0), `monotonic` — монотонные часы кэша нехватки зоны. Свой выпуск и линия — `proto.release.VERSION`,
`LINE`.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.model import AfterVersion, Version
from awgbot.agent.reserve.pair.compat.model import Side
from awgbot.agent.reserve.res.model import Direction, Whose
from awgbot.agent.reserve.zone.model import Shortage
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Bytes


class Compat(Protocol):
    # ── стороны ──────────────────────────────────────────────────────────────
    def mine(self, db_bytes: Bytes | None = Bytes(0)) -> Side:
        """Своя сторона: выпуск и линия — `proto.release`, готовность, шлюз, поколение AWG, порты; `zone` — нехватка
        под базу второй стороны размером `db_bytes` (0 — не известна; `None` — зону не проверять: здесь уже гость
        второй стороны, его память занята). Ничего не пишет."""

    def peer(self, st: St | None, version: Version, line: Version) -> Side:
        """Сторона второго сервера из её последнего `st` (нет — пустая: не готова, без шлюза) и выпуска и линии из
        первого слова её сессии (пусто — не назвала). Её нехватка зоны — из `st.zone`, `zone_need`, `zone_free`."""

    # ── матрица ──────────────────────────────────────────────────────────────
    def direction(self, src: Side, dst: Side, pkg_fresh: bool = True) -> Direction:
        """Готово ли направление «пользователи `src` → на `dst`»: правило шапки, первая выполненная причина — ответ.
        Чистая функция над сторонами (без чтений)."""

    def release(self, peer_line: Version) -> tuple[Version, Whose] | None:
        """Линии разные: (`need` — старшая из двух; `me` — выпуск нужен этому серверу, `peer` — второму). Линии
        одни или вторая сторона не назвала — `None`. Та же форма, что слово `need_release{need, line}`."""

    def zone_lack(self, db_bytes: Bytes | None) -> Shortage | None:
        """Чего не хватает гостевой зоне этого сервера под базу второй стороны: план зоны (`zone.lack(0)`) и
        доступная память (`health.memory()`) читаются одним заходом не чаще `ZONE_CACHE_S`; память сравнивается с
        нуждой гостя под `db_bytes` на каждый вызов (`memory{need_mb, free_mb}` — нужда под эту базу). План не
        прочитан — `Shortage("plan")`; память не узнать — памятью не отказывает («не узнать» — не «не хватает»);
        `db_bytes is None` — память не проверяется."""

    # ── что изменит смена выпуска ────────────────────────────────────────────
    def after(self, peer: Side | None, version: Version, line: Version) -> AfterVersion | None:
        """Что перестанет работать в паре, когда этот сервер перейдёт на выпуск `version` линии `line` (обновление,
        откат): по двум правилам матрицы — принимающая не младше отдающей и одна линия; готовность, порты, шлюз —
        не сюда (действие их не меняет). Только то, что работает сейчас: выключенное уже сейчас — не «перестанет».
        `line` — линии разойдутся (сессия закроется словом `need_release`, пара будет ждать); `back` — цель старше
        установленного. Второй сервер не назвал выпуск, пары нет или ничего не изменится — `None`."""


__all__ = ["Compat"]
