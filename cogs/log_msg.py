"""Log dei messaggi cancellati e modificati → LOG_MSG_CHANNEL_ID

- Messaggio cancellato: autore, canale, contenuto, allegati (foto/GIF/video salvati e riallegati al log,
  adesivi) e (se è stato un moderatore) chi l'ha cancellato
- Messaggio cancellato non in memoria (inviato prima dell'avvio del bot): solo canale e ID
- Cancellazione multipla (es. /clear): quanti messaggi, chi, motivo e riepilogo dei testi
- Messaggio modificato: prima e dopo
"""
import datetime

import discord
from discord.ext import commands, tasks

from config import LOG_MSG_CHANNEL_ID
from utils import audit, media_cache
from utils.embeds import channel_line, make_embed, send_log, truncate

BULK_SUMMARY_LINES = 20


# --- Embed (usati anche dal modulo testing) ---

def user_line(author: discord.abc.User) -> str:
    return f"**User:** {author.mention} (`{author.name}`)"


def message_deleted_embed(
    author: discord.abc.User,
    channel: discord.abc.GuildChannel,
    message_id: int,
    content: str,
    attachment_urls: list[str] | None = None,
    deleted_by: discord.abc.User | None = None,
    recovered: list[str] | None = None,
    stickers: list[str] | None = None,
) -> discord.Embed:
    """recovered = nomi dei file salvati e allegati al log; il primo che è un'immagine viene mostrato."""
    lines = [
        user_line(author),
        channel_line("Channel", channel),
        f"**Message ID:** `{message_id}`",
    ]
    if deleted_by is not None:
        lines.append(f"**Deleted by:** {deleted_by.mention} (`{deleted_by.name}`)")
    lines += ["**Content:**", truncate(content)]
    if recovered:
        lines.append(f"**Media recovered:** {len(recovered)} (allegati qui sotto)")
    if attachment_urls:
        lines.append("**Attachments:**")
        lines += attachment_urls
    if stickers:
        lines.append("**Stickers:** " + ", ".join(stickers))
    embed = make_embed("Message deleted", lines, thumbnail_url=author.display_avatar.url)
    image = next((n for n in recovered or [] if n.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))), None)
    if image:
        embed.set_image(url=f"attachment://{image}")
    return embed


def uncached_deleted_embed(channel: discord.abc.GuildChannel | None, channel_id: int, message_id: int,
                           author: discord.abc.User | None = None,
                           deleted_by: discord.abc.User | None = None) -> discord.Embed:
    lines = [user_line(author) if author else "**User:** *(sconosciuto)*",
             channel_line("Channel", channel, channel_id), f"**Message ID:** `{message_id}`"]
    if deleted_by is not None:
        lines.append(f"**Deleted by:** {deleted_by.mention} (`{deleted_by.name}`)")
    lines += ["**Content:**", "*(non disponibile: messaggio inviato prima dell'avvio del bot)*"]
    return make_embed("Message deleted", lines, thumbnail_url=author.display_avatar.url if author else None)


def bulk_deleted_embed(channel: discord.abc.GuildChannel | None, channel_id: int, count: int,
                       messages: list[discord.Message], entry: discord.AuditLogEntry | None) -> discord.Embed:
    lines = [channel_line("Channel", channel, channel_id), f"**Messages deleted:** {count}", audit.moderator_line(entry)]
    if entry and entry.reason:
        lines.append(f"**Reason:** {entry.reason}")
    if messages:
        lines.append(f"**Saved messages:** {len(messages)} of {count}")
        for message in sorted(messages, key=lambda m: m.id)[-BULK_SUMMARY_LINES:]:
            text = (message.content or ("[attachment]" if message.attachments else "[embed]")).replace("\n", " ")
            lines.append(f"• `{message.author.name}`: {text[:120]}")
    return make_embed("Messages bulk deleted", lines)


def message_edited_embed(
    author: discord.abc.User,
    channel: discord.abc.GuildChannel,
    jump_url: str,
    before: str,
    after: str,
    edited_at: datetime.datetime | None = None,
) -> discord.Embed:
    lines = [
        user_line(author),
        channel_line("Channel", channel),
        f"**Message:** [Jump to message]({jump_url})",
        "**Before:**",
        truncate(before),
        "**After:**",
        truncate(after),
    ]
    return make_embed("Message edited", lines, timestamp=edited_at, thumbnail_url=author.display_avatar.url)


class LogMsg(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.media_cleanup.start()

    def cog_unload(self):
        self.media_cleanup.cancel()

    @tasks.loop(minutes=15)
    async def media_cleanup(self):
        media_cache.cleanup()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if self.should_log(message) and message.attachments:
            await media_cache.save(message)

    @staticmethod
    def should_log(message: discord.Message) -> bool:
        return (
            LOG_MSG_CHANNEL_ID is not None
            and message.guild is not None
            and not message.author.bot
            and message.channel.id != LOG_MSG_CHANNEL_ID
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not self.should_log(message):
            return
        # Se l'ha cancellato un moderatore, Discord lo scrive nel registro (bersaglio = autore del messaggio)
        entry = await audit.find_recent(
            message.guild.id, message.author.id, discord.AuditLogAction.message_delete,
            predicate=lambda e: getattr(getattr(e.extra, "channel", None), "id", None) == message.channel.id,
        )
        files = media_cache.files_for_upload(message.id, message.guild.filesize_limit)
        recovered = {f.filename for f in files}
        embed = message_deleted_embed(
            message.author,
            message.channel,
            message.id,
            message.content,
            [a.url for a in message.attachments if a.filename not in recovered],
            entry.user if entry else None,
            [f.filename for f in files],
            [f"[{s.name}]({s.url})" for s in message.stickers],
        )
        channel = message.guild.get_channel(LOG_MSG_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            await channel.send(embed=embed, files=files, allowed_mentions=discord.AllowedMentions.none())
        media_cache.remove(message.id)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        # I messaggi in memoria li gestisce on_message_delete; qui solo quelli che il bot non ha visto
        if (payload.cached_message is not None or payload.guild_id is None or LOG_MSG_CHANNEL_ID is None
                or payload.channel_id == LOG_MSG_CHANNEL_ID):
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        entry = await audit.find_recent(
            guild.id, None, discord.AuditLogAction.message_delete,
            predicate=lambda e: getattr(getattr(e.extra, "channel", None), "id", None) == payload.channel_id,
        )
        author = entry.target if entry and isinstance(entry.target, (discord.User, discord.Member)) else None
        embed = uncached_deleted_embed(guild.get_channel_or_thread(payload.channel_id), payload.channel_id,
                                       payload.message_id, author, entry.user if entry else None)
        await send_log(guild, LOG_MSG_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        if payload.guild_id is None or LOG_MSG_CHANNEL_ID is None or payload.channel_id == LOG_MSG_CHANNEL_ID:
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        entry = await audit.find_recent(guild.id, payload.channel_id, discord.AuditLogAction.message_bulk_delete)
        messages = [m for m in payload.cached_messages if not m.author.bot]
        embed = bulk_deleted_embed(guild.get_channel_or_thread(payload.channel_id), payload.channel_id,
                                   len(payload.message_ids), messages, entry)
        await send_log(guild, LOG_MSG_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        # Discord genera un "edit" anche quando carica l'anteprima di un link: lo ignoriamo
        if not self.should_log(after) or before.content == after.content:
            return
        embed = message_edited_embed(
            after.author, after.channel, after.jump_url, before.content, after.content, after.edited_at
        )
        await send_log(after.guild, LOG_MSG_CHANNEL_ID, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogMsg(bot))
