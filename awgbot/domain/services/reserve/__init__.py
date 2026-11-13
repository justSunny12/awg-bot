"""
reserve — взаимный резерв серверов AWG на стороне основного бота.

Части (по модулю на заботу, общий замок — `state._LOCK`):
- `state` — строка пары в БД, ключи `rsv_*`, состояния направлений;
- `compat` — возможности пары и матрица готовности направлений;
- `compat_after` — что перестанет работать в паре после смены выпуска этого
  сервера (предупреждение обновления и отката);
- `floor` — вторая сторона без новой формы канала: её пакет без записи, причина
  отказа переезду к себе, её возможности из `hello` до первого `st`;
- `keys` — главный ключ `M`, ключ пакета `K`, поколения и аварийный код (ящики —
  quorum/keys);
- `invite` — приглашение в пару и его отмена (пригласивший);
- `pairing` — сопряжение кодом с обеих сторон;
- `session` — что сервисы отдают каналу пары (`hello`, `st`) и принимают из
  него, готовность направлений;
- `liveness` — живость линка пары (пропуски keepalive, проба по подозрению);
- `endpoint` — адреса сторон линка пары: адрес второй стороны в конфиг линка,
  «где я тебя вижу» в `st`, сверка своего адреса;
- `screen` — данные экранов раздела «🛟 Резерв»;
- `peeradmin` — роль админа второго сервера (и общий админ обоих серверов,
  и он же пользователь этого — «👤 Меню пользователя»);
- `unpair` — удаление пары;
- `package` — пакет переезда: отметки, сборка, досылка, приём;
- `guest` — гость: снимки, состояние, отказы хостовых сервисов;
- `dns` — запись DNS: провайдер, смена, факт, надзор;
- `outbound` — «мои пользователи»: автомат, такт и шаги переезда кнопкой,
  передача бота;
- `outbound_move` — «мои пользователи»: проверка, старт и срыв переезда кнопкой,
  слова резерва на переезде, живое сообщение хода;
- `outbound_health` — «мои пользователи»: away — здоровье основы и возврат сам;
- `outbound_stuck` — «мои пользователи»: зависший вебхук резерва (away и home);
- `outbound_take` — «мои пользователи»: чем забирать канал Telegram (эпоха, порог) и
  уведомление, что забрать не выходит;
- `outbound_forced` — «мои пользователи»: срок шага переезда, а бот уже у гостя
  принудительным захватом (`st.in_tg = forced`) — away, а не срыв;
- `outbound_keep` — «мои пользователи»: приём у резерва сорвался после смены записи
  его процессом открытия — уведомление по `st.in_keep`, запись на себя по `down{rec}`;
- `outbound_return` — «мои пользователи»: возврат с резерва (в том числе без
  реплики и рычагом «вернуть без резерва»);
- `merge_ops` — слияние реплики при возврате: базы, пиры, блокировки, отчёт;
- `inbound` — «пользователи основы у меня»: автомат приёма, такт процесса
  открытия, зона, обслуживание;
- `inbound_go` — переезд кнопкой со стороны резерва: `go_req`/`go` основы, конверт
  с ключом пакета процессу открытия;
- `inbound_back` — их возврат основе (`back_req`, `back`, `evict`), пересылка
  хвоста, relay;
- `inbound_tgwait` — VPN основы у меня, а её бот здесь Telegram не взял: зона
  остаётся, захват повторяется (`st.in_tg`);
- `inbound_keep` — запись DNS уже сменил процесс открытия, а приём сорвался: зона
  не снимается, не доделанное доделывается, клона нет — перезапуск открытия;
- `inbound_recwait` — исход смены записи процессом открытия неизвестен (`record_try`
  без итога): факт у авторитетного сервера до предела провайдера, процесса нет —
  ожидание ведёт бот резерва; подтвердилась — как по `done`, нет — прежний срыв;
- `openproc` — запуск процесса открытия временным юнитом у службы хоста
  (`zone.open_start`: песочницу собирает она), вторая строка, код завершения и
  хвост stderr, остановка юнита;
- `notify` — уведомления пользователям о переезде и возврате;
- `traffic` — итоги трафика через резерв;
- `away` — отказы при away, строка главной;
- `gwside` — постоянные линки моих шлюзов к резерву: ключи шлюзовых сторон,
  обмен `slots`/`slots_ok`, раздел `reserve` документа шлюза, связь шлюзов с
  резервом из снимков, Т-РУ18;
- `zonelinks` — стороны линков шлюзов основы в гостевой зоне (резерв) и
  подъём оболочки зоны после перезагрузки хоста;
- `gwguest` — гостевой канал шлюзов основы у резерва: сессии, живость, `state`
  и эпоха линии первым словом;
- `opening` — предусловия и запуск процесса открытия по точкам кворума или по
  аварийному коду (`reserve_open_block`, `reserve_auto_block`);
- `codewin` — окно аварийного кода (ведёт кандидат кворума) и приём кода;
- `codewait` — итог аварийного кода ответом на сообщение: короткое ожидание
  первого шага процесса открытия;
- `rfzone` — РФ-доступ пользователей основы в зоне: запасной слот «шлюзы резерва»
  у гостя, разрешение резерва;
- `rfpeer` — РФ-доступ через второй сервер: виртуальный слот «шлюзы второго» с
  линком пары у просящего, согласие и правила у транзитного;
- `tgpool` — пул адресов Telegram для порта вебхука: анонсы AS Telegram,
  обучение по SYN, Т-РУ25;
- `journal` — эпоха линии данных и следование основы, пока её пользователи у
  резерва (пакет);
- `quorum` — кворум: состав линии, пиры-зонды и конфиги зондов, ответчик и
  счёт «да», свои пробы и взгляды, слова каналов, данные карточки (пакет);
- `pult` — пульт у основы: бот на резерве не отвечает в Telegram, линк молчит —
  основа забирает Telegram себе, пользователи остаются на резерве (пакет).
"""
from __future__ import annotations

