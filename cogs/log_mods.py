"""Log dal registro di controllo delle azioni fatte SENZA il bot (menu di Discord, altri bot)
→ LOG_MODS_CHANNEL_ID

Le azioni fatte con i comandi del bot (/ban, /kick, /timeout, ...) sono già registrate dai comandi
stessi, quindi qui vengono ignorate per non avere doppioni.
"""
import discord
from discord.ext import commands

from config import LOG_MODS_CHANNEL_ID
from utils.moderation import NO_REASON, mod_embed, send_mod_log


class LogMods(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def resolve_user(self, guild: discord.Guild, target) -> discord.abc.User | None:
        """Il bersaglio del registro può essere un oggetto parziale: recuperiamo l'utente completo."""
        if isinstance(target, (discord.Member, discord.User)):
            return target
        if target is None:
            return None
        user = guild.get_member(target.id) or self.bot.get_user(target.id)
        if user is None:
            try:
                user = await self.bot.fetch_user(target.id)
            except discord.HTTPException:
                return None
        return user

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        if LOG_MODS_CHANNEL_ID is None or entry.user_id == self.bot.user.id:
            return

        action = entry.action
        reason = entry.reason or NO_REASON

        if action == discord.AuditLogAction.ban:
            title, extra = "Member banned", [f"**Reason:** {reason}"]
        elif action == discord.AuditLogAction.unban:
            title, extra = "Member unbanned", [f"**Reason:** {reason}"]
        elif action == discord.AuditLogAction.kick:
            title, extra = "Member kicked", [f"**Reason:** {reason}"]
        elif action == discord.AuditLogAction.member_update and hasattr(entry.after, "timed_out_until"):
            until = entry.after.timed_out_until
            if until is not None:
                title = "Member timed out"
                extra = [f"**Reason:** {reason}", f"**Expires:** {discord.utils.format_dt(until, 'R')}"]
            else:
                title, extra = "Timeout removed", [f"**Reason:** {reason}"]
        else:
            return

        user = await self.resolve_user(entry.guild, entry.target)
        if user is None:
            return
        embed = mod_embed(title, user, entry.user, extra)
        await send_mod_log(entry.guild, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogMods(bot))
