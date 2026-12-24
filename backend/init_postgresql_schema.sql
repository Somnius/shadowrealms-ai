-- =============================================================================
-- ShadowRealms AI - PostgreSQL schema (fresh install)
--
-- Reconstructed from code on 2026-10-04. The original file was never committed
-- and was lost. Column sets, types and constraints were derived from the SQL
-- in backend/ (routes, services, database.py ensure_* helpers), with the SQLite
-- definitions in database.py and the docs as secondary reference.
--
-- Loaded by docker-compose into /docker-entrypoint-initdb.d/01-schema.sql, so
-- it only runs against an EMPTY data volume. After that, backend migrate_db()
-- runs the ensure_* helpers (ADD COLUMN IF NOT EXISTS / CREATE TABLE IF NOT
-- EXISTS); every column they add is already defined here with the same type,
-- so they are no-ops on a fresh install.
--
-- Conventions (matching what the PostgreSQL code paths send):
--   * flags are BOOLEAN (queries use = TRUE / IS TRUE and pass Python bools),
--     except dice_roll_templates.is_system which is INTEGER (code: is_system = 1)
--   * JSON payloads are TEXT (code json.dumps()/json.loads() them itself)
--   * timestamps are TIMESTAMP WITHOUT TIME ZONE (code writes naive datetimes)
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- users
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id                                SERIAL PRIMARY KEY,
    username                          TEXT NOT NULL UNIQUE,
    email                             TEXT NOT NULL UNIQUE,
    password_hash                     TEXT NOT NULL,
    role                              TEXT NOT NULL DEFAULT 'player',   -- 'admin' | 'helper' | 'player'
    is_active                         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at                        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_login                        TIMESTAMP,
    -- profile
    display_timezone                  TEXT,                              -- IANA name
    player_avatar_url                 TEXT,
    active_character_id               INTEGER,                           -- FK added after characters
    -- admin grants / restrictions
    allow_multi_campaign_play         BOOLEAN NOT NULL DEFAULT FALSE,
    self_switch_playing_character     BOOLEAN NOT NULL DEFAULT FALSE,
    restrict_self_join_new_chronicles BOOLEAN NOT NULL DEFAULT FALSE,
    -- admin bans (routes/admin.py)
    ban_type                          TEXT,                              -- 'temporary' | 'permanent'
    ban_until                         TIMESTAMP,
    ban_reason                        TEXT,
    banned_by                         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    banned_at                         TIMESTAMP,
    -- automatic OOC-abuse temp ban (services/ooc_monitor.py uses this name)
    banned_until                      TIMESTAMP,
    -- 'en' | 'el' | NULL; Storyteller reply language when a message is too short to tell
    ui_language                       TEXT,
    -- bumped on password/role change and deactivation (trigger below); JWTs carry it (phase 5)
    token_version                     INTEGER NOT NULL DEFAULT 0,
    voice_settings                    TEXT NOT NULL DEFAULT '{}'           -- player voice settings JSON (docs/VOICE.md)
);

-- -----------------------------------------------------------------------------
-- campaigns (chronicles)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS campaigns (
    id                    SERIAL PRIMARY KEY,
    name                  TEXT NOT NULL,
    description           TEXT,
    game_system           TEXT NOT NULL DEFAULT 'd20',
    status                TEXT NOT NULL DEFAULT 'active',
    max_players           INTEGER DEFAULT 6,
    created_by            INTEGER NOT NULL REFERENCES users(id),
    created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    listing_visibility    TEXT NOT NULL DEFAULT 'private',              -- 'private' | 'listed'
    accepting_players     BOOLEAN NOT NULL DEFAULT FALSE,
    admin_inactive_reason TEXT,
    admin_inactive_at     TIMESTAMP,
    rules_edition         TEXT NOT NULL DEFAULT 'classic',              -- 'classic' (oWoD Revised) | 'v5'
    creation_settings     TEXT NOT NULL DEFAULT '{}',                   -- V5 creation rules JSON (services/creation_settings.py)
    voice_settings        TEXT NOT NULL DEFAULT '{}',                   -- voice read-out defaults JSON (docs/VOICE.md)
    language              TEXT,                                         -- 'el' | 'en' | NULL = the language most messages are in
    chronicle_settings    TEXT NOT NULL DEFAULT '{}'                    -- "The chronicle so far" settings JSON (services/chronicle_settings.py)
);

