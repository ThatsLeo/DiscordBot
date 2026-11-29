"""Verifica dei permessi usata da /test permissions.

Esegue i controlli VERI dei comandi (quelli che Discord fa girare quando qualcuno usa un comando) e le
funzioni vere dei controlli nel codice (gerarchia dei ruoli, staff dei ticket, ...), e li confronta con
POLICY: la tabella di chi DEVE poter usare cosa. Se aggiungi un comando, aggiungilo anche qui.
"""
from types import SimpleNamespace

import discord
from discord import app_commands

PUBLIC = None   # tutti
CODE = "code"   # controllo fatto nel codice del comando (es. staff dei ticket): verificato a parte

# Comando → permesso Discord richiesto per usarlo
POLICY: dict[str, str | None] = {
    "help": PUBLIC, "ping": PUBLIC, "saluta": PUBLIC, "play": PUBLIC,
    "skip": CODE, "stop": CODE, "pause": CODE, "resume": CODE, "queue": PUBLIC, "nowplaying": PUBLIC,
    "clear": "manage_messages",
    "timeout": "moderate_members", "untimeout": "moderate_members",
    "warn": "moderate_members", "unwarn": "moderate_members", "warnings": "moderate_members",
    "kick": "kick_members",
    "ban": "ban_members", "unpermaban": "ban_members",
    "assegna": "manage_roles",
    "regole": "administrator", "ticket-panel": "administrator", "bot-avatar": "administrator",
    "ticket close": CODE, "ticket claim": CODE, "ticket add": CODE, "ticket remove": CODE,
}
TEST_GROUP_PERMISSION = "administrator"  # tutti i /test ...


def required_for(name: str) -> str | None:
    return TEST_GROUP_PERMISSION if name.startswith("test ") else POLICY.get(name, "MISSING")


def fake_interaction(permissions: discord.Permissions) -> SimpleNamespace:
    """Interazione finta: il membro ha `permissions`, il bot ha tutti i permessi."""
    user = SimpleNamespace(id=1, guild_permissions=permissions, roles=[])
    return SimpleNamespace(permissions=permissions, app_permissions=discord.Permissions.all(), user=user,
                           guild=SimpleNamespace(id=1, owner_id=999), channel=None, client=None)


async def can_run(command: app_commands.Command, permissions: discord.Permissions) -> bool:
    try:
        return await command._check_can_run(fake_interaction(permissions))
    except app_commands.AppCommandError:
        return False


async def check_commands(commands: list[app_commands.Command]) -> list[tuple[str, bool, str]]:
    """Per ogni comando: (nome, ok, dettaglio)."""
    results = []
    for command in commands:
        name = command.qualified_name
        required = required_for(name)
        if required == "MISSING":
            results.append((f"/{name}", False, "non è nella tabella POLICY di utils/_permissions_selftest.py"))
            continue
        problems = []
        visible = command.default_permissions or (command.parent.default_permissions if command.parent else None)
        visible_names = {n for n, v in visible if v} if visible else set()
        if required in (PUBLIC, CODE):
            if not await can_run(command, discord.Permissions.none()):
                problems.append("bloccato anche a chi dovrebbe poterlo usare")
        else:
            if await can_run(command, discord.Permissions.none()):
                problems.append("un membro SENZA permessi può eseguirlo")
            if not await can_run(command, discord.Permissions(**{required: True})):
                problems.append(f"bloccato anche a chi ha {required}")
            if required not in visible_names:
                problems.append(f"visibile nel menu anche senza {required}")
        detail = "; ".join(problems) or (
            "tutti" if required is PUBLIC else "controllo nel codice" if required == CODE else required)
        results.append((f"/{name}", not problems, detail))
    return results


# --- Controlli nel codice (funzioni vere con membri/ruoli finti) ---

class FakeRole:
    def __init__(self, position: int, role_id: int = 0, **kw):
        self.position, self.id = position, role_id or position
        self.managed = kw.get("managed", False)
        self.permissions = discord.Permissions(administrator=kw.get("admin", False))
        self.mention = f"<@&{self.id}>"
        self._default = kw.get("default", False)

    def is_default(self):
        return self._default

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position


def fake_member(member_id: int, top: int, admin: bool = False, roles: list | None = None, **perms):
    return SimpleNamespace(id=member_id, top_role=FakeRole(top),
                           guild_permissions=discord.Permissions(administrator=admin, **perms),
                           roles=roles or [], bot=False)


