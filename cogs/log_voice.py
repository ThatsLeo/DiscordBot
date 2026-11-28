"""Log dei canali vocali → LOG_VOICE_CHANNEL_ID

Entrate, uscite, spostamenti (con chi ha spostato/disconnesso: vedi utils/voice_audit.py), microfono/cuffie (anche
silenziati dallo staff), live e webcam.
"""
import discord
from discord.ext import commands

from config import LOG_VOICE_CHANNEL_ID
from utils import audit
from utils.embeds import make_embed, send_log
from utils.voice_audit import tracker as voice_tracker

# Stati vocali da registrare: attributo → etichetta
STATE_LABELS = {
    "self_mute": "Self mute",
    "self_deaf": "Self deaf",
    "mute": "Server mute",
    "deaf": "Server deaf",
    "self_stream": "Streaming",
    "self_video": "Camera",
}


# --- Embed (usati anche dal modulo testing) ---

def voice_channel_line(label: str, channel: discord.VoiceChannel | discord.StageChannel | None) -> str:
    return f"**{label}:** {channel.mention} (`{channel.name}`)" if channel else f"**{label}:** None"


def users_line(label: str, channel: discord.VoiceChannel | discord.StageChannel | None) -> str:
    if channel is None:
        return f"**{label}:** 0/∞"
    limit = getattr(channel, "user_limit", 0) or "∞"
    return f"**{label}:** {len(channel.members)}/{limit}"


def voice_move_embed(member: discord.Member, before: discord.VoiceChannel | None,
                     after: discord.VoiceChannel | None, moved_by: discord.abc.User | None = None,
                     certain: bool = True) -> discord.Embed:
    if before is None:
        title = "User joined voice channel"
    elif after is None:
        title = "User left voice channel"
    else:
        title = "User switched channel"
    lines = [
        f"**User:** {member.mention} (`{member.name}`)",
        voice_channel_line("Channel", after),
        users_line("Users", after),
        voice_channel_line("Previous channel", before),
        users_line("Previous users", before),
    ]
    if moved_by is not None:
        action = "Disconnected by" if after is None else "Moved by"
        guess = "" if certain else " *(probabile)*"
        lines.append(f"**{action}:** {moved_by.mention} (`{moved_by.name}`){guess}")
    return make_embed(title, lines, thumbnail_url=member.display_avatar.url)


def voice_state_changes(before: discord.VoiceState, after: discord.VoiceState) -> list[str]:
    return [f"**{label}:** {'Enabled' if getattr(after, attr) else 'Disabled'}"
            for attr, label in STATE_LABELS.items() if getattr(before, attr) != getattr(after, attr)]


def voice_state_embed(member: discord.Member, channel: discord.VoiceChannel | None, changes: list[str],
                      entry: discord.AuditLogEntry | None = None) -> discord.Embed:
    lines = [f"**User:** {member.mention} (`{member.name}`)", voice_channel_line("Channel", channel), *changes]
    if entry is not None:
        lines.append(audit.moderator_line(entry))
    return make_embed("Voice state updated", lines, thumbnail_url=member.display_avatar.url)


class LogVoice(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await voice_tracker.snapshot(guild)

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_VOICE_CHANNEL_ID is not None:
            await send_log(guild, LOG_VOICE_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        if member.bot:
            return
        if before.channel != after.channel:
            moved_by, certain = None, True
            if before.channel is not None:  # chi entra in un vocale lo fa sempre da solo
                moved_by, certain = await voice_tracker.find_mover(member.guild, member, after.channel)
            await self.send(member.guild, voice_move_embed(member, before.channel, after.channel, moved_by, certain))
            return

        changes = voice_state_changes(before, after)
        if not changes:
            return
        entry = None
        if before.mute != after.mute or before.deaf != after.deaf:
            # Silenziato dallo staff: cerchiamo chi è stato nel registro di controllo
            entry = await audit.find_recent(member.guild.id, member.id, discord.AuditLogAction.member_update,
                                            predicate=lambda e: hasattr(e.after, "mute") or hasattr(e.after, "deaf"))
        await self.send(member.guild, voice_state_embed(member, after.channel, changes, entry))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogVoice(bot))
