"""Comandi di moderazione: /timeout, /untimeout, /ban, /kick, /clear → log in LOG_MODS_CHANNEL_ID"""
import datetime

import discord
from discord import app_commands
from discord.ext import commands

from utils.help_docs import doc

from utils.embeds import make_embed
from utils.moderation import (
    NO_REASON, check_target, mod_embed, permission_names, reply_and_log, send_mod_log, user_line,
)

MAX_TIMEOUT_MINUTES = 40320  # limite di Discord: 28 giorni
BULK_DELETE_MAX_AGE = datetime.timedelta(days=14)  # Discord non cancella in blocco messaggi più vecchi


async def clear_messages(
    channel: discord.TextChannel | discord.Thread | discord.VoiceChannel,
    amount: int,
    user: discord.abc.User | None = None,
    reason: str | None = None,
) -> list[discord.Message]:
    """Cancella gli ULTIMI `amount` messaggi del canale (solo quelli di `user`, se indicato).
    Solo messaggi degli ultimi 14 giorni: Discord non permette di cancellare in blocco quelli più vecchi."""
    matched = 0

    def check(message: discord.Message) -> bool:
        nonlocal matched
        if matched >= amount or (user is not None and message.author.id != user.id):
            return False
        matched += 1
        return True

    return await channel.purge(
        # Con il filtro utente scorriamo più messaggi per trovarne abbastanza di quell'utente
        limit=amount if user is None else 500,
        check=check,
        after=discord.utils.utcnow() - BULK_DELETE_MAX_AGE,
        # IMPORTANTE: con `after` discord.py partirebbe dal messaggio più vecchio; vogliamo i più recenti
        oldest_first=False,
        reason=reason,
    )


# --- Embed dei comandi (usati anche dal modulo testing) ---

def timeout_applied_embed(user: discord.abc.User, moderator: discord.abc.User, minutes: int, reason: str,
                          expires_at: datetime.datetime) -> discord.Embed:
    return mod_embed("Member timed out", user, moderator, [
        f"**Duration:** {minutes} min",
        f"**Reason:** {reason}",
        f"**Expires:** {discord.utils.format_dt(expires_at, 'R')}",
    ])


def timeout_removed_embed(user: discord.abc.User, moderator: discord.abc.User, reason: str) -> discord.Embed:
    return mod_embed("Timeout removed", user, moderator, [f"**Reason:** {reason}"])


def ban_embed(user: discord.abc.User, moderator: discord.abc.User, reason: str, delete_days: int) -> discord.Embed:
    return mod_embed("Member banned", user, moderator, [
        f"**Reason:** {reason}",
        f"**Messages deleted:** {delete_days} days" if delete_days else "**Messages deleted:** none",
    ])


def kick_embed(user: discord.abc.User, moderator: discord.abc.User, reason: str) -> discord.Embed:
    return mod_embed("Member kicked", user, moderator, [f"**Reason:** {reason}"])


def cleared_embed(moderator: discord.abc.User, channel: discord.abc.GuildChannel, count: int,
                  user: discord.abc.User | None = None) -> discord.Embed:
    lines = [
        user_line("Moderator", moderator),
        f"**Channel:** {channel.mention} (`{channel.name}`)",
        f"**Messages deleted:** {count}",
    ]
    if user is not None:
        lines.append(user_line("Filtered user", user))
    return make_embed("Messages cleared", lines)


def audit_reason(interaction: discord.Interaction, reason: str) -> str:
    """Motivo salvato nel registro di controllo, con il nome del moderatore."""
    return f"{interaction.user.name}: {reason}"


