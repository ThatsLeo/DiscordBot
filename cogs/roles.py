"""/assegna: dà o toglie un ruolo a un membro.

I ruoli warn non si gestiscono da qui (servono /warn e /unwarn, che calcolano scadenze e database).
Il cambio di ruolo viene registrato da log-ruoli (cogs/log_roles.py) con il motivo.
"""
import discord
from discord import app_commands
from discord.ext import commands

from config import WARN_1_ROLE_ID, WARN_2_ROLE_ID
from utils.help_docs import doc
from utils.moderation import mod_embed

WARN_ROLE_IDS = {WARN_1_ROLE_ID, WARN_2_ROLE_ID}


def check_role(interaction: discord.Interaction, member: discord.Member, role: discord.Role) -> str | None:
    """Restituisce un messaggio d'errore se il ruolo non può essere dato/tolto, altrimenti None."""
    moderator = interaction.user
    guild = interaction.guild
    is_owner = moderator.id == guild.owner_id
    if role.is_default():
        return "Non si può assegnare il ruolo @everyone."
    if role.managed:
        return f"{role.mention} è gestito da un bot o da un'integrazione (es. booster): Discord non permette di assegnarlo."
    if role.id in WARN_ROLE_IDS:
        return "I ruoli warn si gestiscono con `/warn` e `/unwarn`, così scadenze e database restano corretti."
    if not is_owner and role >= moderator.top_role:
        return f"Non puoi gestire {role.mention}: è uguale o superiore al tuo ruolo più alto."
    if role >= guild.me.top_role:
        return f"Il mio ruolo è sotto {role.mention}: sposta il ruolo del bot più in alto."
    if role.permissions.administrator and not moderator.guild_permissions.administrator:
        return f"{role.mention} ha i permessi da amministratore: può assegnarlo solo un amministratore."
    if not is_owner and member != moderator and member.top_role >= moderator.top_role:
        return "Non puoi cambiare i ruoli di un membro con un ruolo uguale o superiore al tuo."
    return None


# --- Embed (usato anche dal modulo testing) ---

def role_assigned_embed(member: discord.Member, moderator: discord.abc.User, role: discord.Role, added: bool,
                        reason: str | None = None) -> discord.Embed:
    lines = [f"**Role:** {role.mention} (`{role.name}`)"]
    if reason:
        lines.append(f"**Reason:** {reason}")
    return mod_embed("Role added" if added else "Role removed", member, moderator, lines)


class Roles(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="assegna", description="Dà o toglie un ruolo a un membro",
        extras=doc("Moderazione", "Dà (azione Assegna) o toglie (azione Rimuovi) un ruolo a un membro. "
                                  "La modifica finisce anche in `LOG_ROLES_CHANNEL_ID` con il motivo.",
                   notes=["Puoi gestire solo ruoli più in basso del tuo ruolo più alto (e di quello del bot).",
                          "I ruoli con permessi da amministratore li può assegnare solo un amministratore.",
                          "Non funziona con @everyone, con i ruoli dei bot/booster e con i ruoli warn "
                          "(per quelli usa /warn e /unwarn).",
                          "Se il membro ha già il ruolo (o non ce l'ha, per Rimuovi) il bot te lo segnala."],
                   examples=["/assegna user:@Mario role:@VIP action:Assegna",
                             "/assegna user:@Mario role:@VIP action:Rimuovi reason:fine evento"]),
    )
    @app_commands.describe(
        user="Il membro",
        role="Il ruolo da dare o togliere",
        action="Assegna o Rimuovi (predefinito Assegna)",
        reason="Motivo (facoltativo, compare nei log)",
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="Assegna", value="add"),
        app_commands.Choice(name="Rimuovi", value="remove"),
    ])
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.checks.bot_has_permissions(manage_roles=True)
    async def assegna(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        role: discord.Role,
        action: app_commands.Choice[str] | None = None,
        reason: str | None = None,
    ):
        add = action is None or action.value == "add"
        error = check_role(interaction, user, role)
        if error is None and add and role in user.roles:
            error = f"{user.mention} ha già il ruolo {role.mention}."
        if error is None and not add and role not in user.roles:
            error = f"{user.mention} non ha il ruolo {role.mention}."
        if error:
            await interaction.response.send_message(error, ephemeral=True,
                                                    allowed_mentions=discord.AllowedMentions.none())
            return

        audit_reason = f"/assegna di {interaction.user.name}" + (f": {reason}" if reason else "")
        if add:
            await user.add_roles(role, reason=audit_reason)
        else:
            await user.remove_roles(role, reason=audit_reason)
        await interaction.response.send_message(
            embed=role_assigned_embed(user, interaction.user, role, add, reason),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        moderation = self.bot.get_cog("Moderation")
        if moderation:
            await moderation.cog_app_command_error(interaction, error)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Roles(bot))
