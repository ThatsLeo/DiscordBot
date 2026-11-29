"""Log dei membri → LOG_MEMBERS_CHANNEL_ID

Entrate (con l'invito usato), uscite, kick, ban, timeout, cambi di nickname, nome utente e avatar,
con il moderatore preso dal registro di controllo.
"""
import datetime

import discord
from discord.ext import commands

from config import LOG_MEMBERS_CHANNEL_ID
from utils import audit
from utils.embeds import make_embed, send_log
from utils.invite_tracker import InviteInfo, tracker
from utils.music_profile import is_music_profile_change

NOT_IDENTIFIED = "Not identified"


# --- Embed (usati anche dal modulo testing) ---

def user_line(user: discord.abc.User) -> str:
    return f"**User:** {user.mention} (`{user.name}`)"


def moderator_line(moderator: discord.abc.User | None) -> str:
    return f"**Moderator:** {moderator.mention} (`{moderator.name}`)" if moderator else f"**Moderator:** {NOT_IDENTIFIED}"


def invite_line(invite: InviteInfo | None, certain: bool = True) -> str:
    if invite is None:
        return "**Invite:** Not identified"
    by = f" · created by {invite.inviter.mention} (`{invite.inviter.name}`)" if invite.inviter else " · vanity URL"
    guess = " *(probabile)*" if not certain else ""
    uses = f" · uses {invite.uses}" + (f"/{invite.max_uses}" if invite.max_uses else "")
    return f"**Invite:** `{invite.code}`{by}{uses}{guess}"


def member_joined_embed(member: discord.Member, invite: str | None = None) -> discord.Embed:
    lines = [
        user_line(member),
        f"**Account created:** {discord.utils.format_dt(member.created_at, 'F')}",
        f"**Joined server:** {discord.utils.format_dt(member.joined_at or discord.utils.utcnow(), 'F')}",
        f"**Members:** {member.guild.member_count}",
    ]
    if invite:
        lines.append(invite)
    return make_embed("Member joined", lines, thumbnail_url=member.display_avatar.url)


def member_removed_embed(member: discord.abc.User, guild: discord.Guild, title: str,
                         moderator: discord.abc.User | None, reason: str | None = None) -> discord.Embed:
    """title: "Member left" | "Member kicked" | "Member banned"."""
    lines = [
        user_line(member),
        f"**User ID:** `{member.id}`",
        f"**Members remaining:** {guild.member_count}",
        moderator_line(moderator),
    ]
    if reason:
        lines.append(f"**Reason:** {reason}")
    return make_embed(title, lines, thumbnail_url=member.display_avatar.url)


def removal_title(kick_entry: discord.AuditLogEntry | None, ban_entry: discord.AuditLogEntry | None) -> str:
    """Uscita volontaria, kick o ban, in base alle voci del registro di controllo."""
    return "Member kicked" if kick_entry else "Member banned" if ban_entry else "Member left"


def nickname_embed(member: discord.Member, before: str | None, after: str | None,
                   moderator: discord.abc.User | None) -> discord.Embed:
    lines = [
        user_line(member),
        f"**Nickname before:** {before or 'None'}",
        f"**Nickname now:** {after or 'None'}",
        moderator_line(moderator),
    ]
    return make_embed("Member updated", lines, thumbnail_url=member.display_avatar.url)


def user_updated_embed(user: discord.abc.User, changes: list[str]) -> discord.Embed:
    return make_embed("User updated", [user_line(user), *changes], thumbnail_url=user.display_avatar.url)


def user_changes(before: discord.abc.User, after: discord.abc.User) -> list[str]:
    lines = []
    if before.name != after.name:
        lines.append(f"**Username:** {before.name} → {after.name}")
    if before.global_name != after.global_name:
        lines.append(f"**Display name:** {before.global_name or 'None'} → {after.global_name or 'None'}")
    if before.avatar != after.avatar:
        lines.append(f"**Avatar:** Updated ([old]({before.display_avatar.url}) → [new]({after.display_avatar.url}))")
    return lines


def timeout_embed(member: discord.Member, until: datetime.datetime | None,
                  moderator: discord.abc.User | None) -> discord.Embed:
    if until:
        title, timeout = "Member timed out", f"until {discord.utils.format_dt(until, 'F')}"
    else:
        title, timeout = "Member timeout removed", "removed"
    lines = [user_line(member), f"**Timeout:** {timeout}", moderator_line(moderator)]
    return make_embed(title, lines, thumbnail_url=member.display_avatar.url)


class LogMembers(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_MEMBERS_CHANNEL_ID is not None:
            await send_log(guild, LOG_MEMBERS_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        audit.remember(entry)

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await tracker.load(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        tracker.add(invite)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        tracker.remove(invite)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        invite, certain = await tracker.find_used(member.guild)
        await self.send(member.guild, member_joined_embed(member, invite_line(invite, certain)))

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        changes = user_changes(before, after)
        if not changes or after.bot:
            return
        for guild in self.bot.guilds:
            if guild.get_member(after.id):
                await self.send(guild, user_updated_embed(after, changes))

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        guild = member.guild
        # Uscita volontaria, kick o ban? Lo dice il registro di controllo
        kick = await audit.find_recent(guild.id, member.id, discord.AuditLogAction.kick)
        ban = None if kick else await audit.find_recent(guild.id, member.id, discord.AuditLogAction.ban, wait=False)
        entry = kick or ban
        title = removal_title(kick, ban)
        await self.send(guild, member_removed_embed(
            member, guild, title, entry.user if entry else None, entry.reason if entry else None
        ))

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        music = is_music_profile_change(after, before.nick, after.nick)  # nome/immagine automatici della musica
        if before.nick != after.nick and not music:
            entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.member_update,
                                            attribute="nick")
            await self.send(after.guild, nickname_embed(after, before.nick, after.nick, entry.user if entry else None))

        if before.guild_avatar != after.guild_avatar and not music:
            await self.send(after.guild, user_updated_embed(after, ["**Server avatar:** Updated"]))

        if before.timed_out_until != after.timed_out_until:
            entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.member_update,
                                            attribute="timed_out_until")
            until = after.timed_out_until  # None = timeout rimosso
            await self.send(after.guild, timeout_embed(after, until, entry.user if entry else None))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogMembers(bot))
