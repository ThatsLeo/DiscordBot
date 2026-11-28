"""Memoria breve del registro di controllo, per sapere CHI ha fatto un'azione.

Discord invia gli eventi (es. "membro uscito") separati dalle voci del registro di controllo
(es. "kick fatto da X"). Qui teniamo le voci arrivate negli ultimi secondi, misurando il tempo
con l'orologio interno del bot: così il risultato non dipende dall'ora del PC.
"""
import asyncio
import time

import discord

MAX_AGE_SECONDS = 20
WAIT_SECONDS = 2  # la voce del registro può arrivare poco dopo l'evento

_recent: list[tuple[float, discord.AuditLogEntry]] = []


def remember(entry: discord.AuditLogEntry) -> None:
    now = time.monotonic()
    _recent.append((now, entry))
    _recent[:] = [(t, e) for t, e in _recent if now - t <= MAX_AGE_SECONDS]


async def find_recent(
    guild_id: int,
    target_id: int | None,
    action: discord.AuditLogAction,
    *,
    attribute: str | None = None,
    predicate=None,
    wait: bool = True,
) -> discord.AuditLogEntry | None:
    """Ultima voce recente per quel bersaglio e azione.
    target_id=None accetta qualsiasi bersaglio; `attribute` richiede che la voce modifichi quel campo;
    `predicate(entry)` permette controlli extra (es. il canale di un messaggio cancellato)."""
    if wait:
        await asyncio.sleep(WAIT_SECONDS)
    now = time.monotonic()
    for t, entry in reversed(_recent):
        if now - t > MAX_AGE_SECONDS:
            break
        if (entry.guild.id == guild_id and entry.action == action
                and (target_id is None or getattr(entry.target, "id", None) == target_id)
                and (attribute is None or hasattr(entry.after, attribute))
                and (predicate is None or predicate(entry))):
            return entry
    return None


def moderator_line(entry: discord.AuditLogEntry | None) -> str:
    """Riga **Moderator:** dal registro di controllo, come nei log del server."""
    user = entry.user if entry else None
    return f"**Moderator:** {user.mention} (`{user.name}`)" if user else "**Moderator:** Not identified"