CREATE INDEX IF NOT EXISTS idx_campaigns_created_by ON campaigns(created_by);
CREATE INDEX IF NOT EXISTS idx_campaigns_listing ON campaigns(is_active, listing_visibility, accepting_players);

-- -----------------------------------------------------------------------------
-- locations (rooms inside a campaign; type 'ooc' = OOC lobby)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS locations (
    id                  SERIAL PRIMARY KEY,
    campaign_id         INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    type                TEXT NOT NULL DEFAULT 'custom',
    description         TEXT,
    created_by          INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    is_open             BOOLEAN NOT NULL DEFAULT TRUE,
    closure_reason      TEXT,
    dice_leniency_floor INTEGER,                                         -- Classic floor 2-10; NULL = normal RNG
    dice_leniency_v5    TEXT                                             -- V5 switches JSON; NULL = off
);

CREATE INDEX IF NOT EXISTS idx_locations_campaign ON locations(campaign_id, is_active);

-- -----------------------------------------------------------------------------
-- characters
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS characters (
    id                          SERIAL PRIMARY KEY,
    name                        TEXT NOT NULL,
    user_id                     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_id                 INTEGER REFERENCES campaigns(id) ON DELETE CASCADE,
    system_type                 TEXT NOT NULL DEFAULT 'd20',
    attributes                  TEXT NOT NULL DEFAULT '{}',
    skills                      TEXT NOT NULL DEFAULT '{}',
    background                  TEXT NOT NULL DEFAULT '',
    merits_flaws                TEXT NOT NULL DEFAULT '{}',
    wod_meta                    TEXT NOT NULL DEFAULT '{}',
    portrait_url                TEXT,
    is_active                   BOOLEAN NOT NULL DEFAULT TRUE,
    is_npc                      BOOLEAN NOT NULL DEFAULT FALSE,
    sheet_locked                BOOLEAN NOT NULL DEFAULT FALSE,
    rules_edition               TEXT NOT NULL DEFAULT 'classic',     -- copied from campaign at create
    -- legacy d20 fields still read by routes/ai.py character context
    character_class             TEXT,
    level                       INTEGER DEFAULT 1,
    character_data              TEXT,
    -- location tracking (routes/locations.py enter/leave)
    current_location_id         INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    last_location_id            INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    -- admin play suspension
    play_suspended              BOOLEAN NOT NULL DEFAULT FALSE,
    play_suspension_reason_code TEXT,
    play_suspension_message     TEXT,
    play_suspended_at           TIMESTAMP,
    play_suspended_by           INTEGER REFERENCES users(id) ON DELETE SET NULL,
    play_suspension_updated_at  TIMESTAMP,
    gender                      TEXT,                                -- voice gender: female/male/neutral, NULL = not set (docs/VOICE.md)
    voice_override              TEXT,                                -- a catalog voice id picked by the owner; beats gender
    created_at                  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_characters_user ON characters(user_id);
CREATE INDEX IF NOT EXISTS idx_characters_campaign ON characters(campaign_id);

-- users.active_character_id -> characters (circular, so added afterwards)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'users_active_character_id_fkey'
    ) THEN
        ALTER TABLE users
            ADD CONSTRAINT users_active_character_id_fkey
            FOREIGN KEY (active_character_id) REFERENCES characters(id) ON DELETE SET NULL;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- campaign_players (membership; ON CONFLICT (campaign_id, user_id) in code)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS campaign_players (
    id                  SERIAL PRIMARY KEY,
    campaign_id         INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role                TEXT DEFAULT 'player',                           -- 'owner' | 'player'
    joined_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    active_character_id INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    UNIQUE (campaign_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_players_user ON campaign_players(user_id);

-- The playing character a member had when they left, given back when they return
-- (services/playing_character.py). Same definition as database.ensure_campaign_former_players_table
CREATE TABLE IF NOT EXISTS campaign_former_players (
    campaign_id  INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    character_id INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    PRIMARY KEY (campaign_id, user_id)
);

-- -----------------------------------------------------------------------------
-- character_locations (presence history)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS character_locations (
    id           SERIAL PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    location_id  INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    entered_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    entry_reason TEXT,
    exited_at    TIMESTAMP,
    exit_reason  TEXT
);

CREATE INDEX IF NOT EXISTS idx_character_locations_char ON character_locations(character_id, exited_at);
CREATE INDEX IF NOT EXISTS idx_character_locations_loc ON character_locations(location_id, exited_at);

-- -----------------------------------------------------------------------------
-- messages (chat)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS messages (
    id              SERIAL PRIMARY KEY,
    campaign_id     INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id     INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    character_id    INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    message_type    TEXT NOT NULL DEFAULT 'ic',                          -- 'ic' | 'ooc' | 'system' ...
    content         TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'user',                        -- 'user' | 'assistant' ...
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ai_message_kind TEXT,
    speaker_mode    TEXT,                                                -- 'character' | 'player' | 'staff'
    reply_to_id     INTEGER REFERENCES messages(id) ON DELETE SET NULL,  -- quoted message (v0.10 phase 3)
    source          TEXT,                                                -- NULL | 'voice' | 'phone-voice'
    clip_id         TEXT,                                                -- voice_clips.clip_id
    clip_ms         INTEGER,                                             -- clip length
    lang            TEXT,                                                -- 'en' | 'el': language of content
    orig_lang       TEXT                                                 -- set when the original is in message_translations
);

CREATE INDEX IF NOT EXISTS idx_messages_location ON messages(campaign_id, location_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_location_id ON messages(campaign_id, location_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_user ON messages(user_id);
CREATE INDEX IF NOT EXISTS idx_messages_reply_to ON messages(reply_to_id) WHERE reply_to_id IS NOT NULL;

-- -----------------------------------------------------------------------------
-- location_reads (unread tracking; same shape as routes/messages.py creates)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS location_reads (
    id                   SERIAL PRIMARY KEY,
    character_id         INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    location_id          INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    last_read_message_id INTEGER,
    last_read_at         TIMESTAMP,
    updated_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (character_id, location_id)
);

-- -----------------------------------------------------------------------------
-- AI tables
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ai_interactions (
    id               SERIAL PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(id),
    campaign_id      INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    interaction_type TEXT NOT NULL,
    prompt           TEXT NOT NULL,
    response         TEXT NOT NULL,
    performance_mode TEXT DEFAULT 'medium',
    tokens_used      INTEGER,
    response_time_ms INTEGER,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ai_interactions_user ON ai_interactions(user_id);

CREATE TABLE IF NOT EXISTS ai_memory (
    id          SERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    memory_type TEXT NOT NULL,
    content     TEXT NOT NULL,
    context     TEXT,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ai_memory_campaign ON ai_memory(campaign_id, created_at DESC);

-- Same definition as services/ai_runtime_settings.ensure_app_settings_table
CREATE TABLE IF NOT EXISTS app_settings (
    key        VARCHAR(255) PRIMARY KEY,
    value      TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- One-time permits to save an AI reply as an assistant message (services/assistant_grants.py)
CREATE TABLE IF NOT EXISTS ai_reply_grants (
    id             BIGSERIAL PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_id    INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id    INTEGER,
    content_sha256 TEXT NOT NULL,
    created_at     TIMESTAMP NOT NULL DEFAULT NOW(),
    consumed_at    TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ai_reply_grants_lookup ON ai_reply_grants(user_id, campaign_id, content_sha256);

-- Laya evaluation (services/laya_eval.py, admin "Laya" tab). Same definitions as
-- database.ensure_laya_eval_tables. One human label per chat message: is it in character, and
-- its intent. content_sha256 is the message text at labelling time (a changed text = stale label).
CREATE TABLE IF NOT EXISTS laya_labels (
    message_id     INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    in_character   BOOLEAN NOT NULL,
    intent         TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    labelled_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at     TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Evaluation runs; report is JSON text (message ids only, never message text).
CREATE TABLE IF NOT EXISTS laya_eval_reports (
    id          SERIAL PRIMARY KEY,
    status      TEXT NOT NULL DEFAULT 'running',   -- running | done | failed
    source      TEXT NOT NULL DEFAULT 'admin',     -- admin | cli
    started_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at  TIMESTAMP NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMP,
    report      TEXT
);
-- At most one run at a time.
CREATE UNIQUE INDEX IF NOT EXISTS idx_laya_eval_reports_one_running ON laya_eval_reports(status) WHERE status = 'running';

-- -----------------------------------------------------------------------------
-- Moderation / audit
-- -----------------------------------------------------------------------------
-- No FKs on purpose: audit rows must never block a write (actions can be
-- logged for ids that are later deleted; delete code reassigns them anyway).
CREATE TABLE IF NOT EXISTS user_moderation_log (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER,                    -- subject of the action
    admin_id   INTEGER,                    -- actor
    action     TEXT NOT NULL,
    details    TEXT,                       -- JSON string
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_user_moderation_log_user ON user_moderation_log(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_moderation_log_created ON user_moderation_log(created_at DESC);

CREATE TABLE IF NOT EXISTS character_moderation (
    id                SERIAL PRIMARY KEY,
    character_id      INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    action            TEXT NOT NULL,       -- 'kill' (old rows may say 'convert_to_npc')
    death_type        TEXT,                -- 'soft' | 'mid' | 'horrible'
    death_description TEXT,
    moderated_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    moderated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_character_moderation_char ON character_moderation(character_id, moderated_at DESC);

CREATE TABLE IF NOT EXISTS ooc_violations (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    violated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ooc_violations_lookup ON ooc_violations(user_id, campaign_id, violated_at);

-- Campaign-scoped posting bans from the OOC monitor (services/ooc_monitor.py). Site bans are
-- users.ban_type / ban_until (admin only). Same definition as database.ensure_campaign_bans_table
CREATE TABLE IF NOT EXISTS campaign_bans (
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_id  INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    banned_until TIMESTAMP NOT NULL,
    reason       TEXT,
    created_at   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, campaign_id)
);

-- Same definition as database.ensure_character_downtime_requests_table
CREATE TABLE IF NOT EXISTS character_downtime_requests (
    id           BIGSERIAL PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_id  INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    request_text TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',   -- 'pending' | 'approved' | 'rejected'
    admin_reason TEXT,
    resolved_at  TIMESTAMP,
    resolved_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_downtime_user ON character_downtime_requests(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_downtime_status ON character_downtime_requests(status);

-- Saved-point spends (Forge v2 part D, routes/spend_requests.py, services/saved_points.py).
-- Same definition as database.ensure_character_spend_requests_table
CREATE TABLE IF NOT EXISTS character_spend_requests (
    id           BIGSERIAL PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    campaign_id  INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,                     -- 'saved_advantage' | 'saved_specialty'
    payload      TEXT NOT NULL,                     -- JSON: the spend as asked
    rule_check   TEXT NOT NULL,                     -- JSON {ok, problems:[{code, params}], house_rule}
    status       TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | reversed
    approver     TEXT,                              -- 'ai' (the rule check, AI mode) | 'user'
    resolved_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at  TIMESTAMP,
    reason       TEXT,                              -- the approve / reject reason
    before_state TEXT,                              -- JSON: the touched sheet keys before the apply
    after_state  TEXT,                              -- JSON: the same keys after it, plus changes
    reversed_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reversed_at  TIMESTAMP,
    reverse_reason TEXT,                            -- why it was reversed (reason = why approved/rejected)
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_spend_campaign_status ON character_spend_requests(campaign_id, status);
CREATE INDEX IF NOT EXISTS idx_spend_character ON character_spend_requests(character_id, created_at DESC);

CREATE TABLE IF NOT EXISTS location_deletion_log (
    id                   SERIAL PRIMARY KEY,
    location_id          INTEGER NOT NULL,                       -- no FK: kept as history
    campaign_id          INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_name        TEXT NOT NULL,
    location_type        TEXT NOT NULL,
    location_description TEXT,
    deleted_by           INTEGER NOT NULL REFERENCES users(id),  -- reassigned on account delete
    deleted_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    message_count        INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_deletion_log_campaign ON location_deletion_log(campaign_id, deleted_at DESC);

-- -----------------------------------------------------------------------------
-- Dice (same definitions as database.ensure_dice_tables, so it keeps them)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dice_roll_templates (
    id                 BIGSERIAL PRIMARY KEY,
    campaign_id        INTEGER REFERENCES campaigns(id) ON DELETE CASCADE,
    name               TEXT NOT NULL DEFAULT '',
    description        TEXT,
    dice_pool_formula  TEXT,
    default_difficulty INTEGER DEFAULT 6,
    created_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    is_system          INTEGER NOT NULL DEFAULT 0,
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_dice_roll_templates_campaign ON dice_roll_templates(campaign_id);

CREATE TABLE IF NOT EXISTS dice_rolls (
    id                 BIGSERIAL PRIMARY KEY,
    campaign_id        INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id        INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    user_id            INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    character_id       INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    roll_type          TEXT NOT NULL,
    action_description TEXT NOT NULL,
    dice_pool          INTEGER NOT NULL,
    difficulty         INTEGER NOT NULL,
    results            TEXT NOT NULL,
    successes          INTEGER NOT NULL,
    is_botch           BOOLEAN NOT NULL DEFAULT FALSE,
    is_critical        BOOLEAN NOT NULL DEFAULT FALSE,
    modifiers          TEXT,
    rolled_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_dice_rolls_location ON dice_rolls(campaign_id, location_id, rolled_at DESC);

-- -----------------------------------------------------------------------------
-- NPCs, combat, relationships, location graph (read by routes/ai.py context)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS npcs (
    id          SERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    name        TEXT NOT NULL,
    type        TEXT,
    description TEXT,
    personality TEXT,
    faction     TEXT,
    npc_data    TEXT,                                            -- JSON string
    created_by  INTEGER NOT NULL REFERENCES users(id),           -- reassigned on account delete
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    gender      TEXT                                             -- voice gender, as characters.gender
);

CREATE INDEX IF NOT EXISTS idx_npcs_location ON npcs(campaign_id, location_id);

CREATE TABLE IF NOT EXISTS npc_messages (
    id          SERIAL PRIMARY KEY,
    npc_id      INTEGER NOT NULL REFERENCES npcs(id) ON DELETE CASCADE,
    location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    context     TEXT,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_npc_messages ON npc_messages(npc_id, created_at DESC);

CREATE TABLE IF NOT EXISTS combat_encounters (
    id               SERIAL PRIMARY KEY,
    campaign_id      INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id      INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    status           TEXT NOT NULL DEFAULT 'active',
    initiative_order TEXT,                                       -- JSON string
    round_number     INTEGER DEFAULT 1,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ended_at         TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_combat_encounters_location ON combat_encounters(campaign_id, location_id, status);

CREATE TABLE IF NOT EXISTS combat_participants (
    id           SERIAL PRIMARY KEY,
    encounter_id INTEGER NOT NULL REFERENCES combat_encounters(id) ON DELETE CASCADE,
    character_id INTEGER REFERENCES characters(id) ON DELETE CASCADE,
    npc_id       INTEGER REFERENCES npcs(id) ON DELETE CASCADE,
    initiative   INTEGER DEFAULT 0,
    current_hp   INTEGER,
    max_hp       INTEGER,
    conditions   TEXT                                            -- JSON string
);

CREATE INDEX IF NOT EXISTS idx_combat_participants_encounter ON combat_participants(encounter_id);

CREATE TABLE IF NOT EXISTS relationships (
    id                SERIAL PRIMARY KEY,
    campaign_id       INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    entity1_type      TEXT NOT NULL,                             -- 'character' | 'npc' ...
    entity1_id        INTEGER NOT NULL,
    entity2_type      TEXT NOT NULL,
    entity2_id        INTEGER NOT NULL,
    relationship_type TEXT NOT NULL,
    strength          INTEGER DEFAULT 0,
    notes             TEXT,
    last_interaction  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_relationships ON relationships(campaign_id, entity1_type, entity1_id);

CREATE TABLE IF NOT EXISTS location_connections (
    id               SERIAL PRIMARY KEY,
    location1_id     INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    location2_id     INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    connection_type  TEXT DEFAULT 'path',
    description      TEXT,
    is_bidirectional BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_location_connections_1 ON location_connections(location1_id);
CREATE INDEX IF NOT EXISTS idx_location_connections_2 ON location_connections(location2_id);

-- -----------------------------------------------------------------------------
-- Auth hardening (v0.9 phase 5; services/auth_tokens.py, docs/SECURITY_MODEL.md)
-- users.token_version is bumped whenever a password hash or role changes or an account is
-- deactivated, from any code path; JWTs carry the version they were issued with.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION users_bump_token_version() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.password_hash IS DISTINCT FROM OLD.password_hash
            AND COALESCE(current_setting('srai.rehash', true), '') <> 'on')
        OR NEW.role IS DISTINCT FROM OLD.role
        OR (COALESCE(OLD.is_active, TRUE) AND NOT COALESCE(NEW.is_active, TRUE)) THEN
        NEW.token_version := COALESCE(OLD.token_version, 0) + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER trg_users_token_version
    BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION users_bump_token_version();

CREATE TABLE IF NOT EXISTS auth_revoked_tokens (
    jti        TEXT PRIMARY KEY,
    user_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,
    expires_at TIMESTAMP NOT NULL,
    revoked_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_auth_revoked_tokens_expires ON auth_revoked_tokens(expires_at);

CREATE TABLE IF NOT EXISTS auth_refresh_tokens (
    jti        TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    family_id  TEXT NOT NULL,                 -- one login's rotation chain
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    used_at    TIMESTAMP,                     -- set on rotation; a second use = reuse => family revoked
    revoked_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_auth_refresh_tokens_family ON auth_refresh_tokens(family_id);
CREATE INDEX IF NOT EXISTS idx_auth_refresh_tokens_user ON auth_refresh_tokens(user_id);

CREATE TABLE IF NOT EXISTS auth_events (
    id         BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    event      TEXT NOT NULL,                 -- login | login_failed | lockout | login_blocked | logout | ...
    user_id    INTEGER,
    username   TEXT,
    ip         TEXT,
    user_agent TEXT,
    details    TEXT                           -- JSON string
);

CREATE INDEX IF NOT EXISTS idx_auth_events_created ON auth_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_auth_events_user ON auth_events(user_id, created_at DESC);

-- -----------------------------------------------------------------------------
-- Chat activity counters for the live-update stream (routes/events.py, v0.9 phase 2).
-- A trigger on messages bumps one tiny row per campaign and per room; each SSE stream polls
-- campaign_activity (primary-key lookup) instead of scanning messages. No FKs on purpose:
-- the trigger also fires for messages removed by a campaign/room cascade delete.
-- reset_version counts UPDATE/DELETE (clients refetch the room instead of appending).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS campaign_activity (
    campaign_id INTEGER PRIMARY KEY,
    version     BIGINT NOT NULL DEFAULT 0,
    updated_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS campaign_location_activity (
    location_id     INTEGER PRIMARY KEY,
    campaign_id     INTEGER NOT NULL,
    version         BIGINT NOT NULL DEFAULT 0,
    last_message_id INTEGER NOT NULL DEFAULT 0,
    reset_version   BIGINT NOT NULL DEFAULT 0,
    updated_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_campaign_location_activity_campaign ON campaign_location_activity(campaign_id);

CREATE OR REPLACE FUNCTION messages_bump_activity() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    r RECORD;
    is_reset BOOLEAN := TG_OP <> 'INSERT';
BEGIN
    IF TG_OP = 'DELETE' THEN
        r := OLD;
    ELSE
        r := NEW;
    END IF;
    -- Campaign row first, then the room row: every writer locks in the same order (no deadlocks).
    INSERT INTO campaign_activity AS a (campaign_id, version, updated_at)
    VALUES (r.campaign_id, 1, NOW())
    ON CONFLICT (campaign_id) DO UPDATE SET version = a.version + 1, updated_at = NOW();
    INSERT INTO campaign_location_activity AS a
        (location_id, campaign_id, version, last_message_id, reset_version, updated_at)
    VALUES (r.location_id, r.campaign_id, 1, CASE WHEN is_reset THEN 0 ELSE r.id END,
            CASE WHEN is_reset THEN 1 ELSE 0 END, NOW())
    ON CONFLICT (location_id) DO UPDATE SET
        campaign_id = EXCLUDED.campaign_id,
        version = a.version + 1,
        last_message_id = GREATEST(a.last_message_id, EXCLUDED.last_message_id),
        reset_version = a.reset_version + EXCLUDED.reset_version,
        updated_at = NOW();
    IF TG_OP = 'UPDATE' AND OLD.location_id IS DISTINCT FROM NEW.location_id THEN
        UPDATE campaign_location_activity
           SET version = version + 1, reset_version = reset_version + 1, updated_at = NOW()
         WHERE location_id = OLD.location_id;
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER trg_messages_activity
    AFTER INSERT OR UPDATE OR DELETE ON messages
    FOR EACH ROW EXECUTE FUNCTION messages_bump_activity();



-- -----------------------------------------------------------------------------
-- voice_audio: spoken lines in the speech service's cache, per message (NULL = a voice preview, or a "Previously on…" recap when campaign_id is set)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS voice_audio (
    id          SERIAL PRIMARY KEY,
    message_id  INTEGER,
    audio_key   TEXT NOT NULL,
    voice_id    TEXT,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    campaign_id INTEGER,
    location_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_voice_audio_message ON voice_audio(message_id);
CREATE INDEX IF NOT EXISTS idx_voice_audio_key ON voice_audio(audio_key);

-- -----------------------------------------------------------------------------
-- user_gemini_keys: a player's own Gemini key, encrypted (services/gemini_keys.py)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_gemini_keys (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    key_enc     TEXT NOT NULL,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- -----------------------------------------------------------------------------
-- voice_clips: recorded voice messages (Ogg/Opus in the speech service), kept for the chronicle's life
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS voice_clips (
    clip_id         TEXT PRIMARY KEY,
    campaign_id     INTEGER NOT NULL,
    location_id     INTEGER,
    user_id         INTEGER NOT NULL,
    message_id      INTEGER,
    duration_ms     INTEGER,
    lang            TEXT,
    transcript_raw  TEXT,
    transcript_checked TEXT,  -- voice phase 6: JSON segments [{"t": text, "raw": Whisper's words}]
    translated_lang TEXT,
    translated_text TEXT,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_voice_clips_message ON voice_clips(message_id);
CREATE INDEX IF NOT EXISTS idx_voice_clips_campaign ON voice_clips(campaign_id);

-- -----------------------------------------------------------------------------
-- message_translations: a message in the other language ('ai') or the player's original words ('original')
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS message_translations (
    message_id      INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    lang            TEXT NOT NULL,
    text            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'ai',
    model           TEXT,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_id, lang)
);

-- -----------------------------------------------------------------------------
-- The chronicle so far (0.24, docs/CHRONICLE.md): chapters per room and night, era and final digests,
-- writer jobs with live progress, archives written when a chronicle is deleted, session-end marks,
-- and the cross-process "Storyteller busy" marker. Same DDL as database.CHRONICLE_TABLES_SQL.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chronicle_chapters (
    id               SERIAL PRIMARY KEY,
    campaign_id      INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    location_id      INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    chapter_key      TEXT NOT NULL,
    lang             TEXT NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'story',
    first_message_id INTEGER NOT NULL,
    last_message_id  INTEGER NOT NULL,
    started_at       TIMESTAMP,
    ended_at         TIMESTAMP,
    chapter          TEXT NOT NULL,
    source_hash      TEXT NOT NULL,
    model            TEXT,
    written_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (campaign_id, chapter_key, lang)
);

CREATE INDEX IF NOT EXISTS idx_chronicle_chapters_campaign ON chronicle_chapters(campaign_id, started_at);

CREATE TABLE IF NOT EXISTS chronicle_digests (
    id              SERIAL PRIMARY KEY,
    campaign_id     INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL DEFAULT 'final',
    era             INTEGER NOT NULL DEFAULT 0,
    lang            TEXT NOT NULL,
    digest          TEXT NOT NULL,
    source_hash     TEXT NOT NULL,
    model           TEXT,
    written_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    edited_markdown TEXT,
    edited_by       INTEGER,
    edited_at       TIMESTAMP,
    edited_from_hash TEXT,
    translated_from TEXT,
    UNIQUE (campaign_id, kind, era, lang)
);

CREATE TABLE IF NOT EXISTS chronicle_jobs (
    id                SERIAL PRIMARY KEY,
    campaign_id       INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    requested_by      INTEGER,
    scope             TEXT NOT NULL DEFAULT 'update',
    lang              TEXT,
    status            TEXT NOT NULL DEFAULT 'queued',
    phase             TEXT,
    night             INTEGER NOT NULL DEFAULT 0,
    nights            INTEGER NOT NULL DEFAULT 0,
    nights_total      INTEGER NOT NULL DEFAULT 0,
    nights_done       INTEGER NOT NULL DEFAULT 0,
    tokens_night      INTEGER NOT NULL DEFAULT 0,
    tokens_total      INTEGER NOT NULL DEFAULT 0,
    tok_per_s         REAL,
    eta_s             INTEGER,
    seconds_per_night REAL,
    cancel_requested  BOOLEAN NOT NULL DEFAULT FALSE,
    error             TEXT,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    started_at        TIMESTAMP,
    updated_at        TIMESTAMP,
    finished_at       TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_chronicle_jobs_campaign ON chronicle_jobs(campaign_id, id);

CREATE INDEX IF NOT EXISTS idx_chronicle_jobs_status ON chronicle_jobs(status);

CREATE TABLE IF NOT EXISTS chronicle_archives (
    id             SERIAL PRIMARY KEY,
    campaign_id    INTEGER NOT NULL,
    campaign_name  TEXT NOT NULL,
    dir_name       TEXT NOT NULL,
    deleted_by     INTEGER,
    storyteller_id INTEGER,
    nights         INTEGER NOT NULL DEFAULT 0,
    nights_written INTEGER NOT NULL DEFAULT 0,
    messages       INTEGER NOT NULL DEFAULT 0,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS chronicle_session_marks (
    message_id  INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    created_by  INTEGER,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_busy_marks (
    name       TEXT PRIMARY KEY,
    active     INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- "Previously on…" (0.27): when a user last opened a room, and where their last 12-hour absence began
CREATE TABLE IF NOT EXISTS chronicle_room_visits (
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    location_id  INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
    last_seen_at TIMESTAMP NOT NULL,
    away_since   TIMESTAMP,
    PRIMARY KEY (user_id, location_id)
);

-- Downtime rounds (0.32, routes/downtime.py): same definitions as database.ensure_downtime_tables.
-- Indicators, chronicle_variables and downtime_changes are Storyteller-only.
CREATE TABLE IF NOT EXISTS downtime_rounds (
    id          BIGSERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    title       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open',
    opened_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    opened_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolving_at TIMESTAMP,
    released_at TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_downtime_rounds_live ON downtime_rounds(campaign_id) WHERE status <> 'released';

CREATE INDEX IF NOT EXISTS idx_downtime_rounds_campaign ON downtime_rounds(campaign_id, opened_at DESC);

CREATE TABLE IF NOT EXISTS downtime_projects (
    id             BIGSERIAL PRIMARY KEY,
    campaign_id    INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    character_id   INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    character_name TEXT NOT NULL DEFAULT '',
    parent_id      BIGINT REFERENCES downtime_projects(id) ON DELETE SET NULL,
    title          TEXT NOT NULL,
    goal           TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'active',
    created_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_downtime_projects_campaign ON downtime_projects(campaign_id);

CREATE INDEX IF NOT EXISTS idx_downtime_projects_character ON downtime_projects(character_id);

CREATE TABLE IF NOT EXISTS downtime_phases (
    id                 BIGSERIAL PRIMARY KEY,
    project_id         BIGINT NOT NULL REFERENCES downtime_projects(id) ON DELETE CASCADE,
    round_id           BIGINT NOT NULL REFERENCES downtime_rounds(id) ON DELETE CASCADE,
    action             TEXT NOT NULL,
    difficulty         INTEGER,
    difficulty_hidden  BOOLEAN NOT NULL DEFAULT FALSE,
    difficulty_set     BOOLEAN NOT NULL DEFAULT FALSE,
    dice_roll_id       BIGINT REFERENCES dice_rolls(id) ON DELETE SET NULL,
    result_kind        TEXT,
    result_text        TEXT,
    result_location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
    st_note            TEXT,
    resolved_by        INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at        TIMESTAMP,
    version            INTEGER NOT NULL DEFAULT 1,
    created_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (project_id, round_id)
);

CREATE INDEX IF NOT EXISTS idx_downtime_phases_round ON downtime_phases(round_id);

CREATE TABLE IF NOT EXISTS downtime_indicators (
    id         BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES downtime_projects(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    value      INTEGER NOT NULL DEFAULT 0,
    version    INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS chronicle_variables (
    id          BIGSERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    value       INTEGER NOT NULL DEFAULT 0,
    note        TEXT NOT NULL DEFAULT '',
    version     INTEGER NOT NULL DEFAULT 1,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (campaign_id, name)
);

CREATE TABLE IF NOT EXISTS downtime_changes (
    id          BIGSERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    phase_id    BIGINT REFERENCES downtime_phases(id) ON DELETE SET NULL,
    target_kind TEXT NOT NULL,
    target_id   BIGINT NOT NULL,
    old_value   INTEGER NOT NULL,
    new_value   INTEGER NOT NULL,
    delta       INTEGER NOT NULL,
    by_user     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_downtime_changes_target ON downtime_changes(target_kind, target_id);

CREATE INDEX IF NOT EXISTS idx_downtime_changes_phase ON downtime_changes(phase_id);

COMMIT;