from .away import ReserveAwayMixin
from .codewin import ReserveCodeWindowMixin
from .dns import ReserveDnsMixin
from .endpoint import ReserveEndpointMixin
from .guest import ReserveGuestMixin
from .gwside import ReserveGwSideMixin
from .inbound import ReserveInboundMixin
from .inbound_back import ReserveInboundBackMixin
from .inbound_go import ReserveInboundGoMixin
from .inbound_keep import ReserveInboundKeepMixin
from .inbound_recwait import ReserveInboundRecWaitMixin
from .inbound_tgwait import ReserveInboundTgWaitMixin
from .journal import ReserveJournalMixin
from .invite import ReserveInviteMixin
from .keys import ReserveKeysMixin
from .liveness import ReserveLivenessMixin
from .merge_ops import ReserveMergeOpsMixin
from .notify import ReserveNotifyMixin
from .openproc import ReserveOpenProcMixin
from .outbound import ReserveOutboundMixin
from .outbound_health import ReserveOutHealthMixin
from .outbound_move import ReserveMoveMixin
from .outbound_return import ReserveReturnMixin
from .outbound_stuck import ReserveStuckMixin
from .outbound_take import ReserveTakeMixin
from .outbound_forced import ReserveForcedTakeMixin
from .outbound_keep import ReserveOutKeepMixin
from .package import ReservePackageMixin
from .pult import ReservePultMixin
from .pairing import ReservePairingMixin
from .peeradmin import ReservePeerAdminMixin
from .quorum import ReserveQuorumMixin
from .rfpeer import ReserveRfPeerMixin
from .rfzone import ReserveRfZoneMixin
from .tgpool import ReserveTgPoolMixin
from .screen import ReserveScreenMixin
from .session import ReserveSessionMixin
from .state import ReserveStateMixin
from .traffic import ReserveTrafficMixin
from .unpair import ReserveUnpairMixin
from .gwguest import ReserveGwGuestMixin
from .floor import ReservePairFloorMixin
from .opening import ReserveOpeningMixin
from .zonelinks import ReserveZoneLinksMixin
from .words import ReserveWordsMixin


class ReserveMixin(ReserveStateMixin, ReserveKeysMixin, ReserveInviteMixin, ReservePairingMixin,
                   ReserveSessionMixin, ReserveLivenessMixin, ReserveEndpointMixin, ReserveScreenMixin, ReservePeerAdminMixin, ReservePackageMixin, ReserveUnpairMixin,
                   ReserveGuestMixin, ReserveDnsMixin, ReserveOutboundMixin, ReserveInboundMixin, ReserveNotifyMixin,
                   ReserveTrafficMixin, ReserveAwayMixin, ReserveGwSideMixin, ReserveZoneLinksMixin, ReserveGwGuestMixin,
                   ReserveOpeningMixin, ReserveRfZoneMixin, ReserveRfPeerMixin, ReserveTgPoolMixin, ReserveMergeOpsMixin,
                   ReserveCodeWindowMixin, ReserveReturnMixin, ReserveOpenProcMixin, ReserveJournalMixin,
                   ReserveInboundBackMixin, ReserveInboundTgWaitMixin, ReserveInboundKeepMixin, ReserveInboundRecWaitMixin,
                   ReserveStuckMixin, ReserveTakeMixin,
                   ReserveForcedTakeMixin, ReserveOutKeepMixin, ReserveQuorumMixin, ReservePultMixin,
                   ReserveMoveMixin, ReserveOutHealthMixin, ReserveInboundGoMixin, ReserveWordsMixin,
                   ReservePairFloorMixin):
    """Резерв серверов: всё о паре — в одном месте сервисов."""


__all__ = ["ReserveMixin"]