def check_code_rules() -> list[tuple[str, bool]]:
    from cogs.roles import check_role
    from cogs.tickets import is_staff
    from cogs.warns import WARN_ROLE_IDS, can_manage_warns
    from config import TICKET_STAFF_ROLE_ID
    from utils.moderation import check_target

    owner_id = 999
    me = fake_member(500, top=80)
    moderator = fake_member(2, top=50, moderate_members=True, manage_roles=True)
    guild = SimpleNamespace(id=1, owner_id=owner_id, me=me)
    inter = SimpleNamespace(user=moderator, guild=guild)

    lower, higher, same = fake_member(3, 10), fake_member(4, 60), fake_member(5, 50)
    above_bot = fake_member(6, 90)
    owner = fake_member(owner_id, 100)
    admin = fake_member(7, 10, admin=True)
    results = [
        ("Sanzione su un membro con ruolo più basso: permessa", check_target(inter, lower) is None),
        ("Sanzione su un membro con ruolo più alto: bloccata", check_target(inter, higher) is not None),
        ("Sanzione su un membro con ruolo uguale: bloccata", check_target(inter, same) is not None),
        ("Sanzione su un membro sopra il bot: bloccata", check_target(inter, above_bot) is not None),
        ("Sanzione sul proprietario: bloccata", check_target(inter, owner) is not None),
        ("Sanzione su sé stessi: bloccata", check_target(inter, moderator) is not None),
        ("Timeout a un amministratore: bloccato", check_target(inter, admin, timeout=True) is not None),
    ]
    results += [
        ("/assegna ruolo sotto il proprio: permesso", check_role(inter, lower, FakeRole(20)) is None),
        ("/assegna ruolo sopra il proprio: bloccato", check_role(inter, lower, FakeRole(60)) is not None),
        ("/assegna ruolo da amministratore senza esserlo: bloccato",
         check_role(inter, lower, FakeRole(20, admin=True)) is not None),
        ("/assegna ruolo warn: bloccato", check_role(inter, lower, FakeRole(20, WARN_ROLE_IDS[1] or 1)) is not None),
        ("/assegna @everyone: bloccato", check_role(inter, lower, FakeRole(0, default=True)) is not None),
    ]
    staff_role = SimpleNamespace(id=TICKET_STAFF_ROLE_ID)
    results += [
        ("Staff ticket: chi ha il ruolo staff è staff", is_staff(fake_member(8, 10, roles=[staff_role]))),
        ("Staff ticket: un membro normale non è staff", not is_staff(fake_member(9, 10))),
        ("Warn a mano: con Metti in timeout i membri è permesso", can_manage_warns(fake_member(10, 10, moderate_members=True))),
        ("Warn a mano: con solo Gestisci ruoli è bloccato", not can_manage_warns(fake_member(11, 10, manage_roles=True))),
    ]
    results += check_music_rules()
    return results


def check_music_rules() -> list[tuple[str, bool]]:
    """Chi può usare /skip, /stop, /pause (check_control di cogs/music.py) con membri e vocali finti."""
    from cogs.music import QueuedTrack, check_control
    bot_member = SimpleNamespace(id=500, bot=True)

    def member(member_id, channel, **perms):
        m = SimpleNamespace(id=member_id, bot=False, guild_permissions=discord.Permissions(**perms))
        m.voice = SimpleNamespace(channel=channel) if channel else None
        return m

    voice = SimpleNamespace(members=[], mention="#vocale")
    requester, other = member(1, voice), member(2, voice)
    outside, staff_outside = member(3, None), member(4, None, move_members=True)
    voice.members = [bot_member, requester, other]
    current = QueuedTrack(SimpleNamespace(), requester)
    alone = member(5, voice)
    voice_alone = SimpleNamespace(members=[bot_member, alone], mention="#vocale2")
    alone.voice = SimpleNamespace(channel=voice_alone)
    return [
        ("Musica: /pause nel vocale del bot è permesso", check_control(other, voice, current, "pause") is None),
        ("Musica: /pause fuori dal vocale è bloccato", check_control(outside, voice, current, "pause") is not None),
        ("Musica: /skip di chi ha chiesto il brano è permesso", check_control(requester, voice, current, "skip") is None),
        ("Musica: /skip di un altro ascoltatore è bloccato", check_control(other, voice, current, "skip") is not None),
        ("Musica: /skip dello staff (Sposta membri) è permesso", check_control(staff_outside, voice, current, "skip") is None),
        ("Musica: /stop di un ascoltatore è bloccato", check_control(requester, voice, current, "stop") is not None),
        ("Musica: /stop dello staff è permesso", check_control(staff_outside, voice, current, "stop") is None),
        ("Musica: /stop di chi è da solo con il bot è permesso",
         check_control(alone, voice_alone, QueuedTrack(SimpleNamespace(), requester), "stop") is None),
    ]
