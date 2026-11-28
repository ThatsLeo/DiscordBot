"""Sistema warn: /warn, /warnings, /unwarn, scadenza automatica e gestione dei ruoli a mano
→ log in LOG_MODS_CHANNEL_ID

Regole (salvate nel database, tabella warn_levels):
- 1° warn → ruolo Warn 1 per 30 giorni
- 2° warn → ruolo Warn 2 per 14-30 giorni (scelti dal moderatore), in aggiunta ai giorni
  rimanenti del Warn 1: entrambi i ruoli scadono insieme alla fine del Warn 2
- 3° warn → Permaban con ruolo (vedi cogs/permaban.py)

Funziona a GIORNI (ora italiana) e senza storico: il database contiene solo i warn attivi.
Un warn tolto (scaduto, /unwarn, ruolo tolto a mano) viene cancellato.

Ruoli: ogni membro ha UN SOLO ruolo warn, quello del livello attuale (Warn 2 sostituisce Warn 1;
togliendo il Warn 2 torna il Warn 1). Nel database restano entrambi i warn, per scadenze e ritorno indietro.

Il ruolo è la "verità" visibile: se lo staff cambia a mano il ruolo warn di un membro, il bot porta il
database al livello del ruolo (e registra chi l'ha fatto). A ogni avvio il database viene riallineato ai ruoli.
"""
import datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import LOG_MODS_CHANNEL_ID, WARN_1_ROLE_ID, WARN_2_ROLE_ID
from utils import audit
from utils import database as db
from utils.embeds import make_embed, send_log
from utils.help_docs import doc
from utils.moderation import NO_REASON, check_target, mod_embed, reply_and_log

WARN_ROLE_IDS = {1: WARN_1_ROLE_ID, 2: WARN_2_ROLE_ID}
LEVEL_NAMES = {1: "Warn 1", 2: "Warn 2", 3: "Permaban"}
EXPIRY_CHECK_TIME = datetime.time(hour=0, minute=1, tzinfo=db.TIMEZONE)  # ogni giorno alle 00:01
MANUAL_REASON = "Ruolo assegnato a mano"


def level_label(guild: discord.Guild, level: int) -> str:
    role = guild.get_role(WARN_ROLE_IDS.get(level) or 0)
    return f"{role.mention} (`{role.name}`)" if role else LEVEL_NAMES[level]


def fmt_day(value: str | datetime.date | None, relative: bool = False) -> str:
    """Giorno in formato Discord (es. "16 dicembre 2026"), con "tra N giorni" se relative=True."""
    day = db.from_day(value) if isinstance(value, str) else value
    if day is None:
        return "Never"
    start = db.day_start(day)
    text = discord.utils.format_dt(start, "D")
    return f"{text} ({discord.utils.format_dt(start, 'R')})" if relative else text


def calculate_expiry(level: int, today: datetime.date, warn1_expires_on: datetime.date | None = None,
                     days: int | None = None) -> datetime.date:
    """Giorno di scadenza di un nuovo Warn 1 o Warn 2 (regole nella tabella warn_levels).
    Il Warn 2 parte dalla fine del Warn 1 (se c'è) e dura `days` giorni (predefinito: il minimo)."""
    rules = db.get_warn_level(level)
    if level == 1:
        return today + datetime.timedelta(days=rules["days_min"])
    start = max(today, warn1_expires_on or today)
    return start + datetime.timedelta(days=days or rules["days_min"])


def plan_warn_levels(current_level: int, amount: int) -> list[int]:
    """Livelli da assegnare aggiungendo `amount` warn a chi è al livello `current_level` (0 = nessun warn).
    Arrivare al 3° warn significa Permaban: in quel caso il piano è solo [3].
    Esempi: (0, 1) → [1] · (0, 2) → [1, 2] · (1, 1) → [2] · (1, 2) → [3] · (qualsiasi, 3) → [3]"""
    target = min(current_level + amount, 3)
    if target == 3:
        return [3]
    return list(range(current_level + 1, target + 1))


