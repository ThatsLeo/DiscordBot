"""Sistema ticket → canali in TICKET_CATEGORY_ID, log e trascrizioni in LOG_TICKET_CHANNEL_ID

Flusso:
0. A ogni avvio il bot controlla che nel canale TICKET_PANEL_CHANNEL_ID ci sia il pannello: se manca lo
   pubblica, se testi/GIF nel codice sono cambiati cancella il vecchio e ne manda uno nuovo (ensure_panel)
1. /ticket-panel pubblica il pannello con il pulsante "Apri un ticket"
2. Il pulsante chiede il motivo e crea un canale privato visibile solo all'utente e allo staff
   (TICKET_STAFF_ROLE_ID). Un solo ticket aperto per utente.
3. Nel ticket: "Prendi in carico" (solo staff) e "Chiudi" (utente o staff, con conferma)
4. Alla chiusura la conversazione viene salvata in un file .txt inviato nel log, poi il canale viene eliminato

I pulsanti continuano a funzionare anche dopo un riavvio del bot (view persistenti).
"""
import asyncio
import io
import re
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from utils.help_docs import doc

from config import LOG_TICKET_CHANNEL_ID, TICKET_CATEGORY_ID, TICKET_PANEL_CHANNEL_ID, TICKET_STAFF_ROLE_ID
from utils import database as db
from utils.embeds import make_embed, send_log
from utils.moderation import user_line

TICKET_COLOR = discord.Color.from_rgb(155, 92, 255)  # viola del pannello ticket attuale
DELETE_DELAY = 5  # secondi tra la chiusura e l'eliminazione del canale

# Pannello per aprire i ticket (pubblicato in TICKET_PANEL_CHANNEL_ID)
PANEL_COLOR = discord.Color(0xFF85B3)  # rosa
PANEL_TITLE = "🌸 Sportello TICKET — SOUL SOCIETY ✨"
PANEL_DESCRIPTION = (
    "Hai bisogno di una mano, vuoi fare una domanda o chiacchierare con lo staff?\n"
    "Premi il pulsantino qui sotto e apriremo subito una stanza tutta per te! 💌"
)
PANEL_RULES_TITLE = "✨ Piccole Regole"
PANEL_RULES = (
    "🌷 Un solo ticket attivo alla volta\n"
    "🧸 Raccontaci con calma cosa ti serve\n"
    "🍵 Lo staff arriva appena possibile!"
)
PANEL_GIF = Path(__file__).parent.parent / "assets" / "ticket.gif"  # allegata al messaggio (max ~10 MB)
# Stessa GIF rimpicciolita (300 px di larghezza), sotto il motivo nel messaggio di benvenuto del ticket.
# Discord non ingrandisce le immagini piccole: per cambiarne la dimensione si rigenera il file, es.
#   magick assets/ticket.gif -coalesce -resize 300x -layers Optimize assets/ticket_small.gif
TICKET_GIF = Path(__file__).parent.parent / "assets" / "ticket_small.gif"
PANEL_BUTTON_LABEL = "Apri un Ticket"
PANEL_BUTTON_EMOJI = "🎀"


def is_staff(member: discord.Member) -> bool:
    return member.guild_permissions.manage_channels or any(r.id == TICKET_STAFF_ROLE_ID for r in member.roles)


def channel_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:20] or "utente"


def fmt_dt(value: str | None, style: str = "f") -> str:
    dt = db.from_iso(value)
    return discord.utils.format_dt(dt, style) if dt else "-"


# --- Embed (usati anche dal modulo testing) ---

def panel_embed() -> discord.Embed:
    embed = discord.Embed(title=PANEL_TITLE, description=PANEL_DESCRIPTION, color=PANEL_COLOR,
                          timestamp=discord.utils.utcnow())
    embed.add_field(name=PANEL_RULES_TITLE, value=PANEL_RULES, inline=False)
    embed.set_image(url=f"attachment://{PANEL_GIF.name}")
    return embed


