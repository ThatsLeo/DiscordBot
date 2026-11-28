"""Permaban con ruolo → log in LOG_MODS_CHANNEL_ID

Al 3° warn (o se lo staff assegna a mano il ruolo PERMABAN_ROLE_ID) il membro NON viene bannato da Discord:
- i suoi ruoli vengono salvati nel database e tolti; gli resta solo il ruolo Permaban, che non vede nessun
  canale (nel server @everyone non ha permessi: i canali si vedono solo grazie ai ruoli);
- dopo APPEAL_DAYS giorni il bot apre un canale privato tra lui e lo staff (TICKET_STAFF_ROLE_ID) nella
  categoria PERMABAN_CATEGORY_ID (creata dal bot se manca) per chiedere lo sban;
- se esce e rientra, il ruolo Permaban viene rimesso; i ruoli che riceve nel frattempo (es. dalla verifica)
  vengono tolti;
- se entra in un canale vocale (possibile solo con permessi personali sul canale, es. dati a mano o da
  TempVoice) viene disconnesso subito e la cosa finisce nel log;
- /unpermaban (o togliere a mano il ruolo, se si ha il permesso) restituisce i ruoli salvati e, come da
  regolamento, assegna Warn 1 + Warn 2 per 30 + 30 giorni.
"""
import asyncio
import datetime
import re

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    LOG_MODS_CHANNEL_ID, PERMABAN_CATEGORY_ID, PERMABAN_ROLE_ID, PERMABAN_VIEWER_IDS, TICKET_STAFF_ROLE_ID,
)
from cogs.tickets import build_transcript
from cogs.warns import WARN_ROLE_IDS, can_manage_warns, fmt_day
from utils import audit
from utils import database as db
from utils.embeds import make_embed, send_log
from utils.help_docs import doc
from utils.moderation import NO_REASON, mod_embed, reply_and_log

APPEAL_DAYS = 30  # dal regolamento: dopo 30 giorni si può chiedere lo sban
UNBAN_WARN_DAYS = 30  # in caso di sban si rientra con Warn 1 + Warn 2 per 30 + 30 giorni
CATEGORY_NAME = "☢️ PERMABAN"
DAILY_CHECK_TIME = datetime.time(hour=0, minute=2, tzinfo=db.TIMEZONE)
COLOR = discord.Color.from_rgb(155, 92, 255)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "utente"


# --- Embed (usati anche dal modulo testing) ---

def permaban_embed(user: discord.abc.User, moderator: discord.abc.User | None, reason: str,
                   appeal_on: datetime.date, *, manual: bool = False, added: int = 1) -> discord.Embed:
    lines = ["**Level:** Permaban (3° warn)" if not manual else "**Level:** Permaban",
             f"**Reason:** {reason}",
             f"**Appeal:** potrà chiedere lo sban dal {fmt_day(appeal_on, relative=True)}"]
    if manual:
        lines.append("**Method:** ruolo assegnato a mano")
    if added > 1:
        lines.append(f"**Warns added:** {added} (Permaban diretto)" if added == 3 else f"**Warns added:** {added}")
    return mod_embed("Member permabanned", user, moderator, lines)


def appeal_opened_embed(user: discord.abc.User, channel: discord.abc.GuildChannel, record: dict) -> discord.Embed:
    return mod_embed("Permaban appeal opened", user, None, [
        f"**Channel:** {channel.mention} (`{channel.name}`)",
        f"**Permaban since:** {fmt_day(record['given_on'])}",
        f"**Original reason:** {record['reason']}",
    ])


