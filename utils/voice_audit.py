"""Chi ha spostato o disconnesso un membro da un canale vocale.

Il registro di controllo di Discord per queste azioni NON dice chi è stato spostato: una voce contiene solo
il moderatore, il canale di destinazione e un contatore ("ha spostato 3 membri in #canale"). In più, le azioni
ripetute dello stesso moderatore vengono raggruppate: il contatore della voce esistente aumenta, senza che
il bot riceva un evento.

Soluzione: ricordiamo il contatore di ogni voce. Quando qualcuno cambia canale o esce, rileggiamo il
registro: se un contatore è aumentato, quell'aumento è uno spostamento/disconnessione fatto dallo staff e lo
"assegniamo" a quel membro. Se nessun contatore è aumentato, il membro si è spostato o è uscito da solo.
"""
import asyncio
import time
from dataclasses import dataclass

import discord

FIRST_WAIT = 1.5     # secondi da attendere prima di leggere il registro (la voce arriva poco dopo l'evento)
RETRY_WAIT = 2.0     # seconda lettura se la prima non trova nulla
PENDING_SECONDS = 30  # per quanto un aumento non ancora assegnato resta valido
FETCH_LIMIT = 10

ACTIONS = (discord.AuditLogAction.member_move, discord.AuditLogAction.member_disconnect)


@dataclass
class Pending:
    entry_id: int
    moderator: discord.abc.User | None
    channel_id: int | None   # canale di destinazione (solo per gli spostamenti)
    remaining: int           # spostamenti/disconnessioni non ancora assegnati
    seen_at: float


class VoiceAuditTracker:
    def __init__(self):
        self.counts: dict[int, int] = {}          # id voce → ultimo contatore visto
        self.pending: dict[int, list[Pending]] = {a.value: [] for a in ACTIONS}
        self.lock = asyncio.Lock()
        self.ready: set[int] = set()               # server per cui abbiamo già la "fotografia" iniziale

    @staticmethod
    def entry_count(entry: discord.AuditLogEntry) -> int:
        return getattr(entry.extra, "count", None) or 1

    @staticmethod
    def entry_channel_id(entry: discord.AuditLogEntry) -> int | None:
        channel = getattr(entry.extra, "channel", None)
        return getattr(channel, "id", None)

    async def _fetch(self, guild: discord.Guild, action: discord.AuditLogAction) -> list[discord.AuditLogEntry]:
        try:
            return [e async for e in guild.audit_logs(limit=FETCH_LIMIT, action=action)]
        except discord.HTTPException:
            return []

    async def snapshot(self, guild: discord.Guild) -> None:
        """Fotografia iniziale dei contatori (all'avvio), così le voci vecchie non vengono scambiate per nuove."""
        for action in ACTIONS:
            for entry in await self._fetch(guild, action):
                self.counts[entry.id] = self.entry_count(entry)
        self.ready.add(guild.id)

    def update(self, entries: list[discord.AuditLogEntry], action: discord.AuditLogAction) -> None:
        """Registra gli aumenti dei contatori come spostamenti/disconnessioni da assegnare."""
        now = time.monotonic()
        for entry in entries:
            count = self.entry_count(entry)
            delta = count - self.counts.get(entry.id, 0)
            self.counts[entry.id] = count
            if delta > 0:
                self.pending[action.value].append(
                    Pending(entry.id, entry.user, self.entry_channel_id(entry), delta, now))

    def claim(self, action: discord.AuditLogAction, channel_id: int | None) -> tuple[discord.abc.User | None, bool]:
        """Assegna un aumento in sospeso. Restituisce (moderatore, certo?)."""
        now = time.monotonic()
        items = self.pending[action.value]
        items[:] = [p for p in items if p.remaining > 0 and now - p.seen_at <= PENDING_SECONDS]
        candidates = [p for p in items if channel_id is None or p.channel_id == channel_id]
        if not candidates:
            return None, True
        moderators = {getattr(p.moderator, "id", None) for p in candidates}
        chosen = max(candidates, key=lambda p: p.seen_at)
        chosen.remaining -= 1
        return chosen.moderator, len(moderators) == 1

    async def find_mover(self, guild: discord.Guild, member: discord.Member,
                         destination: discord.abc.GuildChannel | None) -> tuple[discord.abc.User | None, bool]:
        """Chi ha spostato (destination = nuovo canale) o disconnesso (destination = None) il membro.
        (None, True) = si è spostato/è uscito da solo."""
        action = discord.AuditLogAction.member_disconnect if destination is None else discord.AuditLogAction.member_move
        channel_id = getattr(destination, "id", None)
        await asyncio.sleep(FIRST_WAIT)
        for attempt in range(2):
            async with self.lock:
                if guild.id not in self.ready:
                    await self.snapshot(guild)
                self.update(await self._fetch(guild, action), action)
                moderator, certain = self.claim(action, channel_id)
            if moderator is not None:
                return (None, True) if moderator.id == member.id else (moderator, certain)
            if attempt == 0:
                await asyncio.sleep(RETRY_WAIT)
        return None, True


tracker = VoiceAuditTracker()