def panel_message() -> dict:
    """Tutto ciò che serve per inviare il pannello: channel.send(**panel_message(), view=...)."""
    return {"embed": panel_embed(), "file": discord.File(PANEL_GIF, filename=PANEL_GIF.name)}


def panel_is_current(message: discord.Message) -> bool:
    """Il pannello pubblicato corrisponde a quello attuale del codice? (testi, GIF, pulsante)"""
    if not message.embeds:
        return False
    old, new = message.embeds[0], panel_embed()
    same_fields = [(f.name, f.value) for f in old.fields] == [(f.name, f.value) for f in new.fields]
    buttons = [item for row in message.components for item in getattr(row, "children", [])]
    same_button = any(getattr(b, "label", None) == PANEL_BUTTON_LABEL and str(getattr(b, "emoji", "")) == PANEL_BUTTON_EMOJI
                      for b in buttons)
    # La GIF allegata ha un link di Discord che contiene il nome del file
    same_image = PANEL_GIF.name in (old.image.url or "")
    return (old.title == new.title and old.description == new.description and same_fields and same_image
            and (old.footer.text or None) == (new.footer.text or None) and old.color == new.color and same_button)


def ticket_welcome_embed(ticket_id: int, owner: discord.abc.User, reason: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"✦ TICKET #{ticket_id}",
        description=(
            f"Ciao {owner.mention}, grazie per aver aperto un ticket.\n"
            "Lo staff ti risponderà appena possibile 💜\n\n"
            f"**Motivo:**\n{reason}"
        ),
        color=TICKET_COLOR,
    )
    embed.set_thumbnail(url=owner.display_avatar.url)
    if TICKET_GIF.exists():
        embed.set_image(url=f"attachment://{TICKET_GIF.name}")
    embed.set_footer(text="Usa i pulsanti qui sotto per gestire il ticket")
    return embed


def ticket_welcome_files() -> list[discord.File]:
    """File da allegare al messaggio di benvenuto del ticket (la GIF sotto il motivo)."""
    return [discord.File(TICKET_GIF, filename=TICKET_GIF.name)] if TICKET_GIF.exists() else []


def ticket_opened_log(ticket: dict, owner: discord.abc.User, channel: discord.TextChannel) -> discord.Embed:
    return make_embed("Ticket opened", [
        user_line("User", owner),
        f"**Ticket:** {channel.mention} (`{channel.name}`)",
        f"**ID:** `{ticket['id']}`",
        f"**Reason:** {ticket['reason']}",
    ], thumbnail_url=owner.display_avatar.url)


def ticket_closed_log(ticket: dict, owner: discord.abc.User | None, closer: discord.abc.User,
                      channel_name: str, message_count: int, close_reason: str | None) -> discord.Embed:
    lines = [
        user_line("User", owner),
        user_line("Closed by", closer),
        f"**Claimed by:** <@{ticket['claimed_by']}>" if ticket["claimed_by"] else "**Claimed by:** *(nessuno)*",
        f"**Ticket:** `{channel_name}` · ID `{ticket['id']}`",
        f"**Opened:** {fmt_dt(ticket['created_at'])}",
        f"**Messages:** {message_count}",
        f"**Reason:** {ticket['reason']}",
    ]
    if close_reason:
        lines.append(f"**Close reason:** {close_reason}")
    return make_embed("Ticket closed", lines, thumbnail_url=owner.display_avatar.url if owner else None)


