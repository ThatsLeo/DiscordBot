"""Log dei thread creati, modificati (nome, archiviato, bloccato, slowmode) e cancellati → LOG_THREAD_CHANNEL_ID"""
import discord
from discord.ext import commands

from config import LOG_THREAD_CHANNEL_ID
from utils import audit
from utils.embeds import channel_line, make_embed, send_log


# --- Embed (usati anche dal modulo testing) ---

def thread_changes(before: discord.Thread, after: discord.Thread) -> list[str]:
    lines = []
    if before.name != after.name:
        lines.append(f"**Name:** {before.name} → {after.name}")
    if before.archived != after.archived:
        lines.append(f"**Archived:** {'Yes' if after.archived else 'No'}")
    if before.locked != after.locked:
        lines.append(f"**Locked:** {'Yes' if after.locked else 'No'}")
    if before.slowmode_delay != after.slowmode_delay:
        lines.append(f"**Slowmode (s):** {before.slowmode_delay} → {after.slowmode_delay}")
    if before.auto_archive_duration != after.auto_archive_duration:
        lines.append(f"**Auto archive (min):** {before.auto_archive_duration} → {after.auto_archive_duration}")
    return lines


def thread_updated_embed(thread: discord.Thread, changes: list[str], entry: discord.AuditLogEntry | None,
                         automatic: bool = False) -> discord.Embed:
    lines = [f"**Thread:** {thread.mention} (`{thread.name}`)",
             channel_line("Parent channel", thread.parent, thread.parent_id), *changes]
    lines.append("**Moderator:** Discord (archiviazione automatica)" if automatic else audit.moderator_line(entry))
    return make_embed("Thread updated", lines)


class LogThread(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread):
        if LOG_THREAD_CHANNEL_ID is None:
            return
        lines = [
            f"**Thread:** {thread.mention}",
            f"**Name:** {thread.name}",
            channel_line("Parent channel", thread.parent, thread.parent_id),
            f"**ID:** `{thread.id}`",
        ]
        embed = make_embed("Thread created", lines, timestamp=thread.created_at)
        await send_log(thread.guild, LOG_THREAD_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread):
        if LOG_THREAD_CHANNEL_ID is None:
            return
        changes = thread_changes(before, after)
        if not changes:
            return
        entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.thread_update)
        # Archiviato senza voce nel registro = archiviazione automatica per inattività
        automatic = entry is None and after.archived and not before.archived and len(changes) == 1
        await send_log(after.guild, LOG_THREAD_CHANNEL_ID, thread_updated_embed(after, changes, entry, automatic))

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent):
        # Evento "raw": arriva anche se il thread non era in memoria
        if LOG_THREAD_CHANNEL_ID is None:
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        name = payload.thread.name if payload.thread else "*(sconosciuto)*"
        lines = [
            f"**Thread:** {name}",
            channel_line("Parent channel", guild.get_channel(payload.parent_id), payload.parent_id),
            f"**ID:** `{payload.thread_id}`",
        ]
        embed = make_embed("Thread deleted", lines)
        await send_log(guild, LOG_THREAD_CHANNEL_ID, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogThread(bot))
