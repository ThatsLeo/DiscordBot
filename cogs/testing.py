"""Modulo di test: /test ... per provare ogni funzione del bot senza effetti sul server.

- Tutti i test vengono eseguiti nel canale di test (TESTING_CHANNEL_ID nel .env), da qualunque canale
  si usi il comando; se la variabile non è impostata si usa il canale corrente.
- Le anteprime (benvenuto, log, moderazione, warn) usano te stesso come "utente": nessuna sanzione
  reale e nessun dato salvato.
- I test "reali" (thread, inviti, ticket) creano e cancellano subito un thread/invito/ticket di prova,
  così si attivano davvero gli eventi e i log arrivano nei canali di log configurati.
"""
import asyncio
import datetime
import time
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

from utils.help_docs import doc

import config
from cogs.log_members import (
    invite_line, member_joined_embed, member_removed_embed, nickname_embed, removal_title, timeout_embed,
    user_changes,
)
from cogs.log_channels import channel_changes, channel_created_embed, channel_deleted_embed, channel_updated_embed
from cogs.log_commands import command_text, command_used_embed
from cogs.log_msg import bulk_deleted_embed, message_deleted_embed, message_edited_embed, uncached_deleted_embed
from cogs.log_roles import member_roles_embed, role_changes, role_created_embed, role_deleted_embed, role_updated_embed
from cogs.log_automod import automod_action_embed
from cogs.log_members import user_updated_embed
from cogs.log_server import (
    GUILD_FIELDS, IMAGE_FIELDS, boost_embed, emoji_embed, guild_changes, server_updated_embed, webhook_embed,
)
from cogs.log_thread import thread_changes, thread_updated_embed
from cogs.welcome import WELCOME_GIF
from utils import media_cache
from utils.invite_tracker import InviteInfo
from cogs.log_voice import voice_move_embed, voice_state_changes, voice_state_embed
from cogs.backup import BACKUP_TIME, list_backups
from cogs.help import all_commands, missing_docs
from cogs.rules import build_rules_embeds
from cogs.tickets import TicketPanelView, panel_is_current, panel_message
from cogs.permaban import APPEAL_DAYS, is_permabanned, permaban_embed, unpermaban_embed, voice_blocked_embed
from cogs.roles import role_assigned_embed
from cogs.warns import (
    LEVEL_NAMES, WARN_ROLE_IDS, calculate_expiry, fmt_day, manual_reverted_embed, plan_warn_levels, warn_embed,
    warn_ended_embed,
    warns_removed_embed,
)
from cogs.welcome import Welcome
from utils import database as db
from utils.embeds import make_embed
from cogs.moderation import (
    ban_embed, clear_messages, cleared_embed, kick_embed, timeout_applied_embed, timeout_removed_embed,
)

NO_PINGS = discord.AllowedMentions.none()
REAL_EVENT_WAIT = 3  # secondi tra creazione e cancellazione di thread/inviti di prova

# Variabili del .env da controllare: nome → descrizione
CHANNEL_SETTINGS = {
    "TESTING_CHANNEL_ID": "Test",
    "WELCOME_CHANNEL_ID": "Benvenuto",
    "LOG_MSG_CHANNEL_ID": "Log messaggi",
    "LOG_MEMBERS_CHANNEL_ID": "Log membri",
    "LOG_THREAD_CHANNEL_ID": "Log thread",
    "LOG_INVITE_CHANNEL_ID": "Log inviti",
    "LOG_MODS_CHANNEL_ID": "Log moderazione",
    "LOG_TICKET_CHANNEL_ID": "Log ticket",
    "LOG_ROLES_CHANNEL_ID": "Log ruoli",
    "LOG_CHANNELS_CHANNEL_ID": "Log canali",
    "LOG_VOICE_CHANNEL_ID": "Log voice",
    "LOG_COMMANDS_CHANNEL_ID": "Log comandi",
    "LOG_SERVER_CHANNEL_ID": "Log server",
}


# Attributi copiati per simulare "prima" di una modifica (usati con le funzioni *_changes dei log)
ROLE_ATTRS = ("name", "color", "permissions", "hoist", "mentionable", "display_icon")
CHANNEL_ATTRS = ("name", "category", "topic", "slowmode_delay", "nsfw", "bitrate", "user_limit", "overwrites")
THREAD_ATTRS = ("name", "archived", "locked", "slowmode_delay", "auto_archive_duration", "mention", "parent", "parent_id")
USER_ATTRS = ("name", "global_name", "avatar", "display_avatar")
VOICE_STATE_ATTRS = ("self_mute", "self_deaf", "mute", "deaf", "self_stream", "self_video")
GUILD_ATTRS = (*GUILD_FIELDS, *IMAGE_FIELDS)
FAKE_ENTRY = object()  # una "voce del registro" qualsiasi, per removal_title


def snapshot(obj, attrs, **overrides) -> SimpleNamespace:
    """Copia degli attributi `attrs` di un oggetto vero, con alcuni valori cambiati."""
    values = {a: getattr(obj, a, None) for a in attrs}
    values.update(overrides)
    return SimpleNamespace(**values)


async def send_test(channel: discord.abc.Messageable, title: str, **kwargs) -> None:
    await channel.send(content=f"🧪 **TEST · {title}**", allowed_mentions=NO_PINGS, **kwargs)


