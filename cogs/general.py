"""Comandi di base: !ciao, !somma, /ping, /saluta"""
import discord
from discord import app_commands
from discord.ext import commands

from utils.help_docs import doc


class General(commands.Cog):
    """Comandi di base."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # --- Comandi con prefisso ---

    @commands.command()
    async def ciao(self, ctx: commands.Context):
        """!ciao"""
        await ctx.send(f"Ciao {ctx.author.mention}!")

    @commands.command()
    async def somma(self, ctx: commands.Context, a: int, b: int):
        """!somma 3 4"""
        await ctx.send(f"{a} + {b} = {a + b}")

    # --- Slash command ---

    @app_commands.command(name="ping", description="Controlla la latenza del bot",
        extras=doc("Generale", "Risponde con la latenza del bot, cioè quanto tempo impiega a comunicare con Discord. "
                "Serve a controllare al volo che il bot sia online.",
        examples=["/ping"]),
    )
    async def ping(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"Pong! {round(self.bot.latency * 1000)} ms"
        )

    @app_commands.command(name="saluta", description="Saluta un utente",
        extras=doc("Generale", "Il bot saluta il membro scelto menzionandolo.",
        notes=["È il comando di esempio del tutorial iniziale."],
        examples=["/saluta utente:@Mario"]),
    )
    @app_commands.describe(utente="Chi vuoi salutare")
    async def saluta(self, interaction: discord.Interaction, utente: discord.Member):
        await interaction.response.send_message(f"👋 Ciao {utente.mention}!")


async def setup(bot: commands.Bot):
    await bot.add_cog(General(bot))
