"""Log dei ruoli → LOG_ROLES_CHANNEL_ID

Ruoli dati/tolti ai membri, ruoli creati, eliminati e modificati, con il moderatore dal registro di controllo.
"""
import discord
from discord.ext import commands

from config import LOG_ROLES_CHANNEL_ID
from utils import audit
from utils.embeds import make_embed, send_log
from utils.permissions_diff import role_permission_lines


# --- Embed (usati anche dal modulo testing) ---

def role_list(roles: list[discord.Role]) -> str:
    return ", ".join(r.mention for r in roles)


def member_roles_embed(member: discord.Member, added: list[discord.Role], removed: list[discord.Role],
                       entry: discord.AuditLogEntry | None) -> discord.Embed:
    lines = [f"**User:** {member.mention} (`{member.name}`)"]
    if added:
        lines.append(f"**Roles added:** {role_list(added)}")
    if removed:
        lines.append(f"**Roles removed:** {role_list(removed)}")
    lines.append(audit.moderator_line(entry))
    if entry and entry.reason:
        lines.append(f"**Reason:** {entry.reason}")
    return make_embed("Member roles updated", lines, thumbnail_url=member.display_avatar.url)


def role_line(role: discord.Role) -> str:
    return f"**Role:** {role.mention} (`{role.name}`)"


def role_created_embed(role: discord.Role, entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Role created", [role_line(role), f"**ID:** `{role.id}`", audit.moderator_line(entry)])


def role_deleted_embed(role: discord.Role, entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Role deleted", [f"**Role:** `{role.name}`", f"**ID:** `{role.id}`", audit.moderator_line(entry)])


def role_changes(before: discord.Role, after: discord.Role) -> list[str]:
    """Righe con le modifiche di un ruolo (la posizione è esclusa: cambia a ogni riordino)."""
    lines = []
    if before.name != after.name:
        lines.append(f"**Name:** {before.name} → {after.name}")
    if before.color != after.color:
        lines.append(f"**Color:** `{before.color}` → `{after.color}`")
    if before.permissions != after.permissions:
        lines += role_permission_lines(before.permissions, after.permissions)
    if before.hoist != after.hoist:
        lines.append(f"**Shown separately:** {'Yes' if after.hoist else 'No'}")
    if before.mentionable != after.mentionable:
        lines.append(f"**Mentionable:** {'Yes' if after.mentionable else 'No'}")
    if before.display_icon != after.display_icon:
        lines.append("**Icon:** Updated")
    return lines


def role_updated_embed(role: discord.Role, changes: list[str], entry: discord.AuditLogEntry | None) -> discord.Embed:
    return make_embed("Role updated", [f"**Role:** {role.mention}", *changes, audit.moderator_line(entry)])


class LogRoles(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_ROLES_CHANNEL_ID is not None:
            await send_log(guild, LOG_ROLES_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        if not added and not removed:
            return
        entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.member_role_update)
        await self.send(after.guild, member_roles_embed(after, added, removed, entry))

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        entry = await audit.find_recent(role.guild.id, role.id, discord.AuditLogAction.role_create)
        await self.send(role.guild, role_created_embed(role, entry))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        entry = await audit.find_recent(role.guild.id, role.id, discord.AuditLogAction.role_delete)
        await self.send(role.guild, role_deleted_embed(role, entry))

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        changes = role_changes(before, after)
        if not changes:
            return
        entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.role_update)
        await self.send(after.guild, role_updated_embed(after, changes, entry))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogRoles(bot))
