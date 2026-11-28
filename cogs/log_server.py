"""Log del server → LOG_SERVER_CHANNEL_ID

Modifiche alle impostazioni del server, emoji e sticker, bot aggiunti, boost, webhook ed eventi programmati,
con il moderatore dal registro di controllo.
"""
import discord
from discord.ext import commands

from config import LOG_SERVER_CHANNEL_ID
from utils import audit
from utils.embeds import make_embed, send_log

# Impostazioni del server da confrontare: attributo → etichetta
GUILD_FIELDS = {
    "name": "Name",
    "description": "Description",
    "verification_level": "Verification level",
    "explicit_content_filter": "Content filter",
    "default_notifications": "Default notifications",
    "afk_channel": "AFK channel",
    "afk_timeout": "AFK timeout (s)",
    "system_channel": "System channel",
    "rules_channel": "Rules channel",
    "public_updates_channel": "Updates channel",
    "vanity_url_code": "Vanity URL",
    "owner_id": "Owner",
    "mfa_level": "2FA for moderation",
    "premium_tier": "Boost level",
    "preferred_locale": "Language",
}
IMAGE_FIELDS = {"icon": "Icon", "banner": "Banner", "splash": "Invite background"}


def fmt_value(value) -> str:
    if value is None or value == "":
        return "None"
    if isinstance(value, discord.abc.GuildChannel):
        return value.mention
    return str(value).replace("_", " ")


# --- Embed (usati anche dal modulo testing) ---

def guild_changes(before: discord.Guild, after: discord.Guild) -> list[str]:
    lines = []
    for attr, label in GUILD_FIELDS.items():
        old, new = getattr(before, attr, None), getattr(after, attr, None)
        if old != new:
            if attr == "owner_id":
                lines.append(f"**{label}:** <@{old}> → <@{new}>")
            else:
                lines.append(f"**{label}:** {fmt_value(old)} → {fmt_value(new)}")
    for attr, label in IMAGE_FIELDS.items():
        if getattr(before, attr) != getattr(after, attr):
            lines.append(f"**{label}:** Updated")
    return lines


def server_updated_embed(guild: discord.Guild, changes: list[str], entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Server updated", [*changes, audit.moderator_line(entry)],
                      thumbnail_url=guild.icon.url if guild.icon else None)


def emoji_embed(title: str, emoji: discord.Emoji | discord.GuildSticker, extra: list[str],
                entry: discord.AuditLogEntry | None) -> discord.Embed:
    shown = str(emoji) if isinstance(emoji, discord.Emoji) and title != "Emoji deleted" else f"`{emoji.name}`"
    label = "Emoji" if isinstance(emoji, discord.Emoji) else "Sticker"
    return make_embed(title, [f"**{label}:** {shown}", f"**ID:** `{emoji.id}`", *extra, audit.moderator_line(entry)],
                      thumbnail_url=emoji.url)


def bot_added_embed(bot_user: discord.abc.User, entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Bot added", [f"**Bot:** {bot_user.mention} (`{bot_user.name}`)", audit.moderator_line(entry)],
                      thumbnail_url=bot_user.display_avatar.url)


def boost_embed(member: discord.Member, boosted: bool) -> discord.Embed:
    lines = [f"**User:** {member.mention} (`{member.name}`)",
             f"**Boosts:** {member.guild.premium_subscription_count} · Level {member.guild.premium_tier}"]
    return make_embed("Member boosted" if boosted else "Boost removed", lines, thumbnail_url=member.display_avatar.url)


WEBHOOK_TITLES = {
    discord.AuditLogAction.webhook_create: "Webhook created",
    discord.AuditLogAction.webhook_update: "Webhook updated",
    discord.AuditLogAction.webhook_delete: "Webhook deleted",
}


def webhook_embed(title: str, name: str | None, channel: discord.abc.GuildChannel | None,
                  entry: discord.AuditLogEntry | None, changes: list[str] | None = None) -> discord.Embed:
    lines = [f"**Webhook:** `{name or 'sconosciuto'}`"]
    if channel is not None:
        lines.append(f"**Channel:** {channel.mention} (`{channel.name}`)")
    lines += changes or []
    lines.append(audit.moderator_line(entry))
    return make_embed(title, lines)


def scheduled_event_embed(title: str, event: discord.ScheduledEvent, changes: list[str] | None = None,
                          entry: discord.AuditLogEntry | None = None) -> discord.Embed:
    where = event.channel.mention if event.channel else (event.location or "None")
    lines = [f"**Event:** {event.name}", f"**Start:** {discord.utils.format_dt(event.start_time, 'F')}",
             f"**Where:** {where}", *(changes or []), audit.moderator_line(entry)]
    return make_embed(title, lines, thumbnail_url=event.cover_image.url if event.cover_image else None)


