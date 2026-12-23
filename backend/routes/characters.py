#!/usr/bin/env python3
"""
ShadowRealms AI - Characters Routes
Character management and character sheets
"""

import os

from urllib.parse import quote

from flask import Blueprint, Response, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from werkzeug.exceptions import BadRequest
import logging
import json
from datetime import datetime
from services import character_death
from services.rules_edition import CLASSIC, V5, edition_of
from services.classic_ghoul import CLASSIC_GHOUL_RULES_VERSION, domitor_generation, sanity_check_classic_ghoul
from services.character_sheet_v5 import creation_shape_problems, is_ghoul, sanity_check_v5, stamp_v5_meta
from services.creation_settings import creation_problems
from services.language import normalize_language
from services.saved_points import clamp_saved
from services.strict_json import loads_stored
from services.log_safety import safe_log_value
from services.request_validation import RequestValidationError, image_data_url
from services.playing_character import can_view_character_sheet, is_campaign_storyteller_or_staff
from services.v5_catalog import load_catalog
from services.v5_chargen import validate_creation
from services.v5_ghoul_chargen import validate_ghoul_creation
from services.retainers import domitor_id, domitor_summary, load_domitor, retainer_summaries

from database import (
    ensure_characters_gender_column,
    get_db,
    ensure_campaigns_creation_settings_column,
    ensure_character_portrait_url_column,
    ensure_characters_is_active_column,
    ensure_characters_wod_sheet_columns,
    ensure_characters_play_suspension_columns,
    ensure_character_downtime_requests_table,
    ensure_users_allow_multi_campaign_play_column,
    ensure_campaign_players_active_character_id_column,
)

# Stored as TEXT (URLs or data URLs); cap size to protect the DB.
MAX_PORTRAIT_URL_LEN = 524288

# wod_meta.creation: how a V5 sheet passed the creation rules. Set by the server only (create and
# POST /<id>/creation-override); {validated, at, rules} or {validated: false, override: {by,
# reason, at}, problems: [{code, params}]}; `reason: 'catalog_missing' | 'catalog_error'` when the
# rules couldn't be checked.
CREATION_RULES_VERSION = 'v2'
# A ghoul's record says which check it passed (services/v5_ghoul_chargen.py).
GHOUL_RULES_VERSION = 'ghoul-v1'
CREATION_OVERRIDE_REASON_MAX = 500


def _utc_stamp():
    return datetime.utcnow().replace(microsecond=0).isoformat() + 'Z'


def _override_reason(raw):
    """The reason of a creation override body ({reason}), or None when it is missing or too long."""
    reason = raw.get('reason') if isinstance(raw, dict) else None
    reason = reason.strip() if isinstance(reason, str) else ''
    return reason if 0 < len(reason) <= CREATION_OVERRIDE_REASON_MAX else None


# A catalog without these can't check a sheet: treated as not installed.
_CATALOG_CORE = ('clans', 'disciplines', 'predator_types')


def _creation_check(attributes, skills, wod_meta, settings, domitor=None):
    """
    validate_creation() on a V5 sheet (validate_ghoul_creation() on a ghoul's, with its domitor's
    row): (problems, status). status is 'ok', 'catalog_missing' (no catalog, or one without clans,
    Disciplines or predator types) or 'catalog_error' (the catalog or the check itself failed). The
    sheet isn't refused for those two: its record says why.
    """
    try:
        catalog = load_catalog()
    except Exception as e:  # e.g. a broken catalog file: creation goes on, unchecked
        logger.error("V5 catalog could not be read: %s", safe_log_value(e))
        return [], 'catalog_error'
    if not isinstance(catalog, dict) or not all(catalog.get(k) for k in _CATALOG_CORE):
        logger.warning("V5 catalog not installed or incomplete: the creation rules were not checked")
        return [], 'catalog_missing'
    meta = {k: v for k, v in (wod_meta if isinstance(wod_meta, dict) else {}).items() if k != 'creation'}
    payload = {'attributes': attributes, 'skills': skills, 'wod_meta': meta}
    try:
        if is_ghoul(meta):
            return validate_ghoul_creation(payload, catalog, settings, domitor), 'ok'
        return validate_creation(payload, catalog, settings), 'ok'
    except Exception as e:
        logger.error("V5 creation check failed: %s", safe_log_value(e))
        return [], 'catalog_error'

try:
    import sqlite3

    _INTEGRITY_ERRORS = (sqlite3.IntegrityError,)
except ImportError:
    _INTEGRITY_ERRORS = ()

try:
    from psycopg2 import IntegrityError as _PsycopgIntegrityError

    _INTEGRITY_ERRORS = _INTEGRITY_ERRORS + (_PsycopgIntegrityError,)
except ImportError:
    pass

logger = logging.getLogger(__name__)

bp = Blueprint('characters', __name__)

ALLOWED_SYSTEM_TYPES = frozenset(
    {'d20', 'd10', 'besm', 'vampire', 'werewolf', 'mage'}
)


def _campaign_is_active_sql(alias: str = "c") -> str:
    """PostgreSQL uses BOOLEAN; SQLite often uses 0/1."""
    p = f"{alias}." if alias else ""
    if os.getenv("DATABASE_TYPE", "sqlite").lower() == "postgresql":
        return f"{p}is_active IS TRUE"
    return f"{p}is_active = 1"


def _ensure_character_schema(cursor):
    # Not decorated: each helper below is once_per_process and run by migrate_db().
    ensure_character_portrait_url_column(cursor)
    ensure_characters_is_active_column(cursor)
    ensure_characters_wod_sheet_columns(cursor)
    ensure_characters_play_suspension_columns(cursor)
    ensure_character_downtime_requests_table(cursor)
    ensure_users_allow_multi_campaign_play_column(cursor)
    ensure_campaigns_creation_settings_column(cursor)
    ensure_characters_gender_column(cursor)


GENDERS = ('female', 'male', 'neutral')


def _gender_error(data):
    """An error message when data carries a bad voice gender (None/'' clears it)."""
    if 'gender' not in data or data['gender'] in (None, '') or data['gender'] in GENDERS:
        return None
    return 'gender must be female, male, neutral or empty'


def _voice_override_response(data):
    """(json, status) when data's voice_override is not a catalog voice, else None."""
    if data.get('voice_override') in (None, ''):
        return None
    from services.voice_tts import voice_override_error
    verr = voice_override_error(data['voice_override'], catalog_voice_ids())
    if verr:
        return jsonify({'error': verr}), (503 if verr == 'speech_unavailable' else 400)
    return None


def catalog_voice_ids():
    """Voice ids the speech service lists, or None when it is down."""
    from services import speech_client
    try:
        status, data = speech_client.call_json("GET", "/voices")
    except speech_client.SpeechUnavailable:
        return None
    if status != 200:
        return None
    return {v.get("id") for v in data.get("voices") or [] if isinstance(v, dict)}


def _set_gender(cursor, character_id, data):
    if 'gender' in data and _gender_error(data) is None:
        cursor.execute("UPDATE characters SET gender = %s WHERE id = %s", (data['gender'] or None, character_id))


