"""Log dell'AutoMod di Discord → LOG_MODS_CHANNEL_ID

Messaggi bloccati, timeout dati dall'AutoMod e regole create/modificate/eliminate.
"""
import discord
from discord.ext import commands

from config import LOG_MODS_CHANNEL_ID
from utils import audit
from utils.embeds import channel_line, make_embed, send_log, truncate

ACTION_NAMES = {
    discord.AutoModRuleActionType.block_message: "Message blocked",
    discord.AutoModRuleActionType.timeout: "Timeout",
}
TRIGGER_NAMES = {
    discord.AutoModRuleTriggerType.keyword: "Parole vietate",
    discord.AutoModRuleTriggerType.harmful_link: "Link dannosi",
    discord.AutoModRuleTriggerType.spam: "Spam",
    discord.AutoModRuleTriggerType.keyword_preset: "Liste predefinite",
    discord.AutoModRuleTriggerType.mention_spam: "Troppe menzioni",
    discord.AutoModRuleTriggerType.member_profile: "Profilo del membro",
}


# --- Embed (usati anche dal modulo testing) ---

def automod_action_embed(member: discord.abc.User, channel: discord.abc.GuildChannel | None, rule_name: str,
                         action: str, keyword: str | None, content: str | None) -> discord.Embed:
    lines = [f"**User:** {member.mention} (`{member.name}`)", channel_line("Channel", channel),
             f"**Rule:** {rule_name}", f"**Action:** {action}"]
    if keyword:
        lines.append(f"**Matched:** `{keyword}`")
    if content:
        lines += ["**Content:**", truncate(content)]
    return make_embed("AutoMod action", lines, thumbnail_url=member.display_avatar.url)


def automod_rule_embed(title: str, rule: discord.AutoModRule, entry: discord.AuditLogEntry | None) -> discord.Embed:
    actions = ", ".join(ACTION_NAMES.get(a.type, a.type.name.replace("_", " ")) for a in rule.actions) or "None"
    lines = [f"**Rule:** {rule.name}", f"**Type:** {TRIGGER_NAMES.get(rule.trigger.type, rule.trigger.type.name)}",
             f"**Enabled:** {'Yes' if rule.enabled else 'No'}", f"**Actions:** {actions}"]
    if rule.trigger.keyword_filter:
        lines.append(f"**Keywords:** {len(rule.trigger.keyword_filter)}")
    lines.append(audit.moderator_line(entry))
    return make_embed(title, lines)


class LogAutomod(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if LOG_MODS_CHANNEL_ID is not None:
            await send_log(guild, LOG_MODS_CHANNEL_ID, embed)

    @commands.Cog.listener()
    async def on_automod_action(self, execution: discord.AutoModAction):
        # Per una violazione Discord manda un evento per ogni azione: l'avviso nel canale lo saltiamo
        if execution.action.type == discord.AutoModRuleActionType.send_alert_message:
            return
        guild = execution.guild
        member = execution.member or guild.get_member(execution.user_id) or await self.bot.fetch_user(execution.user_id)
        try:
            rule = await guild.fetch_automod_rule(execution.rule_id)
            rule_name = rule.name
        except discord.HTTPException:
            rule_name = TRIGGER_NAMES.get(execution.rule_trigger_type, "Regola AutoMod")
        action = ACTION_NAMES.get(execution.action.type, execution.action.type.name)
        if execution.action.type == discord.AutoModRuleActionType.timeout and execution.action.duration:
            action += f" ({int(execution.action.duration.total_seconds() // 60)} min)"
        await self.send(guild, automod_action_embed(member, execution.channel, rule_name, action,
                                                    execution.matched_keyword, execution.content))

    async def _rule(self, rule: discord.AutoModRule, title: str, action: discord.AuditLogAction) -> None:
        entry = await audit.find_recent(rule.guild.id, rule.id, action)
        await self.send(rule.guild, automod_rule_embed(title, rule, entry))

    @commands.Cog.listener()
    async def on_automod_rule_create(self, rule: discord.AutoModRule):
        await self._rule(rule, "AutoMod rule created", discord.AuditLogAction.automod_rule_create)

    @commands.Cog.listener()
    async def on_automod_rule_update(self, rule: discord.AutoModRule):
        await self._rule(rule, "AutoMod rule updated", discord.AuditLogAction.automod_rule_update)

    @commands.Cog.listener()
    async def on_automod_rule_delete(self, rule: discord.AutoModRule):
        await self._rule(rule, "AutoMod rule deleted", discord.AuditLogAction.automod_rule_delete)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogAutomod(bot))
