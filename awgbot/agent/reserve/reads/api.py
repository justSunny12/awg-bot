"""api.py — внутренний договор чтений модуля для экранов и соседей (`reads`): `Reads`.

Чистые сборщики ресурсов `reserve.res.model` (и положения сервера `Standing`, встречи `Gate`) для операций чтения
`reserve.api.Api` и портов `reserve/serves.py`: каждый берёт проекции автоматов (`Engine.view(<View>)`) и чтения
подпакетов одной транзакцией чтения, отдаёт ресурс и ничего не пишет (чтение ничего не коммитит: пустая транзакция
записи будила бы чужие такты). Правило «не узнать ≠ нет»: чтение, которое не ответило (служба хоста, резолв), — поле
`None`, а не отрицательный факт. Соответствия состояний автоматов перечням ресурсов — `reads/model.py`.

Не занимается: записью (действия — `ops`), словами для человека (бот), номерами сообщений (бот).

Зовут: `ops` (операции чтения `Api`: `gate`, `summary`, `can`, `setup`, `pair`, `move`, `journal`, `quorum`, `record`,
`guest`, `package`, `rf`, `code`, `invite`, `backing`, `hosted`), `reserve/serves.py` (`standing` — порты
`kernel.wiring.Writes`, `access.Fence`, `peers.Following`).

Сборка (`build.py` подпакета): `Reads(engine, kernel, store, pairing, peer_admin, session, guestlink, compat, keys,
journal, quorum, record, right, take, move, package, rfpeer, zone, guest_host, guest_inside, mail, settings, configs,
slots, traffic, health, clock)` — каждый — договор своего подпакета (`api.py`) или нижнего модуля; у сборки гостя —
`guest_inside` и только `gate`, `summary`, `hosted` (прочие чтения гостю не служат: `SERVED["guest"]`).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.model import Gate, Standing
from awgbot.agent.reserve.res.model import (Backing, Can, Code, Guest, Hosted, Invite, Journal, Move, Package, Pair,
                                            Quorum, Record, Rf, Setup, Summary)


class Reads(Protocol):
    # ── положение сервера и вход ─────────────────────────────────────────────
    def standing(self) -> Standing:
        """Положение сервера одним снимком сохранённых строк: роль и держатель (`JrnView`), ограждение кворума
        (`LeadView.fenced` — причины `quorum`, `start`, `members` дают `barred`), строка `guest` (уступка, «вебхук не
        здесь», свой хвост — причины без `barred`), имя второго сервера. Без сети и службы хоста; верно с первого
        мгновения после старта. Строки не прочитались — исключение (порт `access.Fence` действие не исполняет)."""

    def gate(self) -> Gate:
        """Встреча в боте: `fenced` — `standing().barred`; `away` — пульт у основы (`RightView.state = pult`); имя
        второго сервера. Смена ответа — сигнал `sig_reserve_gate_changed` (выпускает переход, сменивший её)."""

    # ── главная и кнопки ─────────────────────────────────────────────────────
    def summary(self) -> Summary:
        """Строка главной: вариант по `OutView`/`BackView` (`leaving`, `away`, `returning`, `relay_home`), `InView`
        (`hosting`, `relay_guest`), живость второй стороны (`SessionView`: `down` — линк молчит, `offline` — сессии
        нет, `never` — не было), готовность направления «к ней» (`pair/compat.direction` и `package.sent` — данных для
        переезда нет: `not_ready` с причиной), иначе `ready`; у гостя — `Hosted` (`guest_inside.hosted`)."""

    def can(self) -> Can:
        """Запреты кнопок кодами и данные диалогов: `move.refusals` (переезд, возврат, рычаг с минутами), `take` —
        «↩️ Вернуть всё на …» (`EvictRefusal`), `right.pult_refusal`, `guest_host` — «✍️ Вернуть запись гостю»
        (`RearmRefusal`, вернёт ли и бот), удаление пары (`UnpairRefusal`), `journal` — «🗑 Не ждать» и «переезд шёл
        журналом», `record` — «↩️ Вернуть запись» (`RecordRefusal`), имя и цель записи, ручная ли; голоса — когда
        сервер лишён кворума или ничья (`quorum.mine`), видят ли бот на втором сервере (`quorum.back_seen`); с какого
        момента второй сервер не на связи; с какого момента гость не пишет (`guest_host.reading`)."""

    # ── ресурсы раздела «🛟 Резерв» ──────────────────────────────────────────
    def setup(self) -> Setup:
        """Сервер без пары: собственный адрес (`configs.own_host`) и адрес ли это, порт AWG, свои шлюзы и голосуют ли
        (`slots.list`, `Slot.usable`), готовность (`reserve.ready`), идёт ли приглашение или подключение
        (`pairing.invite`)."""

    def pair(self) -> Pair | None:
        """Пара и связь: строка пары (`store.peer`), последнее `st` второй стороны и её выпуск и линия
        (`SessionView`), тумблеры и рычаг (настройки), интервал возврата (`BackView.hold_until`), живость, направления
        (`compat.direction` по обеим сторонам, `pkg_fresh` — `package.sent` против её `st.pkg`), шлюзы и их линк к её
        зоне (`slots`, снимки). Пары нет — `None`."""

    def move(self) -> Move | None:
        """Ход в обе стороны: `OutView`, `BackView` (`reads.model.OUT_WORD`, `RETURNING`, `MOVE_STEP`), срыв и коды
        (`OutView.why`, данные строки — код второй стороны, код слияния), `InView` (`IN_WORD`, удержание, код процесса
        открытия, предусловие и направление), устройств на связи здесь (`traffic.live`) и там (`st.online`), запись и
        цель (`record.name`, последний резолв адреса второго сервера — `record.peer_ip`), ручная ли, пульт
        (`right.pult`), пульт второй стороны (`st.tg_pult`), почему автоматический переезд сюда не пойдёт
        (`take.block("dead")`, `take.block_dir`). Пары нет — `None`."""

    def journal(self) -> Journal | None:
        """Журнал: `journal.on`, `moved`, роль, эпоха и причины ограждения (`JrnView`), следование (`journal.follow` —
        отставание на лету), ожидание С9 (`journal.c9`), свой хвост (`journal.own_tail`). Пары нет — `None`."""

    def quorum(self) -> Quorum | None:
        """Голосование: `quorum.off`, `pending`, `mine`, `peer`; у гостя — фаза ожидания состава. Пары нет —
        `None`."""

    def record(self) -> Record:
        """DNS-запись: `record.facts` (провайдер, токен, исход проверки, последняя проба — адреса и TTL), свой адрес
        (`record.own_ip`, резолв с памятью процесса: не определился — `None`), указывает ли запись сюда (не узнать —
        `None`). Без пары тоже отвечает. Ничего не сохраняет."""

    def guest(self) -> Guest | None:
        """Гостевой экземпляр глазами бота резерва: на связи по локальному каналу (`guest_host.running`), уступил ли
        эпоху (`guest_host.reading`), устройств основы у гостя (`guest_host.online`). Приёма нет (`InView` в `idle`)
        — `None`."""

    def package(self) -> Package | None:
        """Данные для переезда: отправлено и итог (`package.sent`, `trouble`), принято от второй стороны
        (`package.received`), память под её гостя (`zone.fit`, её `st.zone_free`), итог трафика за месяц
        (`move.traffic().now`). Пары нет — `None`."""

    def rf(self) -> Rf | None:
        """РФ-доступ через шлюзы второго сервера в обе стороны (`rfpeer.view`). Пары нет — `None`."""

    def code(self) -> Code:
        """Аварийный код: пара есть, код есть и когда показан (`keys.code` не пуст, `keys.shown`), ящик почты
        подключён (`mail.box`), окно кода (`CandView.code_open`, `code_since`, `code_by`, `tries_left`), имена сторон,
        запись основы (её `st.host`)."""

    def invite(self) -> Invite | None:
        """Идущее приглашение или подключение (`pairing.invite`); нет — `None`."""

    def backing(self) -> Backing | None:
        """Роль администратора второго сервера: готовность принять его пользователей (`compat.direction` «к себе»),
        готовность и AWG, связь, шлюзы, РФ-доступ через мои шлюзы (`rfpeer`), свободная память (`zone.fit`), шлюзы
        основы на гостевом канале и их линк к зоне (`guestlink.peers`, `zone.sides`, `session` — `GwPeer`, «не
        видят»), голоса о её боте (`quorum.peer`), приём (`InView`), пакет её (`package.received`), итог трафика «к
        себе» (`move.traffic().now`), есть ли у её администратора профиль здесь. Пары нет — `None`."""

    def hosted(self) -> Hosted:
        """Гостевой экземпляр о себе (сборка гостя): `guest_inside.hosted`; хозяин ещё ничего не прислал — поля
        пусты."""


__all__ = ["Reads"]