def _wod_meta_parse(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return loads_stored(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        return {}


def _sheet_locked_bool(val):
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return bool(val)


def _character_public_dict(row, owner_name=None, campaign_name=None):
    wod_meta = _wod_meta_parse(row.get('wod_meta'))
    d = {
        'id': row['id'],
        'name': row['name'],
        'system_type': row['system_type'],
        'attributes': loads_stored(row['attributes']) if row['attributes'] else {},
        'skills': loads_stored(row['skills']) if row['skills'] else {},
        'background': row['background'],
        'merits_flaws': loads_stored(row['merits_flaws']) if row['merits_flaws'] else {},
        'user_id': row['user_id'],
        'campaign_id': row['campaign_id'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'portrait_url': row.get('portrait_url'),
        'sheet_locked': _sheet_locked_bool(row.get('sheet_locked')),
        # voice gender for read-out (docs/VOICE.md); None = not set, spoken as neutral
        'gender': row.get('gender') if row.get('gender') in GENDERS else None,
        'voice_override': row.get('voice_override') or None,
        'wod_meta': wod_meta,
        # 'ghoul' for a ghoul's sheet (wod_meta.sheet_kind), else None
        'sheet_kind': wod_meta.get('sheet_kind') if isinstance(wod_meta, dict) else None,
        'rules_edition': edition_of(row),
        'is_active': bool(row.get('is_active', True)),
        'play_suspended': _sheet_locked_bool(row.get('play_suspended')),
        'play_suspension_reason_code': row.get('play_suspension_reason_code'),
        'play_suspension_message': row.get('play_suspension_message'),
        'play_suspended_at': row.get('play_suspended_at'),
        'play_suspended_by': row.get('play_suspended_by'),
    }
    if owner_name is not None:
        d['owner_name'] = owner_name
    if campaign_name is not None:
        d['campaign_name'] = campaign_name
    return d


_LOCKED_PC_CONFLICT = {
    'error': (
        'You already have a locked character in another '
        'chronicle. Only a site administrator can grant '
        'access to additional campaigns or multiple '
        'locked characters.'
    ),
    'error_code': 'single_locked_pc_conflict',
}


def _lock_for_checks(cursor, user_id=None, campaign_id=None):
    """
    Hold the owner's row and then the chronicle's (always in that order) until the commit, so two
    requests at once can't both pass the unique-name and one-locked-character checks. NO KEY: a
    plain FOR UPDATE would also block every insert that references those rows (chat messages).
    """
    if os.getenv("DATABASE_TYPE", "sqlite").lower() != "postgresql":
        return
    if user_id is not None:
        cursor.execute("SELECT id FROM users WHERE id = %s FOR NO KEY UPDATE", (user_id,))
    if campaign_id is not None:
        cursor.execute("SELECT id FROM campaigns WHERE id = %s FOR NO KEY UPDATE", (campaign_id,))


def _locked_pc_conflict(cursor, user_id, campaign_id, exclude_character_id=None):
    """
    The 409 body when a player without allow_multi_campaign_play already has an active,
    locked character in another chronicle; None when the character may go in. Characters
    with no chronicle yet don't count.
    """
    cursor.execute(
        "SELECT allow_multi_campaign_play FROM users WHERE id = %s",
        (user_id,),
    )
    uallow = cursor.fetchone() or {}
    if bool(uallow.get('allow_multi_campaign_play') or False):
        return None
    cursor.execute(
        """
        SELECT id, campaign_id, sheet_locked, is_active
        FROM characters
        WHERE user_id = %s
        """,
        (user_id,),
    )
    for er in cursor.fetchall():
        if exclude_character_id is not None and int(er['id']) == int(exclude_character_id):
            continue
        if er.get('campaign_id') is None:
            continue
        if not bool(er.get('is_active', True)):
            continue
        if not _sheet_locked_bool(er.get('sheet_locked')):
            continue
        if int(er['campaign_id']) != int(campaign_id):
            return dict(_LOCKED_PC_CONFLICT)
    return None


@bp.route('/', methods=['GET'])
@jwt_required()
def get_characters():
    """Get characters (filtered by user and campaign)"""
    try:
        current_user_id = int(get_jwt_identity())
        campaign_id = request.args.get('campaign_id', type=int)
        
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        # Get current user role
        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        current_user = cursor.fetchone()
        
        if not current_user:
            return jsonify({'error': 'User not found'}), 404
        
        # Build query based on user role and filters
        if current_user['role'] in ['admin', 'helper']:
            # Admins and helpers can see all characters
            if campaign_id:
                cursor.execute("""
                    SELECT ch.*, u.username as owner_name, c.name as campaign_name
                    FROM characters ch
                    JOIN users u ON ch.user_id = u.id
                    LEFT JOIN campaigns c ON ch.campaign_id = c.id
                    WHERE ch.campaign_id = %s
                    ORDER BY ch.created_at DESC
                """, (campaign_id,))
            else:
                cursor.execute("""
                    SELECT ch.*, u.username as owner_name, c.name as campaign_name
                    FROM characters ch
                    JOIN users u ON ch.user_id = u.id
                    LEFT JOIN campaigns c ON ch.campaign_id = c.id
                    ORDER BY ch.created_at DESC
                """)
        else:
            # Players can only see their own characters
            if campaign_id:
                cursor.execute("""
                    SELECT ch.*, u.username as owner_name, c.name as campaign_name
                    FROM characters ch
                    JOIN users u ON ch.user_id = u.id
                    LEFT JOIN campaigns c ON ch.campaign_id = c.id
                    WHERE ch.user_id = %s AND ch.campaign_id = %s
                    ORDER BY ch.created_at DESC
                """, (current_user_id, campaign_id))
            else:
                cursor.execute("""
                    SELECT ch.*, u.username as owner_name, c.name as campaign_name
                    FROM characters ch
                    JOIN users u ON ch.user_id = u.id
                    LEFT JOIN campaigns c ON ch.campaign_id = c.id
                    WHERE ch.user_id = %s
                    ORDER BY ch.created_at DESC
                """, (current_user_id,))
        
        rows = cursor.fetchall()
        fallen = character_death.deaths(cursor, [r['id'] for r in rows])
        characters = []
        for row in rows:
            ch = _character_public_dict(
                row, owner_name=row['owner_name'], campaign_name=row['campaign_name']
            )
            ch['death'] = fallen.get(int(row['id']))
            characters.append(ch)
        
        return jsonify({
            'characters': characters,
            'total': len(characters)
        }), 200
        
    except Exception as e:
        logger.error(f"Error getting characters: {e}")
        return jsonify({'error': 'Failed to retrieve characters'}), 500
    finally:
        if 'db' in locals():
            db.close()

@bp.route('/', methods=['POST'])
@jwt_required()
def create_character():
    """Create new character (WoD lines: system_type must match campaign game_system)."""
    try:
        try:
            current_user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid session'}), 401

        data = request.get_json()

        if not data:
            return jsonify({'error': 'No data provided'}), 400

        if _gender_error(data):
            return jsonify({'error': _gender_error(data)}), 400
        verr = _voice_override_response(data)
        if verr:
            return verr

        if isinstance(data.get('wod_meta'), dict) and data['wod_meta'].get('sheet_kind') == 'ghoul':
            return _create_ghoul(current_user_id, data)

        name = (data.get('name') or '').strip()
        raw_cid = data.get('campaign_id')
        try:
            campaign_id = int(raw_cid)
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid campaign ID'}), 400
        system_type = (data.get('system_type') or '').strip().lower()

        if not all([name, system_type]):
            return jsonify(
                {'error': 'Name, campaign ID, and system type are required'}
            ), 400

        if system_type not in ALLOWED_SYSTEM_TYPES:
            return jsonify({'error': 'Invalid system type'}), 400

        wm = data.get('wod_meta')
        if wm is not None and not isinstance(wm, dict):
            return jsonify({'error': 'wod_meta must be a JSON object'}), 400
        wod_meta = json.dumps(wm if isinstance(wm, dict) else {})

        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        ur = cursor.fetchone()
        if not ur:
            return jsonify({'error': 'User not found'}), 404
        user_role = ur['role']

        if user_role in ('admin', 'helper'):
            cursor.execute(
                f"SELECT * FROM campaigns WHERE id = %s AND {_campaign_is_active_sql('')}",
                (campaign_id,),
            )
        else:
            cursor.execute(
                f"""
                SELECT c.*
                FROM campaigns c
                WHERE c.id = %s AND {_campaign_is_active_sql('c')}
                  AND (
                    c.created_by = %s OR EXISTS (
                      SELECT 1 FROM campaign_players cp
                      WHERE cp.campaign_id = c.id AND cp.user_id = %s
                    )
                  )
                """,
                (campaign_id, current_user_id, current_user_id),
            )

        campaign = cursor.fetchone()
        if not campaign:
            return jsonify({'error': 'Campaign not found or access denied'}), 404

        cgs = (campaign.get('game_system') or '').strip().lower()
        if cgs in ('vampire', 'werewolf', 'mage') and system_type != cgs:
            return jsonify(
                {
                    'error': (
                        f'Character system_type must match this campaign '
                        f'({cgs}).'
                    )
                }
            ), 400

        rules_edition = edition_of(campaign)
        if rules_edition == V5:
            wm_dict = stamp_v5_meta(wm if isinstance(wm, dict) else {})
            problems = sanity_check_v5(
                data.get('attributes'), data.get('skills'), wm_dict
            ) or creation_shape_problems(data.get('attributes'), data.get('skills'), wm_dict)
            if problems:
                return jsonify({
                    'error': 'Invalid V5 sheet: ' + '; '.join(problems[:10]),
                    'problems': problems,
                }), 400
            # A Storyteller (or staff) may create a sheet outside the rules with a reason.
            override = data.get('creation_override')
            override_reason = None
            if override is not None:
                override_reason = _override_reason(override)
                if override_reason is None:
                    return jsonify({
                        'error': f'creation_override needs a reason (1-{CREATION_OVERRIDE_REASON_MAX} characters).',
                        'error_code': 'creation_override_reason',
                    }), 400
                if not is_campaign_storyteller_or_staff(cursor, current_user_id, campaign_id):
                    return jsonify({
                        'error': (
                            "Only this chronicle's Storyteller or staff can approve a sheet "
                            'outside the creation rules.'
                        ),
                        'error_code': 'creation_override_forbidden',
                    }), 403
            not_allowed = creation_problems(campaign.get('creation_settings'), wm_dict)
            if not_allowed and override_reason is None:
                return jsonify({
                    'error': ' '.join(not_allowed),
                    'problems': not_allowed,
                }), 400
            # The creation budget, recomputed from the stored sheet (services/v5_chargen.py).
            found, status = _creation_check(
                data.get('attributes'), data.get('skills'), wm_dict, campaign.get('creation_settings')
            )
            checked = status == 'ok'
            stamp = _utc_stamp()
            if found and override_reason is None:
                return jsonify({
                    'error': (
                        'This sheet breaks the V5 creation rules: '
                        + ', '.join(dict.fromkeys(p['code'] for p in found)) + '.'
                    ),
                    'error_code': 'creation_invalid',
                    'problems': found,
                }), 400
            if override_reason is not None and (found or not_allowed or not checked):
                wm_dict['creation'] = {
                    'validated': False,
                    'at': stamp,
                    'rules': CREATION_RULES_VERSION,
                    'override': {'by': current_user_id, 'reason': override_reason, 'at': stamp},
                    'problems': found,
                }
                if not checked:
                    wm_dict['creation']['reason'] = status
            elif checked:
                wm_dict['creation'] = {'validated': True, 'at': stamp, 'rules': CREATION_RULES_VERSION}
            else:
                wm_dict['creation'] = {
                    'validated': False, 'at': stamp, 'rules': CREATION_RULES_VERSION, 'reason': status,
                }
            # Saved points come from the server's own count of what the sheet leaves unspent
            # (the forge's number only when it is lower), never from the client alone (part D).
            wm_dict['saved'] = clamp_saved(wm_dict, data.get('skills'), campaign.get('creation_settings'))
            wod_meta = json.dumps(wm_dict)

        try:
            portrait_url = image_data_url(data.get('portrait_url'), 'portrait_url', MAX_PORTRAIT_URL_LEN)
        except RequestValidationError as ve:
            return jsonify({'error': ve.public_message}), 400

        # Players' sheets are locked at creation (changes go through downtime); staff may leave one open.
        sheet_locked = bool(data.get('sheet_locked', True)) if user_role in ('admin', 'helper') else True
        is_active = bool(data.get('is_active', True))

        _lock_for_checks(cursor, current_user_id, campaign_id)
        cursor.execute(
            """
            SELECT id FROM characters
            WHERE name = %s AND campaign_id = %s
            """,
            (name, campaign_id),
        )
        if cursor.fetchone():
            return jsonify(
                {'error': 'Character name already exists in this campaign'}
            ), 409

        if sheet_locked and user_role == 'player':
            conflict = _locked_pc_conflict(cursor, current_user_id, campaign_id)
            if conflict:
                cursor.close()
                db.close()
                return jsonify(conflict), 409

        now = datetime.utcnow()
        cursor.execute(
            """
            INSERT INTO characters (
                name, system_type, attributes, skills, background, merits_flaws,
                user_id, campaign_id, portrait_url, is_active, sheet_locked,
                wod_meta, created_at, updated_at, rules_edition
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                name,
                system_type,
                json.dumps(data.get('attributes') or {}),
                json.dumps(data.get('skills') or {}),
                data.get('background') or '',
                json.dumps(data.get('merits_flaws') or {}),
                current_user_id,
                campaign_id,
                portrait_url,
                is_active,
                sheet_locked,
                wod_meta,
                now,
                now,
                rules_edition,
            ),
        )

        result = cursor.fetchone()
        character_id = result['id']
        _set_gender(cursor, character_id, data)
        ensure_campaign_players_active_character_id_column(cursor)
        cursor.execute(
            """
            UPDATE campaign_players SET active_character_id = %s
            WHERE campaign_id = %s AND user_id = %s
              AND active_character_id IS NULL
            """,
            (character_id, campaign_id, current_user_id),
        )
        db.commit()

        logger.info(
            "Character '%s' created by user %s in campaign %s",
            safe_log_value(name),
            safe_log_value(current_user_id),
            safe_log_value(campaign_id),
        )

        return jsonify(
            {
                'message': 'Character created successfully',
                'character_id': character_id,
                'name': name,
                'rules_edition': rules_edition,
            }
        ), 201

    except BadRequest:
        return jsonify({'error': 'The request body is not valid JSON'}), 400
    except _INTEGRITY_ERRORS as e:
        logger.exception("Error creating character (integrity): %s", e)
        return jsonify(
            {
                'error': (
                    'Could not create character. The name may already be taken, '
                    'or the chronicle reference is no longer valid.'
                ),
                'error_code': 'character_create_integrity',
            }
        ), 409
    except Exception as e:
        logger.exception("Error creating character: %s", e)
        return jsonify({'error': 'Failed to create character'}), 500
    finally:
        if 'db' in locals():
            db.close()


def _creation_record(found, status, override_reason, by, rules):
    """wod_meta.creation for a sheet the check passed, or an override let in (see the module note)."""
    stamp = _utc_stamp()
    checked = status == 'ok'
    if override_reason is not None and (found or not checked):
        record = {
            'validated': False,
            'at': stamp,
            'rules': rules,
            'override': {'by': by, 'reason': override_reason, 'at': stamp},
            'problems': found,
        }
        if not checked:
            record['reason'] = status
        return record
    if checked:
        return {'validated': True, 'at': stamp, 'rules': rules}
    return {'validated': False, 'at': stamp, 'rules': rules, 'reason': status}


def _create_ghoul(current_user_id, data):
    """
    POST /api/characters/ for a ghoul's sheet (wod_meta.sheet_kind 'ghoul',
    docs/CHARACTER_SHEET_BLOCKS.md). A ghoul has no chronicle of its own (campaign_id must be null)
    and belongs to its domitor's owner; the domitor (wod_meta.ghoul.domitor.character_id) is a V5
    vampire of the caller's (any for staff; a player's of their chronicle for its Storyteller, with
    creation_override). A player's ghoul is locked like any player's sheet.
    The server copies the domitor's name and clan onto the sheet, checks it with
    validate_ghoul_creation (the domitor's chronicle settings when it has one) and records the
    result as for vampires (rules 'ghoul-v1'); the domitor's Storyteller or staff may override.
    """
    name = (data.get('name') or '').strip()
    system_type = (data.get('system_type') or 'vampire').strip().lower()
    if not name:
        return jsonify({'error': 'Name is required'}), 400
    if system_type != 'vampire':
        return jsonify({
            'error': 'A ghoul is a Vampire: The Masquerade sheet.',
            'error_code': 'ghoul_not_vampire_line',
        }), 400
    if data.get('campaign_id') is not None:
        return jsonify({
            'error': 'A ghoul has no chronicle of its own; it goes where its domitor goes.',
            'error_code': 'ghoul_has_no_chronicle',
        }), 400
    wm = data['wod_meta']
    dom_id = domitor_id(wm)
    if dom_id is None:
        return jsonify({"error": "Choose the ghoul's domitor.", 'error_code': 'ghoul_domitor_missing'}), 400

    db = None
    try:
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        ur = cursor.fetchone()
        if not ur:
            return jsonify({'error': 'User not found'}), 404
        staff = ur['role'] in ('admin', 'helper')
        admin = ur['role'] == 'admin'
        domitor = load_domitor(cursor, dom_id)
        if not domitor:
            return jsonify({'error': 'The domitor was not found.', 'error_code': 'ghoul_domitor_not_found'}), 404
        # the domitor's owner or staff; the Storyteller of the domitor's chronicle only to approve an
        # exception for their player (with creation_override)
        if (
            str(domitor.get('user_id')) != str(current_user_id)
            and not staff
            and not (
                data.get('creation_override') is not None
                and domitor.get('campaign_id') is not None
                and is_campaign_storyteller_or_staff(cursor, current_user_id, domitor['campaign_id'])
            )
        ):
            return jsonify({
                'error': 'A ghoul can only be made for one of your own characters.',
                'error_code': 'ghoul_domitor_not_yours',
            }), 403
        dom_meta = _wod_meta_parse(domitor.get('wod_meta'))
        dom_meta = dom_meta if isinstance(dom_meta, dict) else {}
        if (domitor.get('system_type') or '').strip().lower() != 'vampire' or is_ghoul(dom_meta):
            return jsonify({
                'error': "A ghoul's domitor is a vampire (V5 or Classic) of the Vampire line.",
                'error_code': 'ghoul_domitor_not_vampire',
            }), 400
        owner_id = int(domitor['user_id'])
        # a ghoul follows its domitor's rules: a V5 ghoul (no Blood Pool) or a Classic one (Blood Pool 10)
        classic = edition_of(domitor) != V5

        override = data.get('creation_override')
        override_reason = None
        if override is not None:
            override_reason = _override_reason(override)
            if override_reason is None:
                return jsonify({
                    'error': f'creation_override needs a reason (1-{CREATION_OVERRIDE_REASON_MAX} characters).',
                    'error_code': 'creation_override_reason',
                }), 400
            # as for a sheet without a chronicle: the domitor's Storyteller or staff, an admin when it has none
            if not (
                is_campaign_storyteller_or_staff(cursor, current_user_id, domitor['campaign_id'])
                if domitor.get('campaign_id') is not None else admin
            ):
                return jsonify({
                    'error': (
                        "Only the domitor's Storyteller or staff can approve a ghoul outside the "
                        'creation rules (a site admin when the domitor has no chronicle).'
                    ),
                    'error_code': 'creation_override_forbidden',
                }), 403

        if classic:
            # Classic sheets have no creation check (the Classic forge holds the budgets, as for
            # Classic vampires): the server checks the bounds and records what it did.
            wm_dict = {k: v for k, v in wm.items() if k != 'creation'}
            # an object here: domitor_id(wm) above refused a missing / non-object ghoul block (400)
            ghoul = dict(wm_dict['ghoul'])
            ghoul['domitor'] = {
                'character_id': dom_id,
                'name': domitor.get('name'),
                'clan': dom_meta.get('clan'),
                'generation': domitor_generation(dom_meta),
            }
            wm_dict['ghoul'] = ghoul
            problems = sanity_check_classic_ghoul(data.get('attributes'), data.get('skills'), wm_dict)
            if problems:
                return jsonify({
                    'error': 'Invalid Classic ghoul sheet: ' + '; '.join(problems[:10]),
                    'error_code': 'classic_ghoul_bounds',
                    'problems': problems,
                }), 400
            stamp = _utc_stamp()
            wm_dict['creation'] = {'rules': CLASSIC_GHOUL_RULES_VERSION, 'checked': 'bounds', 'at': stamp}
            if override_reason is not None:
                wm_dict['creation']['override'] = {'by': current_user_id, 'reason': override_reason, 'at': stamp}
        else:
            wm_dict = stamp_v5_meta(wm)
            ghoul = dict(wm_dict['ghoul'])
            # the server's copy of who the domitor is, for the PDF and the AI prompt
            ghoul['domitor'] = {'character_id': dom_id, 'name': domitor.get('name'), 'clan': dom_meta.get('clan')}
            wm_dict['ghoul'] = ghoul
            problems = (
                sanity_check_v5(data.get('attributes'), data.get('skills'), wm_dict)
                or creation_shape_problems(data.get('attributes'), data.get('skills'), wm_dict)
            )
            if problems:
                return jsonify({
                    'error': 'Invalid V5 sheet: ' + '; '.join(problems[:10]),
                    'problems': problems,
                }), 400
            settings = domitor.get('creation_settings') if domitor.get('campaign_id') is not None else None
            found, status = _creation_check(data.get('attributes'), data.get('skills'), wm_dict, settings, domitor)
            if found and override_reason is None:
                return jsonify({
                    'error': (
                        "This ghoul breaks the creation rules: "
                        + ', '.join(dict.fromkeys(p['code'] for p in found)) + '.'
                    ),
                    'error_code': 'creation_invalid',
                    'problems': found,
                }), 400
            wm_dict['creation'] = _creation_record(found, status, override_reason, current_user_id,
                                                   GHOUL_RULES_VERSION)

        try:
            portrait_url = image_data_url(data.get('portrait_url'), 'portrait_url', MAX_PORTRAIT_URL_LEN)
        except RequestValidationError as ve:
            return jsonify({'error': ve.public_message}), 400

        _lock_for_checks(cursor, owner_id)
        cursor.execute(
            "SELECT id FROM characters WHERE name = %s AND user_id = %s AND campaign_id IS NULL",
            (name, owner_id),
        )
        if cursor.fetchone():
            return jsonify({'error': 'A character without a chronicle already has this name.'}), 409

        now = datetime.utcnow()
        cursor.execute(
            """
            INSERT INTO characters (
                name, system_type, attributes, skills, background, merits_flaws,
                user_id, campaign_id, portrait_url, is_active, sheet_locked,
                wod_meta, created_at, updated_at, rules_edition
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                name,
                'vampire',
                json.dumps(data.get('attributes') or {}),
                json.dumps(data.get('skills') or {}),
                data.get('background') or '',
                json.dumps(data.get('merits_flaws') or {}),
                owner_id,
                portrait_url,
                bool(data.get('is_active', True)),
                bool(data.get('sheet_locked', True)) if staff else True,  # a player's ghoul is locked
                json.dumps(wm_dict),
                now,
                now,
                CLASSIC if classic else V5,
            ),
        )
        character_id = cursor.fetchone()['id']
        _set_gender(cursor, character_id, data)
        db.commit()
        logger.info(
            "Ghoul '%s' (domitor %s) created by user %s",
            safe_log_value(name),
            safe_log_value(dom_id),
            safe_log_value(current_user_id),
        )
        return jsonify({
            'message': 'Ghoul created',
            'character_id': character_id,
            'name': name,
            'rules_edition': CLASSIC if classic else V5,
            'sheet_kind': 'ghoul',
            'domitor_id': dom_id,
        }), 201
    except _INTEGRITY_ERRORS as e:
        logger.exception("Error creating ghoul (integrity): %s", e)
        return jsonify({
            'error': 'Could not create the ghoul. The name may already be taken.',
            'error_code': 'character_create_integrity',
        }), 409
    except Exception as e:
        logger.exception("Error creating ghoul: %s", e)
        return jsonify({'error': 'Failed to create character'}), 500
    finally:
        if db is not None:
            db.close()


@bp.route('/downtime-requests/mine', methods=['GET'])
@jwt_required()
def list_my_downtime_requests():
    """Pending and past downtime requests for the logged-in player."""
    try:
        current_user_id = int(get_jwt_identity())
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute(
            """
            SELECT d.id, d.character_id, d.campaign_id, d.request_text, d.status,
                   d.admin_reason, d.resolved_at, d.created_at,
                   ch.name AS character_name, c.name AS campaign_name
            FROM character_downtime_requests d
            JOIN characters ch ON ch.id = d.character_id
            JOIN campaigns c ON c.id = d.campaign_id
            WHERE d.user_id = %s
            ORDER BY d.created_at DESC
            LIMIT 200
            """,
            (current_user_id,),
        )
        rows = cursor.fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    'id': r['id'],
                    'character_id': r['character_id'],
                    'character_name': r['character_name'],
                    'campaign_id': r['campaign_id'],
                    'campaign_name': r['campaign_name'],
                    'request_text': r['request_text'],
                    'status': r['status'],
                    'admin_reason': r.get('admin_reason'),
                    'resolved_at': r.get('resolved_at'),
                    'created_at': r['created_at'],
                }
            )
        return jsonify({'requests': out, 'total': len(out)}), 200
    except Exception as e:
        logger.error(f"list_my_downtime_requests: {e}")
        return jsonify({'error': 'Failed to list requests'}), 500
    finally:
        if 'db' in locals():
            db.close()


