"""Prova della logica di utils/voice_audit.py con un registro finto (usata da /test voice-audit)."""
import asyncio
from types import SimpleNamespace

import discord

from utils import voice_audit


async def run() -> list[tuple[str, bool]]:
    waits = voice_audit.FIRST_WAIT, voice_audit.RETRY_WAIT
    voice_audit.FIRST_WAIT = voice_audit.RETRY_WAIT = 0  # niente attese nella simulazione
    try:
        return await _scenarios()
    finally:
        voice_audit.FIRST_WAIT, voice_audit.RETRY_WAIT = waits  # rimette le attese vere del bot


async def _scenarios() -> list[tuple[str, bool]]:
    tracker = voice_audit.VoiceAuditTracker()  # tracker separato: quello vero del bot non viene toccato
    log = {discord.AuditLogAction.member_move: [], discord.AuditLogAction.member_disconnect: []}

    async def fake_fetch(guild, action):
        return list(log[action])
    tracker._fetch = fake_fetch

    guild = SimpleNamespace(id=1)
    mod_a = SimpleNamespace(id=10, name="modA")
    mod_b = SimpleNamespace(id=11, name="modB")
    member = SimpleNamespace(id=99)
    room1, room2 = SimpleNamespace(id=201), SimpleNamespace(id=202)

    def entry(eid, user, count, channel=None):
        return SimpleNamespace(id=eid, user=user, extra=SimpleNamespace(count=count, channel=channel))

    move, disc = discord.AuditLogAction.member_move, discord.AuditLogAction.member_disconnect
    log[move] = [entry(1, mod_a, 5, room1)]                       # voce vecchia, già presente all'avvio
    await tracker.snapshot(guild)
    results = []

    r = await tracker.find_mover(guild, member, room1)
    results.append(("Spostamento da solo (voce vecchia ignorata)", r == (None, True)))

    log[move] = [entry(1, mod_a, 6, room1)]                       # modA sposta una persona: contatore 5 → 6
    r = await tracker.find_mover(guild, member, room1)
    results.append(("Spostato da modA (contatore aumentato)", r == (mod_a, True)))

    log[move] = [entry(1, mod_a, 8, room1)]                       # modA sposta 2 persone insieme: 6 → 8
    a = await tracker.find_mover(guild, member, room1)
    b = await tracker.find_mover(guild, member, room1)
    c = await tracker.find_mover(guild, member, room1)
    results.append(("Due spostati insieme: entrambi assegnati, il terzo no",
                    a == (mod_a, True) and b == (mod_a, True) and c == (None, True)))

    log[move] = [entry(2, mod_b, 1, room2), entry(1, mod_a, 8, room1)]   # voce nuova di modB verso room2
    r = await tracker.find_mover(guild, member, room2)
    results.append(("Voce nuova di modB nel canale giusto", r == (mod_b, True)))

    log[move] = [entry(2, mod_b, 2, room2), entry(3, mod_a, 1, room2)]   # modA e modB nello stesso canale
    r = await tracker.find_mover(guild, member, room2)
    results.append(("Due moderatori insieme → probabile", r[0] is not None and r[1] is False))

    log[disc] = [entry(4, mod_b, 1)]                              # disconnessione
    r = await tracker.find_mover(guild, member, None)
    results.append(("Disconnesso da modB", r == (mod_b, True)))
    r = await tracker.find_mover(guild, member, None)
    results.append(("Uscita volontaria dopo", r == (None, True)))
    return results


if __name__ == "__main__":
    for name, ok in asyncio.run(run()):
        print("✅" if ok else "❌", name)
