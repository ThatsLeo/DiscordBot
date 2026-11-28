"""Descrivere in modo leggibile quali permessi sono cambiati (canali e ruoli)."""
import discord

MAX_LINES = 12


# Nomi interni di discord.py diversi da quelli che si vedono su Discord
ALIASES = {"read_messages": "View channel", "manage_guild": "Manage server", "view_guild_insights": "View insights",
           "use_voice_activation": "Use voice activity", "external_emojis": "Use external emojis"}


def perm_name(name: str) -> str:
    return ALIASES.get(name) or name.replace("_", " ").replace("guild", "server").capitalize()


def role_permission_lines(before: discord.Permissions, after: discord.Permissions) -> list[str]:
    """Permessi di un ruolo: ✅ aggiunti, ❌ tolti."""
    added = [perm_name(n) for n, v in after if v and not getattr(before, n)]
    removed = [perm_name(n) for n, v in before if v and not getattr(after, n)]
    lines = []
    if added:
        lines.append("**Permissions added:** ✅ " + ", ".join(added))
    if removed:
        lines.append("**Permissions removed:** ❌ " + ", ".join(removed))
    return lines


def _state(allow: bool | None) -> str:
    return "✅" if allow is True else "❌" if allow is False else "➖"


def target_name(target) -> str:
    if isinstance(target, discord.Role):
        return "@everyone" if target.is_default() else target.mention
    if isinstance(target, (discord.Member, discord.User)):
        return target.mention
    return f"`{getattr(target, 'id', target)}`"


def overwrite_lines(before: dict, after: dict) -> list[str]:
    """Permessi di un canale: per ogni ruolo/membro, cosa è passato tra ✅ consentito, ❌ negato e ➖ come predefinito."""
    lines = []
    for target in list(before) + [t for t in after if t not in before]:
        old = before.get(target)
        new = after.get(target)
        if old == new:
            continue
        if old is None:
            lines.append(f"**{target_name(target)}:** permissions added")
            old = discord.PermissionOverwrite()
        elif new is None:
            lines.append(f"**{target_name(target)}:** permissions removed")
            continue
        changes = []
        for (name, old_value), (_, new_value) in zip(old, new):
            if old_value != new_value:
                changes.append(f"{perm_name(name)} {_state(old_value)}→{_state(new_value)}")
        if changes:
            lines.append(f"**{target_name(target)}:** " + ", ".join(changes))
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"*… e altri {len(lines) - MAX_LINES}*"]
    return lines
