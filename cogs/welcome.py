"""Messaggio di benvenuto per i nuovi membri → WELCOME_CHANNEL_ID"""
from pathlib import Path

import discord
from discord.ext import commands

from config import WELCOME_CHANNEL_ID
from utils import database as db

WELCOME_GIF = Path(__file__).parent.parent / "assets" / "welcome.gif"
WELCOME_COLOR = discord.Color.from_rgb(161, 92, 246)  # viola della barra laterale
SEPARATOR = "─" * 18
BLANK = "\u200b"  # riga vuota "invisibile": Discord altrimenti elimina le righe vuote consecutive

# Testi del messaggio (segnaposto disponibili: {mention} {name} {server} {count})
WELCOME_CONTENT = "Benvenuto {mention}!"
WELCOME_TITLE = "✦ BENVENUTO NELLA SOUL SOCIETY"
WELCOME_DESCRIPTION = "\n".join([
    SEPARATOR,
    "",
    "✦ Benvenuto/a {mention} nella Soul Society",
    BLANK,
    BLANK,
    "💜 **Siamo felici di averti qui!**",
    "Esplora la community, conosci nuovi amici",
    "e goditi la tua permanenza.",
    "",
    SEPARATOR,
])


class Welcome(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def build_message(member: discord.Member) -> tuple[str, discord.Embed, discord.File]:
        values = {
            "mention": member.mention,
            "name": member.display_name,
            "server": member.guild.name,
            "count": member.guild.member_count,
        }
        embed = discord.Embed(
            title=WELCOME_TITLE.format(**values),
            description=WELCOME_DESCRIPTION.format(**values),
            color=WELCOME_COLOR,
        )
        embed.add_field(name="✦ MEMBER NUMBER", value=f"`{member.guild.member_count}`", inline=True)
        embed.add_field(name="✦ NEW MEMBER", value=member.mention, inline=True)
        embed.set_thumbnail(url=member.display_avatar.url)
        file = discord.File(WELCOME_GIF, filename="welcome.gif")
        embed.set_image(url="attachment://welcome.gif")
        return WELCOME_CONTENT.format(**values), embed, file

    async def send_welcome(self, member: discord.Member) -> bool:
        if WELCOME_CHANNEL_ID is None:
            return False
        channel = member.guild.get_channel(WELCOME_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            print(f"Canale di benvenuto {WELCOME_CHANNEL_ID} non trovato in {member.guild.name}")
            return False
        content, embed, file = self.build_message(member)
        # La menzione nel testo sopra l'embed fa arrivare la notifica al nuovo membro
        await channel.send(content=content, embed=embed, file=file)
        return True

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot or db.get_permaban(member.guild.id, member.id):
            return  # chi è in permaban e rientra non riceve il benvenuto
        await self.send_welcome(member)


async def setup(bot: commands.Bot):
    await bot.add_cog(Welcome(bot))
