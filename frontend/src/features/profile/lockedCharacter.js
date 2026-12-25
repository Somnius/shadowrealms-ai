import { useEffect, useState } from 'react';

const NONE = [];

/**
 * The chronicles of a player's active, locked characters, when they may play in only one: the same
 * rule as the server's single_locked_pc_conflict (backend/routes/characters.py, _locked_pc_conflict).
 * Empty for admins, helpers and players allowed in several chronicles.
 */
export function lockedChronicleIds(user, characters) {
  if (!user || user.role !== 'player' || user.allow_multi_campaign_play) return NONE;
  return (characters || [])
    .filter((c) => String(c.user_id) === String(user.id) && c.campaign_id != null && c.is_active && c.sheet_locked)
    .map((c) => c.campaign_id);
}

/**
 * lockedChronicleIds for the signed-in user, read fresh (an administrator may just have allowed
 * more). Empty until known and when it can't be read: the server still checks the finished sheet.
 */
export function useLockedChronicleIds(api, enabled) {
  const [ids, setIds] = useState(NONE);
  useEffect(() => {
    if (!enabled) return undefined;
    let live = true;
    (async () => {
      const me = await api('/users/me');
      if (!live || !me.ok || me.data.role !== 'player' || me.data.allow_multi_campaign_play) return;
      const r = await api('/characters/');
      if (live && r.ok && Array.isArray(r.data.characters)) setIds(lockedChronicleIds(me.data, r.data.characters));
    })().catch(() => {});
    return () => {
      live = false;
    };
  }, [api, enabled]);
  return enabled ? ids : NONE;
}
