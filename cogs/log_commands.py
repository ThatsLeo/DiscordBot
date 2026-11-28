"""Log dei comandi slash usati → LOG_COMMANDS_CHANNEL_ID"""
import discord
from discord.ext import commands

from config import LOG_COMMANDS_CHANNEL_ID
from utils.embeds import channel_line, make_embed, send_log

USER_LIKE = {discord.AppCommandOptionType.user.value, discord.AppCommandOptionType.mentionable.value}


def format_options(options: list[dict]) -> tuple[str, list[str]]:
    """Dai dati dell'interazione ricava sottocomandi ("ticket close") e parametri ("reason:risolto")."""
    names, params = [], []
    for option in options or []:
        if "options" in option or option.get("type") in (1, 2):  # sottocomando o gruppo
            names.append(option["name"])
            sub_names, sub_params = format_options(option.get("options", []))
            if sub_names:
                names.append(sub_names)
            params += sub_params
        else:
            value = option.get("value")
            if option.get("type") in USER_LIKE:
                value = f"<@{value}>"
            elif option.get("type") == discord.AppCommandOptionType.channel.value:
                value = f"<#{value}>"
            elif option.get("type") == discord.AppCommandOptionType.role.value:
                value = f"<@&{value}>"
            params.append(f"{option['name']}:{value}")
    return " ".join(names), params


def command_text(name: str, options: list[dict]) -> str:
    sub, params = format_options(options)
    return " ".join(part for part in (f"/{name}", sub, *params) if part)


# --- Embed (usato anche dal modulo testing) ---

def command_used_embed(user: discord.abc.User, command: str, channel: discord.abc.GuildChannel | None) -> discord.Embed:
    return make_embed("Command used", [
        f"**User:** {user.mention} (`{user.name}`)",
        f"**Command:** `{command[:900]}`",
        channel_line("Channel", channel),
    ], thumbnail_url=user.display_avatar.url)


class LogCommands(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if (LOG_COMMANDS_CHANNEL_ID is None or interaction.guild is None
                or interaction.type != discord.InteractionType.application_command):
            return
        data = interaction.data or {}
        text = command_text(data.get("name", "?"), data.get("options", []))
        await send_log(interaction.guild, LOG_COMMANDS_CHANNEL_ID,
                       command_used_embed(interaction.user, text, interaction.channel))


async def setup(bot: commands.Bot):
    await bot.add_cog(LogCommands(bot))
