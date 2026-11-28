"""Log dei canali → LOG_CHANNELS_CHANNEL_ID

Canali e categorie creati, eliminati e modificati, con il moderatore dal registro di controllo.
Le modifiche fatte da altri bot (es. i contatori "Online: 56" che si rinominano di continuo) sono ignorate
se IGNORE_BOT_UPDATES è True; creazioni ed eliminazioni vengono sempre registrate.
"""
import discord
from discord.ext import commands

from config import LOG_CHANNELS_CHANNEL_ID
from utils import audit
from utils.embeds import make_embed, send_log
from utils.permissions_diff import overwrite_lines

IGNORE_BOT_UPDATES = True

CHANNEL_TYPES = {
    discord.ChannelType.text: "Text",
    discord.ChannelType.voice: "Voice",
    discord.ChannelType.category: "Category",
    discord.ChannelType.news: "Announcement",
    discord.ChannelType.stage_voice: "Stage",
    discord.ChannelType.forum: "Forum",
}


# --- Embed (usati anche dal modulo testing) ---

def channel_info(channel: discord.abc.GuildChannel) -> list[str]:
    lines = [f"**Type:** {CHANNEL_TYPES.get(channel.type, str(channel.type).title())}"]
    if channel.category:
        lines.append(f"**Category:** `{channel.category.name}`")
    return lines


def channel_created_embed(channel: discord.abc.GuildChannel, entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Channel created", [
        f"**Channel:** {channel.mention} (`{channel.name}`)", *channel_info(channel), audit.moderator_line(entry),
    ])


def channel_deleted_embed(channel: discord.abc.GuildChannel, entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Channel deleted", [
        f"**Channel:** `{channel.name}`", f"**ID:** `{channel.id}`", *channel_info(channel),
        audit.moderator_line(entry),
    ])


def channel_changes(before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> list[str]:
    """Righe con le modifiche (la posizione è esclusa: cambia a ogni spostamento di altri canali)."""
    lines = []
    if before.name != after.name:
        lines.append(f"**Name:** {before.name} → {after.name}")
    if before.category != after.category:
        old = before.category.name if before.category else "None"
        new = after.category.name if after.category else "None"
        lines.append(f"**Category:** {old} → {new}")
    for attr, label in (("topic", "Topic"), ("slowmode_delay", "Slowmode (s)"), ("nsfw", "NSFW"),
                        ("bitrate", "Bitrate"), ("user_limit", "User limit")):
        old, new = getattr(before, attr, None), getattr(after, attr, None)
        if old != new:
            lines.append(f"**{label}:** {old if old not in (None, '') else 'None'} → {new if new not in (None, '') else 'None'}")
    if before.overwrites != after.overwrites:
        lines += overwrite_lines(before.overwrites, after.overwrites) or ["**Permissions:** Updated"]
    return lines


def channel_updated_embed(channel: discord.abc.GuildChannel, changes: list[str],
                          entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Channel updated", [
        f"**Channel:** {channel.mention} (`{channel.name}`)", *changes, audit.moderator_line(entry),
    ])


class LogChannels(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_CHANNELS_CHANNEL_ID is not None:
            await send_log(guild, LOG_CHANNELS_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        entry = await audit.find_recent(channel.guild.id, channel.id, discord.AuditLogAction.channel_create)
        await self.send(channel.guild, channel_created_embed(channel, entry))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        entry = await audit.find_recent(channel.guild.id, channel.id, discord.AuditLogAction.channel_delete)
        await self.send(channel.guild, channel_deleted_embed(channel, entry))

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        changes = channel_changes(before, after)
        if not changes:
            return
        actions = (discord.AuditLogAction.channel_update, discord.AuditLogAction.overwrite_create,
                   discord.AuditLogAction.overwrite_update, discord.AuditLogAction.overwrite_delete)
        entry = None
        for i, action in enumerate(actions):
            entry = await audit.find_recent(after.guild.id, after.id, action, wait=i == 0)
            if entry:
                break
        if IGNORE_BOT_UPDATES and entry and entry.user and entry.user.bot:
            return
        await self.send(after.guild, channel_updated_embed(after, changes, entry))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogChannels(bot))
