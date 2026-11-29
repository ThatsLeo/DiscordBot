"""Profilo del bot in questo server: /bot-avatar cambia l'immagine del bot SOLO in questo server.

L'immagine e il nome veri del bot (quelli del Developer Portal) non cambiano. Mentre il bot suona musica ha nome
e immagine di un capitano (utils/music_profile.py): in quel caso /bot-avatar non cambia l'immagine subito, ma
quella che il bot rimetterà quando esce dal vocale.
"""
import discord
from discord import app_commands
from discord.ext import commands

from utils import music_profile
from utils.embeds import make_embed
from utils.help_docs import doc

AVATAR_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}  # formati accettati da Discord
MAX_AVATAR_MB = 8


def check_avatar(content_type: str | None, size: int) -> str | None:
    """Errore da mostrare se il file non va bene come immagine del bot, altrimenti None."""
    if (content_type or "").split(";")[0] not in AVATAR_TYPES:
        return "Il file deve essere un'immagine PNG, JPG, GIF o WEBP."
    if size > MAX_AVATAR_MB * 1024 * 1024:
        return f"L'immagine è troppo grande: massimo {MAX_AVATAR_MB} MB."
    return None


def avatar_embed(member: discord.Member, action: str) -> discord.Embed:
    """Messaggio di conferma con l'immagine che il bot ha ora in questo server."""
    embed = make_embed(f"Bot avatar {action}".strip(), [
        f"**Server:** {member.guild.name}",
        f"**Immagine:** {'solo per questo server' if member.guild_avatar else 'quella normale del bot'}",
    ])
    embed.set_thumbnail(url=member.display_avatar.url)
    return embed


class BotProfile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="bot-avatar", description="Cambia l'immagine del bot solo in questo server",
        extras=doc("Server", "Cambia l'immagine del bot solo in questo server, oppure rimette quella normale. "
                             "Senza opzioni mostra l'immagine attuale.",
                   notes=["Il nome e l'immagine veri del bot (Developer Portal) non cambiano.",
                          f"Formati: PNG, JPG, GIF, WEBP; massimo {MAX_AVATAR_MB} MB.",
                          "Discord limita i cambi d'immagine: se ne fai molti di seguito può volerci qualche minuto.",
                          "Mentre il bot suona ha l'immagine di un capitano: la nuova immagine viene messa "
                          "quando esce dal vocale."],
                   examples=["/bot-avatar immagine:<file>", "/bot-avatar ripristina:True", "/bot-avatar"]),
    )
    @app_commands.describe(immagine="Nuova immagine del bot in questo server",
                           ripristina="Rimette l'immagine normale del bot")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def avatar_command(self, interaction: discord.Interaction, immagine: discord.Attachment | None = None,
                             ripristina: bool = False):
        me = interaction.guild.me
        if not ripristina and immagine is None:
            await interaction.response.send_message(embed=avatar_embed(me, ""), ephemeral=True)
            return
        if immagine is not None and not ripristina:
            error = check_avatar(immagine.content_type, immagine.size)
            if error:
                await interaction.response.send_message(error, ephemeral=True)
                return
        if music_profile.has_saved(interaction.guild.id):  # sta suonando con l'immagine di un capitano
            music_profile.update_saved_avatar(interaction.guild.id, None if ripristina else await immagine.read())
            await interaction.response.send_message(
                "Il bot sta suonando con l'immagine di un capitano: la nuova immagine verrà messa quando esce dal "
                "vocale ✅", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if ripristina:
                me = await me.edit(avatar=None) or interaction.guild.me
                action = "reset"
            else:
                me = await me.edit(avatar=await immagine.read()) or interaction.guild.me
                action = "updated"
        except discord.HTTPException as error:
            await interaction.followup.send(f"Discord non ha accettato l'immagine: {error.text or error}", ephemeral=True)
            return
        await interaction.followup.send(embed=avatar_embed(me, action), ephemeral=True)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("Solo gli amministratori possono farlo.", ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(BotProfile(bot))