@bp.route('/<int:character_id>/downtime-requests', methods=['POST'])
@jwt_required()
def create_character_downtime_request(character_id):
    """Submit a downtime / sheet-change request for Storyteller review."""
    try:
        current_user_id = int(get_jwt_identity())
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        text = (data.get('request_text') or '').strip()
        if not text:
            return jsonify({'error': 'request_text is required'}), 400
        if len(text) > 20000:
            return jsonify({'error': 'request_text is too long'}), 400

        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute(
            """
            SELECT id, user_id, campaign_id FROM characters WHERE id = %s
            """,
            (character_id,),
        )
        ch = cursor.fetchone()
        if not ch:
            return jsonify({'error': 'Character not found'}), 404
        if str(ch['user_id']) != str(current_user_id):
            return jsonify({'error': 'Access denied'}), 403
        if ch['campaign_id'] is None:
            # Downtime goes to a chronicle's Storyteller; bring the character in first.
            return jsonify({
                'error': 'Bring this character into a chronicle first.',
                'error_code': 'character_has_no_chronicle',
            }), 400

        cursor.execute(
            """
            INSERT INTO character_downtime_requests (
                character_id, user_id, campaign_id, request_text, status, created_at
            )
            VALUES (%s, %s, %s, %s, 'pending', %s)
            RETURNING id
            """,
            (
                character_id,
                current_user_id,
                ch['campaign_id'],
                text,
                datetime.utcnow(),
            ),
        )
        rid = cursor.fetchone()['id']
        db.commit()
        return jsonify(
            {'message': 'Request submitted', 'id': rid}
        ), 201
    except BadRequest:
        return jsonify({'error': 'The request body is not valid JSON'}), 400
    except Exception as e:
        logger.error(f"create_character_downtime_request: {e}")
        return jsonify({'error': 'Failed to submit request'}), 500
    finally:
        if 'db' in locals():
            db.close()