def scheduled_event_changes(before: discord.ScheduledEvent, after: discord.ScheduledEvent) -> list[str]:
    lines = []
    for attr, label in (("name", "Name"), ("description", "Description"), ("location", "Location"),
                        ("status", "Status")):
        old, new = getattr(before, attr), getattr(after, attr)
        if old != new:
            lines.append(f"**{label}:** {fmt_value(old)} → {fmt_value(new)}")
    if before.start_time != after.start_time:
        lines.append(f"**Start:** {discord.utils.format_dt(before.start_time, 'f')} → "
                     f"{discord.utils.format_dt(after.start_time, 'f')}")
    if before.channel != after.channel:
        lines.append(f"**Channel:** {fmt_value(before.channel)} → {fmt_value(after.channel)}")
    return lines


class LogServer(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_SERVER_CHANNEL_ID is not None:
            await send_log(guild, LOG_SERVER_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        changes = guild_changes(before, after)
        if not changes:
            return
        entry = await audit.find_recent(after.id, after.id, discord.AuditLogAction.guild_update)
        await self.send(after, server_updated_embed(after, changes, entry))

    async def _diff(self, guild: discord.Guild, before, after, kind: str) -> None:
        actions = {
            "Emoji": (discord.AuditLogAction.emoji_create, discord.AuditLogAction.emoji_delete,
                      discord.AuditLogAction.emoji_update),
            "Sticker": (discord.AuditLogAction.sticker_create, discord.AuditLogAction.sticker_delete,
                        discord.AuditLogAction.sticker_update),
        }[kind]
        old = {e.id: e for e in before}
        new = {e.id: e for e in after}
        for item_id in new.keys() - old.keys():
            entry = await audit.find_recent(guild.id, item_id, actions[0])
            await self.send(guild, emoji_embed(f"{kind} created", new[item_id], [], entry))
        for item_id in old.keys() - new.keys():
            entry = await audit.find_recent(guild.id, item_id, actions[1])
            await self.send(guild, emoji_embed(f"{kind} deleted", old[item_id], [], entry))
        for item_id in old.keys() & new.keys():
            if old[item_id].name != new[item_id].name:
                entry = await audit.find_recent(guild.id, item_id, actions[2])
                await self.send(guild, emoji_embed(f"{kind} updated", new[item_id],
                                                   [f"**Name:** {old[item_id].name} → {new[item_id].name}"], entry))

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild: discord.Guild, before, after):
        await self._diff(guild, before, after, "Emoji")

    @commands.Cog.listener()
    async def on_guild_stickers_update(self, guild: discord.Guild, before, after):
        await self._diff(guild, before, after, "Sticker")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.premium_since is None and after.premium_since is not None:
            await self.send(after.guild, boost_embed(after, True))
        elif before.premium_since is not None and after.premium_since is None:
            await self.send(after.guild, boost_embed(after, False))

    @commands.Cog.listener()
    async def on_scheduled_event_create(self, event: discord.ScheduledEvent):
        entry = await audit.find_recent(event.guild.id, event.id, discord.AuditLogAction.scheduled_event_create)
        await self.send(event.guild, scheduled_event_embed("Event created", event, entry=entry))

    @commands.Cog.listener()
    async def on_scheduled_event_delete(self, event: discord.ScheduledEvent):
        entry = await audit.find_recent(event.guild.id, event.id, discord.AuditLogAction.scheduled_event_delete)
        await self.send(event.guild, scheduled_event_embed("Event deleted", event, entry=entry))

    @commands.Cog.listener()
    async def on_scheduled_event_update(self, before: discord.ScheduledEvent, after: discord.ScheduledEvent):
        changes = scheduled_event_changes(before, after)
        if changes:
            entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.scheduled_event_update)
            await self.send(after.guild, scheduled_event_embed("Event updated", after, changes, entry))

    async def log_webhook(self, entry: discord.AuditLogEntry) -> None:
        # Per i webhook i dati utili sono nel registro di controllo (prima/dopo)
        data = entry.after if entry.action != discord.AuditLogAction.webhook_delete else entry.before
        name = getattr(data, "name", None) or getattr(entry.before, "name", None)
        channel = getattr(data, "channel", None)
        channel = entry.guild.get_channel(channel.id) if channel is not None else None
        changes = []
        if entry.action == discord.AuditLogAction.webhook_update:
            if getattr(entry.before, "name", None) != getattr(entry.after, "name", None) and hasattr(entry.after, "name"):
                changes.append(f"**Name:** {entry.before.name} → {entry.after.name}")
            if hasattr(entry.after, "channel"):
                changes.append(f"**Moved to:** {fmt_value(channel)}")
            if hasattr(entry.after, "avatar"):
                changes.append("**Avatar:** Updated")
        await self.send(entry.guild, webhook_embed(WEBHOOK_TITLES[entry.action], name, channel, entry, changes))

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        if entry.action in WEBHOOK_TITLES:
            await self.log_webhook(entry)
            return
        if entry.action != discord.AuditLogAction.bot_add or entry.target is None:
            return
        bot_user = self.bot.get_user(entry.target.id)
        if bot_user is None:
            try:
                bot_user = await self.bot.fetch_user(entry.target.id)
            except discord.HTTPException:
                return
        await self.send(entry.guild, bot_added_embed(bot_user, entry))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogServer(bot))