class Testing(commands.Cog):
    test = app_commands.Group(
        name="test",
        description="Prova le funzioni del bot (solo amministratori)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
        extras=doc("Test", "Comandi per provare le funzioni del bot. Tutti i test arrivano nel canale di test (`TESTING_CHANNEL_ID`) "
                           "e non hanno effetti reali."),
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Controllo reale (non solo visibilità): i comandi /test li esegue solo un amministratore."""
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            raise app_commands.MissingPermissions(["administrator"])
        return True

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            message = "I comandi di test sono riservati agli amministratori."
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        else:
            raise error

    # =====================================================================
    # Funzioni di test (usabili anche fuori dai comandi slash)
    # =====================================================================

    async def status_embed(self, guild: discord.Guild) -> discord.Embed:
        me = guild.me
        lines = ["**Canali (.env)**"]
        for name, label in CHANNEL_SETTINGS.items():
            channel_id = getattr(config, name)
            channel = guild.get_channel(channel_id) if channel_id else None
            if channel_id is None:
                lines.append(f"❌ {label} · `{name}` non impostato")
            elif channel is None:
                lines.append(f"❌ {label} · `{name}` = `{channel_id}` canale non trovato")
            else:
                perms = channel.permissions_for(me)
                ok = perms.send_messages and perms.embed_links and perms.attach_files
                lines.append(f"{'✅' if ok else '⚠️'} {label} · {channel.mention}" + ("" if ok else " (mancano permessi)"))

        lines += ["", "**Ruoli warn (.env)**"]
        for level, role_id in WARN_ROLE_IDS.items():
            role = guild.get_role(role_id or 0)
            if role is None:
                lines.append(f"❌ Warn {level} · `WARN_{level}_ROLE_ID` non impostato o ruolo non trovato")
            elif role >= me.top_role:
                lines.append(f"⚠️ Warn {level} · {role.mention} è sopra il ruolo del bot: non posso assegnarlo")
            else:
                lines.append(f"✅ Warn {level} · {role.mention} ({len(role.members)} membri)")

        permaban_role = guild.get_role(config.PERMABAN_ROLE_ID or 0)
        permaban_cat = guild.get_channel(config.PERMABAN_CATEGORY_ID or 0)
        lines += [
            "",
            "**Permaban (.env)**",
            (f"✅ Ruolo · {permaban_role.mention} ({len(permaban_role.members)} membri)" if permaban_role and
             permaban_role < me.top_role else "❌ Ruolo · `PERMABAN_ROLE_ID` non impostato, non trovato o sopra il bot"),
            (f"✅ Categoria sban · `{permaban_cat.name}`" if isinstance(permaban_cat, discord.CategoryChannel)
             else "⚠️ Categoria sban · `PERMABAN_CATEGORY_ID` non impostato (il bot la crea e stampa l'ID)"),
            f"Vedono la categoria: " + (", ".join(t.mention for t in self.bot.get_cog("Permaban").viewers(guild))
                                        or "nessuno (`PERMABAN_VIEWER_IDS` vuoto)"),
            f"In permaban: {len(db.get_all_permabans())}",
        ]

        category = guild.get_channel(config.TICKET_CATEGORY_ID or 0)
        staff = guild.get_role(config.TICKET_STAFF_ROLE_ID or 0)
        tickets = db.count_tickets()
        backups = list_backups()
        lines += [
            "",
            "**Backup database**",
            (f"✅ {len(backups)}/{db.MAX_BACKUPS} · ultimo `{backups[-1].name.split('backup-')[-1]}`" if backups
             else "⚠️ Nessun backup ancora (il primo alle 03:00)"),
        ]
        panel_channel = guild.get_channel(config.TICKET_PANEL_CHANNEL_ID or 0)
        panel = await self.bot.get_cog("Tickets").find_panel(panel_channel) \
            if isinstance(panel_channel, discord.TextChannel) else None
        lines += [
            "",
            "**Ticket (.env)**",
            (f"{'✅' if panel and panel_is_current(panel) else '⚠️'} Pannello · {panel_channel.mention} "
             + ("(pubblicato e aggiornato)" if panel and panel_is_current(panel)
                else "(da aggiornare: lo fa il bot al prossimo avvio)" if panel
                else "(manca: viene pubblicato al prossimo avvio o con /ticket-panel)"))
            if panel_channel else "❌ Pannello · `TICKET_PANEL_CHANNEL_ID` non impostato o canale non trovato",
            f"{'✅' if isinstance(category, discord.CategoryChannel) else '❌'} Categoria · "
            + (f"`{category.name}`" if category else "`TICKET_CATEGORY_ID` non impostato o non trovato"),
            f"{'✅' if staff else '❌'} Staff · " + (f"{staff.mention} ({len(staff.members)} membri)" if staff
                                                   else "`TICKET_STAFF_ROLE_ID` non impostato o non trovato"),
            f"Aperti: {tickets.get('open', 0)} · Chiusi: {tickets.get('closed', 0)}",
        ]

        active_warns = db.count_warns()
        levels = [db.get_warn_level(level) for level in (1, 2, 3)]
        lines += [
            "",
            "**Database warn**",
            f"Warn attivi: {active_warns} (nessuno storico: i warn tolti vengono cancellati)",
            *(
                f"{lv['name']}: " + (f"{lv['days_min']}-{lv['days_max']} giorni" if lv["days_min"] else "permanente")
                for lv in levels
            ),
            "",
            "**Bot**",
            f"Ruolo più alto: {me.top_role.mention} · Amministratore: {'sì' if me.guild_permissions.administrator else 'no'}",
            f"Latenza: {round(self.bot.latency * 1000)} ms · Moduli caricati: {', '.join(self.bot.cogs)}",
            "",
            "**Guida comandi (/help)**",
            ("❌ Senza guida: " + ", ".join(missing)) if (missing := missing_docs(self.bot.tree))
            else f"✅ Tutti i {len(all_commands(self.bot.tree))} comandi hanno la guida",
        ]
        return make_embed("Bot status", lines)

    async def run_welcome(self, channel: discord.TextChannel, member: discord.Member) -> None:
        content, embed, file = Welcome.build_message(member)
        await send_test(channel, "Benvenuto (anteprima, inviata qui e non nel canale di benvenuto)")
        await channel.send(content=content, embed=embed, file=file, allowed_mentions=NO_PINGS)

    async def run_message_logs(self, channel: discord.TextChannel, member: discord.Member) -> None:
        sample = await channel.send("Messaggio di esempio per il test dei log ✏️", allowed_mentions=NO_PINGS)
        await send_test(channel, "Log messaggio cancellato (anteprima)",
                        embed=message_deleted_embed(member, channel, sample.id, "Messaggio di esempio cancellato"))
        await send_test(channel, "Log messaggio modificato (anteprima)",
                        embed=message_edited_embed(member, channel, sample.jump_url,
                                                   "Testo prima della modifica", "Testo dopo la modifica"))
        await sample.delete()

    async def run_members(self, channel: discord.TextChannel, member: discord.Member) -> None:
        """Anteprime del log membri, generate con le stesse funzioni usate dal log vero."""
        guild = channel.guild
        until = discord.utils.utcnow() + datetime.timedelta(minutes=30)
        invite = InviteInfo("abc123", 3, 0, member)
        previews = {
            "Membro entrato": member_joined_embed(member, invite_line(invite)),
            "Membro entrato (invito monouso)": member_joined_embed(member, invite_line(InviteInfo("xyz", 0, 1, member), False)),
            "Membro uscito": member_removed_embed(member, guild, removal_title(None, None), None),
            "Membro espulso": member_removed_embed(member, guild, removal_title(FAKE_ENTRY, None), member, "Test"),
            "Membro bannato": member_removed_embed(member, guild, removal_title(None, FAKE_ENTRY), member, "Test"),
            "Nickname cambiato": nickname_embed(member, "Nickname vecchio", "Nickname nuovo", member),
            "Nome e avatar": user_updated_embed(member, user_changes(
                snapshot(member, USER_ATTRS, global_name="vecchio nome"), member)),
            "Timeout": timeout_embed(member, until, member),
            "Timeout rimosso": timeout_embed(member, None, member),
        }
        for name, embed in previews.items():
            await send_test(channel, f"Log membri · {name} (anteprima)", embed=embed)

    async def run_other_logs(self, channel: discord.TextChannel, member: discord.Member) -> None:
        """Anteprime dei log di messaggi (extra), ruoli, canali, voice, comandi, server, thread e AutoMod.
        Ogni messaggio e ogni "prima → dopo" viene dalle funzioni vere dei log, applicate a canali, ruoli e
        membri veri del server con una modifica simulata (niente viene davvero modificato)."""
        guild = channel.guild
        role = member.top_role
        voice = next((c for c in guild.voice_channels if c.permissions_for(guild.me).view_channel), None)

        # Modifiche simulate: "prima" = copia con valori diversi, "dopo" = oggetto vero
        role_before = snapshot(role, ROLE_ATTRS, name="nome vecchio",
                               permissions=discord.Permissions(role.permissions.value ^ discord.Permissions(manage_messages=True).value))
        overwrites_before = dict(channel.overwrites)
        overwrites_before[guild.default_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        channel_before = snapshot(channel, CHANNEL_ATTRS, name="nome-vecchio", overwrites=overwrites_before)
        guild_before = snapshot(guild, GUILD_ATTRS, name="Nome vecchio del server")
        thread_now = snapshot(channel, ("mention", "slowmode_delay"), name="thread di esempio", parent=channel,
                              parent_id=channel.id, archived=False, locked=True, auto_archive_duration=1440)
        thread_before = snapshot(thread_now, THREAD_ATTRS, name="nome vecchio", locked=False)
        state_before = snapshot(None, VOICE_STATE_ATTRS, **{a: False for a in VOICE_STATE_ATTRS})
        state_after = snapshot(None, VOICE_STATE_ATTRS, **{a: a == "self_mute" for a in VOICE_STATE_ATTRS})
        options = [{"name": "user", "type": 6, "value": str(member.id)}, {"name": "reason", "type": 3, "value": "esempio"}]

        previews = {
            "Log messaggi · cancellato da un moderatore": message_deleted_embed(
                member, channel, channel.last_message_id or 0, "Messaggio di esempio", None, member),
            "Log messaggi · cancellato, non in memoria": uncached_deleted_embed(channel, channel.id, 0),
            "Log messaggi · cancellazione multipla": bulk_deleted_embed(channel, channel.id, 25, [], None),
            "Log ruoli · ruoli di un membro": member_roles_embed(member, [role], [], None),
            "Log ruoli · ruolo creato": role_created_embed(role, None),
            "Log ruoli · ruolo eliminato": role_deleted_embed(role, None),
            "Log ruoli · ruolo modificato": role_updated_embed(role, role_changes(role_before, role), None),
            "Log canali · canale creato": channel_created_embed(channel, None),
            "Log canali · canale eliminato": channel_deleted_embed(channel, None),
            "Log canali · canale modificato": channel_updated_embed(channel, channel_changes(channel_before, channel), None),
            "Log voice · entrato": voice_move_embed(member, None, voice),
            "Log voice · uscito": voice_move_embed(member, voice, None),
            "Log voice · spostato dallo staff": voice_move_embed(member, voice, voice, member),
            "Log voice · microfono": voice_state_embed(member, voice, voice_state_changes(state_before, state_after)),
            "Log comandi": command_used_embed(member, command_text("warn", options), channel),
            "Log server · impostazioni": server_updated_embed(guild, guild_changes(guild_before, guild), None),
            "Log server · boost": boost_embed(member, True),
            "Log server · webhook": webhook_embed("Webhook created", "Esempio", channel, None),
            "Log thread · modificato": thread_updated_embed(thread_now, thread_changes(thread_before, thread_now), None),
            "AutoMod · messaggio bloccato": automod_action_embed(member, channel, "Parole vietate",
                                                                 "Message blocked", "parola", "testo di esempio"),
        }
        if guild.emojis:
            previews["Log server · emoji aggiunta"] = emoji_embed("Emoji created", guild.emojis[0], [], None)
        for name, embed in previews.items():
            await send_test(channel, f"{name} (anteprima)", embed=embed)

    async def run_thread(self, channel: discord.TextChannel) -> str:
        thread = await channel.create_thread(
            name="🧪 thread di prova",
            type=discord.ChannelType.public_thread,
            auto_archive_duration=60,
            reason="Test del log thread",
        )
        await asyncio.sleep(REAL_EVENT_WAIT)
        await thread.edit(name="🧪 thread di prova rinominato", locked=True, reason="Test del log thread")
        await asyncio.sleep(REAL_EVENT_WAIT)
        await thread.delete(reason="Test del log thread")
        # Cancella anche l'avviso "ha creato un thread" che Discord lascia nel canale
        async for message in channel.history(limit=10):
            if message.type == discord.MessageType.thread_created and message.reference \
                    and message.reference.channel_id == thread.id:
                await message.delete()
                break
        log = channel.guild.get_channel(config.LOG_THREAD_CHANNEL_ID or 0)
        return f"Thread di prova creato, rinominato, bloccato e cancellato: controlla {log.mention if log else '(log thread non configurato)'}"

    async def run_webhook(self, channel: discord.TextChannel) -> str:
        """Test reale: crea, rinomina ed elimina un webhook di prova (log in LOG_SERVER_CHANNEL_ID)."""
        webhook = await channel.create_webhook(name="Test log Aizen", reason="Test del log webhook")
        await asyncio.sleep(REAL_EVENT_WAIT)
        await webhook.edit(name="Test log Aizen (rinominato)", reason="Test del log webhook")
        await asyncio.sleep(REAL_EVENT_WAIT)
        await webhook.delete(reason="Test del log webhook")
        log = channel.guild.get_channel(config.LOG_SERVER_CHANNEL_ID or 0)
        return f"Webhook di prova creato, rinominato ed eliminato: controlla {log.mention if log else '(log server non configurato)'}"

    async def run_media(self, channel: discord.TextChannel) -> str:
        """Test reale del recupero media: un messaggio con un'immagine viene salvato, cancellato e mostrato
        come nel log dei messaggi cancellati (qui nel canale di test)."""
        image = WELCOME_GIF if WELCOME_GIF.exists() else None
        if image is None:
            return "Test saltato: manca assets/welcome.gif da usare come immagine di prova."
        message = await channel.send("🧪 Messaggio con immagine per il test del recupero media",
                                     file=discord.File(image, filename="prova.gif"))
        saved = await media_cache.save(message)
        await message.delete()
        files = media_cache.files_for_upload(message.id, channel.guild.filesize_limit)
        embed = message_deleted_embed(channel.guild.me, channel, message.id, message.content, None, None,
                                      [f.filename for f in files])
        await send_test(channel, "Log messaggio cancellato con media recuperato (test reale)", embed=embed, files=files)
        media_cache.remove(message.id)
        ok = saved == 1 and len(files) == 1
        return f"{'✅' if ok else '❌'} Media salvato e recuperato dopo la cancellazione: {len(files)} file"

    async def run_invite(self, channel: discord.TextChannel) -> str:
        invite = await channel.create_invite(max_age=300, max_uses=1, unique=True, reason="Test del log inviti")
        await asyncio.sleep(REAL_EVENT_WAIT)
        await invite.delete(reason="Test del log inviti")
        log = channel.guild.get_channel(config.LOG_INVITE_CHANNEL_ID or 0)
        return f"Invito di prova creato e cancellato: controlla {log.mention if log else '(log inviti non configurato)'}"

    async def run_moderation(self, channel: discord.TextChannel, member: discord.Member, moderator: discord.abc.User) -> None:
        """Anteprime dei comandi di moderazione, con le stesse funzioni usate dai comandi."""
        expires = discord.utils.utcnow() + datetime.timedelta(minutes=30)
        previews = {
            "/timeout": timeout_applied_embed(member, moderator, 30, "Test", expires),
            "/untimeout": timeout_removed_embed(member, moderator, "Test"),
            "/ban": ban_embed(member, moderator, "Test", 1),
            "/kick": kick_embed(member, moderator, "Test"),
            "/assegna → Assegna": role_assigned_embed(member, moderator, member.top_role, True, "Test"),
            "/assegna → Rimuovi": role_assigned_embed(member, moderator, member.top_role, False),
            "/clear": cleared_embed(moderator, channel, 25, member),
        }
        for name, embed in previews.items():
            await send_test(channel, f"{name} (anteprima, nessuna sanzione reale)", embed=embed)

    async def run_clear(self, channel: discord.TextChannel) -> str:
        """Test reale di /clear: invia 5 messaggi, ne cancella 2 e controlla che siano spariti i 2 PIÙ RECENTI.
        Poi cancella anche gli altri 3 messaggi di prova."""
        sent = [await channel.send(f"🧪 messaggio di prova per /clear {i}/5") for i in range(1, 6)]
        deleted = await clear_messages(channel, 2, channel.guild.me, reason="Test /clear")
        deleted_ids = {m.id for m in deleted}
        newest_ok = deleted_ids == {sent[-1].id, sent[-2].id}
        await clear_messages(channel, 3, channel.guild.me, reason="Test /clear (pulizia)")
        return (f"{'✅' if newest_ok else '❌'} /clear amount:2 ha cancellato {len(deleted)} messaggi: "
                + ("i 2 più recenti, come previsto" if newest_ok else "NON i 2 più recenti"))

    async def run_warns(self, channel: discord.TextChannel, member: discord.Member, moderator: discord.abc.User) -> None:
        """Anteprime dei warn: scadenze calcolate con calculate_expiry (la stessa funzione di /warn) e messaggi
        con le stesse funzioni dei comandi. Nessun ruolo o dato viene modificato."""
        guild = channel.guild
        today = db.today()
        warn1_end = calculate_expiry(1, today)
        warn2_end = calculate_expiry(2, today, warn1_end)
        warn1 = {"id": 0, "level": 1, "reason": "Test", "given_on": db.to_day(today), "expires_on": db.to_day(warn2_end)}
        warn2 = warn1 | {"level": 2}
        previews = {
            "/warn → 1° warn": warn_embed(guild, member, moderator, 1, "Test", warn1_end),
            f"/warn → 2° warn ({db.get_warn_level(2)['days_min']} giorni)": warn_embed(
                guild, member, moderator, 2, "Test", warn2_end, db.get_warn_level(2)["days_min"]),
            "/warn → 3° warn": permaban_embed(member, moderator, "Test", today + datetime.timedelta(days=APPEAL_DAYS)),
            "/warn amount:2 (da nessun warn)": warn_embed(
                guild, member, moderator, plan_warn_levels(0, 2)[-1], "Test", warn2_end,
                db.get_warn_level(2)["days_min"], added=len(plan_warn_levels(0, 2))),
            "/warn amount:3 (Permaban diretto)": permaban_embed(
                member, moderator, "Test", today + datetime.timedelta(days=APPEAL_DAYS), added=3),
            "/unwarn (1 warn)": warns_removed_embed(guild, member, moderator, [warn2], "Test", 1),
            "/unwarn amount:2": warns_removed_embed(guild, member, moderator, [warn2, warn1], "Test", 0),
            "Scadenza automatica": warn_ended_embed(guild, member, moderator, warn1, "Warn expired"),
        }
        for name, embed in previews.items():
            await send_test(channel, f"{name} (anteprima, nessun ruolo o dato modificato)", embed=embed)
        # Piano dei livelli per ogni combinazione (la stessa funzione usata da /warn)
        cases = {(0, 1): [1], (0, 2): [1, 2], (0, 3): [3], (1, 1): [2], (1, 2): [3], (1, 3): [3],
                 (2, 1): [3], (2, 3): [3]}
        lines = [f"{'✅' if plan_warn_levels(cur, n) == exp else '❌'} da "
                 f"{LEVEL_NAMES.get(cur, 'nessun warn')} con amount:{n} → "
                 f"{' + '.join(LEVEL_NAMES[lv] for lv in plan_warn_levels(cur, n))}" for (cur, n), exp in cases.items()]
        await send_test(channel, "/warn amount: livelli assegnati", embed=make_embed("Warn amount plan", lines))

    async def run_warn_expiry(self, channel: discord.TextChannel) -> None:
        """Calendario delle scadenze dei warn attivi (sola lettura: non toglie nulla)."""
        guild = channel.guild
        today = db.today()
        due = {w["id"] for w in db.get_expired_warns(today)}
        lines = [f"**Oggi:** {fmt_day(today)}", f"**Prossimo controllo:** ogni giorno alle 00:01 e a ogni avvio", ""]
        for w in db.get_all_active_warns():
            member = guild.get_member(w["user_id"])
            who = f"{member.mention} (`{member.name}`)" if member else f"`{w['user_id']}` (non nel server)"
            left = db.days_left(w["expires_on"])
            status = "⏰ da togliere al prossimo controllo" if w["id"] in due else \
                "permanente" if left is None else f"mancano {left} giorni"
            lines.append(f"**#{w['id']} · {LEVEL_NAMES[w['level']]}** · {who}\n"
                         f"dato il {fmt_day(w['given_on'])} → scade il {fmt_day(w['expires_on'])} · {status}")
        if len(lines) == 3:
            lines.append("Nessun warn attivo.")
        await send_test(channel, "Scadenze dei warn (sola lettura, nessuna modifica)",
                        embed=make_embed("Warn schedule", lines))

    async def run_warn_manual(self, channel: discord.TextChannel, moderator: discord.Member) -> str:
        """Test reale dei ruoli warn cambiati a mano, usando il BOT come membro (nessun utente toccato).
        I ruoli vengono cambiati davvero, come farebbe lo staff, e il bot reagisce tramite l'evento di Discord.
        I log arrivano nel canale di test."""
        warns = self.bot.get_cog("Warns")
        guild = channel.guild
        role1, role2 = (guild.get_role(WARN_ROLE_IDS[level] or 0) for level in (1, 2))
        if role1 is None or role2 is None:
            return "Test saltato: ruoli warn non configurati."
        if db.get_active_warns(guild.id, guild.me.id):
            return "Test saltato: il bot ha già un warn attivo."

        def state() -> tuple[int, set[int]]:
            me = guild.me
            return warns.db_level(me), {lvl for lvl, rid in WARN_ROLE_IDS.items() if rid in {r.id for r in me.roles}}

        steps = [
            ("Warn 1 messo a mano", lambda: guild.me.add_roles(role1, reason="Test warn a mano"), (1, {1})),
            ("Warn 2 messo a mano → il Warn 1 deve sparire", lambda: guild.me.add_roles(role2, reason="Test warn a mano"), (2, {2})),
            ("Warn 2 tolto a mano → deve tornare il Warn 1", lambda: guild.me.remove_roles(role2, reason="Test warn a mano"), (1, {1})),
            ("Warn 1 tolto a mano → nessun warn", lambda: guild.me.remove_roles(role1, reason="Test warn a mano"), (0, set())),
        ]
        results = []
        warns.log_override_channel_id = channel.id
        try:
            for name, action, expected in steps:
                await send_test(channel, f"{name} (test reale sul bot)")
                await action()
                await asyncio.sleep(6)  # evento + registro di controllo + correzione dei ruoli
                level, roles = state()
                ok = (level, roles) == expected
                results.append(f"{'✅' if ok else '❌'} {name}: database livello {level}, ruoli {sorted(roles) or '-'}")
        finally:
            warns.log_override_channel_id = None
            db.delete_member_warns(guild.id, guild.me.id)  # pulizia: il bot non deve restare con warn
            await warns.sync_roles(guild.me)
        await send_test(channel, "Ruolo cambiato da chi non ha i permessi (anteprima)",
                        embed=manual_reverted_embed(guild, guild.me, moderator, 1, False))
        return "\n".join(results)

    async def run_permaban(self, channel: discord.TextChannel, moderator: discord.abc.User) -> str:
        """Test reale del permaban sul BOT stesso (nessun utente toccato): permaban → canale sban → sban.
        I log vanno nel canale di test; alla fine i warn di prova vengono cancellati."""
        cog = self.bot.get_cog("Permaban")
        warns = self.bot.get_cog("Warns")
        guild = channel.guild
        me = guild.me
        if cog.role(guild) is None:
            return "Test saltato: ruolo Permaban non configurato."
        if db.get_permaban(guild.id, me.id) or db.get_active_warns(guild.id, me.id):
            return "Test saltato: il bot ha già un permaban o dei warn."
        roles_before = {r.id for r in me.roles}
        results = []
        cog.log_override_channel_id = warns.log_override_channel_id = channel.id
        try:
            await send_test(channel, "Permaban (test reale sul bot)")
            appeal_on = await cog.apply(me, moderator, "Test permaban")
            await send_test(channel, "Messaggio del permaban (anteprima)",
                            embed=permaban_embed(me, moderator, "Test permaban", appeal_on))
            await asyncio.sleep(3)
            record = db.get_permaban(guild.id, me.id)
            ok = record is not None and cog.role(guild) in guild.me.roles
            results.append(f"{'✅' if ok else '❌'} Permaban: salvato nel database e ruolo assegnato")
            results.append(f"{'✅' if is_permabanned(guild.me) else '❌'} Vocali: verrebbe disconnesso entrando in un vocale")
            voice = next((c for c in guild.voice_channels), channel)
            await send_test(channel, "Ingresso in vocale bloccato (anteprima)", embed=voice_blocked_embed(me, voice))

            appeal = await cog.open_appeal(guild.me, record, ping_staff=False)  # come se fossero passati 30 giorni
            await appeal.send("🧪 Messaggio di prova nel canale sban")
            results.append(f"{'✅' if appeal else '❌'} Canale sban aperto: `{appeal.name if appeal else '-'}`")

            result = await cog.lift(guild.me, moderator, "Test sban")
            await asyncio.sleep(3)
            results.append(f"{'✅' if not is_permabanned(guild.me) else '❌'} Vocali: dopo lo sban può di nuovo entrare")
            ok = (db.get_permaban(guild.id, me.id) is None and cog.role(guild) not in guild.me.roles
                  and guild.get_channel(appeal.id) is None and len(db.get_active_warns(guild.id, me.id)) == 2)
            results.append(f"{'✅' if ok else '❌'} Sban: ruolo tolto, canale chiuso, Warn 1 + Warn 2 assegnati")
            await send_test(channel, "Messaggio dello sban (anteprima)",
                            embed=unpermaban_embed(me, moderator, "Test sban", *result))
        finally:
            cog.log_override_channel_id = warns.log_override_channel_id = None
            db.delete_permaban(guild.id, me.id)
            db.delete_member_warns(guild.id, me.id)
            await warns.sync_roles(guild.me)
        same_roles = {r.id for r in guild.me.roles} == roles_before
        results.append(f"{'✅' if same_roles else '❌'} Pulizia: il bot ha di nuovo i suoi ruoli di prima")
        return "\n".join(results)

    async def run_backup(self, channel: discord.TextChannel) -> str:
        """Prova il backup su una COPIA temporanea del database (i backup veri non vengono toccati):
        fa più backup di quanti se ne tengono e controlla che restino solo gli ultimi MAX_BACKUPS."""
        import shutil, tempfile, time
        from pathlib import Path
        real_path = db.DB_PATH
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copy(real_path, tmp / real_path.name)
            db.DB_PATH = tmp / real_path.name
            for _ in range(db.MAX_BACKUPS + 2):
                db.backup()
                await asyncio.sleep(1.05)  # i nomi dei backup hanno la precisione del secondo
            kept = len(list(tmp.glob(f"{real_path.name}.backup-*")))
        finally:
            db.DB_PATH = real_path
            shutil.rmtree(tmp, ignore_errors=True)
        real = list_backups()
        lines = [f"**Test rotazione:** {'✅' if kept == db.MAX_BACKUPS else '❌'} "
                 f"{db.MAX_BACKUPS + 2} backup fatti, {kept} tenuti",
                 f"**Backup automatico:** ogni giorno alle {BACKUP_TIME:%H:%M} (ora italiana)",
                 f"**Backup attuali:** {len(real)}/{db.MAX_BACKUPS}", *[f"• `{p.name}`" for p in real]]
        await send_test(channel, "Backup del database", embed=make_embed("Database backups", lines))
        return f"{'✅' if kept == db.MAX_BACKUPS else '❌'} Rotazione backup: tenuti {kept} su {db.MAX_BACKUPS + 2}"

    async def run_bot_profile(self, channel: discord.TextChannel) -> str:
        """Nome della musica e immagine del bot nel server. Il nome viene cambiato davvero e poi rimesso;
        l'immagine no (Discord limita i cambi): si provano i controlli sul file e si mostra quella attuale."""
        from utils import music_profile as mp
        from cogs.bot_profile import MAX_AVATAR_MB, avatar_embed, check_avatar
        guild = channel.guild
        me = guild.me
        results = []
        picks = [mp.pick_nickname("Byakuya Kuchiki") for _ in range(200)]
        results.append(("Capitano a caso: sempre uno della lista e mai uguale al precedente",
                        all(p in mp.MUSIC_NICKNAMES and p != "Byakuya Kuchiki" for p in picks)
                        and len(set(picks)) == len(mp.MUSIC_NICKNAMES) - 1))
        missing = mp.missing_images()
        results.append((f"Immagini dei capitani in `assets/music/`: {len(mp.MUSIC_NICKNAMES) - len(missing)}/"
                        f"{len(mp.MUSIC_NICKNAMES)}" + (f" (mancano: {', '.join(missing)})" if missing else ""),
                        not missing))
        results.append(("Il log membri ignora nome e immagine automatici della musica (solo del bot)",
                        mp.is_music_profile_change(me, None, mp.MUSIC_NICKNAMES[0])
                        and not mp.is_music_profile_change(me, None, "Altro nome")))
        results.append(("Immagine PNG accettata", check_avatar("image/png", 1000) is None))
        results.append(("File non immagine rifiutato", check_avatar("text/plain", 1000) is not None))
        results.append((f"Immagine oltre {MAX_AVATAR_MB} MB rifiutata",
                        check_avatar("image/png", (MAX_AVATAR_MB + 1) * 1024 * 1024) is not None))
        can_nick = me.guild_permissions.change_nickname
        results.append(("Il bot ha il permesso 'Cambia nickname'", can_nick))
        if can_nick and guild.voice_client is None and not mp.has_saved(guild.id):
            before = me.nick
            name = await mp.apply(guild, with_image=False)  # immagine esclusa: Discord ne limita i cambi
            changed = guild.me.nick == name and name in mp.MUSIC_NICKNAMES and mp.has_saved(guild.id)
            await mp.restore(guild)
            results.append((f"Nome cambiato in **{name}** e poi rimesso",
                            changed and guild.me.nick == before and not mp.has_saved(guild.id)))
        elif guild.voice_client is not None:
            results.append(("Cambio nome reale saltato: il bot è in un vocale", True))
        await send_test(channel, "/bot-avatar (immagine attuale)", embed=avatar_embed(guild.me, ""))
        lines = [f"{'✅' if ok else '❌'} {text}" for text, ok in results]
        await send_test(channel, "Profilo del bot", embed=make_embed("Bot profile", lines))
        passed = sum(ok for _, ok in results)
        return f"{'✅' if passed == len(results) else '❌'} Profilo del bot: {passed}/{len(results)}"

    async def run_voice_audit(self, channel: discord.TextChannel) -> str:
        """Prova la logica che scopre chi ha spostato/disconnesso qualcuno dai vocali, con un registro finto."""
        from utils import _voice_audit_selftest
        results = await _voice_audit_selftest.run()
        lines = [f"{'✅' if ok else '❌'} {name}" for name, ok in results]
        await send_test(channel, "Chi sposta/disconnette dai vocali (simulazione)",
                        embed=make_embed("Voice audit test", lines))
        passed = sum(ok for _, ok in results)
        return f"{'✅' if passed == len(results) else '❌'} Vocali: {passed}/{len(results)} casi corretti"

    async def run_permissions(self, channel: discord.TextChannel) -> str:
        """Verifica chi può usare ogni comando, eseguendo i controlli veri (vedi utils/_permissions_selftest.py)."""
        from utils import _permissions_selftest as perms_test
        commands_result = await perms_test.check_commands(all_commands(self.bot.tree))
        code_result = perms_test.check_code_rules()
        lines = [f"{'✅' if ok else '❌'} `{name}` · {detail}" for name, ok, detail in commands_result]
        lines += ["", "**Controlli nel codice**", *[f"{'✅' if ok else '❌'} {name}" for name, ok in code_result]]
        embed = make_embed("Permissions check", lines[:60])
        await send_test(channel, "Permessi dei comandi (controlli veri, membri finti)", embed=embed)
        total = len(commands_result) + len(code_result)
        passed = sum(ok for _, ok, _ in commands_result) + sum(ok for _, ok in code_result)
        return f"{'✅' if passed == total else '❌'} Permessi: {passed}/{total} controlli corretti"

    async def run_music(self, channel: discord.TextChannel, query: str = "bleach number one") -> str:
        """Test di /play con le funzioni vere: suggerimenti (ricerca, link, link non valido), audio estratto e
        convertito da ffmpeg, e una riproduzione reale di pochi secondi in un canale vocale VUOTO (se c'è)."""
        from cogs.music import QueuedTrack, current_embed, now_playing_embed, queue_embed
        from utils import youtube
        music = self.bot.get_cog("Music")
        results = []

        from cogs.music import davey_compatible
        davey_ok, davey_text = davey_compatible()
        results.append((f"Cifratura vocale: {davey_text}" + ("" if davey_ok else " (serve 0.1.x: il bot non si sentirebbe)"),
                        davey_ok))
        choices = await music.suggestions(query)
        results.append((f"Suggerimenti per `{query}`: {len(choices)}", bool(choices)))
        link = choices[0].value if choices else "https://youtu.be/7JEjQG4-tpU"
        short_link = f"https://youtu.be/{youtube.video_id(link)}"
        link_choices = await music.suggestions(short_link)
        results.append((f"Suggerimento per un link: {link_choices[0].name if link_choices else 'nessuno'}",
                        len(link_choices) == 1 and link_choices[0].value == link))
        bad = await music.suggestions("https://example.com/video")
        results.append(("Link non YouTube segnalato come non valido", bool(bad) and bad[0].name.startswith("❌")))

        track = await youtube.resolve(link)
        source = None
        try:
            buffer = await youtube.prepare(track)
            ready = await buffer.wait_ready()
            results.append((f"Buffer pronto prima di suonare: {buffer.downloaded // 1000} KB "
                            f"(minimo {buffer.start_bytes // 1000} KB) in {buffer.ready_after or 0:.1f} s",
                            ready and buffer.downloaded >= min(buffer.start_bytes, buffer.downloaded if buffer.done else 1e12)))
            source = buffer.source()
            packet = await asyncio.to_thread(source.read)
            results.append((f"Audio dal buffer convertito da ffmpeg ({track.title})", bool(packet)))
        except Exception as error:
            results.append((f"Audio: errore {error!r}"[:200], False))
        finally:
            if source:
                source.cleanup()

        guild = channel.guild
        voice = next((c for c in guild.voice_channels if not c.members and c.permissions_for(guild.me).connect
                      and c.permissions_for(guild.me).speak), None)
        if guild.voice_client is not None:
            results.append(("Riproduzione reale saltata: il bot è già in un vocale", True))
        elif voice is None:
            results.append(("Riproduzione reale saltata: nessun canale vocale vuoto", True))
        else:
            # Riproduzione vera con la coda e i controlli del modulo musica (stesse funzioni dei comandi)
            player = music.player(guild)
            player.text_channel = channel
            try:
                second = (await youtube.search("bleach on the precipice of defeat", 1) or [track])[0]
                # Concorrenza: 3 /play nello stesso istante, con la funzione vera enqueue() (lock per server).
                # Deve entrare nel vocale una sola volta e UN solo /play deve far partire la riproduzione.
                listener = SimpleNamespace(id=guild.me.id, guild=guild, voice=SimpleNamespace(channel=voice))
                outcomes = await asyncio.gather(*[
                    music.enqueue(listener, QueuedTrack(t, guild.me), channel) for t in (track, second, track)])
                starters = [o for o in outcomes if o[2]]
                results.append(("3 /play contemporanei: nessun errore, 1 solo avvia, posizioni 1-2-3",
                                all(o[0] is None for o in outcomes) and len(starters) == 1
                                and sorted(o[1] for o in outcomes) == [1, 2, 3]))
                await music.play_next(guild)
                voice_client = guild.voice_client
                loops_start, time_start = voice_client._player.loops, youtube.real_time()
                await asyncio.sleep(4)
                results.append((f"Riproduzione reale in {voice.mention}, 2 brani in coda",
                                voice_client.is_playing() and len(player.queue) == 2))
                # Senza scatti: i pacchetti inviati devono seguire il tempo reale (20 ms l'uno), senza raffiche
                sent = (voice_client._player.loops - loops_start) * 0.02
                elapsed = youtube.real_time() - time_start  # tempo vero, anche se il PC corregge l'ora
                drift = await asyncio.to_thread(youtube.clock_drift, 1.0)
                results.append((f"Pacchetti al ritmo reale (orologio del PC {drift:+.1f}%, riproduttore "
                                f"{'orologio reale' if discord.player.time is youtube._PlayerClock else 'orologio NORMALE'})",
                                discord.player.time is youtube._PlayerClock or abs(drift) < 0.5))
                results.append((f"Audio regolare: {sent:.1f} s inviati in {elapsed:.1f} s (nessuna raffica di recupero)",
                                abs(sent - elapsed) < 0.5))
                source = voice_client.source
                results.append((f"Misura scatti lato bot: {source.lag_report()}",
                                source.packets > 0 and not source.late and not source.slow))
                extra = await music.enqueue(listener, QueuedTrack(second, guild.me), channel)
                results.append(("/play durante la riproduzione va in coda senza ripartire",
                                extra[0] is None and not extra[2] and extra[1] == 3))
                await send_test(channel, "/queue (anteprima)", embed=queue_embed(player))
                results.append(("/pause mette in pausa", music.pause(guild) and voice_client.is_paused()))
                position = player.position()
                await asyncio.sleep(2)
                results.append(("In pausa l'avanzamento è fermo", player.position() == position))
                await send_test(channel, "/nowplaying (anteprima)",
                                embed=current_embed(player, voice, voice_client.is_paused()))
                results.append(("/resume riprende", music.resume(guild) and voice_client.is_playing()))
                # Brano successivo preparato in anticipo (come negli ultimi 30 s): poi /skip deve partire subito
                upcoming = music.prefetch_now(guild)
                prepared = await upcoming.prepared
                await prepared.wait_ready()
                results.append((f"Brano successivo preparato in anticipo: {prepared.downloaded // 1000} KB pronti",
                                prepared.downloaded > 0))
                skipped = music.skip(guild)
                switch_start = time.perf_counter()
                for _ in range(100):
                    await asyncio.sleep(0.1)
                    if voice_client.is_playing() and player.current and player.current.track is second:
                        break
                switch = time.perf_counter() - switch_start
                results.append((f"/skip passa al brano successivo in {switch:.1f} s (era già pronto)",
                                skipped is not None and player.current is not None and player.current.track is second
                                and voice_client.is_playing() and switch < 3))
                voice_client.stop()
                await asyncio.sleep(1)  # lascia chiudere yt-dlp/ffmpeg e cancellare il file temporaneo
                await music.stop(guild)
                results.append(("/stop svuota la coda ed esce dal vocale", guild.voice_client is None))
            except Exception as error:
                results.append((f"Riproduzione reale: errore {error!r}"[:200], False))
            finally:
                if guild.voice_client:
                    await music.leave(guild)
        lines = [f"{'✅' if ok else '❌'} {name}" for name, ok in results]
        await send_test(channel, "/play (suggerimenti, audio, vocale)", embed=make_embed("Music test", lines))
        await send_test(channel, "Messaggio di /play (anteprima)",
                        embed=now_playing_embed(QueuedTrack(track, guild.me), voice or channel))
        passed = sum(ok for _, ok in results)
        return f"{'✅' if passed == len(results) else '❌'} Musica: {passed}/{len(results)} controlli corretti"

    async def run_rules(self, channel: discord.TextChannel) -> None:
        await send_test(channel, "/regole (anteprima)")
        await channel.send(embeds=build_rules_embeds(), allowed_mentions=NO_PINGS)

    async def run_tickets(self, channel: discord.TextChannel, member: discord.Member) -> str:
        """Test reale: pannello, apertura, presa in carico e chiusura di un ticket (senza menzionare lo staff)."""
        tickets = self.bot.get_cog("Tickets")
        await send_test(channel, "Pannello ticket (anteprima: i pulsanti funzionano davvero)",
                        **panel_message(), view=TicketPanelView(tickets))
        result = await tickets.open_ticket(member, "Ticket di prova del modulo testing", ping_staff=False)
        if isinstance(result, str):
            return f"Ticket non aperto: {result}"
        await result.send("Messaggio di prova dentro il ticket 🧪")
        await tickets.claim_ticket(result, member)
        log_id = None if config.LOG_TICKET_CHANNEL_ID else channel.id
        await tickets.close_ticket(result, member, "Test completato", log_channel_id=log_id)
        log = channel.guild.get_channel(log_id or config.LOG_TICKET_CHANNEL_ID)
        return f"Ticket di prova aperto, preso in carico e chiuso: trascrizione in {log.mention}"

    async def run_all(self, channel: discord.TextChannel, member: discord.Member) -> list[str]:
        await send_test(channel, "Stato del bot", embed=await self.status_embed(channel.guild))
        await self.run_welcome(channel, member)
        await self.run_message_logs(channel, member)
        await self.run_members(channel, member)
        await self.run_other_logs(channel, member)
        await self.run_moderation(channel, member, member)
        clear_result = await self.run_clear(channel)
        await self.run_warns(channel, member, member)
        await self.run_warn_expiry(channel)
        await self.run_rules(channel)
        return [await self.run_permissions(channel), clear_result, await self.run_music(channel), await self.run_bot_profile(channel), await self.run_voice_audit(channel), await self.run_backup(channel), await self.run_media(channel), await self.run_webhook(channel), await self.run_warn_manual(channel, member), await self.run_permaban(channel, member), await self.run_thread(channel), await self.run_invite(channel), await self.run_tickets(channel, member)]

    # =====================================================================
    # Comandi slash /test ...
    # =====================================================================

    @staticmethod
    def test_channel(guild: discord.Guild, fallback: discord.abc.GuildChannel | None = None) -> discord.TextChannel | None:
        """Canale dove eseguire i test: TESTING_CHANNEL_ID, oppure `fallback` se non è impostato."""
        channel = guild.get_channel(config.TESTING_CHANNEL_ID or 0)
        if isinstance(channel, discord.TextChannel):
            return channel
        return fallback if isinstance(fallback, discord.TextChannel) else None

    async def _run(self, interaction: discord.Interaction, make_test) -> None:
        """Esegue `make_test(canale_di_test)` e risponde (solo a chi ha usato il comando) con l'esito.

        Rispondiamo SUBITO con un messaggio vero e poi lo aggiorniamo, invece di usare "sta pensando…":
        alcuni test cancellano messaggi in blocco, e questo può far perdere al client il messaggio di
        attesa, mostrando "l'applicazione non ha risposto" anche se il test è riuscito."""
        channel = self.test_channel(interaction.guild, interaction.channel)
        if channel is None:
            await interaction.response.send_message(
                "Canale di test non trovato: imposta `TESTING_CHANNEL_ID` nel .env.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"🧪 Test in corso in {channel.mention}…", ephemeral=True)
        try:
            result = await make_test(channel)
        except Exception as error:
            await interaction.edit_original_response(content=f"❌ Test fallito: `{error!r}`"[:2000])
            raise
        notes = result if isinstance(result, list) else [result] if isinstance(result, str) else []
        await interaction.edit_original_response(
            content="\n".join([f"✅ Test completato in {channel.mention}.", *notes])[:2000]
        )

    @test.command(name="status", description="Controlla configurazione, canali, ruoli e database",
        extras=doc("Test", "Mostra lo stato del bot: canali e ruoli del .env (trovati o no, permessi), database warn e "
            "ticket, moduli caricati, comandi senza guida.", examples=["/test status"]),
    )
    async def test_status(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)  # il controllo del pannello legge il canale
        await interaction.followup.send(embed=await self.status_embed(interaction.guild), ephemeral=True)

    @test.command(name="welcome", description="Anteprima del messaggio di benvenuto (inviata qui)",
        extras=doc("Test", "Mostra il messaggio di benvenuto con te come nuovo membro, nel canale di test "
            "(non nel canale di benvenuto).", examples=["/test welcome"]),
    )
    async def test_welcome(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_welcome(channel, interaction.user))

    @test.command(name="messages", description="Anteprima dei log di messaggi cancellati e modificati",
        extras=doc("Test", "Mostra come appaiono i log dei messaggi cancellati e modificati.",
        notes=["Per un test reale scrivi un messaggio, modificalo e cancellalo: i log arrivano in "
               "`LOG_MSG_CHANNEL_ID` (i messaggi dei bot sono ignorati)."], examples=["/test messages"]),
    )
    async def test_messages(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_message_logs(channel, interaction.user))

    @test.command(
        name="members", description="Anteprima dei log membri (entrate, uscite, kick, ban, timeout, nickname)",
        extras=doc("Test", "Mostra come appaiono tutti i log di `LOG_MEMBERS_CHANNEL_ID`, con te come membro.",
                   notes=["Per un test reale cambia il tuo nickname nel server: il log arriva in log-membri "
                          "con te come moderatore."], examples=["/test members"]),
    )
    async def test_members(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_members(channel, interaction.user))

    @test.command(
        name="logs", description="Anteprima dei log di ruoli, canali, voice, comandi, server e messaggi (extra)",
        extras=doc("Test", "Mostra come appaiono i log di `LOG_ROLES_CHANNEL_ID`, `LOG_CHANNELS_CHANNEL_ID`, "
                           "`LOG_VOICE_CHANNEL_ID`, `LOG_COMMANDS_CHANNEL_ID`, `LOG_SERVER_CHANNEL_ID` e i nuovi "
                           "log dei messaggi (cancellato da un moderatore, non in memoria, cancellazione multipla).",
                   notes=["Sono anteprime: nessun ruolo, canale o impostazione viene modificato.",
                          "Il log comandi è sempre reale: anche questo /test compare in log-comandi.",
                          "Per un test reale dei vocali entra ed esci da un canale vocale."],
                   examples=["/test logs"]),
    )
    async def test_logs(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_other_logs(channel, interaction.user))

    @test.command(name="thread", description="Crea, modifica e cancella un thread di prova (log reale in log-threads)",
        extras=doc("Test", "Test reale: crea un thread di prova nel canale, lo cancella dopo 3 secondi e i due log arrivano "
            "in `LOG_THREAD_CHANNEL_ID`.", examples=["/test thread"]),
    )
    async def test_thread(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_thread(channel))

    @test.command(
        name="media", description="Prova il recupero di foto/GIF dei messaggi cancellati",
        extras=doc("Test", "Test reale: invia un messaggio con un'immagine, lo salva come farebbe con quelli dei "
                           "membri, lo cancella e mostra il log con l'immagine recuperata.",
                   notes=["I messaggi dei bot non finiscono nel log vero: il risultato viene mostrato nel canale "
                          "di test.", "I media vengono tenuti al massimo 6 ore (e massimo 500 MB in tutto)."],
                   examples=["/test media"]),
    )
    async def test_media(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_media(channel))

    @test.command(
        name="webhook", description="Crea, rinomina ed elimina un webhook di prova (log reale in log-server)",
        extras=doc("Test", "Test reale: crea un webhook nel canale di test, lo rinomina e lo elimina; i tre log "
                           "arrivano in `LOG_SERVER_CHANNEL_ID`.", examples=["/test webhook"]),
    )
    async def test_webhook(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_webhook(channel))

    @test.command(name="invite", description="Crea e cancella un invito di prova (log reale in log-invite)",
        extras=doc("Test", "Test reale: crea un invito monouso, lo cancella dopo 3 secondi e i due log arrivano in "
            "`LOG_INVITE_CHANNEL_ID`.", examples=["/test invite"]),
    )
    async def test_invite(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_invite(channel))

    @test.command(name="moderation", description="Anteprima di timeout, ban, kick, assegna e clear (nessuna sanzione reale)",
        extras=doc("Test", "Mostra i messaggi di /timeout, /untimeout, /ban, /kick, /assegna e /clear con te come bersaglio, "
            "senza applicare nessuna sanzione.", examples=["/test moderation"]),
    )
    async def test_moderation(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_moderation(channel, interaction.user, interaction.user))

    @test.command(
        name="clear", description="Prova /clear: cancella 2 di 5 messaggi di prova e controlla che siano i più recenti",
        extras=doc("Test", "Test reale di /clear: il bot invia 5 messaggi di prova nel canale di test, ne cancella 2 "
                           "con la stessa funzione di /clear e controlla che siano spariti i 2 più recenti. "
                           "Poi cancella anche gli altri 3.",
                   notes=["Vengono cancellati solo i messaggi di prova del bot."], examples=["/test clear"]),
    )
    async def test_clear(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_clear(channel))

    @test.command(name="warns", description="Anteprima dei messaggi dei warn (nessun ruolo o dato modificato)",
        extras=doc("Test", "Mostra i messaggi di Warn 1, Warn 2, Permaban, /unwarn e scadenza automatica, senza toccare "
            "ruoli o database.", examples=["/test warns"]),
    )
    async def test_warns(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_warns(channel, interaction.user, interaction.user))

    @test.command(
        name="warn-expiry", description="Calendario delle scadenze dei warn attivi (non toglie nulla)",
        extras=doc("Test", "Mostra tutti i warn attivi con il giorno in cui sono stati dati, il giorno in cui "
                           "scadono e quanti giorni mancano. Quelli segnati ⏰ verranno tolti al prossimo controllo.",
                   notes=["Sola lettura: non toglie ruoli e non modifica il database.",
                          "Il controllo vero avviene ogni giorno alle 00:01 (ora italiana) e a ogni avvio del bot."],
                   examples=["/test warn-expiry"]),
    )
    async def test_warn_expiry(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_warn_expiry(channel))

    @test.command(
        name="warn-manual", description="Prova i cambi a mano dei ruoli warn (Warn 1 ↔ Warn 2) sul bot",
        extras=doc("Test", "Test reale della gestione a mano: cambia davvero i ruoli warn del BOT come farebbe lo "
                           "staff (Warn 1 → Warn 2 → di nuovo Warn 1 → nessun warn) e controlla a ogni passo "
                           "database e ruoli: un solo ruolo alla volta, quello giusto. Mostra anche il messaggio "
                           "di quando qualcuno senza permessi cambia un ruolo warn.",
                   notes=["Nessun utente reale viene toccato: il membro di prova è il bot.",
                          "I log del test arrivano nel canale di test, non nel log di moderazione."],
                   examples=["/test warn-manual"]),
    )
    async def test_warn_manual(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_warn_manual(channel, interaction.user))

    @test.command(
        name="permaban", description="Prova il permaban sul bot: permaban, canale sban e sban",
        extras=doc("Test", "Test reale sul BOT stesso: lo mette in permaban (ruoli salvati e tolti, solo il ruolo "
                           "Permaban), controlla che verrebbe disconnesso dai vocali, apre il canale privato di sban come se fossero passati 30 giorni, poi lo "
                           "sbanna (ruoli restituiti, canale chiuso con trascrizione, Warn 1 + Warn 2) e controlla "
                           "ogni passaggio.",
                   notes=["Nessun utente reale viene toccato: il membro di prova è il bot.",
                          "I log del test vanno nel canale di test; alla fine i warn di prova vengono cancellati.",
                          "Lo staff non viene menzionato nel canale sban di prova."],
                   examples=["/test permaban"]),
    )
    async def test_permaban(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_permaban(channel, interaction.user))

    @test.command(
        name="backup", description="Prova la rotazione dei backup e mostra i backup del database",
        extras=doc("Test", "Prova il backup su una copia temporanea del database: ne fa 7 e controlla che restino "
                           "solo gli ultimi 5. Poi mostra l'elenco dei backup veri e l'orario di quello automatico.",
                   notes=["I backup veri non vengono creati né cancellati dal test."], examples=["/test backup"]),
    )
    async def test_backup(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_backup(channel))

    @test.command(
        name="bot-profile", description="Prova nome e immagine del bot durante la musica e /bot-avatar",
        extras=doc("Test", "Controlla la scelta a caso del capitano della musica, le sue immagini, che il log "
                           "membri ignori questi cambi e i controlli sul file di /bot-avatar. Cambia davvero il "
                           "nome del bot e lo rimette subito.",
                   notes=["L'immagine del bot non viene cambiata (Discord limita i cambi): viene solo mostrata.",
                          "Se il bot è in un vocale il cambio di nome reale viene saltato."],
                   examples=["/test bot-profile"]),
    )
    async def test_bot_profile(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_bot_profile(channel))

    @test.command(
        name="voice-audit", description="Prova come il bot scopre chi sposta o disconnette dai vocali",
        extras=doc("Test", "Simula il registro di controllo (spostamenti singoli, raggruppati, uscite volontarie, due "
                           "moderatori insieme, disconnessioni) e controlla che il bot attribuisca ogni azione al "
                           "moderatore giusto.",
                   notes=["È una simulazione: nessuno viene spostato e il registro vero non viene usato.",
                          "Per una prova reale sposta qualcuno (o te stesso, da un altro account) tra due vocali "
                          "e guarda log-voice."],
                   examples=["/test voice-audit"]),
    )
    async def test_voice_audit(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_voice_audit(channel))

    @test.command(
        name="permissions", description="Verifica che ogni comando sia usabile solo da chi ha i permessi giusti",
        extras=doc("Test", "Per ogni comando esegue i controlli veri che Discord fa quando qualcuno lo usa, con un "
                           "membro finto senza permessi e uno con il permesso richiesto, e controlla anche chi lo "
                           "vede nel menu. Poi verifica i controlli nel codice: gerarchia dei ruoli, /assegna, staff "
                           "dei ticket, warn dati a mano.",
                   notes=["La tabella di chi deve poter usare cosa è POLICY in `utils/_permissions_selftest.py`: "
                          "un comando nuovo va aggiunto lì, altrimenti il test lo segnala.",
                          "Nessun membro reale viene usato."],
                   examples=["/test permissions"]),
    )
    async def test_permissions(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_permissions(channel))

    @test.command(
        name="music", description="Prova /play e i controlli (coda, pausa, skip, stop) in un vocale vuoto",
        extras=doc("Test", "Prova le funzioni vere di /play: i suggerimenti per una ricerca, per un link e per un link "
                           "non valido; l'estrazione dell'audio da YouTube con ffmpeg; poi entra in un canale vocale "
                           "VUOTO con 2 brani in coda e prova davvero /pause, /resume, /skip e /stop.",
                   notes=["Se non ci sono vocali vuoti, o il bot è già in un vocale, la riproduzione reale viene "
                          "saltata.", "Mostra anche l'anteprima del messaggio *Now playing*."],
                   examples=["/test music"]),
    )
    async def test_music(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_music(channel))

    @test.command(name="rules", description="Anteprima del regolamento (/regole)",
        extras=doc("Test", "Mostra il regolamento come lo pubblicherebbe /regole.", examples=["/test rules"]),
    )
    async def test_rules(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_rules(channel))

    @test.command(name="tickets", description="Apre, prende in carico e chiude un ticket di prova (senza menzionare lo staff)",
        extras=doc("Test", "Test reale: mostra il pannello, apre un ticket a tuo nome (senza menzionare lo staff), lo prende "
            "in carico e lo chiude. La trascrizione va in `LOG_TICKET_CHANNEL_ID`, oppure nel canale di test se non è impostato.",
        examples=["/test tickets"]),
    )
    async def test_tickets(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_tickets(channel, interaction.user))

    @test.command(name="all", description="Esegue tutti i test uno dopo l'altro",
        extras=doc("Test", "Esegue tutti i test uno dopo l'altro nel canale di test (`TESTING_CHANNEL_ID`).",
        notes=["Comprende i test reali di thread, inviti e ticket."], examples=["/test all"]),
    )
    async def test_all(self, interaction: discord.Interaction):
        await self._run(interaction, lambda channel: self.run_all(channel, interaction.user))


async def setup(bot: commands.Bot):
    await bot.add_cog(Testing(bot))