async def build_transcript(channel: discord.TextChannel, ticket: dict) -> tuple[discord.File, int]:
    """Trascrizione .txt di tutti i messaggi del ticket."""
    owner = channel.guild.get_member(ticket["user_id"])
    lines = [
        f"Ticket #{ticket['id']} - {channel.name}",
        f"Aperto da: {owner.name if owner else ticket['user_id']} il {ticket['created_at'][:16].replace('T', ' ')} UTC",
        f"Motivo: {ticket['reason']}",
        "=" * 60,
        "",
    ]
    count = 0
    async for message in channel.history(limit=None, oldest_first=True):
        count += 1
        time = message.created_at.strftime("%Y-%m-%d %H:%M")
        text = message.clean_content or ""  # menzioni come @nome invece di <@id>
        for embed in message.embeds:
            description = re.sub(r"<@!?(\d+)>", lambda m: f"@{getattr(channel.guild.get_member(int(m.group(1))), 'name', m.group(1))}",
                                 embed.description or "")
            text += f"\n[embed] {embed.title or ''} {description}".rstrip()
        for attachment in message.attachments:
            text += f"\n[allegato] {attachment.url}"
        lines.append(f"[{time}] {message.author.name}: {text.strip()}")
    data = io.BytesIO("\n".join(lines).encode("utf-8"))
    return discord.File(data, filename=f"ticket-{ticket['id']}-transcript.txt"), count


# --- Interfaccia (pulsanti e finestre) ---

class TicketReasonModal(discord.ui.Modal, title="Apri un ticket"):
    reason = discord.ui.TextInput(
        label="Di cosa hai bisogno?",
        style=discord.TextStyle.paragraph,
        placeholder="Descrivi brevemente il motivo del ticket",
        max_length=500,
    )

    def __init__(self, cog: "Tickets"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.open_ticket(interaction.user, str(self.reason))
        if isinstance(result, str):
            await interaction.followup.send(result, ephemeral=True)
        else:
            await interaction.followup.send(f"Ticket aperto: {result.mention} 💜", ephemeral=True)


class TicketPanelView(discord.ui.View):
    """Pannello pubblico con il pulsante per aprire un ticket."""

    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label=PANEL_BUTTON_LABEL, emoji=PANEL_BUTTON_EMOJI, style=discord.ButtonStyle.primary,
                       custom_id="ticket:open")
    async def open_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        existing = self.cog.existing_ticket_channel(interaction.user)
        if existing:
            await interaction.response.send_message(f"Hai già un ticket aperto: {existing.mention}", ephemeral=True)
            return
        await interaction.response.send_modal(TicketReasonModal(self.cog))


class TicketControlsView(discord.ui.View):
    """Pulsanti dentro il canale del ticket."""

    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Prendi in carico", emoji="🙋", style=discord.ButtonStyle.success, custom_id="ticket:claim")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        message = await self.cog.claim_ticket(interaction.channel, interaction.user)
        if message:
            await interaction.response.send_message(message, ephemeral=True)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="Chiudi", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket:close")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        error = self.cog.can_close(interaction.channel, interaction.user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        await interaction.response.send_message(
            "Vuoi davvero chiudere il ticket? La conversazione verrà salvata e il canale eliminato.",
            view=CloseConfirmView(self.cog),
            ephemeral=True,
        )


