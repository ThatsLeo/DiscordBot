"""/help: elenco dei comandi e guida dettagliata di ognuno.

Tutto viene letto dai comandi registrati: nome, descrizione, parametri (tipo, limiti, obbligatori),
permessi e la guida dichiarata con `extras=doc(...)` (vedi utils/help_docs.py).
Ogni nuovo comando compare quindi da solo; se manca la guida viene segnalato all'avvio e in /test status.
"""
import discord
from discord import app_commands
from discord.ext import commands

from cogs.tickets import is_staff
from utils.embeds import LOG_COLOR
from utils.help_docs import AUTOMATIC_FEATURES, CATEGORIES, doc
from utils.moderation import PERMISSION_NAMES

OTHER_CATEGORY = "Altro"

# Come mostrare il tipo di ogni parametro
TYPE_HINTS = {
    discord.AppCommandOptionType.string: "testo",
    discord.AppCommandOptionType.integer: "numero",
    discord.AppCommandOptionType.number: "numero",
    discord.AppCommandOptionType.boolean: "sì/no",
    discord.AppCommandOptionType.user: "membro",
    discord.AppCommandOptionType.channel: "canale",
    discord.AppCommandOptionType.role: "ruolo",
    discord.AppCommandOptionType.mentionable: "membro o ruolo",
    discord.AppCommandOptionType.attachment: "file",
}


# --- Lettura dei comandi registrati ---

def all_commands(tree: app_commands.CommandTree) -> list[app_commands.Command]:
    """Tutti i comandi eseguibili, sottocomandi dei gruppi compresi, in ordine alfabetico."""
    result = []
    for command in tree.get_commands():
        if isinstance(command, app_commands.Group):
            result += command.walk_commands()
        elif isinstance(command, app_commands.Command):
            result.append(command)
    return [c for c in sorted(result, key=lambda c: c.qualified_name) if isinstance(c, app_commands.Command)]


def get_doc(command: app_commands.Command) -> dict:
    """Guida del comando, con la categoria ereditata dal gruppo se il sottocomando non la indica."""
    own = command.extras or {}
    parent = command.parent.extras if command.parent and command.parent.extras else {}
    merged = doc(parent.get("category") or OTHER_CATEGORY, "") | own
    merged["category"] = own.get("category") or parent.get("category") or OTHER_CATEGORY
    return merged


def has_doc(command: app_commands.Command) -> bool:
    return bool((command.extras or {}).get("details"))


def missing_docs(tree: app_commands.CommandTree) -> list[str]:
    return [f"/{c.qualified_name}" for c in all_commands(tree) if not has_doc(c)]


def required_permissions(command: app_commands.Command) -> list[str]:
    """Permessi necessari: quelli impostati sul comando, sul gruppo o nella guida."""
    perms = command.default_permissions or (command.parent.default_permissions if command.parent else None)
    names = [name for name, value in perms if value] if perms else []
    return names + [p for p in get_doc(command)["permissions"] if p not in names]


def can_use(member: discord.Member, command: app_commands.Command) -> bool:
    perms = member.guild_permissions
    if perms.administrator:
        return True
    for p in required_permissions(command):
        if p == "ticket_staff":  # ruolo staff dei ticket (TICKET_STAFF_ROLE_ID)
            if not is_staff(member):
                return False
        elif not getattr(perms, p, False):
            return False
    return True


def permission_text(command: app_commands.Command) -> str:
    who = get_doc(command)["who"]
    perms = required_permissions(command)
    perm_text = ", ".join(f"**{PERMISSION_NAMES.get(p, p)}**" for p in perms if p != "ticket_staff")
    if who and perm_text:
        return f"{who} ({perm_text})"
    if who:
        return who
    return f"Chi ha il permesso {perm_text}" if perm_text else "Tutti"


def param_hint(param: app_commands.Parameter) -> str:
    if param.choices:
        return " | ".join(choice.name for choice in param.choices)
    hint = TYPE_HINTS.get(param.type, param.type.name)
    if param.min_value is not None and param.max_value is not None:
        hint += f" {param.min_value}-{param.max_value}"
    return hint


def usage(command: app_commands.Command) -> str:
    parts = [f"/{command.qualified_name}"]
    for param in command.parameters:
        token = f"{param.display_name}:<{param_hint(param)}>"
        parts.append(token if param.required else f"[{token}]")
    return " ".join(parts)


# --- Embed ---

FIELD_MAX = 1024  # limite di Discord per il testo di una sezione (field)


def add_fields(embed: discord.Embed, name: str, lines: list[str]) -> None:
    """Aggiunge le righe in una o più sezioni, senza mai tagliare una riga a metà."""
    chunk: list[str] = []
    for line in lines:
        if chunk and len("\n".join(chunk + [line])) > FIELD_MAX:
            embed.add_field(name=name, value="\n".join(chunk), inline=False)
            name, chunk = "\u200b", []  # le sezioni successive continuano senza titolo
        chunk.append(line[:FIELD_MAX])
    if chunk:
        embed.add_field(name=name, value="\n".join(chunk), inline=False)