def appeal_welcome_embed(user: discord.abc.User, record: dict) -> discord.Embed:
    embed = discord.Embed(
        title="✦ RICHIESTA DI SBAN",
        description=(
            f"Ciao {user.mention}, sono passati {APPEAL_DAYS} giorni dal tuo permaban "
            f"(dato il {fmt_day(record['given_on'])}).\n\n"
            "Da qui puoi chiedere allo staff una valutazione per lo sban: spiega con calma la situazione.\n"
            "In caso di sban rientrerai con **Warn 1** e **Warn 2** per 30 + 30 giorni."
        ),
        color=COLOR,
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    return embed


def unpermaban_embed(user: discord.abc.User, moderator: discord.abc.User | None, reason: str,
                     restored: int, warns_until: datetime.date) -> discord.Embed:
    return mod_embed("Permaban removed", user, moderator, [
        f"**Reason:** {reason}",
        f"**Roles restored:** {restored}",
        f"**Warns:** Warn 1 + Warn 2 fino al {fmt_day(warns_until)}",
    ])


def permaban_reverted_embed(user: discord.abc.User, moderator: discord.abc.User, added: bool) -> discord.Embed:
    action = "assegnato" if added else "tolto"
    return mod_embed("Permaban change reverted", user, moderator, [
        f"**Reason:** ruolo Permaban {action} a mano da chi non ha il permesso **Metti in timeout i membri**: "
        "modifica annullata",
    ])


def voice_blocked_embed(user: discord.abc.User, channel: discord.abc.GuildChannel) -> discord.Embed:
    return mod_embed("Permaban voice blocked", user, None, [
        f"**Channel:** {channel.mention} (`{channel.name}`)",
        "**Action:** disconnesso subito: chi è in permaban non può stare nei canali vocali",
        "**Note:** può entrarci solo se qualcuno gli ha dato permessi personali su quel canale",
    ])


def is_permabanned(member: discord.Member) -> bool:
    """In permaban = registrato nel database oppure con il ruolo Permaban (anche dato da poco)."""
    return db.get_permaban(member.guild.id, member.id) is not None or \
        any(r.id == PERMABAN_ROLE_ID for r in getattr(member, "roles", []))


class Permaban(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        db.init_db()
        self.startup_done = False
        self.log_override_channel_id: int | None = None  # usato dai test
        self.daily_check.start()

    def cog_unload(self):
        self.daily_check.cancel()

    # --- Utilità ---

    @staticmethod
    def role(guild: discord.Guild) -> discord.Role | None:
        return guild.get_role(PERMABAN_ROLE_ID or 0)

    async def log(self, guild: discord.Guild, embed: discord.Embed, file: discord.File | None = None,
                  log_channel_id: int | None = None) -> None:
        channel_id = log_channel_id or self.log_override_channel_id or LOG_MODS_CHANNEL_ID
        if channel_id:
            await send_log(guild, channel_id, embed, file)

    @staticmethod
    def removable(member: discord.Member, role: discord.Role) -> bool:
        """Ruoli che il permaban toglie: tutti tranne @everyone, quelli gestiti (bot, booster) e quelli sopra il bot."""
        return not role.is_default() and not role.managed and role < member.guild.me.top_role \
            and role.id != PERMABAN_ROLE_ID

    @staticmethod
    def viewers(guild: discord.Guild) -> list[discord.Role | discord.Member]:
        """Ruoli e membri di PERMABAN_VIEWER_IDS (es. Owner, Co-Owner) che vedono categoria e canali di sban."""
        found = []
        for target_id in PERMABAN_VIEWER_IDS:
            target = guild.get_role(target_id) or guild.get_member(target_id)
            if target is not None:
                found.append(target)
        return found

    @staticmethod
    def viewer_overwrite() -> discord.PermissionOverwrite:
        return discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                           manage_messages=True)

    async def ensure_category(self, guild: discord.Guild) -> discord.CategoryChannel | None:
        """Trova (o crea) la categoria e si assicura che PERMABAN_VIEWER_IDS la possano vedere."""
        category = guild.get_channel(PERMABAN_CATEGORY_ID or 0)
        if not isinstance(category, discord.CategoryChannel):
            category = discord.utils.get(guild.categories, name=CATEGORY_NAME)
        if category is None:
            category = await guild.create_category(
                CATEGORY_NAME,
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(view_channel=True, manage_channels=True),
                },
                reason="Categoria per le richieste di sban dei permaban",
            )
            print(f"Creata la categoria {CATEGORY_NAME}: metti PERMABAN_CATEGORY_ID = \"{category.id}\" nel .env")
        # Accesso per chi è in PERMABAN_VIEWER_IDS (anche nei canali di sban già aperti)
        for target in self.viewers(guild):
            for channel in [category, *category.channels]:
                if channel.overwrites_for(target) != self.viewer_overwrite():
                    await channel.set_permissions(target, overwrite=self.viewer_overwrite(),
                                                  reason="Accesso alla categoria permaban (PERMABAN_VIEWER_IDS)")
        return category

    # --- Logica (usata da /warn, comandi, ruoli a mano e test) ---

    async def apply(self, member: discord.Member, moderator: discord.abc.User | None, reason: str) -> datetime.date | None:
        """Mette in permaban: salva e toglie i ruoli, lascia solo Permaban. Restituisce il giorno dello sban."""
        guild = member.guild
        role = self.role(guild)
        if role is None:
            print("PERMABAN_ROLE_ID non impostato o ruolo non trovato: permaban non applicato")
            return None
        today = db.today()
        appeal_on = today + datetime.timedelta(days=APPEAL_DAYS)
        saved = [r.id for r in member.roles if self.removable(member, r) and r.id not in WARN_ROLE_IDS.values()]
        # Prima il database, poi i ruoli: così gli eventi "ruolo cambiato" vedono già lo stato giusto
        db.delete_member_warns(guild.id, member.id)
        db.add_permaban(guild.id, member.id, moderator.id if moderator else None, reason, today, appeal_on, saved)
        keep = [r for r in member.roles if not r.is_default() and not self.removable(member, r) and r != role]
        await member.edit(roles=[*keep, role], reason=f"Permaban: {reason}"[:500])
        if member.voice and member.voice.channel:
            try:
                await member.move_to(None, reason="Permaban")
            except discord.HTTPException:
                pass
        return appeal_on

    async def enforce(self, member: discord.Member, record: dict) -> None:
        """Un membro in permaban deve avere solo il ruolo Permaban (più quelli che il bot non può togliere)."""
        role = self.role(member.guild)
        if role is None:
            return
        extra = [r for r in member.roles if self.removable(member, r)]
        if extra or role not in member.roles:
            keep = [r for r in member.roles if not r.is_default() and not self.removable(member, r) and r != role]
            await member.edit(roles=[*keep, role], reason="Membro in permaban")
        if record["appeal_channel_id"]:
            channel = member.guild.get_channel(record["appeal_channel_id"])
            if channel is not None:
                await channel.set_permissions(member, view_channel=True, send_messages=True,
                                              read_message_history=True, attach_files=True)

    async def open_appeal(self, member: discord.Member, record: dict, *, ping_staff: bool = True) -> discord.TextChannel | None:
        """Apre il canale privato per chiedere lo sban."""
        guild = member.guild
        category = await self.ensure_category(guild)
        if category is None:
            return None
        staff = guild.get_role(TICKET_STAFF_ROLE_ID or 0)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                                  read_message_history=True, embed_links=True, attach_files=True),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                attach_files=True),
        }
        if staff:
            overwrites[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                            read_message_history=True, manage_messages=True)
        for target in self.viewers(guild):
            overwrites[target] = self.viewer_overwrite()
        channel = await category.create_text_channel(
            f"sban-{slug(member.name)}", overwrites=overwrites,
            topic=f"Richiesta di sban di {member.name} · permaban del {record['given_on']}",
            reason=f"Richiesta di sban di {member.name}",
        )
        db.set_appeal_channel(guild.id, member.id, channel.id)
        content = member.mention + (f" {staff.mention}" if staff and ping_staff else "")
        await channel.send(content=content, embed=appeal_welcome_embed(member, record),
                           allowed_mentions=discord.AllowedMentions(users=True, roles=ping_staff))
        await self.log(guild, appeal_opened_embed(member, channel, record))
        return channel

    async def lift(self, member: discord.Member, moderator: discord.abc.User | None, reason: str) -> tuple[int, datetime.date] | None:
        """Toglie il permaban: ruoli restituiti, canale sban chiuso (trascrizione nel log), Warn 1 + Warn 2."""
        guild = member.guild
        record = db.get_permaban(guild.id, member.id)
        if record is None:
            return None
        db.delete_permaban(guild.id, member.id)  # prima il database (vedi apply)

        channel = guild.get_channel(record["appeal_channel_id"] or 0)
        if isinstance(channel, discord.TextChannel):
            transcript, _ = await build_transcript(channel, {
                "id": f"sban-{member.id}", "user_id": member.id, "reason": record["reason"],
                "created_at": record["given_on"] + "T00:00",
            })
            await self.log(guild, make_embed("Permaban appeal closed", [
                f"**User:** {member.mention} (`{member.name}`)", f"**Channel:** `{channel.name}`",
            ]), transcript)
            await channel.delete(reason=f"Permaban tolto a {member.name}")

        role = self.role(guild)
        restored = [r for rid in db.saved_role_ids(record)
                    if (r := guild.get_role(rid)) and not r.managed and r < guild.me.top_role]
        roles = [r for r in member.roles if not r.is_default() and r != role]
        await member.edit(roles=[*roles, *[r for r in restored if r not in roles]], reason=f"Sban: {reason}"[:500])

        warns = self.bot.get_cog("Warns")
        mod_id = moderator.id if moderator else None
        warns.add_warn_level(member, 1, mod_id, "Rientro dopo il permaban")
        until = warns.add_warn_level(member, 2, mod_id, "Rientro dopo il permaban", UNBAN_WARN_DAYS)
        await warns.sync_roles(member)
        return len(restored), until

    # --- /unpermaban ---

    @app_commands.command(
        name="unpermaban", description="Toglie il permaban: restituisce i ruoli e dà Warn 1 + Warn 2",
        extras=doc("Warn", "Toglie il permaban a un membro: gli restituisce i ruoli che aveva, chiude il suo canale "
                           "di richiesta sban (la conversazione va nel log) e, come da regolamento, gli assegna "
                           "Warn 1 e Warn 2 per 30 + 30 giorni.",
                   notes=["Il permaban si dà con il 3° /warn oppure assegnando a mano il ruolo Permaban.",
                          "Stesso risultato se togli a mano il ruolo Permaban (serve il permesso Metti in timeout "
                          "i membri).",
                          "Il membro deve essere nel server.",
                          "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
                   examples=["/unpermaban user:@Mario reason:sban approvato"]),
    )
    @app_commands.describe(user="Il membro a cui togliere il permaban", reason="Motivo (facoltativo)")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(manage_roles=True, manage_channels=True)
    async def unpermaban(self, interaction: discord.Interaction, user: discord.Member, reason: str = NO_REASON):
        if db.get_permaban(interaction.guild.id, user.id) is None:
            await interaction.response.send_message(f"{user.mention} non è in permaban.", ephemeral=True,
                                                    allowed_mentions=discord.AllowedMentions.none())
            return
        await interaction.response.send_message("⏳ Rimozione del permaban in corso…", ephemeral=True)
        restored, until = await self.lift(user, interaction.user, reason)
        embed = unpermaban_embed(user, interaction.user, reason, restored, until)
        await interaction.edit_original_response(content="✅ Permaban tolto.")
        await interaction.channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        await self.log(interaction.guild, embed)

    # --- Eventi ---

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        # Entrato (o spostato) in un vocale mentre è in permaban: fuori subito
        if after.channel is None or before.channel == after.channel or not is_permabanned(member):
            return
        try:
            await member.move_to(None, reason="Membro in permaban: non può stare nei canali vocali")
        except discord.HTTPException as error:
            print(f"Impossibile disconnettere {member} (permaban) da {after.channel}: {error!r}")
            return
        await self.log(member.guild, voice_blocked_embed(member, after.channel))

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        record = db.get_permaban(member.guild.id, member.id)
        if record is None:
            return
        await self.enforce(member, record)
        if record["appeal_channel_id"] is None and db.from_day(record["appeal_on"]) <= db.today():
            await self.open_appeal(member, record)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.roles == after.roles or PERMABAN_ROLE_ID is None:
            return
        record = db.get_permaban(after.guild.id, after.id)
        has_role = any(r.id == PERMABAN_ROLE_ID for r in after.roles)
        if record and has_role:
            await self.enforce(after, record)  # es. la verifica gli ha ridato il ruolo Member
            return
        if not record and not has_role:
            return
        # Ruolo Permaban cambiato a mano: chi è stato?
        entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.member_role_update)
        moderator = after.guild.get_member(entry.user.id) if entry and entry.user else None
        member = after.guild.get_member(after.id) or after
        allowed = moderator is not None and not moderator.bot and can_manage_warns(moderator)
        if record and not has_role:  # tolto a mano
            if allowed:
                result = await self.lift(member, moderator, "Ruolo tolto a mano")
                if result:
                    await self.log(member.guild, unpermaban_embed(member, moderator, "Ruolo tolto a mano", *result))
            else:
                await self.enforce(member, record)
                if moderator and not moderator.bot:
                    await self.log(member.guild, permaban_reverted_embed(member, moderator, added=False))
        elif has_role and not record:  # assegnato a mano
            if allowed:
                appeal_on = await self.apply(member, moderator, "Ruolo assegnato a mano")
                if appeal_on:
                    await self.log(member.guild, permaban_embed(member, moderator, "Ruolo assegnato a mano",
                                                                appeal_on, manual=True))
            else:
                await member.remove_roles(self.role(member.guild), reason="Permaban assegnato senza permesso")
                if moderator and not moderator.bot:
                    await self.log(member.guild, permaban_reverted_embed(member, moderator, added=True))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        record = db.get_permaban_by_channel(channel.id)
        if record:  # canale sban eliminato a mano: si potrà riaprire solo con un nuovo controllo
            db.set_appeal_channel(record["guild_id"], record["user_id"], None)

    # --- Controllo giornaliero e all'avvio ---

    async def process_due_appeals(self) -> int:
        opened = 0
        for record in db.get_due_appeals():
            guild = self.bot.get_guild(record["guild_id"])
            member = guild.get_member(record["user_id"]) if guild else None
            if member is not None:  # chi non è nel server lo riceverà quando rientra
                await self.open_appeal(member, record)
                opened += 1
        return opened

    async def reconcile(self) -> None:
        """All'avvio: ruoli e database allineati (modifiche fatte mentre il bot era spento)."""
        for guild in self.bot.guilds:
            role = self.role(guild)
            if role is None:
                continue
            for member in role.members:
                if db.get_permaban(guild.id, member.id) is None:
                    await self.apply(member, None, "Ruolo presente all'avvio del bot")
            for record in db.get_all_permabans():
                member = guild.get_member(record["user_id"]) if record["guild_id"] == guild.id else None
                if member is not None:
                    # Prudenza: senza sapere chi ha tolto il ruolo (es. è uscito e rientrato a bot spento) lo rimettiamo
                    await self.enforce(member, record)

    @tasks.loop(time=DAILY_CHECK_TIME)
    async def daily_check(self):
        await self.process_due_appeals()

    @daily_check.before_loop
    async def before_daily_check(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_ready(self):
        if self.startup_done:
            return
        self.startup_done = True
        for guild in self.bot.guilds:
            if self.role(guild):
                await self.ensure_category(guild)
        await self.reconcile()
        await self.process_due_appeals()

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        moderation = self.bot.get_cog("Moderation")
        if moderation:
            await moderation.cog_app_command_error(interaction, error)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Permaban(bot))