class CloseConfirmView(discord.ui.View):
    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=60)
        self.cog = cog

    @discord.ui.button(label="Conferma", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Chiusura in corso…", view=None)
        await self.cog.close_ticket(interaction.channel, interaction.user)

    @discord.ui.button(label="Annulla", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Chiusura annullata.", view=None)


# --- Modulo ---

class Tickets(commands.Cog):
    ticket = app_commands.Group(
        name="ticket", description="Gestione dei ticket", guild_only=True,
        extras=doc("Ticket", "Sistema di ticket privati tra utenti e staff."),
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        db.init_db()

    async def cog_load(self):
        # Registra i pulsanti permanenti: funzionano anche sui messaggi inviati prima di un riavvio
        self.bot.add_view(TicketPanelView(self))
        self.bot.add_view(TicketControlsView(self))

    # --- Logica (usata da pulsanti, comandi e test) ---

    async def find_panel(self, channel: discord.TextChannel) -> discord.Message | None:
        """Il pannello dei ticket del bot nel canale, se c'è (pulsante con custom_id "ticket:open")."""
        async for message in channel.history(limit=50):
            if message.author.id == self.bot.user.id and any(
                    getattr(item, "custom_id", None) == "ticket:open"
                    for row in message.components for item in getattr(row, "children", [])):
                return message
        return None

    async def ensure_panel(self, guild: discord.Guild) -> tuple[discord.Message | None, str]:
        """Si assicura che in TICKET_PANEL_CHANNEL_ID ci sia il pannello e che sia quello attuale del codice.
        Restituisce (messaggio, "created" | "updated" | "ok" | "missing_channel")."""
        channel = guild.get_channel(TICKET_PANEL_CHANNEL_ID or 0)
        if not isinstance(channel, discord.TextChannel):
            return None, "missing_channel"
        panel = await self.find_panel(channel)
        if panel is not None and panel_is_current(panel):
            return panel, "ok"
        action = "created"
        if panel is not None:
            # Testi/GIF cambiati nel codice: il vecchio pannello viene cancellato e ne viene mandato uno nuovo
            # (modificarlo lascerebbe la scritta "(modificato)" sotto il messaggio)
            await panel.delete()
            action = "updated"
        panel = await channel.send(**panel_message(), view=TicketPanelView(self))
        print(f"Pannello ticket {'ripubblicato' if action == 'updated' else 'pubblicato'} in #{channel.name}")
        return panel, action

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self.ensure_panel(guild)

    def existing_ticket_channel(self, member: discord.Member) -> discord.TextChannel | None:
        ticket = db.get_open_ticket(member.guild.id, member.id)
        if ticket is None:
            return None
        channel = member.guild.get_channel(ticket["channel_id"] or 0)
        if channel is None:
            # Il canale non esiste più (eliminato a mano): chiudiamo il ticket nel database
            db.close_ticket(ticket["id"], None, "Canale non trovato", None)
        return channel

    async def open_ticket(self, member: discord.Member, reason: str, *, ping_staff: bool = True) -> discord.TextChannel | str:
        """Crea il canale del ticket. Restituisce il canale oppure un messaggio d'errore."""
        guild = member.guild
        existing = self.existing_ticket_channel(member)
        if existing:
            return f"Hai già un ticket aperto: {existing.mention}"
        category = guild.get_channel(TICKET_CATEGORY_ID or 0)
        if not isinstance(category, discord.CategoryChannel):
            return "Sistema ticket non configurato: controlla TICKET_CATEGORY_ID nel .env."
        staff_role = guild.get_role(TICKET_STAFF_ROLE_ID or 0)

        member_perms = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
        )
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: member_perms,
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, manage_channels=True,
                manage_messages=True, embed_links=True, attach_files=True,
            ),
        }
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True,
                embed_links=True, manage_messages=True,
            )

        ticket_id = db.add_ticket(guild.id, member.id, reason)
        channel = await category.create_text_channel(
            name=f"ticket-{ticket_id:04d}-{channel_slug(member.name)}",
            overwrites=overwrites,
            topic=f"Ticket #{ticket_id} di {member.name} · {reason[:200]}",
            reason=f"Ticket #{ticket_id} aperto da {member.name}",
        )
        db.set_ticket_channel(ticket_id, channel.id)

        mentions = member.mention + (f" {staff_role.mention}" if staff_role and ping_staff else "")
        await channel.send(
            content=mentions,
            embed=ticket_welcome_embed(ticket_id, member, reason),
            files=ticket_welcome_files(),
            view=TicketControlsView(self),
            allowed_mentions=discord.AllowedMentions(users=True, roles=ping_staff),
        )
        if LOG_TICKET_CHANNEL_ID:
            await send_log(guild, LOG_TICKET_CHANNEL_ID, ticket_opened_log(db.get_ticket_by_channel(channel.id), member, channel))
        return channel

    async def claim_ticket(self, channel: discord.abc.GuildChannel, staff: discord.Member) -> str | None:
        """Lo staff prende in carico il ticket. Restituisce un messaggio d'errore o None."""
        ticket = db.get_ticket_by_channel(channel.id)
        if ticket is None or ticket["status"] != "open":
            return "Questo non è un ticket aperto."
        if not is_staff(staff):
            return "Solo lo staff può prendere in carico un ticket."
        if ticket["claimed_by"]:
            return f"Ticket già preso in carico da <@{ticket['claimed_by']}>."
        db.claim_ticket(ticket["id"], staff.id)
        await channel.send(
            embed=discord.Embed(description=f"🙋 {staff.mention} ha preso in carico il ticket.", color=TICKET_COLOR),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return None

    def can_close(self, channel: discord.abc.GuildChannel, member: discord.Member) -> str | None:
        ticket = db.get_ticket_by_channel(channel.id)
        if ticket is None or ticket["status"] != "open":
            return "Questo non è un ticket aperto."
        if member.id != ticket["user_id"] and not is_staff(member):
            return "Solo chi ha aperto il ticket o lo staff può chiuderlo."
        return None

    async def close_ticket(
        self,
        channel: discord.TextChannel,
        closer: discord.abc.User,
        close_reason: str | None = None,
        *,
        log_channel_id: int | None = None,
    ) -> None:
        """Salva la trascrizione, la invia nel log, chiude il ticket nel database ed elimina il canale."""
        ticket = db.get_ticket_by_channel(channel.id)
        if ticket is None or ticket["status"] != "open":
            return
        await channel.send(embed=discord.Embed(
            description=f"🔒 Ticket chiuso da {closer.mention}. Il canale verrà eliminato tra {DELETE_DELAY} secondi.",
            color=TICKET_COLOR,
        ), allowed_mentions=discord.AllowedMentions.none())

        transcript, count = await build_transcript(channel, ticket)
        db.close_ticket(ticket["id"], closer.id, close_reason, count)

        log_id = log_channel_id or LOG_TICKET_CHANNEL_ID
        if log_id:
            owner = channel.guild.get_member(ticket["user_id"]) or self.bot.get_user(ticket["user_id"])
            closed = db.get_ticket_by_channel(channel.id)  # dati aggiornati (es. chi l'ha preso in carico)
            embed = ticket_closed_log(closed, owner, closer, channel.name, count, close_reason)
            await send_log(channel.guild, log_id, embed, transcript)
        else:
            print(f"Ticket #{ticket['id']} chiuso: LOG_TICKET_CHANNEL_ID non impostato, trascrizione non salvata")

        await asyncio.sleep(DELETE_DELAY)
        await channel.delete(reason=f"Ticket #{ticket['id']} chiuso da {closer.name}")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        ticket = db.get_ticket_by_channel(channel.id)
        if ticket and ticket["status"] == "open":
            db.close_ticket(ticket["id"], None, "Canale eliminato manualmente", None)

    # --- Comandi /ticket ... ---

    @app_commands.command(name="ticket-panel", description="Pubblica il pannello per aprire i ticket in questo canale",
        extras=doc("Ticket", "Pubblica il pannello 🌸 Sportello TICKET con il pulsante 🎀 Apri un Ticket nel canale in cui sei.",
        notes=["Il pulsante chiede il motivo e crea un canale privato nella categoria `TICKET_CATEGORY_ID`, "
               "visibile solo all'utente e allo staff (`TICKET_STAFF_ROLE_ID`), che viene menzionato.",
               "Ogni utente può avere un solo ticket aperto.",
               "I pulsanti funzionano anche dopo un riavvio del bot."],
        examples=["/ticket-panel"]),
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def ticket_panel(self, interaction: discord.Interaction):
        await interaction.channel.send(**panel_message(), view=TicketPanelView(self))
        await interaction.response.send_message("Pannello ticket pubblicato ✅", ephemeral=True)

    @ticket.command(name="close", description="Chiude il ticket in cui ti trovi",
        extras=doc("Ticket", "Chiude il ticket in cui ti trovi: salva tutta la conversazione in un file .txt, la invia in "
              "`LOG_TICKET_CHANNEL_ID` con il riepilogo ed elimina il canale dopo 5 secondi.",
        notes=["Fa la stessa cosa del pulsante 🔒 Chiudi (che però chiede conferma).",
               "Il motivo di chiusura è facoltativo e compare nel log."],
        examples=["/ticket close", "/ticket close reason:risolto"],
        who="Chi ha aperto il ticket o lo staff"),
    )
    @app_commands.describe(reason="Motivo della chiusura (facoltativo)")
    async def ticket_close(self, interaction: discord.Interaction, reason: str | None = None):
        error = self.can_close(interaction.channel, interaction.user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        await interaction.response.send_message("Chiusura in corso…", ephemeral=True)
        await self.close_ticket(interaction.channel, interaction.user, reason)

    @ticket.command(name="claim", description="Prendi in carico il ticket in cui ti trovi (staff)",
        extras=doc("Ticket", "Segnala che te ne occupi tu: compare un messaggio nel ticket e il tuo nome finisce nel log di chiusura.",
        notes=["Fa la stessa cosa del pulsante 🙋 Prendi in carico.",
               "Un ticket può essere preso in carico una sola volta."],
        examples=["/ticket claim"], who="Staff", permissions=["ticket_staff"]),
    )
    async def ticket_claim(self, interaction: discord.Interaction):
        message = await self.claim_ticket(interaction.channel, interaction.user)
        await interaction.response.send_message(message or "Ticket preso in carico ✅", ephemeral=True)

    async def _edit_access(self, interaction: discord.Interaction, user: discord.Member, add: bool):
        ticket = db.get_ticket_by_channel(interaction.channel_id)
        if ticket is None or ticket["status"] != "open":
            await interaction.response.send_message("Usa questo comando dentro un ticket aperto.", ephemeral=True)
            return
        if not is_staff(interaction.user):
            await interaction.response.send_message("Solo lo staff può farlo.", ephemeral=True)
            return
        if not add and user.id == ticket["user_id"]:
            await interaction.response.send_message("Non puoi rimuovere chi ha aperto il ticket.", ephemeral=True)
            return
        overwrite = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True
        ) if add else None
        await interaction.channel.set_permissions(user, overwrite=overwrite, reason=f"/ticket da {interaction.user.name}")
        text = f"➕ {user.mention} è stato aggiunto al ticket." if add else f"➖ {user.mention} è stato rimosso dal ticket."
        await interaction.response.send_message(
            embed=discord.Embed(description=text, color=TICKET_COLOR), allowed_mentions=discord.AllowedMentions.none()
        )

    @ticket.command(name="add", description="Aggiunge un membro al ticket (staff)",
        extras=doc("Ticket", "Dà accesso al ticket a un altro membro, per esempio un testimone o un altro moderatore.",
        examples=["/ticket add user:@Mario"], who="Staff", permissions=["ticket_staff"]),
    )
    @app_commands.describe(user="Il membro da aggiungere")
    async def ticket_add(self, interaction: discord.Interaction, user: discord.Member):
        await self._edit_access(interaction, user, add=True)

    @ticket.command(name="remove", description="Rimuove un membro dal ticket (staff)",
        extras=doc("Ticket", "Toglie l'accesso al ticket a un membro aggiunto in precedenza.",
        notes=["Non si può rimuovere chi ha aperto il ticket."],
        examples=["/ticket remove user:@Mario"], who="Staff", permissions=["ticket_staff"]),
    )
    @app_commands.describe(user="Il membro da rimuovere")
    async def ticket_remove(self, interaction: discord.Interaction, user: discord.Member):
        await self._edit_access(interaction, user, add=False)


    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("Solo gli amministratori possono farlo.", ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Tickets(bot))
