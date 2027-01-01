from __future__ import annotations

import discord


async def interaction_has_permission(
    interaction: discord.Interaction,
    permission: str,
) -> bool:
    """Check per-server role access for playback or data management.

    Server administrators and members with Manage Server always bypass
    configured role restrictions. Empty playback role list means everyone;
    empty data role list means administrators only.
    """
    guild = interaction.guild
    user = interaction.user

    if guild is None or not isinstance(user, discord.Member):
        return False

    return await member_has_permission(user, getattr(interaction.client, "db", None), permission)


async def member_has_permission(user: discord.Member, db, permission: str) -> bool:
    if user.guild_permissions.administrator or user.guild_permissions.manage_guild:
        return True

    if db is None:
        return False

    role_ids = await db.get_role_ids(user.guild.id, permission)

    if permission == "playback" and not role_ids:
        return True

    if permission == "manage_data" and not role_ids:
        return False

    member_role_ids = {role.id for role in user.roles}
    return bool(member_role_ids.intersection(role_ids))
