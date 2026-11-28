"""Funzioni comuni per gli embed nello stile del bot (log, moderazione)."""
import datetime

import discord

LOG_COLOR = discord.Color(0x19C7E8)  # azzurro dei log (stesso colore usato finora nel server)
MAX_CONTENT = 1500  # taglia i testi troppo lunghi (limite embed: 4096 caratteri)


def make_embed(
    title: str,
    lines: list[str],
    timestamp: datetime.datetime | None = None,
    thumbnail_url: str | None = None,
) -> discord.Embed:
    """Embed nello stile del bot: titolo + righe in un blocco citato + orario."""
    embed = discord.Embed(
        title=title,
        description=">>> " + "\n".join(lines),
        color=LOG_COLOR,
        timestamp=timestamp or discord.utils.utcnow(),
    )
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    return embed


def channel_line(label: str, channel: discord.abc.GuildChannel | None, fallback_id: int | None = None) -> str:
    """Riga tipo: **Channel:** #canale (`canale`)"""
    if channel is not None:
        return f"**{label}:** {channel.mention} (`{channel.name}`)"
    if fallback_id is not None:
        return f"**{label}:** <#{fallback_id}>"
    return f"**{label}:** *(sconosciuto)*"


def truncate(text: str) -> str:
    if not text:
        return "*(nessun testo)*"
    return text[:MAX_CONTENT] + "…" if len(text) > MAX_CONTENT else text


async def send_log(
    guild: discord.Guild, channel_id: int, embed: discord.Embed, file: discord.File | None = None
) -> None:
    """Invia l'embed (ed eventualmente un file) nel canale di log, senza notificare le menzioni."""
    channel = guild.get_channel(channel_id)
    if isinstance(channel, discord.TextChannel):
        kwargs = {"file": file} if file else {}
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none(), **kwargs)
    else:
        print(f"Canale di log {channel_id} non trovato in {guild.name}")