def can_manage_warns(member: discord.Member) -> bool:
    """Chi può dare e togliere warn: stesso permesso di /warn e /unwarn."""
    return member.guild_permissions.moderate_members or member.guild_permissions.administrator


# --- Embed (usati anche dal modulo testing) ---

def warn_embed(
    guild: discord.Guild,
    user: discord.abc.User,
    moderator: discord.abc.User | None,
    level: int,
    reason: str,
    expires_on: datetime.date | None,
    days: int | None = None,
    *,
    manual: bool = False,
    added: int = 1,
) -> discord.Embed:
    if level == 3:
        return mod_embed("Member permabanned", user, moderator, [
            "**Level:** Permaban (3° warn)",
            f"**Reason:** {reason}",
            "**Appeal:** dopo 30 giorni può chiedere una valutazione per lo sban",
        ])
    lines = [f"**Level:** {level_label(guild, level)}", f"**Reason:** {reason}"]
    if days:
        lines.append(f"**Duration:** {days} days (+ giorni rimanenti del Warn 1)")
    lines.append(f"**Expires:** {fmt_day(expires_on, relative=True)}")
    if level == 2:
        lines.append("**Next warn:** Permaban")
    if manual:
        lines.append("**Method:** ruolo assegnato a mano (durata standard)")
    if added > 1:
        lines.append(f"**Warns added:** {added}")
    return mod_embed("Member warned", user, moderator, lines)


def warn_ended_embed(
    guild: discord.Guild,
    user: discord.abc.User,
    moderator: discord.abc.User | None,
    warn: dict,
    title: str,
    reason: str | None = None,
) -> discord.Embed:
    """title: "Warn removed" | "Warn expired"."""
    lines = [
        f"**Level:** {level_label(guild, warn['level'])}",
        f"**Original reason:** {warn['reason']}",
        f"**Given:** {fmt_day(warn['given_on'])}",
    ]
    if reason:
        lines.append(f"**Reason:** {reason}")
    return mod_embed(title, user, moderator, lines)


def warns_removed_embed(
    guild: discord.Guild,
    user: discord.abc.User,
    moderator: discord.abc.User | None,
    warns: list[dict],
    reason: str | None = None,
    remaining: int = 0,
) -> discord.Embed:
    """Risposta di /unwarn: uno o più warn tolti insieme."""
    if len(warns) == 1:
        embed = warn_ended_embed(guild, user, moderator, warns[0], "Warn removed", reason)
        embed.description += f"\n**Remaining warns:** {remaining}"
        return embed
    lines = [f"**Removed:** {len(warns)} warns"]
    for warn in warns:
        lines.append(f"**{LEVEL_NAMES[warn['level']]}** · dato il {fmt_day(warn['given_on'])} · {warn['reason']}")
    if reason:
        lines.append(f"**Reason:** {reason}")
    lines.append(f"**Remaining warns:** {remaining}")
    return mod_embed("Warns removed", user, moderator, lines)


def manual_reverted_embed(guild: discord.Guild, user: discord.abc.User, moderator: discord.abc.User,
                          level: int, added: bool) -> discord.Embed:
    action = "aggiunto" if added else "tolto"
    return mod_embed("Warn change reverted", user, moderator, [
        f"**Level:** {level_label(guild, level)}",
        f"**Reason:** ruolo {action} a mano da chi non ha il permesso **Metti in timeout i membri**: "
        "modifica annullata",
    ])


