"""
journal — эпоха и следование (журнал данных резерва) на стороне основного бота.

Части:
- `epoch` — эпоха линии данных: передачи права записи по фактам (передача
  бота, 409 и чужой вебхук, живой резерв несёт моих после моего перехода домой;
  возврат, «вернуть без резерва», срыв переезда) одним правилом, сверяемым на
  каждом такте;
- `follow` — основа в следовании: блокировки держателя для её оставшихся
  сессий, отложенный месячный сброс, отказ базы словами раздела; применение
  событий и счётчиков держателя, пиры и блокировки по ним, сводка эпохи;
- `ship` — своя линия к резерву: захват по направлению, сверка до первой
  отправки, события и пачки счётчиков, подтверждения, снимок по правилам;
- `keep` — сторона резерва: журнал линии второй стороны на диске, снятие по
  снимку, её записи — и её боту у меня;
- `route` — разбор сообщений журнала по линии (моя / второй стороны), транзит
  записей гостя;
- `handover` — передача права записи при переезде кнопкой и возврате без
  реплики и слияния;
- `tail` — хвост старой эпохи: отправка бывшим держателем, перенос у
  держателя (спорное — позднее решение главнее), `jtail_ok` со списком
  спорного, уведомление о переносе, отказ обновления, пока хвост не пришёл;
- `tail_notes` — уведомление о переносе, одно на перенос: Т-Ж5 или сводное с
  заменённым (строки, снимок всего списка);
- `c9` — «вернуть без резерва»: правки бота на резерве после потери связи —
  хвостом при встрече, уведомление о переносе после возврата;
- `c9wait` — отметка С9 без рычага: плашка карточки «жду события», по сроку без
  продвижения — экран «не ждать» и снятие отметки админом;
- `c9deliver` — сторона резерва: журнал данных гостя с диска основе, которая
  ждёт его по отметке С9, или слово «журнала нет» (`jc9none`);
- `gjdisk` — журнал гостя на диске резерва со стороны основы: метка
  перенесённого (снимается словом резерва, что журнала нет), эпоха выше журнала
  гостя и его перенос, когда основа дома держит прежнюю эпоху;
- `guestj` — гость с журналом: свой журнал данных на диске,
  записи основе, следование до передачи бота, возврат без реплики;
- `guestj_tail` — свой хвост гостя: перенос поверх его базы (возврат права
  записи, хвост, отложенный открытием по журналу);
- `ownmove` — свой перенос хвоста одним разом: снятие хвоста и отметка
  «перенесено» — транзакцией переноса, побочные действия и сводка — по отметке;
- `guestj_yield` — уступка эпохи гостем, у которого хвост из открытия ещё не
  перенесён: сначала перенос, не вышел — уступка ждёт, решения не пишутся.

Запрет записи решений у следующего — в самой базе (util/rsvjrn).
"""
from __future__ import annotations

from .c9 import ReserveC9Mixin
from .c9deliver import ReserveC9DeliverMixin
from .c9wait import ReserveC9WaitMixin
from .epoch import ReserveEpochMixin
from .follow import ReserveFollowMixin
from .gjdisk import ReserveGuestDiskMixin
from .guestj import ReserveGuestJournalMixin
from .guestj_tail import ReserveGuestTailMixin
from .guestj_yield import ReserveGuestYieldMixin
from .handover import ReserveHandoverMixin
from .ownmove import ReserveOwnMoveMixin
from .tail import ReserveTailMixin
from .tail_notes import ReserveTailNotesMixin
from .keep import ReserveKeepMixin
from .route import ReserveJournalRouteMixin
from .ship import ReserveShipMixin


class ReserveJournalMixin(ReserveEpochMixin, ReserveFollowMixin, ReserveShipMixin, ReserveKeepMixin,
                          ReserveJournalRouteMixin, ReserveGuestJournalMixin, ReserveGuestTailMixin,
                          ReserveGuestYieldMixin, ReserveHandoverMixin, ReserveTailMixin,
                          ReserveTailNotesMixin, ReserveC9Mixin, ReserveC9WaitMixin, ReserveC9DeliverMixin,
                          ReserveGuestDiskMixin, ReserveOwnMoveMixin):
    """Эпоха, следование, доставка и хранение журнала."""


__all__ = ["ReserveJournalMixin"]