def overview_embed(tree: app_commands.CommandTree, member: discord.Member) -> discord.Embed:
    by_category: dict[str, list[app_commands.Command]] = {}
    for command in all_commands(tree):
        if can_use(member, command):
            by_category.setdefault(get_doc(command)["category"], []).append(command)

    embed = discord.Embed(
        title="✦ GUIDA AI COMANDI",
        description="Ecco i comandi che puoi usare.\n"
                    "Per la guida completa di un comando: `/help comando:<nome>` (es. `/help comando:warn`).",
        color=LOG_COLOR,
    )
    for category in CATEGORIES + sorted(set(by_category) - set(CATEGORIES)):
        commands_in = by_category.get(category)
        if commands_in:
            add_fields(embed, category, [f"`/{c.qualified_name}` — {c.description}" for c in commands_in])
    embed.set_footer(text="Le parentesi [ ] indicano un parametro facoltativo")
    return embed


def features_embed() -> discord.Embed:
    """Funzioni automatiche, in un riquadro a parte (insieme ai comandi supererebbero i limiti di Discord)."""
    embed = discord.Embed(title="✦ FUNZIONI AUTOMATICHE", description="Cosa fa il bot da solo, senza comandi.",
                          color=LOG_COLOR)
    add_fields(embed, "Funzioni", [f"**{name}** — {text}" for name, text in AUTOMATIC_FEATURES])
    return embed


def command_embed(command: app_commands.Command) -> discord.Embed:
    info = get_doc(command)
    embed = discord.Embed(
        title=f"/{command.qualified_name}",
        description=info["details"] or command.description,
        color=LOG_COLOR,
    )
    embed.add_field(name="Uso", value=f"```{usage(command)}```", inline=False)
    if command.parameters:
        lines = []
        for param in command.parameters:
            required = "obbligatorio" if param.required else "facoltativo"
            default = "" if param.required or param.default in (None, discord.utils.MISSING) \
                else f", predefinito `{param.default}`"
            lines.append(f"`{param.display_name}` · {param_hint(param)} · {required}{default}\n"
                         f"↳ {param.description}")
        add_fields(embed, "Parametri", lines)
    embed.add_field(name="Chi può usarlo", value=permission_text(command), inline=False)
    if info["notes"]:
        add_fields(embed, "Da sapere", [f"• {n}" for n in info["notes"]])
    if info["examples"]:
        add_fields(embed, "Esempi", [f"`{e}`" for e in info["examples"]])
    embed.set_footer(text=f"Categoria: {info['category']}")
    return embed


def group_embed(group: app_commands.Group, member: discord.Member) -> discord.Embed:
    info = group.extras or {}
    embed = discord.Embed(
        title=f"/{group.qualified_name}",
        description=info.get("details") or group.description,
        color=LOG_COLOR,
    )
    lines = [f"`/{c.qualified_name}` — {c.description}" for c in group.walk_commands()
             if isinstance(c, app_commands.Command) and can_use(member, c)]
    add_fields(embed, "Sottocomandi", lines or ["*(nessuno disponibile per te)*"])
    embed.set_footer(text=f"Guida di un sottocomando: /help comando:{group.qualified_name} <nome>")
    return embed


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def find(self, name: str) -> app_commands.Command | app_commands.Group | None:
        name = name.strip().lstrip("/").lower()
        for command in all_commands(self.bot.tree):
            if command.qualified_name == name:
                return command
        for command in self.bot.tree.get_commands():
            if isinstance(command, app_commands.Group) and command.name == name:
                return command
        return None

    @app_commands.command(
        name="help",
        description="Mostra i comandi disponibili o la guida completa di un comando",
        extras=doc("Generale", "Senza parametri mostra l'elenco dei comandi che puoi usare, divisi per categoria. "
                               "Con il parametro comando mostra la guida completa: cosa fa, come si usa, "
                               "parametri, chi può usarlo, cose da sapere ed esempi.",
                   notes=["Mostra solo i comandi che hai il permesso di usare.",
                          "Mentre scrivi il nome del comando, Discord ti suggerisce quelli disponibili.",
                          "La risposta la vedi solo tu."],
                   examples=["/help", "/help comando:warn", "/help comando:ticket", "/help comando:ticket close"]),
    )
    @app_commands.describe(comando="Il comando di cui vuoi la guida (es. warn, ticket close)")
    @app_commands.guild_only()
    async def help(self, interaction: discord.Interaction, comando: str | None = None):
        if comando is None:
            # Due messaggi separati: Discord ha un limite di 6000 caratteri per messaggio
            await interaction.response.send_message(embed=overview_embed(self.bot.tree, interaction.user),
                                                    ephemeral=True)
            if interaction.user.guild_permissions.manage_messages:
                await interaction.followup.send(embed=features_embed(), ephemeral=True)
            return
        else:
            command = self.find(comando)
            if command is None:
                await interaction.response.send_message(
                    f"Comando `{comando}` non trovato. Usa `/help` per l'elenco.", ephemeral=True
                )
                return
            embed = group_embed(command, interaction.user) if isinstance(command, app_commands.Group) \
                else command_embed(command)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @help.autocomplete("comando")
    async def help_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower().lstrip("/")
        names = [g.name for g in self.bot.tree.get_commands() if isinstance(g, app_commands.Group)]
        names += [c.qualified_name for c in all_commands(self.bot.tree) if can_use(interaction.user, c)]
        matches = sorted({n for n in names if current in n})
        return [app_commands.Choice(name=f"/{n}", value=n) for n in matches[:25]]

    @commands.Cog.listener()
    async def on_ready(self):
        missing = missing_docs(self.bot.tree)
        if missing:
            print(f"ATTENZIONE: comandi senza guida per /help (aggiungi extras=doc(...)): {', '.join(missing)}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))
