"""Funzioni comuni ai comandi di moderazione e al loro log (LOG_MODS_CHANNEL_ID)."""
import discord

from config import LOG_MODS_CHANNEL_ID
from utils.embeds import make_embed, send_log

NO_REASON = "Nessun motivo"

# Nomi italiani dei permessi, per i messaggi d'errore
PERMISSION_NAMES = {
    "moderate_members": "Metti in timeout i membri",
    "ban_members": "Banna membri",
    "kick_members": "Espelli membri",
    "manage_messages": "Gestisci messaggi",
    "read_message_history": "Leggi la cronologia dei messaggi",
    "manage_roles": "Gestisci ruoli",
    "administrator": "Amministratore",
    "manage_channels": "Gestisci canali",
}


def permission_names(perms: list[str]) -> str:
    return ", ".join(f"**{PERMISSION_NAMES.get(p, p)}**" for p in perms)


def check_target(interaction: discord.Interaction, member: discord.Member, *, timeout: bool = False) -> str | None:
    """Restituisce un messaggio d'errore se il membro non può essere sanzionato, altrimenti None."""
    moderator = interaction.user
    guild = interaction.guild
    me = guild.me
    if member == moderator:
        return "Non puoi usare questo comando su te stesso."
    if member == me:
        return "Non posso usare questo comando su me stesso."
    if member.id == guild.owner_id:
        return "Non puoi sanzionare il proprietario del server."
    if timeout and member.guild_permissions.administrator:
        return "Gli amministratori non possono essere messi in timeout."
    if moderator.id != guild.owner_id and member.top_role >= moderator.top_role:
        return "Non puoi sanzionare un membro con un ruolo uguale o superiore al tuo."
    if member.top_role >= me.top_role:
        return "Il mio ruolo è troppo in basso: sposta il ruolo del bot sopra quello del membro."
    return None


def user_line(label: str, user: discord.abc.User | None) -> str:
    if user is None:
        return f"**{label}:** *(sconosciuto)*"
    return f"**{label}:** {user.mention} (`{user.name}`)"


def mod_embed(
    title: str,
    user: discord.abc.User,
    moderator: discord.abc.User | None,
    extra_lines: list[str],
) -> discord.Embed:
    """Embed comune a tutte le azioni di moderazione su un utente (timeout, ban, kick, warn, ...)."""
    lines = [user_line("User", user), user_line("Moderator", moderator), *extra_lines]
    return make_embed(title, lines, thumbnail_url=user.display_avatar.url)


async def send_mod_log(guild: discord.Guild, embed: discord.Embed, *, skip_channel_id: int | None = None) -> None:
    """Invia l'embed nel canale log dei moderatori (se configurato e diverso da skip_channel_id)."""
    if LOG_MODS_CHANNEL_ID is not None and skip_channel_id != LOG_MODS_CHANNEL_ID:
        await send_log(guild, LOG_MODS_CHANNEL_ID, embed)


async def reply_and_log(interaction: discord.Interaction, embed: discord.Embed, *, ephemeral: bool = False) -> None:
    """Risponde al comando e invia lo stesso embed nel canale log dei moderatori."""
    no_pings = discord.AllowedMentions.none()
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=ephemeral, allowed_mentions=no_pings)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=ephemeral, allowed_mentions=no_pings)
    # Se la risposta è visibile ed è già nel canale di log, non la duplichiamo
    await send_mod_log(interaction.guild, embed, skip_channel_id=None if ephemeral else interaction.channel_id)