class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # --- /timeout ---

    @app_commands.command(name="timeout", description="Mette un membro in timeout: non può scrivere né entrare nei vocali",
        extras=doc("Moderazione", "Mette un membro in timeout per i minuti indicati: non può scrivere, reagire, aprire thread "
                   "né entrare nei canali vocali. Se è in un canale vocale viene disconnesso. "
                   "Il timeout finisce da solo allo scadere.",
        notes=["Durata da 1 a 40320 minuti (28 giorni). 60 = 1 ora, 1440 = 1 giorno, 10080 = 1 settimana.",
               "Bloccato su: te stesso, il bot, il proprietario, gli amministratori e chi ha un ruolo pari o "
               "superiore al tuo o a quello del bot.",
               "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
        examples=["/timeout user:@Mario minutes:60 reason:spam",
                  "/timeout user:@Mario minutes:1440 reason:insulti"]),
    )
    @app_commands.describe(
        user="Il membro da mettere in timeout",
        minutes="Durata in minuti (max 40320 = 28 giorni)",
        reason="Motivo del timeout",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def timeout(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        minutes: app_commands.Range[int, 1, MAX_TIMEOUT_MINUTES],
        reason: str,
    ):
        error = check_target(interaction, user, timeout=True)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        duration = datetime.timedelta(minutes=minutes)
        expires_at = discord.utils.utcnow() + duration
        await user.timeout(duration, reason=audit_reason(interaction, reason))

        # Se era in un canale vocale, lo disconnettiamo (il timeout impedisce solo di rientrare)
        if user.voice and user.voice.channel:
            try:
                await user.move_to(None, reason="Timeout")
            except discord.Forbidden:
                pass  # manca il permesso "Sposta membri": il timeout resta comunque attivo

        embed = timeout_applied_embed(user, interaction.user, minutes, reason, expires_at)
        await reply_and_log(interaction, embed)

    # --- /untimeout ---

    @app_commands.command(name="untimeout", description="Rimuove il timeout da un membro",
        extras=doc("Moderazione", "Toglie subito il timeout a un membro.",
        notes=["Il motivo è facoltativo (predefinito: \"Nessun motivo\").",
               "Se il membro non è in timeout il bot te lo segnala.",
               "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
        examples=["/untimeout user:@Mario", "/untimeout user:@Mario reason:chiarito in privato"]),
    )
    @app_commands.describe(user="Il membro a cui togliere il timeout", reason="Motivo (facoltativo)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def untimeout(self, interaction: discord.Interaction, user: discord.Member, reason: str = NO_REASON):
        if not user.is_timed_out():
            await interaction.response.send_message(f"{user.mention} non è in timeout.", ephemeral=True)
            return
        error = check_target(interaction, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        await user.timeout(None, reason=audit_reason(interaction, reason))

        embed = timeout_removed_embed(user, interaction.user, reason)
        await reply_and_log(interaction, embed)

    # --- /ban ---

    @app_commands.command(name="ban", description="Banna un utente dal server (anche se non è nel server)",
        extras=doc("Moderazione", "Banna un utente in modo permanente. Funziona anche con chi non è più nel server: "
                   "nel campo user incolla il suo ID. Può cancellare i suoi messaggi degli ultimi 0-7 giorni.",
        notes=["Per i ban del sistema disciplinare usa /warn: al 3° warn il Permaban parte da solo.",
               "Se l'utente è già bannato il bot te lo segnala.",
               "Bloccato su te stesso, il bot, il proprietario e chi ha un ruolo pari o superiore al tuo o "
               "a quello del bot.",
               "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
        examples=["/ban user:@Mario reason:raid", "/ban user:@Mario reason:spam delete_days:1"]),
    )
    @app_commands.describe(
        user="L'utente da bannare",
        reason="Motivo del ban",
        delete_days="Giorni di messaggi da cancellare (0-7, predefinito 0)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    async def ban(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        reason: str,
        delete_days: app_commands.Range[int, 0, 7] = 0,
    ):
        # Se è nel server controlliamo ruoli e gerarchia; altrimenti solo i casi base
        member = interaction.guild.get_member(user.id)
        if member is not None:
            error = check_target(interaction, member)
        elif user.id == interaction.user.id:
            error = "Non puoi usare questo comando su te stesso."
        else:
            error = None
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        try:
            await interaction.guild.fetch_ban(user)
            await interaction.response.send_message(f"{user.mention} è già bannato.", ephemeral=True)
            return
        except discord.NotFound:
            pass

        await interaction.guild.ban(
            user,
            reason=audit_reason(interaction, reason),
            delete_message_seconds=delete_days * 86400,
        )

        embed = ban_embed(user, interaction.user, reason, delete_days)
        await reply_and_log(interaction, embed)

    # --- /kick ---

    @app_commands.command(name="kick", description="Espelle un membro dal server (potrà rientrare con un invito)",
        extras=doc("Moderazione", "Espelle un membro dal server: potrà rientrare con un nuovo invito.",
        notes=["Stessi controlli di ruolo di /ban.",
               "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
        examples=["/kick user:@Mario reason:comportamento non consono"]),
    )
    @app_commands.describe(user="Il membro da espellere", reason="Motivo dell'espulsione")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    @app_commands.checks.has_permissions(kick_members=True)
    @app_commands.checks.bot_has_permissions(kick_members=True)
    async def kick(self, interaction: discord.Interaction, user: discord.Member, reason: str):
        error = check_target(interaction, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        await user.kick(reason=audit_reason(interaction, reason))

        embed = kick_embed(user, interaction.user, reason)
        await reply_and_log(interaction, embed)

    # --- /clear ---

    @app_commands.command(name="clear", description="Cancella gli ultimi messaggi del canale (max 100)",
        extras=doc("Moderazione", "Cancella gli ultimi messaggi del canale in cui sei. Con il parametro user cancella "
                   "solo gli ultimi messaggi di quell'utente.",
        notes=["Massimo 100 messaggi per volta.",
               "Solo messaggi degli ultimi 14 giorni (limite di Discord per le cancellazioni in blocco).",
               "La risposta la vedi solo tu; il riepilogo va in `LOG_MODS_CHANNEL_ID`."],
        examples=["/clear amount:20", "/clear amount:10 user:@Mario"]),
    )
    @app_commands.describe(
        amount="Quanti messaggi cancellare (1-100)",
        user="Cancella solo i messaggi di questo utente (facoltativo)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.checks.bot_has_permissions(manage_messages=True, read_message_history=True)
    async def clear(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 100],
        user: discord.User | None = None,
    ):
        channel = interaction.channel
        if not hasattr(channel, "purge"):
            await interaction.response.send_message("Non posso cancellare messaggi in questo canale.", ephemeral=True)
            return

        # Rispondiamo SUBITO con un messaggio vero (non "sta pensando…"): la cancellazione in blocco nello
        # stesso canale può far perdere al client il messaggio di attesa ("l'applicazione non ha risposto")
        await interaction.response.send_message("🧹 Cancellazione in corso…", ephemeral=True)

        deleted = await clear_messages(channel, amount, user, reason=f"/clear di {interaction.user.name}")

        if not deleted:
            await interaction.edit_original_response(
                content="Nessun messaggio da cancellare (i messaggi più vecchi di 14 giorni non si possono "
                        "cancellare in blocco)."
            )
            return

        embed = cleared_embed(interaction.user, channel, len(deleted), user)
        await interaction.edit_original_response(content=None, embed=embed, allowed_mentions=discord.AllowedMentions.none())
        await send_mod_log(interaction.guild, embed)

    # --- Gestione errori dei comandi ---

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            message = f"Non hai i permessi per usare questo comando (serve {permission_names(error.missing_permissions)})."
        elif isinstance(error, app_commands.BotMissingPermissions):
            message = f"Mi manca il permesso {permission_names(error.missing_permissions)} in questo server o canale."
        elif isinstance(error, app_commands.CommandInvokeError) and isinstance(error.original, discord.Forbidden):
            message = "Discord ha rifiutato l'azione: controlla che il ruolo del bot sia sopra quello del membro."
        else:
            message = "Si è verificato un errore durante l'esecuzione del comando."
            print(f"Errore in /{interaction.command.name if interaction.command else '?'}: {error!r}")
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
