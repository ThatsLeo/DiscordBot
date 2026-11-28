"""Log degli inviti creati e cancellati → LOG_INVITE_CHANNEL_ID"""
import discord
from discord.ext import commands

from config import LOG_INVITE_CHANNEL_ID
from utils.embeds import channel_line, make_embed, send_log


class LogInvite(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def invite_channel(invite: discord.Invite) -> discord.abc.GuildChannel | None:
        # invite.channel può essere un oggetto parziale: recuperiamo il canale completo dal server
        if invite.guild is None or invite.channel is None:
            return None
        return invite.guild.get_channel(invite.channel.id)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if LOG_INVITE_CHANNEL_ID is None or not isinstance(invite.guild, discord.Guild):
            return
        inviter = invite.inviter
        uses_limit = str(invite.max_uses) if invite.max_uses else "Unlimited"
        expires = discord.utils.format_dt(invite.expires_at, "R") if invite.expires_at else "Never"
        lines = [
            f"**Code:** `{invite.code}`",
            channel_line("Channel", self.invite_channel(invite), invite.channel and invite.channel.id),
            f"**Created by:** {inviter.mention} (`{inviter.name}`)" if inviter else "**Created by:** *(sconosciuto)*",
            f"**Uses limit:** {uses_limit}",
            f"**Expires:** {expires}",
        ]
        embed = make_embed(
            "Invite created",
            lines,
            timestamp=invite.created_at,
            thumbnail_url=inviter.display_avatar.url if inviter else None,
        )
        await send_log(invite.guild, LOG_INVITE_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if LOG_INVITE_CHANNEL_ID is None or not isinstance(invite.guild, discord.Guild):
            return
        lines = [
            f"**Code:** `{invite.code}`",
            channel_line("Channel", self.invite_channel(invite), invite.channel and invite.channel.id),
        ]
        embed = make_embed("Invite deleted", lines)
        await send_log(invite.guild, LOG_INVITE_CHANNEL_ID, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogInvite(bot))
