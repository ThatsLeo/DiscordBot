"""/regole: pubblica il regolamento (testo in assets/regole.txt) nel canale dove viene usato."""
import re
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from utils.help_docs import doc

RULES_FILE = Path(__file__).parent.parent / "assets" / "regole.txt"
RULES_TITLE = "𓆩 𝓢𝓞𝓤𝓛 𝓢𝓞𝓒𝓘𝓔𝓣𝓨 𓆪"
RULES_COLOR = discord.Color.from_rgb(161, 92, 246)  # stesso viola del benvenuto
EMBED_MAX_CHARS = 3800  # limite Discord: 4096 caratteri per descrizione


def load_rules_text() -> str:
    text = RULES_FILE.read_text(encoding="utf-8").strip()
    # Il titolo va nel titolo dell'embed, non nel testo
    text = re.sub(rf"^#\s*{re.escape(RULES_TITLE)}\s*", "", text)
    # Titoli delle regole in grassetto: "**1. 𝓔𝓣𝓐̀ 𝓜𝓘𝓝𝓘𝓜𝓐**"
    text = re.sub(r"^(\d+\. .+?)[ \t]*$", r"**\1**", text, flags=re.MULTILINE)
    # Al massimo una riga vuota tra i paragrafi (anche se le righe vuote contengono spazi)
    return re.sub(r"\n[ \t]*(\n[ \t]*)+\n", "\n\n", text)


def build_rules_embeds() -> list[discord.Embed]:
    """Divide il regolamento in più embed (uno per gruppo di regole) senza spezzare le sezioni."""
    text = load_rules_text()
    sections = re.split(r"\n(?=\*\*\d+\. )", text)
    chunks: list[str] = []
    for section in sections:
        if chunks and len(chunks[-1]) + len(section) + 2 <= EMBED_MAX_CHARS:
            chunks[-1] += "\n\n" + section
        else:
            chunks.append(section)
    embeds = [discord.Embed(description=chunk, color=RULES_COLOR) for chunk in chunks]
    embeds[0].title = RULES_TITLE
    return embeds


class Rules(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="regole", description="Pubblica il regolamento del server in questo canale",
        extras=doc("Server", "Pubblica il regolamento ufficiale nel canale in cui usi il comando, diviso in più riquadri. "
              "Il messaggio è inviato dal bot, senza la scritta \"ha usato /regole\".",
        notes=["Il testo è nel file `assets/regole.txt`: per cambiare le regole modifica il file e ripubblica.",
               "Non ha pulsanti: la verifica dei nuovi membri la fa il bot Verifier."],
        examples=["/regole"]),
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def regole(self, interaction: discord.Interaction):
        await interaction.channel.send(embeds=build_rules_embeds(), allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.send_message("Regolamento pubblicato ✅", ephemeral=True)


    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("Solo gli amministratori possono pubblicare il regolamento.",
                                                    ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Rules(bot))