class Warns(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        db.init_db()
        self.startup_done = False
        # Modifiche ai ruoli warn fatte dal bot stesso: non vanno trattate come modifiche a mano
        self.bot_role_changes: set[tuple[int, int]] = set()
        self.log_override_channel_id: int | None = None  # usato dai test per mandare i log nel canale di test
        self.daily_expiry_check.start()

    def cog_unload(self):
        self.daily_expiry_check.cancel()

    async def log(self, guild: discord.Guild, embed: discord.Embed, log_channel_id: int | None = None) -> None:
        channel_id = log_channel_id or LOG_MODS_CHANNEL_ID
        if channel_id:
            await send_log(guild, channel_id, embed)

    @staticmethod
    def db_level(member: discord.Member) -> int:
        """Livello attuale nel database: 0 = nessun warn, 1 = Warn 1, 2 = Warn 2."""
        return max((w["level"] for w in db.get_active_warns(member.guild.id, member.id)), default=0)

    @staticmethod
    def role_level(member: discord.Member) -> int:
        """Livello indicato dai ruoli del membro (il più alto, se per errore ne ha due)."""
        role_ids = {r.id for r in member.roles}
        return max((level for level, role_id in WARN_ROLE_IDS.items() if role_id in role_ids), default=0)

    async def sync_roles(self, member: discord.Member) -> None:
        """Dà al membro SOLO il ruolo del suo livello attuale nel database (Warn 1 oppure Warn 2)."""
        current = self.db_level(member)
        for level, role_id in WARN_ROLE_IDS.items():
            role = member.guild.get_role(role_id or 0)
            if role is None:
                continue
            has_role = role in member.roles
            if (level == current) == has_role:
                continue
            self.bot_role_changes.add((member.id, role.id))
            try:
                if has_role:
                    await member.remove_roles(role, reason=f"{LEVEL_NAMES[level]} non più attivo")
                else:
                    await member.add_roles(role, reason=f"{LEVEL_NAMES[level]} attivo")
            except discord.HTTPException:
                self.bot_role_changes.discard((member.id, role.id))
                raise

    async def fetch_user(self, user_id: int | None) -> discord.abc.User | None:
        if user_id is None:
            return None
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                return None
        return user

    # --- Logica dei warn (usata da comandi, ruoli a mano e test) ---

    def add_warn_level(self, member: discord.Member, level: int, moderator_id: int | None, reason: str,
                       days: int | None = None) -> datetime.date:
        """Salva un Warn 1 o Warn 2 nel database e restituisce il giorno di scadenza."""
        today = db.today()
        active = db.get_active_warns(member.guild.id, member.id)
        warn1 = next((w for w in active if w["level"] == 1), None)
        warn1_end = db.from_day(warn1["expires_on"]) if warn1 else None
        expires_on = calculate_expiry(level, today, warn1_end, days)
        if level == 2 and warn1:
            db.set_warn_expiry(warn1["id"], expires_on)  # il Warn 1 viene prolungato fino allo stesso giorno
        db.add_warn(member.guild.id, member.id, level, moderator_id, reason, today, expires_on)
        return expires_on

    def remove_warn(self, warn: dict) -> None:
        """Cancella un warn; se è un Warn 2, il Warn 1 torna alla sua scadenza originale."""
        db.delete_warn(warn["id"])
        if warn["level"] == 2:
            for w in db.get_active_warns(warn["guild_id"], warn["user_id"]):
                if w["level"] == 1:
                    original = db.from_day(w["given_on"]) + datetime.timedelta(days=db.get_warn_level(1)["days_min"])
                    db.set_warn_expiry(w["id"], original)

    def remove_warns(self, member: discord.Member, amount: int) -> list[dict]:
        """Toglie fino a `amount` warn, dal più alto; se ne ha meno, toglie quelli che ci sono."""
        removed = []
        for _ in range(amount):
            active = db.get_active_warns(member.guild.id, member.id)
            if not active:
                break
            warn = max(active, key=lambda w: (w["level"], w["given_on"]))  # prima il Warn 2, poi il Warn 1
            self.remove_warn(warn)
            removed.append(warn)
        return removed

    async def apply_manual_roles(self, member: discord.Member, moderator: discord.abc.User | None, *,
                                 log_channel_id: int | None = None) -> None:
        """Lo staff ha cambiato a mano i ruoli warn: porta il database al livello indicato dal ruolo."""
        guild = member.guild
        staff = guild.get_member(moderator.id) if moderator else None
        target = self.role_level(member)
        current = self.db_level(member)
        if current == 2 and target == 0:
            # Tolto il Warn 2 (l'unico ruolo che aveva): si torna al Warn 1, come con /unwarn
            target = 1

        if target != current and staff is not None and not staff.bot and not can_manage_warns(staff):
            # Chi l'ha fatto non può gestire i warn: rimettiamo i ruoli come da database
            await self.sync_roles(member)
            await self.log(guild, manual_reverted_embed(guild, member, staff, target or current, target > current),
                           log_channel_id)
            return

        if target > current:
            # Salita: 0 → 1, 0 → 2 oppure 1 → 2 (il Warn 2 parte dalla fine del Warn 1)
            expires_on = self.add_warn_level(member, target, moderator.id if moderator else None, MANUAL_REASON)
            await self.log(guild, warn_embed(guild, member, moderator, target, MANUAL_REASON, expires_on, manual=True),
                           log_channel_id)
        elif target < current:
            # Discesa: 2 → 1 (torna il Warn 1), 2 → 0 o 1 → 0 (warn tolti)
            active = db.get_active_warns(guild.id, member.id)
            for warn in sorted(active, key=lambda w: -w["level"]):
                if warn["level"] > target:
                    self.remove_warn(warn)
                    await self.log(guild, warn_ended_embed(guild, member, moderator, warn, "Warn removed",
                                                           "Ruolo cambiato a mano"), log_channel_id)
            if target == 1 and self.db_level(member) == 0:
                # Era Warn 2 senza un Warn 1 registrato: lo creiamo con la durata standard
                expires_on = self.add_warn_level(member, 1, moderator.id if moderator else None, MANUAL_REASON)
                await self.log(guild, warn_embed(guild, member, moderator, 1, MANUAL_REASON, expires_on, manual=True),
                               log_channel_id)
        # In ogni caso il membro deve avere un solo ruolo warn, quello giusto
        await self.sync_roles(member)

    # --- /warn ---

    @app_commands.command(
        name="warn", description="Assegna uno o più warn (1° Warn 1, 2° Warn 2, 3° Permaban)",
        extras=doc("Warn", "Assegna warn secondo il sistema disciplinare: il bot sceglie da solo il livello in base "
                           "ai warn attivi del membro e gestisce ruoli e scadenze. Con amount puoi assegnarne più "
                           "di uno insieme.",
                   notes=["amount è facoltativo (predefinito 1): quanti warn aggiungere ai warn attuali. "
                          "amount:3 dà sempre il Permaban diretto; da Warn 1, amount:2 porta al Permaban.",
                          "1° warn → ruolo Warn 1 per 30 giorni.",
                          "2° warn → ruolo Warn 2 per 14-30 giorni (parametro days, predefinito 14), aggiunti ai "
                          "giorni rimanenti del Warn 1: i due ruoli scadono insieme.",
                          "3° warn → Permaban: il membro perde tutti i ruoli e riceve solo il ruolo Permaban, "
                          "senza accesso ai canali; dopo 30 giorni il bot gli apre un canale privato per chiedere "
                          "lo sban (vedi /unpermaban). I suoi warn vengono cancellati.",
                          "Il parametro days vale solo quando si arriva al Warn 2.",
                          "Le durate sono in giorni: il warn viene tolto e cancellato da solo il giorno della "
                          "scadenza (controllo ogni giorno alle 00:01 e a ogni avvio del bot).",
                          "Il membro ha un solo ruolo warn: al Warn 2 il ruolo Warn 1 viene tolto e sostituito.",
                          "Puoi anche cambiare a mano il ruolo warn: il bot porta il database a quel livello "
                          "(durata standard: 30 giorni per il Warn 1, 14 giorni per il Warn 2).",
                          "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
                   examples=["/warn user:@Mario reason:offese in vocale",
                             "/warn user:@Mario reason:recidivo days:30",
                             "/warn user:@Mario reason:grave amount:2",
                             "/warn user:@Mario reason:gravissimo amount:3"]),
    )
    @app_commands.describe(
        user="Il membro da warnare",
        reason="Motivo del warn",
        amount="Quanti warn assegnare (1-3, predefinito 1): 3 = Permaban diretto",
        days="Solo per il Warn 2: durata in giorni (14-30, predefinito 14)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(manage_roles=True)
    async def warn(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        reason: str,
        amount: app_commands.Range[int, 1, 3] = 1,
        days: app_commands.Range[int, 1, 365] | None = None,
    ):
        error = check_target(interaction, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        guild = interaction.guild
        if db.get_permaban(guild.id, user.id):
            await interaction.response.send_message(f"{user.mention} è già in permaban.", ephemeral=True,
                                                    allowed_mentions=discord.AllowedMentions.none())
            return
        current_level = max((w["level"] for w in db.get_active_warns(guild.id, user.id)), default=0)
        levels = plan_warn_levels(current_level, amount)
        level = levels[-1]

        if 2 in levels:
            rules = db.get_warn_level(2)
            days = days or rules["days_min"]
            if not rules["days_min"] <= days <= rules["days_max"]:
                await interaction.response.send_message(
                    f"Il Warn 2 dura da {rules['days_min']} a {rules['days_max']} giorni.", ephemeral=True
                )
                return
        elif days is not None:
            await interaction.response.send_message(
                f"Il parametro `days` vale solo quando si arriva al Warn 2: qui si arriverebbe a "
                f"{LEVEL_NAMES[level]}.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        if level == 3:
            # Permaban con ruolo (cogs/permaban.py): ruoli tolti, sban richiedibile dopo 30 giorni
            from cogs.permaban import permaban_embed
            appeal_on = await self.bot.get_cog("Permaban").apply(user, interaction.user, reason)
            if appeal_on is None:
                await interaction.followup.send("Ruolo Permaban non configurato: controlla PERMABAN_ROLE_ID nel .env.")
                return
            await reply_and_log(interaction, permaban_embed(user, interaction.user, reason, appeal_on,
                                                            added=min(amount, 3 - current_level)))
            return
        for new_level in levels:
            expires_on = self.add_warn_level(user, new_level, interaction.user.id, reason,
                                             days if new_level == 2 else None)
        await self.sync_roles(user)

        embed = warn_embed(guild, user, interaction.user, level, reason, expires_on, days if level == 2 else None,
                           added=len(levels))
        await reply_and_log(interaction, embed)

    # --- /warnings ---

    @app_commands.command(
        name="warnings", description="Mostra i warn attivi di un membro",
        extras=doc("Warn", "Mostra i warn attivi di un membro: livello, motivo, moderatore, giorno in cui è stato "
                           "dato e giorno di scadenza.",
                   notes=["La risposta la vedi solo tu.",
                          "I warn tolti o scaduti non vengono conservati, quindi non compaiono."],
                   examples=["/warnings user:@Mario"]),
    )
    @app_commands.describe(user="Il membro da controllare")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warnings(self, interaction: discord.Interaction, user: discord.User):
        active = db.get_active_warns(interaction.guild.id, user.id)
        lines = [f"**User:** {user.mention} (`{user.name}`)", f"**Active warns:** {len(active)}"]
        for w in active:
            lines += [
                "",
                f"**{LEVEL_NAMES[w['level']]}** · dato il {fmt_day(w['given_on'])}",
                f"Reason: {w['reason']}",
                f"Moderator: <@{w['moderator_id']}>" if w["moderator_id"] else "Moderator: *(sconosciuto)*",
                f"Expires: {fmt_day(w['expires_on'], relative=True)}",
            ]
        embed = make_embed("Warnings", lines, thumbnail_url=user.display_avatar.url)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- /unwarn ---

    @app_commands.command(
        name="unwarn", description="Rimuove uno o più warn attivi di un membro (dal più alto)",
        extras=doc("Warn", "Toglie i warn attivi di un membro partendo dal più alto: prima il Warn 2, poi il Warn 1. "
                           "Con amount scegli quanti toglierne. I ruoli vengono aggiornati subito e i warn "
                           "cancellati dal database.",
                   notes=["amount è facoltativo (predefinito 1). amount:2 toglie tutti i warn.",
                          "Se chiedi di toglierne più di quanti ne ha, toglie quelli che ci sono, senza errori.",
                          "Togliendo solo il Warn 2, il membro torna ad avere il ruolo Warn 1 con la sua scadenza "
                          "originale (30 giorni dal giorno in cui è stato dato).",
                          "Stesso risultato se cambi a mano il ruolo warn dal profilo del membro.",
                          "Non annulla un Permaban: per quello c'è /unpermaban.",
                          "Risposta nel canale e copia in `LOG_MODS_CHANNEL_ID`."],
                   examples=["/unwarn user:@Mario", "/unwarn user:@Mario amount:2",
                             "/unwarn user:@Mario amount:2 reason:warn dati per errore"]),
    )
    @app_commands.describe(
        user="Il membro a cui togliere i warn",
        amount="Quanti warn togliere (1-2, predefinito 1)",
        reason="Motivo (facoltativo)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(manage_roles=True)
    async def unwarn(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        amount: app_commands.Range[int, 1, 2] = 1,
        reason: str = NO_REASON,
    ):
        active = db.get_active_warns(interaction.guild.id, user.id)
        if not active:
            await interaction.response.send_message(f"{user.mention} non ha warn attivi.", ephemeral=True)
            return
        error = check_target(interaction, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        removed = self.remove_warns(user, amount)
        await interaction.response.defer()
        await self.sync_roles(user)
        remaining = len(db.get_active_warns(interaction.guild.id, user.id))
        embed = warns_removed_embed(interaction.guild, user, interaction.user, removed, reason, remaining)
        await reply_and_log(interaction, embed)

    # --- Ruoli warn cambiati a mano ---

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        manual_change = False
        for role_id in WARN_ROLE_IDS.values():
            had = any(r.id == role_id for r in before.roles)
            has = any(r.id == role_id for r in after.roles)
            if had == has:
                continue
            if (after.id, role_id) in self.bot_role_changes:
                self.bot_role_changes.discard((after.id, role_id))  # modifica fatta dal bot
            else:
                manual_change = True
        if manual_change:
            entry = await audit.find_recent(after.guild.id, after.id, discord.AuditLogAction.member_role_update)
            member = after.guild.get_member(after.id) or after  # stato più aggiornato dopo l'attesa
            await self.apply_manual_roles(member, entry.user if entry else None,
                                          log_channel_id=self.log_override_channel_id)

    # --- Scadenza automatica (a giorni) e allineamento all'avvio ---

    async def expire_warns(self, day: datetime.date | None = None) -> list[dict]:
        """Toglie e cancella tutti i warn il cui giorno di scadenza è `day` (oggi) o è già passato."""
        expired = db.get_expired_warns(day)
        for warn in expired:
            db.delete_warn(warn["id"])
            guild = self.bot.get_guild(warn["guild_id"])
            if guild is None:
                continue
            member = guild.get_member(warn["user_id"])
            if member is not None:
                await self.sync_roles(member)
            user = member or await self.fetch_user(warn["user_id"])
            if user is not None:
                moderator = await self.fetch_user(warn["moderator_id"])
                await self.log(guild, warn_ended_embed(guild, user, moderator, warn, "Warn expired"))
        if expired:
            print(f"Warn scaduti tolti: {len(expired)}")
        return expired

    async def reconcile_roles(self) -> None:
        """Allinea database e ruoli all'avvio (modifiche fatte a mano mentre il bot era spento)."""
        for guild in self.bot.guilds:
            with_role = {m.id for role_id in WARN_ROLE_IDS.values()
                         if (role := guild.get_role(role_id or 0)) for m in role.members}
            in_db = {w["user_id"] for w in db.get_all_active_warns() if w["guild_id"] == guild.id}
            for member_id in with_role | in_db:
                member = guild.get_member(member_id)
                if member is not None:  # chi è uscito dal server mantiene i suoi warn
                    await self.apply_manual_roles(member, None)

    @tasks.loop(time=EXPIRY_CHECK_TIME)
    async def daily_expiry_check(self):
        await self.expire_warns()

    @daily_expiry_check.before_loop
    async def before_daily_expiry_check(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.startup_done:
            self.startup_done = True
            await self.expire_warns()  # recupera i giorni in cui il bot era spento
            await self.reconcile_roles()

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        # Stessa gestione errori del modulo moderation
        moderation = self.bot.get_cog("Moderation")
        if moderation:
            await moderation.cog_app_command_error(interaction, error)
        else:
            raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Warns(bot))
