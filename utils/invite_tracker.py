"""Capire con quale invito è entrato un membro.

Discord non lo dice: teniamo in memoria quante volte è stato usato ogni invito e, quando entra qualcuno,
confrontiamo con i numeri aggiornati. L'invito il cui contatore è salito è quello usato.
Gli inviti monouso spariscono appena usati: per questo ricordiamo per un minuto quelli appena eliminati.
"""
import time

import discord

DELETED_MEMORY_SECONDS = 60


class InviteInfo:
    def __init__(self, code: str, uses: int, max_uses: int, inviter: discord.abc.User | None):
        self.code, self.uses, self.max_uses, self.inviter = code, uses, max_uses, inviter


class InviteTracker:
    def __init__(self):
        self.cache: dict[int, dict[str, InviteInfo]] = {}
        self.deleted: dict[int, list[tuple[float, InviteInfo]]] = {}

    @staticmethod
    async def _fetch(guild: discord.Guild) -> dict[str, InviteInfo]:
        invites = {i.code: InviteInfo(i.code, i.uses or 0, i.max_uses or 0, i.inviter) for i in await guild.invites()}
        if "VANITY_URL" in guild.features:
            try:
                vanity = await guild.vanity_invite()
                if vanity:
                    invites[vanity.code] = InviteInfo(vanity.code, vanity.uses or 0, 0, None)
            except discord.HTTPException:
                pass
        return invites

    async def load(self, guild: discord.Guild) -> None:
        try:
            self.cache[guild.id] = await self._fetch(guild)
        except discord.HTTPException:
            self.cache[guild.id] = {}

    def add(self, invite: discord.Invite) -> None:
        if invite.guild is not None:
            self.cache.setdefault(invite.guild.id, {})[invite.code] = InviteInfo(
                invite.code, invite.uses or 0, invite.max_uses or 0, invite.inviter)

    def remove(self, invite: discord.Invite) -> None:
        if invite.guild is None:
            return
        info = self.cache.get(invite.guild.id, {}).pop(invite.code, None)
        if info is not None:
            self.deleted.setdefault(invite.guild.id, []).append((time.monotonic(), info))

    async def find_used(self, guild: discord.Guild) -> tuple[InviteInfo | None, bool]:
        """(invito usato, certo?). certo=False se è una deduzione (invito monouso sparito)."""
        old = self.cache.get(guild.id, {})
        try:
            new = await self._fetch(guild)
        except discord.HTTPException:
            return None, False
        self.cache[guild.id] = new
        used = [info for code, info in new.items() if info.uses > (old[code].uses if code in old else 0)]
        if len(used) == 1:
            return used[0], True
        # Inviti spariti nel frattempo: probabilmente arrivati al numero massimo di utilizzi
        now = time.monotonic()
        recent = [i for t, i in self.deleted.get(guild.id, []) if now - t <= DELETED_MEMORY_SECONDS]
        self.deleted[guild.id] = [(t, i) for t, i in self.deleted.get(guild.id, []) if now - t <= DELETED_MEMORY_SECONDS]
        vanished = [i for code, i in old.items() if code not in new] + recent
        maxed = [i for i in vanished if i.max_uses and i.uses + 1 >= i.max_uses]
        if len(maxed) == 1:
            return maxed[0], False
        return None, False


tracker = InviteTracker()