@bp.route('/<int:character_id>', methods=['GET'])
@jwt_required()
def get_character(character_id):
    """Get specific character details"""
    try:
        current_user_id = int(get_jwt_identity())
        
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        # Get current user role
        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        current_user = cursor.fetchone()
        
        if not current_user:
            return jsonify({'error': 'User not found'}), 404
        
        # Get character
        cursor.execute("""
            SELECT ch.*, u.username as owner_name, c.name as campaign_name
            FROM characters ch
            JOIN users u ON ch.user_id = u.id
            LEFT JOIN campaigns c ON ch.campaign_id = c.id
            WHERE ch.id = %s
        """, (character_id,))
        
        character = cursor.fetchone()
        
        if not character:
            return jsonify({'error': 'Character not found'}), 404
        
        # owner, the chronicle's Storyteller, admins/helpers (same rule as the PDF)
        if not can_view_character_sheet(cursor, current_user_id, character):
            return jsonify({'error': 'Access denied'}), 403
        
        ch = _character_public_dict(
            character,
            owner_name=character['owner_name'],
            campaign_name=character['campaign_name'],
        )
        _add_ghoul_links(cursor, character, ch)
        # fallen by an admin kill: the death text, for whoever may read the sheet
        ch['death'] = character_death.death_of(cursor, character_id)
        return jsonify({'character': ch}), 200
        
    except Exception as e:
        logger.error(f"Error getting character {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to retrieve character'}), 500
    finally:
        if 'db' in locals():
            db.close()

def _add_ghoul_links(cursor, row, ch):
    """A ghoul's sheet gets `domitor` ({id, name, clan, generation, campaign_id, campaign_name,
    exists}); a vampire's (V5 or Classic) gets `retainers` (its ghouls: [{id, name, portrait_url,
    template, kind, retainer_dots, rules_edition, is_active}]). A failed lookup leaves them out
    rather than failing the sheet."""
    try:
        if ch.get('sheet_kind') == 'ghoul':
            ch['domitor'] = domitor_summary(cursor, row)
        elif (row.get('system_type') or '').strip().lower() == 'vampire':
            ch['retainers'] = retainer_summaries(cursor, row.get('user_id'), row.get('id'))
    except Exception as e:  # noqa: BLE001 - the sheet still loads
        logger.warning(f"Ghoul links of character {safe_log_value(row.get('id'))}: {safe_log_value(e)}")


def _requester_ui_language(cursor, user_id):
    """users.ui_language of the requester ('en' / 'el'); 'en' when unset or unreadable."""
    try:
        cursor.execute("SELECT ui_language FROM users WHERE id = %s", (user_id,))
        row = cursor.fetchone()
        return normalize_language(row['ui_language'] if row else None) or 'en'
    except Exception:  # noqa: BLE001 - a language hint never blocks the download
        return 'en'


@bp.route('/<int:character_id>/sheet.pdf', methods=['GET'])
@jwt_required()
def character_sheet_pdf(character_id):
    """Fillable PDF of the sheet (?paper=a4|letter): the owner, the chronicle's Storyteller, staff.

    ?flat=1 is the print version: the same sheet with every value drawn as page text and no form
    fields, so it looks the same in every viewer.

    Anyone else gets 404, so the endpoint doesn't tell which character ids exist.
    """
    try:
        current_user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid session'}), 401
    paper = (request.args.get('paper') or 'a4').strip().lower()
    if paper not in ('a4', 'letter'):
        paper = 'a4'
    flat = (request.args.get('flat') or '').strip().lower() in ('1', 'true', 'yes')
    db = None
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            SELECT ch.*, u.username AS owner_name, c.name AS campaign_name
            FROM characters ch
            JOIN users u ON ch.user_id = u.id
            LEFT JOIN campaigns c ON ch.campaign_id = c.id
            WHERE ch.id = %s
        """, (character_id,))
        row = cursor.fetchone()
        if not can_view_character_sheet(cursor, current_user_id, row):
            return jsonify({'error': 'Character not found'}), 404
        ch = _character_public_dict(row, owner_name=row['owner_name'], campaign_name=row['campaign_name'])
        _add_ghoul_links(cursor, row, ch)
        lang = _requester_ui_language(cursor, current_user_id) if ch['rules_edition'] == V5 else 'en'
    except Exception as e:
        logger.error(f"Error loading character {safe_log_value(character_id)} for PDF: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to retrieve character'}), 500
    finally:
        if db is not None:
            db.close()

    from services.character_sheet_pdf import build_sheet_pdf, safe_filename

    catalog = None
    if ch['rules_edition'] == V5:  # Reference page(s): catalog descriptions of what's on the sheet
        try:
            from services.v5_catalog import load_catalog

            catalog = load_catalog()
        except Exception as e:  # noqa: BLE001 - the sheet still prints, without the Reference page
            logger.warning(f"V5 catalog unreadable, sheet PDF without Reference page: {safe_log_value(e)}")

    # a ghoul's chronicle is its domitor's
    chronicle = ch.get('campaign_name') or ((ch.get('domitor') or {}).get('campaign_name')) or ''
    try:
        pdf = build_sheet_pdf(ch, paper=paper, chronicle_name=chronicle,
                              player_name=ch.get('owner_name') or '', catalog=catalog, lang=lang, flat=flat)
    except Exception as e:
        logger.exception(f"Error building sheet PDF for character {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to build the PDF'}), 500
    name = safe_filename(ch.get('name'))
    if flat:
        name += ' (print)'
    ascii_name = name.encode('ascii', 'ignore').decode().strip() or 'character'
    resp = Response(pdf, mimetype='application/pdf')
    resp.headers['Content-Disposition'] = (
        f'attachment; filename="{ascii_name}.pdf"; filename*=UTF-8\'\'{quote(name + ".pdf")}'
    )
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


@bp.route('/<int:character_id>', methods=['PUT'])
@jwt_required()
def update_character(character_id):
    """Update character (owner, admin, or helper only)"""
    try:
        current_user_id = int(get_jwt_identity())
        data = request.get_json()
        
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        # Get current user role
        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        current_user = cursor.fetchone()
        
        if not current_user:
            return jsonify({'error': 'User not found'}), 404
        
        # Get character
        cursor.execute("SELECT * FROM characters WHERE id = %s", (character_id,))
        character = cursor.fetchone()
        
        if not character:
            return jsonify({'error': 'Character not found'}), 404
        
        # Check permissions
        if current_user['role'] not in ['admin', 'helper'] and int(character['user_id']) != int(current_user_id):
            return jsonify({'error': 'Access denied'}), 403

        player_locked = current_user['role'] not in (
            'admin',
            'helper',
        ) and _sheet_locked_bool(character.get('sheet_locked'))
        if _gender_error(data):
            return jsonify({'error': _gender_error(data)}), 400
        verr = _voice_override_response(data)
        if verr:
            return verr

        if player_locked:
            # portrait and voice gender are not rules: a locked sheet may still change them
            data = {k: v for k, v in data.items() if k in ('portrait_url', 'gender', 'voice_override')}
            if not data:
                return jsonify(
                    {
                        'error': (
                            'Sheet is locked. You may only update portrait_url, '
                            'or submit a downtime request from Player Profile.'
                        )
                    }
                ), 403

        # Update fields
        updates = []
        params = []

        if 'name' in data and data['name'] != character['name']:
            # Check if name is already taken in this campaign
            _lock_for_checks(cursor, campaign_id=character['campaign_id'])
            cursor.execute("""
                SELECT id FROM characters 
                WHERE name = %s AND campaign_id = %s AND id != %s
            """, (data['name'], character['campaign_id'], character_id))
            
            if cursor.fetchone():
                return jsonify({'error': 'Character name already exists in this campaign'}), 409
            
            updates.append("name = %s")
            params.append(data['name'])
        
        if 'attributes' in data:
            updates.append("attributes = %s")
            params.append(json.dumps(data['attributes']))
        
        if 'skills' in data:
            updates.append("skills = %s")
            params.append(json.dumps(data['skills']))
        
        if 'background' in data:
            updates.append("background = %s")
            params.append(data['background'])
        
        if 'merits_flaws' in data:
            updates.append("merits_flaws = %s")
            params.append(json.dumps(data['merits_flaws']))

        if 'gender' in data:
            updates.append("gender = %s")
            params.append(data['gender'] or None)

        if 'voice_override' in data:
            updates.append("voice_override = %s")
            params.append(data['voice_override'] or None)

        if 'portrait_url' in data:
            try:
                pu = image_data_url(data['portrait_url'], 'portrait_url', MAX_PORTRAIT_URL_LEN)
            except RequestValidationError as ve:
                return jsonify({'error': ve.public_message}), 400
            updates.append("portrait_url = %s")
            params.append(pu)

        if current_user['role'] in ('admin', 'helper'):
            if 'sheet_locked' in data:
                updates.append("sheet_locked = %s")
                params.append(bool(data['sheet_locked']))
            if 'wod_meta' in data:
                wm = data['wod_meta']
                if wm is not None and not isinstance(wm, dict):
                    return jsonify({'error': 'wod_meta must be an object'}), 400
                updates.append("wod_meta = %s")
                params.append(json.dumps(wm if isinstance(wm, dict) else {}))
            if 'is_active' in data:
                # a fallen character comes back only through the admin revive (it logs the row), for every role
                if data['is_active'] and character_death.death_of(cursor, character_id):
                    return jsonify({'error': 'This character has fallen', 'error_code': 'character_fallen'}), 409
                updates.append("is_active = %s")
                params.append(bool(data['is_active']))

        stored_meta = _wod_meta_parse(character.get('wod_meta'))
        if edition_of(character) != V5 and is_ghoul(stored_meta) and any(
            k in data for k in ('attributes', 'skills', 'wod_meta')
        ):
            # a Classic ghoul keeps its bounds (services/classic_ghoul.py) and its creation record
            new_meta = None
            if 'wod_meta' in data and current_user['role'] in ('admin', 'helper'):
                new_meta = dict(data['wod_meta'] or {})
                new_meta.pop('creation', None)
                if isinstance(stored_meta, dict) and stored_meta.get('creation') is not None:
                    new_meta['creation'] = stored_meta['creation']
                params[updates.index("wod_meta = %s")] = json.dumps(new_meta)
            problems = sanity_check_classic_ghoul(
                data.get('attributes') if 'attributes' in data else None,
                data.get('skills') if 'skills' in data else None,
                new_meta,
            )
            if problems:
                return jsonify({
                    'error': 'Invalid Classic ghoul sheet: ' + '; '.join(problems[:10]),
                    'error_code': 'classic_ghoul_bounds',
                    'problems': problems,
                }), 400
        elif edition_of(character) == V5 and any(
            k in data for k in ('attributes', 'skills', 'wod_meta')
        ):
            new_meta = None
            if 'wod_meta' in data and current_user['role'] in ('admin', 'helper'):
                new_meta = stamp_v5_meta(data['wod_meta'] or {})
                # wod_meta.creation is the server's record (create / creation-override): keep it.
                new_meta.pop('creation', None)
                stored = _wod_meta_parse(character.get('wod_meta'))
                stored_creation = stored.get('creation') if isinstance(stored, dict) else None
                if stored_creation is not None:
                    new_meta['creation'] = stored_creation
                # replace the already-queued wod_meta value with the stamped one
                idx = updates.index("wod_meta = %s")
                params[idx] = json.dumps(new_meta)
            problems = sanity_check_v5(
                data.get('attributes') if 'attributes' in data else None,
                data.get('skills') if 'skills' in data else None,
                new_meta,
            )
            if problems:
                return jsonify({
                    'error': 'Invalid V5 sheet: ' + '; '.join(problems[:10]),
                    'problems': problems,
                }), 400

        # Apply updates if any
        if updates:
            params.append(datetime.utcnow())  # updated_at
            params.append(character_id)
            
            query = f"UPDATE characters SET {', '.join(updates)}, updated_at = %s WHERE id = %s"
            cursor.execute(query, params)
            
            db.commit()
            
            logger.info(f"Character {safe_log_value(character_id)} updated by user {safe_log_value(current_user_id)}")
        
        # Return updated character
        return get_character(character_id)
        
    except BadRequest:
        return jsonify({'error': 'The request body is not valid JSON'}), 400
    except Exception as e:
        logger.error(f"Error updating character {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to update character'}), 500
    finally:
        if 'db' in locals():
            db.close()

@bp.route('/<int:character_id>', methods=['DELETE'])
@jwt_required()
def delete_character(character_id):
    """Delete character (owner, admin, or helper only)"""
    try:
        current_user_id = int(get_jwt_identity())
        
        db = get_db()
        cursor = db.cursor()
        
        # Get current user role
        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        current_user = cursor.fetchone()
        
        if not current_user:
            return jsonify({'error': 'User not found'}), 404
        
        # Get character (locked, so a kill in progress is seen below)
        lock = " FOR UPDATE" if os.getenv("DATABASE_TYPE", "sqlite").lower() == "postgresql" else ""
        cursor.execute(f"SELECT * FROM characters WHERE id = %s{lock}", (character_id,))
        character = cursor.fetchone()
        
        if not character:
            return jsonify({'error': 'Character not found'}), 404
        
        # Check permissions
        staff = current_user['role'] in ('admin', 'helper')
        if not staff and int(character['user_id']) != int(current_user_id):
            return jsonify({'error': 'Access denied'}), 403
        # The kill record goes with the character, and only an admin revive undoes a death.
        if not staff and character_death.death_of(cursor, character_id):
            return jsonify({'error': 'This character has fallen', 'error_code': 'character_fallen'}), 409
        
        cursor.execute(
            "UPDATE users SET active_character_id = NULL WHERE active_character_id = %s",
            (character_id,),
        )
        cursor.execute("DELETE FROM characters WHERE id = %s", (character_id,))
        db.commit()
        
        logger.info(f"Character {safe_log_value(character_id)} ({safe_log_value(character['name'])}) "
                    f"deleted by user {safe_log_value(current_user_id)}")
        
        return jsonify({'message': 'Character deleted successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error deleting character {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to delete character'}), 500
    finally:
        if 'db' in locals():
            db.close()


@bp.route('/<int:character_id>/assign', methods=['POST'])
@jwt_required()
def assign_character_to_chronicle(character_id):
    """
    Bring a character that has no chronicle yet into one: {campaign_id}. The owner (or
    an admin/helper) may do it when the owner is a member of that chronicle and the
    character fits it (game line, rules edition, one locked character rule, unique name).
    Moving a character out of a chronicle is not supported.
    """
    try:
        current_user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid session'}), 401
    data = request.get_json(silent=True) or {}
    try:
        campaign_id = int(data.get('campaign_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid campaign ID'}), 400

    try:
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        actor = cursor.fetchone()
        if not actor:
            return jsonify({'error': 'User not found'}), 404

        cursor.execute("SELECT * FROM characters WHERE id = %s", (character_id,))
        character = cursor.fetchone()
        if not character:
            return jsonify({'error': 'Character not found'}), 404
        owner_id = int(character['user_id'])
        if actor['role'] not in ('admin', 'helper') and owner_id != current_user_id:
            return jsonify({'error': 'Access denied'}), 403
        if is_ghoul(character.get('wod_meta')):
            return jsonify({
                'error': 'A ghoul has no chronicle of its own; it goes where its domitor goes.',
                'error_code': 'ghoul_follows_domitor',
            }), 400
        if character.get('campaign_id') is not None:
            return jsonify({
                'error': 'This character already belongs to a chronicle.',
                'error_code': 'character_already_in_chronicle',
            }), 400

        # Same membership rule as creating a character in a chronicle, for the owner.
        cursor.execute(
            f"""
            SELECT c.*
            FROM campaigns c
            WHERE c.id = %s AND {_campaign_is_active_sql('c')}
              AND (
                c.created_by = %s OR EXISTS (
                  SELECT 1 FROM campaign_players cp
                  WHERE cp.campaign_id = c.id AND cp.user_id = %s
                )
              )
            """,
            (campaign_id, owner_id, owner_id),
        )
        campaign = cursor.fetchone()
        if not campaign:
            return jsonify({'error': 'Campaign not found or access denied'}), 404

        cgs = (campaign.get('game_system') or '').strip().lower()
        if cgs in ('vampire', 'werewolf', 'mage') and (character.get('system_type') or '').lower() != cgs:
            return jsonify({
                'error': f'Character system_type must match this campaign ({cgs}).',
                'error_code': 'game_line_mismatch',
            }), 400
        if edition_of(campaign) != edition_of(character):
            return jsonify({
                'error': 'This character uses different rules than that chronicle.',
                'error_code': 'rules_edition_mismatch',
            }), 400
        # The chronicle's creation rules apply to a sheet brought in too. Staff and the
        # chronicle's own Storyteller may bring in a sheet that breaks them (their call).
        if (
            edition_of(campaign) == V5
            and actor['role'] not in ('admin', 'helper')
            and str(campaign.get('created_by')) != str(current_user_id)
        ):
            not_allowed = creation_problems(
                campaign.get('creation_settings'), _wod_meta_parse(character.get('wod_meta'))
            )
            if not_allowed:
                return jsonify({
                    'error': ' '.join(not_allowed),
                    'error_code': 'creation_rules',
                    'problems': not_allowed,
                }), 400

        _lock_for_checks(cursor, owner_id, campaign_id)
        cursor.execute(
            "SELECT id FROM characters WHERE name = %s AND campaign_id = %s",
            (character['name'], campaign_id),
        )
        if cursor.fetchone():
            return jsonify({'error': 'Character name already exists in this campaign'}), 409

        cursor.execute("SELECT role FROM users WHERE id = %s", (owner_id,))
        owner = cursor.fetchone() or {}
        if owner.get('role') == 'player' and _sheet_locked_bool(character.get('sheet_locked')):
            conflict = _locked_pc_conflict(cursor, owner_id, campaign_id, character_id)
            if conflict:
                return jsonify(conflict), 409

        cursor.execute(
            """
            UPDATE characters SET campaign_id = %s, updated_at = %s
            WHERE id = %s AND campaign_id IS NULL
            """,
            (campaign_id, datetime.utcnow(), character_id),
        )
        if cursor.rowcount != 1:
            db.rollback()
            return jsonify({
                'error': 'This character already belongs to a chronicle.',
                'error_code': 'character_already_in_chronicle',
            }), 400
        ensure_campaign_players_active_character_id_column(cursor)
        cursor.execute(
            """
            UPDATE campaign_players SET active_character_id = %s
            WHERE campaign_id = %s AND user_id = %s
              AND active_character_id IS NULL
              AND EXISTS (
                SELECT 1 FROM characters
                WHERE id = %s AND is_active IS TRUE AND COALESCE(play_suspended, FALSE) IS FALSE
              )
            """,
            (character_id, campaign_id, owner_id, character_id),
        )
        db.commit()
        logger.info(
            "Character %s brought into campaign %s by user %s",
            safe_log_value(character_id),
            safe_log_value(campaign_id),
            safe_log_value(current_user_id),
        )
        return jsonify({
            'message': 'Character brought into the chronicle',
            'character_id': character_id,
            'campaign_id': campaign_id,
            'campaign_name': campaign.get('name'),
            'rules_edition': edition_of(character),
        }), 200
    except _INTEGRITY_ERRORS as e:
        logger.error(f"Error assigning character {safe_log_value(character_id)} (integrity): {safe_log_value(e)}")
        return jsonify({'error': 'Could not bring the character into that chronicle'}), 409
    except Exception as e:
        logger.error(f"Error assigning character {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to bring the character into the chronicle'}), 500
    finally:
        if 'db' in locals():
            db.close()


@bp.route('/<int:character_id>/creation-override', methods=['POST'])
@jwt_required()
def creation_override(character_id):
    """
    Approve an existing V5 sheet outside the creation rules (an imported sheet, a house rule):
    {reason}. The Storyteller of the character's chronicle or staff may do it; a site admin
    when the character has no chronicle; for a ghoul, staff or the Storyteller of its domitor's
    chronicle (an admin when the domitor has none); the ghoul check reruns with the domitor's row. Stores wod_meta.creation = {validated: false,
    override: {by, reason, at}, problems} with what the creation check finds now.
    """
    try:
        current_user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid session'}), 401
    reason = _override_reason(request.get_json(silent=True) or {})
    if reason is None:
        return jsonify({
            'error': f'A reason is required (1-{CREATION_OVERRIDE_REASON_MAX} characters).',
            'error_code': 'creation_override_reason',
        }), 400
    db = None
    try:
        db = get_db()
        cursor = db.cursor()
        _ensure_character_schema(cursor)
        db.commit()

        cursor.execute("SELECT role FROM users WHERE id = %s", (current_user_id,))
        actor = cursor.fetchone()
        if not actor:
            return jsonify({'error': 'User not found'}), 404
        cursor.execute("SELECT * FROM characters WHERE id = %s FOR UPDATE", (character_id,))
        character = cursor.fetchone()
        if not character:
            db.rollback()
            return jsonify({'error': 'Character not found'}), 404
        campaign_id = character.get('campaign_id')
        meta = _wod_meta_parse(character.get('wod_meta'))
        meta = meta if isinstance(meta, dict) else {}
        ghoul = is_ghoul(meta)
        domitor = load_domitor(cursor, domitor_id(meta)) if ghoul else None
        if domitor is not None and str(domitor.get('user_id')) != str(character.get('user_id')):
            domitor = None  # not this owner's character any more: checked without it
        if ghoul and campaign_id is None and (domitor or {}).get('campaign_id') is not None:
            # the Storyteller of the domitor's chronicle, or staff
            allowed = is_campaign_storyteller_or_staff(cursor, current_user_id, domitor['campaign_id'])
        elif campaign_id is None:
            allowed = actor.get('role') == 'admin'
        else:
            allowed = is_campaign_storyteller_or_staff(cursor, current_user_id, campaign_id)
        if not allowed:
            db.rollback()
            return jsonify({
                'error': (
                    "Only the character's Storyteller or staff can approve it "
                    '(a site admin when it has no chronicle).'
                ),
                'error_code': 'creation_override_forbidden',
            }), 403
        if edition_of(character) != V5:
            db.rollback()
            return jsonify({
                'error': 'Only V5 sheets have creation rules to override.',
                'error_code': 'not_v5',
            }), 400

        settings = None
        if campaign_id is not None:
            cursor.execute("SELECT creation_settings FROM campaigns WHERE id = %s", (campaign_id,))
            settings = (cursor.fetchone() or {}).get('creation_settings')
        elif domitor is not None and domitor.get('campaign_id') is not None:
            settings = domitor.get('creation_settings')

        def _json(col):
            try:
                v = json.loads(character.get(col) or '{}')
            except (TypeError, ValueError):
                return {}
            return v if isinstance(v, dict) else {}

        found, status = _creation_check(_json('attributes'), _json('skills'), meta, settings, domitor)
        stamp = _utc_stamp()
        meta['creation'] = {
            'validated': False,
            'at': stamp,
            'rules': GHOUL_RULES_VERSION if ghoul else CREATION_RULES_VERSION,
            'override': {'by': current_user_id, 'reason': reason, 'at': stamp},
            'problems': found,
        }
        if status != 'ok':
            meta['creation']['reason'] = status
        cursor.execute(
            "UPDATE characters SET wod_meta = %s, updated_at = %s WHERE id = %s",
            (json.dumps(meta), datetime.utcnow(), character_id),
        )
        db.commit()
        logger.info(
            "Creation override on character %s by user %s",
            safe_log_value(character_id),
            safe_log_value(current_user_id),
        )
        return jsonify({
            'message': 'Creation override recorded',
            'character_id': character_id,
            'creation': meta['creation'],
        }), 200
    except Exception as e:
        logger.error(f"Error recording a creation override on {safe_log_value(character_id)}: {safe_log_value(e)}")
        return jsonify({'error': 'Failed to record the creation override'}), 500
    finally:
        if db is not None:
            db.close()
