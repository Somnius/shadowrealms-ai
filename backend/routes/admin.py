#!/usr/bin/env python3
"""
ShadowRealms AI - Admin User Management Routes
Administrative controls for user moderation, bans, and character management
"""

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta
from services.rules_edition import edition_of

from database import (
    get_db,
    ensure_character_downtime_requests_table,
    ensure_characters_is_active_column,
    ensure_characters_is_npc_column,
    ensure_characters_play_suspension_columns,
    ensure_characters_wod_sheet_columns,
    ensure_character_portrait_url_column,
    ensure_users_allow_multi_campaign_play_column,
    ensure_users_self_switch_playing_character_column,
    ensure_users_restrict_self_join_new_chronicles_column,
    ensure_campaigns_listing_columns,
    ensure_campaigns_staff_pause_columns,
)
from services import character_death
from services.moderation_audit import log_moderation_action, log_moderation_action_cursor, moderation_entry_kind
from services.auth_security import check_password_policy, hash_password
from services.account_bans import LIFT_BAN_SQL, temporary_ban_over
from services.account_identity import (
    ARCHIVE_EMAIL,
    ARCHIVE_USERNAME,
    AccountFieldError,
    clean_email,
    clean_username,
    is_archive_account,
    taken_by_another,
)
from routes.auth import _invites_locked, load_invites, save_invites
from services.play_suspension import ALLOWED_REASON_CODES
from services.playing_character import keep_playing_character, restore_playing_character
from services.request_validation import RequestValidationError
from services.auth_events_query import (
    build_auth_events_sql,
    parse_auth_events_query,
    parse_ip,
    public_auth_event,
)
from services.log_safety import safe_log_value

logger = logging.getLogger(__name__)

bp = Blueprint('admin', __name__, url_prefix='/api/admin')


def _sql_ph() -> str:
    return "%s" if os.getenv("DATABASE_TYPE", "sqlite").lower() == "postgresql" else "?"

def require_admin():
    """Decorator to ensure user is admin"""
    def decorator(f):
        @jwt_required()
        def wrapper(*args, **kwargs):
            user_id = int(get_jwt_identity())
            db = get_db()
            cursor = db.cursor()
            cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            cursor.close()
            db.close()
            
            if not user or user['role'] != 'admin':
                return jsonify({'error': 'Admin access required'}), 403
            
            return f(*args, **kwargs)
        wrapper.__name__ = f.__name__
        return wrapper
    return decorator

@bp.route('/users', methods=['GET'])
@require_admin()
def get_all_users():
    """Get all users with their status"""
    try:
        db = get_db()
        cursor = db.cursor()
        
        ensure_users_allow_multi_campaign_play_column(cursor)
        ensure_users_self_switch_playing_character_column(cursor)
        # A temporary ban that has run out is lifted here as well as at login, so the list
        # never shows "Active" for an account that is still switched off.
        cursor.execute(
            LIFT_BAN_SQL + " WHERE ban_type = 'temporary' AND ban_until <= %s AND is_active = FALSE"
            " AND NOT (username = %s AND LOWER(email) = %s)",  # the archive account stays off
            (datetime.now(), ARCHIVE_USERNAME, ARCHIVE_EMAIL),
        )
        db.commit()
        cursor.execute("""
            SELECT id, username, email, role, is_active, created_at, last_login,
                   ban_type, ban_until, ban_reason, banned_by, banned_at,
                   allow_multi_campaign_play, self_switch_playing_character
            FROM users
            ORDER BY created_at DESC
        """)
        
        users = []
        for row in cursor.fetchall():
            user_data = {
                'id': row['id'],
                'username': row['username'],
                'email': row['email'],
                'role': row['role'],
                'is_active': bool(row['is_active']),
                'created_at': row['created_at'],
                'last_login': row['last_login'],
                'ban_type': row['ban_type'],
                'ban_until': row['ban_until'],
                'ban_reason': row['ban_reason'],
                'banned_by': row['banned_by'],
                'banned_at': row['banned_at'],
                'allow_multi_campaign_play': bool(
                    row.get('allow_multi_campaign_play') or False
                ),
                'self_switch_playing_character': bool(
                    row.get('self_switch_playing_character') or False
                ),
            }
            
            # Check if temp ban has expired
            if user_data['ban_type'] == 'temporary' and user_data['ban_until']:
                # PostgreSQL returns datetime objects, SQLite returns strings
                ban_until = user_data['ban_until']
                if isinstance(ban_until, str):
                    ban_until = datetime.fromisoformat(ban_until)
                
                if temporary_ban_over('temporary', ban_until):
                    user_data['ban_type'] = None
                    user_data['is_banned'] = False
                else:
                    user_data['is_banned'] = True
                    user_data['ban_time_remaining'] = str(ban_until - datetime.now())
            elif user_data['ban_type'] == 'permanent':
                user_data['is_banned'] = True
            else:
                user_data['is_banned'] = False
            
            users.append(user_data)
        
        cursor.close()
        db.close()
        
        return jsonify(users), 200
        
    except Exception as e:
        logger.error(f"Error getting users: {e}")
        return jsonify({'error': 'Failed to get users'}), 500

@bp.route('/users/<int:user_id>', methods=['PUT'])
@require_admin()
def update_user(user_id):
    """Update user profile (username, email)"""
    try:
        admin_id = int(get_jwt_identity())
        data = request.get_json()
        
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        
        db = get_db()
        cursor = db.cursor()
        
        cursor.execute("SELECT username, email FROM users WHERE id = %s", (user_id,))
        target = cursor.fetchone()
        if not target:
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404
        if is_archive_account(target['username'], target['email']):
            cursor.close()
            db.close()
            return jsonify({'error': 'Cannot edit the system archive account'}), 400

        updates = []
        params = []
        
        # Registration's rules; a value that is not changing is left alone.
        try:
            if 'username' in data and data['username'] != target['username']:
                username = clean_username(data['username'])
                if taken_by_another(cursor, 'username', username, user_id):
                    cursor.close()
                    db.close()
                    return jsonify({'error': 'Username already taken', 'code': 'USERNAME_TAKEN'}), 409
                updates.append("username = %s")
                params.append(username)

            if 'email' in data and data['email'] != target['email']:
                email = clean_email(data['email'])
                if taken_by_another(cursor, 'email', email, user_id):
                    cursor.close()
                    db.close()
                    return jsonify({'error': 'Email already taken', 'code': 'EMAIL_TAKEN'}), 409
                updates.append("email = %s")
                params.append(email)
        except AccountFieldError as ve:
            cursor.close()
            db.close()
            return jsonify({'error': ve.public_message, 'code': ve.code}), 400
        
        if 'role' in data and data['role'] in ['admin', 'player']:
            updates.append("role = %s")
            params.append(data['role'])

        if 'allow_multi_campaign_play' in data:
            ensure_users_allow_multi_campaign_play_column(cursor)
            db.commit()
            updates.append("allow_multi_campaign_play = %s")
            params.append(bool(data['allow_multi_campaign_play']))

        if 'self_switch_playing_character' in data:
            ensure_users_self_switch_playing_character_column(cursor)
            db.commit()
            updates.append("self_switch_playing_character = %s")
            params.append(bool(data['self_switch_playing_character']))

        if 'restrict_self_join_new_chronicles' in data:
            ensure_users_restrict_self_join_new_chronicles_column(cursor)
            db.commit()
            updates.append("restrict_self_join_new_chronicles = %s")
            params.append(bool(data['restrict_self_join_new_chronicles']))
        
        if not updates:
            cursor.close()
            db.close()
            if 'username' in data or 'email' in data:
                # only unchanged name/email were sent
                return jsonify({'message': 'User updated successfully'}), 200
            return jsonify({'error': 'No valid fields to update'}), 400
        
        params.append(user_id)
        query = f"UPDATE users SET {', '.join(updates)} WHERE id = %s"
        
        cursor.execute(query, params)
        db.commit()
        
        # Log the action
        log_moderation_action(user_id, admin_id, 'edit_profile', {
            'updated_fields': list(data.keys())
        })
        
        cursor.close()
        db.close()
        
        return jsonify({'message': 'User updated successfully'}), 200
        
    except Exception as e:
        # The database error text can quote the whole row, password hash included.
        logger.error(f"Error updating user: {type(e).__name__}")
        return jsonify({'error': 'Failed to update user'}), 500

@bp.route('/users/<int:user_id>/reset-password', methods=['POST'])
@require_admin()
def reset_user_password(user_id):
    """Reset user password to admin-chosen password"""
    try:
        admin_id = int(get_jwt_identity())
        data = request.get_json()
        
        new_password = (data or {}).get('new_password')
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT username, email FROM users WHERE id = %s", (user_id,))
        target = cursor.fetchone()
        if not target:
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404
        problem = check_password_policy(new_password, target['username'], target['email'])
        if problem:
            cursor.close()
            db.close()
            return jsonify({'error': problem[1], 'code': problem[0]}), 400

        # The users_bump_token_version trigger ends all of the user's sessions.
        cursor.execute("UPDATE users SET password_hash = %s WHERE id = %s",
                       (hash_password(new_password), user_id))
        db.commit()
        
        # Log the action
        log_moderation_action(user_id, admin_id, 'reset_password', {
            'reset_by_admin': True
        })
        
        cursor.close()
        db.close()
        
        return jsonify({'message': 'Password reset successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error resetting password: {e}")
        return jsonify({'error': 'Failed to reset password'}), 500

@bp.route('/users/<int:user_id>/ban', methods=['POST'])
@require_admin()
def ban_user(user_id):
    """Ban a user (temporary or permanent)"""
    try:
        admin_id = int(get_jwt_identity())
        data = request.get_json()
        
        ban_type = data.get('ban_type')  # 'temporary' or 'permanent'
        ban_reason = data.get('ban_reason', 'No reason provided')
        
        if ban_type not in ['temporary', 'permanent']:
            return jsonify({'error': 'Invalid ban type'}), 400
        if user_id == admin_id:
            return jsonify({'error': 'You cannot ban your own account'}), 400
        
        ban_until = None
        if ban_type == 'temporary':
            duration_hours = data.get('duration_hours')
            duration_days = data.get('duration_days')
            
            if not duration_hours and not duration_days:
                return jsonify({'error': 'Duration required for temporary ban'}), 400
            
            hours = duration_hours or 0
            days = duration_days or 0
            ban_until = datetime.now() + timedelta(days=days, hours=hours)
        
        db = get_db()
        cursor = db.cursor()
        
        cursor.execute("SELECT username, email FROM users WHERE id = %s", (user_id,))
        target = cursor.fetchone()
        if target and is_archive_account(target['username'], target['email']):
            cursor.close()
            db.close()
            return jsonify({'error': 'Cannot ban the system archive account'}), 400

        cursor.execute("""
            UPDATE users 
            SET ban_type = %s, ban_until = %s, ban_reason = %s, banned_by = %s, banned_at = %s, is_active = FALSE
            WHERE id = %s
        """, (ban_type, ban_until.isoformat() if ban_until else None, ban_reason, admin_id, datetime.now(), user_id))
        if cursor.rowcount == 0:
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404
        
        db.commit()
        
        # Log the action
        log_moderation_action(user_id, admin_id, 'ban', {
            'ban_type': ban_type,
            'ban_until': ban_until.isoformat() if ban_until else None,
            'ban_reason': ban_reason
        })
        
        cursor.close()
        db.close()
        
        return jsonify({'message': f'User banned ({ban_type})'}), 200
        
    except Exception as e:
        logger.error(f"Error banning user: {e}")
        return jsonify({'error': 'Failed to ban user'}), 500

@bp.route('/users/<int:user_id>/unban', methods=['POST'])
@require_admin()
def unban_user(user_id):
    """Unban a user"""
    try:
        admin_id = int(get_jwt_identity())
        
        db = get_db()
        cursor = db.cursor()
        
        # The archive account must stay switched off.
        cursor.execute(LIFT_BAN_SQL + " WHERE id = %s AND username <> %s", (user_id, ARCHIVE_USERNAME))
        if cursor.rowcount == 0:
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404
        
        db.commit()
        
        # Log the action
        log_moderation_action(user_id, admin_id, 'unban', {})
        
        cursor.close()
        db.close()
        
        return jsonify({'message': 'User unbanned successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error unbanning user: {e}")
        return jsonify({'error': 'Failed to unban user'}), 500

@bp.route('/users/<int:user_id>/characters', methods=['GET'])
@require_admin()
def get_user_characters(user_id):
    """Get all characters for a user"""
    try:
        ph = _sql_ph()
        db = get_db()
        cursor = db.cursor()
        ensure_character_portrait_url_column(cursor)
        ensure_characters_is_active_column(cursor)
        ensure_characters_wod_sheet_columns(cursor)
        ensure_characters_is_npc_column(cursor)
        ensure_characters_play_suspension_columns(cursor)
        db.commit()

        cursor.execute(f"""
            SELECT id, name, system_type, campaign_id, is_npc, is_active, created_at,
                   sheet_locked,
                   play_suspended,
                   play_suspension_reason_code, play_suspension_message,
                   play_suspended_at, play_suspended_by
            FROM characters
            WHERE user_id = {ph}
            ORDER BY created_at DESC
        """, (user_id,))
        
        characters = []
        for row in cursor.fetchall():
            characters.append({
                'id': row['id'],
                'name': row['name'],
                'character_type': row.get('system_type'),
                'system_type': row.get('system_type'),
                'campaign_id': row['campaign_id'],
                'is_npc': bool(row.get('is_npc')),
                'is_active': bool(row['is_active']),
                'created_at': row['created_at'],
                'sheet_locked': bool(row.get('sheet_locked')),
                'play_suspended': bool(row.get('play_suspended') or False),
                'play_suspension_reason_code': row.get('play_suspension_reason_code'),
                'play_suspension_message': row.get('play_suspension_message'),
                'play_suspended_at': row.get('play_suspended_at'),
                'play_suspended_by': row.get('play_suspended_by'),
            })
        
        cursor.close()
        db.close()
        
        return jsonify(characters), 200
        
    except Exception as e:
        logger.error(f"Error getting characters: {e}")
        return jsonify({'error': 'Failed to get characters'}), 500

@bp.route('/characters/<int:character_id>/convert-to-npc', methods=['POST'])
@require_admin()
def convert_character_to_npc(character_id):
    """Convert a player character to NPC"""
    try:
        admin_id = int(get_jwt_identity())
        
        db = get_db()
        cursor = db.cursor()
        
        # Update character to be NPC
        cursor.execute("""
            INSERT INTO character_moderation (character_id, action, moderated_by, moderated_at)
            VALUES (%s, 'convert_to_npc', %s, %s)
        """, (character_id, admin_id, datetime.now()))
        
        db.commit()
        cursor.close()
        db.close()
        
        return jsonify({'message': 'Character converted to NPC'}), 200
        
    except Exception as e:
        logger.error(f"Error converting character: {e}")
        return jsonify({'error': 'Failed to convert character'}), 500

@bp.route('/characters', methods=['GET'])
@require_admin()
def list_all_characters():
    """Every player character with owner, chronicle, edition and whether it has fallen (Admin → Characters)."""
    try:
        db = get_db()
        cursor = db.cursor()
        ensure_characters_is_active_column(cursor)
        ensure_characters_is_npc_column(cursor)
        db.commit()
        cursor.execute("""
            SELECT ch.id, ch.name, ch.user_id, u.username AS owner_name, ch.campaign_id,
                   c.name AS campaign_name, ch.rules_edition, ch.is_active, ch.is_npc, ch.created_at
            FROM characters ch
            LEFT JOIN users u ON ch.user_id = u.id
            LEFT JOIN campaigns c ON ch.campaign_id = c.id
            WHERE COALESCE(ch.is_npc, FALSE) = FALSE
            ORDER BY ch.name
        """)
        rows = cursor.fetchall()
        fallen = character_death.deaths(cursor, [r['id'] for r in rows])
        out = [{
            'id': r['id'],
            'name': r['name'],
            'user_id': r['user_id'],
            'owner_name': r.get('owner_name'),
            'campaign_id': r.get('campaign_id'),
            'campaign_name': r.get('campaign_name'),
            'rules_edition': edition_of(r),
            'is_active': bool(r.get('is_active', True)),
            'created_at': r.get('created_at'),
            'death': fallen.get(int(r['id'])),
        } for r in rows]
        cursor.close()
        db.close()
        return jsonify(out), 200
    except Exception as e:
        logger.error(f"Error listing characters: {e}")
        return jsonify({'error': 'Failed to list characters'}), 500


def _character_for_moderation(cursor, character_id):
    cursor.execute("SELECT id, name, user_id FROM characters WHERE id = %s", (character_id,))
    return cursor.fetchone()


@bp.route('/characters/<int:character_id>/kill', methods=['POST'])
@require_admin()
def kill_character(character_id):
    """Kill a character with AI-generated death description"""
    try:
        admin_id = int(get_jwt_identity())
        data = request.get_json(silent=True) or {}
        
        death_type = data.get('death_type', 'mid')  # 'soft', 'mid', 'horrible'
        
        if death_type not in ['soft', 'mid', 'horrible']:
            return jsonify({'error': 'Invalid death type'}), 400

        db = get_db()
        cursor = db.cursor()
        ch = _character_for_moderation(cursor, character_id)
        already = character_death.death_of(cursor, character_id) if ch else None
        cursor.close()
        db.close()
        if not ch:
            return jsonify({'error': 'Character not found'}), 404
        if already:
            return jsonify({'error': 'Character has already fallen', 'error_code': 'character_fallen'}), 409
        
        # AI-written in the chronicle's language from the player view; the canned sentence on any
        # failure (services/death_writeup.py). It reads on its own connection and closes it before the
        # model call, so nothing is held open while the model writes.
        from services import death_writeup
        death_description, generated = death_writeup.write(get_db, character_id, death_type)
        
        db = get_db()
        cursor = db.cursor()
        # Another kill may have finished while the model wrote: lock the row and look again; the later one loses
        lock = " FOR UPDATE" if os.getenv("DATABASE_TYPE", "sqlite").lower() == "postgresql" else ""
        cursor.execute(f"SELECT id FROM characters WHERE id = %s{lock}", (character_id,))
        if not cursor.fetchone() or character_death.death_of(cursor, character_id):
            db.rollback()
            cursor.close()
            db.close()
            return jsonify({'error': 'Character has already fallen', 'error_code': 'character_fallen'}), 409
        
        # Retire the character (is_active false: no longer played, rolled for or given to the AI) and log it
        cursor.execute("UPDATE characters SET is_active = %s WHERE id = %s", (False, character_id))
        cursor.execute("""
            INSERT INTO character_moderation 
            (character_id, action, death_type, death_description, moderated_by, moderated_at)
            VALUES (%s, 'kill', %s, %s, %s, %s)
        """, (character_id, death_type, death_description, admin_id, datetime.now()))
        log_moderation_action_cursor(cursor, ch['user_id'], admin_id, 'character_kill', {
            'character_id': character_id, 'character_name': ch['name'], 'death_type': death_type,
            'generated': generated,
        })
        
        db.commit()
        cursor.close()
        db.close()
        
        return jsonify({
            'message': 'Character killed',
            'death_description': death_description,
            'generated': generated,
        }), 200
        
    except Exception as e:
        logger.error(f"Error killing character: {e}")
        return jsonify({'error': 'Failed to kill character'}), 500


@bp.route('/characters/<int:character_id>/revive', methods=['POST'])
@require_admin()
def revive_character(character_id):
    """Undo a kill: the character is active again; the kill row stays in the log, a 'revive' row follows it."""
    try:
        admin_id = int(get_jwt_identity())
        db = get_db()
        cursor = db.cursor()
        ch = _character_for_moderation(cursor, character_id)
        if not ch:
            cursor.close()
            db.close()
            return jsonify({'error': 'Character not found'}), 404
        if not character_death.death_of(cursor, character_id):
            cursor.close()
            db.close()
            return jsonify({'error': 'Character has not fallen', 'error_code': 'character_not_fallen'}), 409
        cursor.execute("UPDATE characters SET is_active = %s WHERE id = %s", (True, character_id))
        cursor.execute("""
            INSERT INTO character_moderation (character_id, action, moderated_by, moderated_at)
            VALUES (%s, 'revive', %s, %s)
        """, (character_id, admin_id, datetime.now()))
        log_moderation_action_cursor(cursor, ch['user_id'], admin_id, 'character_revive', {
            'character_id': character_id, 'character_name': ch['name'],
        })
        db.commit()
        cursor.close()
        db.close()
        return jsonify({'message': 'Character revived'}), 200
    except Exception as e:
        logger.error(f"Error reviving character: {e}")
        return jsonify({'error': 'Failed to revive character'}), 500


@bp.route('/character-deaths', methods=['GET'])
@require_admin()
def list_character_deaths():
    """Kill and revive rows, newest first: who, whom, when, death type and the text."""
    try:
        limit = max(1, min(request.args.get('limit', 100, type=int), 500))
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            SELECT m.id, m.character_id, ch.name AS character_name, o.username AS owner_name,
                   c.name AS campaign_name, m.action, m.death_type, m.death_description,
                   m.moderated_by, a.username AS admin_username, m.moderated_at
            FROM character_moderation m
            LEFT JOIN characters ch ON m.character_id = ch.id
            LEFT JOIN users o ON ch.user_id = o.id
            LEFT JOIN campaigns c ON ch.campaign_id = c.id
            LEFT JOIN users a ON m.moderated_by = a.id
            WHERE m.action IN ('kill', 'revive')
            ORDER BY m.moderated_at DESC, m.id DESC
            LIMIT %s
        """, (limit,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        db.close()
        return jsonify(rows), 200
    except Exception as e:
        logger.error(f"Error listing character deaths: {e}")
        return jsonify({'error': 'Failed to list character deaths'}), 500

@bp.route('/moderation-log', methods=['GET'])
@require_admin()
def get_moderation_log():
    """Get moderation action log"""
    try:
        limit = request.args.get('limit', 100, type=int)
        limit = max(1, min(limit, 500))
        
        db = get_db()
        cursor = db.cursor()
        
        cursor.execute("""
            SELECT ml.id, ml.user_id, u.username AS target_username, ml.admin_id,
                   a.username AS actor_username,
                   ml.action, ml.details, ml.created_at
            FROM user_moderation_log ml
            LEFT JOIN users u ON ml.user_id = u.id
            LEFT JOIN users a ON ml.admin_id = a.id
            ORDER BY ml.created_at DESC
            LIMIT %s
        """, (limit,))
        
        logs = []
        for row in cursor.fetchall():
            details = json.loads(row['details']) if row['details'] else {}
            uid = row['user_id']
            aid = row['admin_id']
            action = row['action']
            logs.append({
                'id': row['id'],
                'user_id': uid,
                'username': row['target_username'],
                'admin_id': aid,
                'admin_username': row['actor_username'],
                'action': action,
                'details': details,
                'created_at': row['created_at'],
                'entry_kind': moderation_entry_kind(action, uid, aid, details),
            })
        
        cursor.close()
        db.close()
        
        return jsonify(logs), 200
        
    except Exception as e:
        logger.error(f"Error getting moderation log: {e}")
        return jsonify({'error': 'Failed to get moderation log'}), 500


def _generate_unique_invite_code(invites_dict):
    for _ in range(64):
        code = f"SR-{secrets.token_hex(3).upper()}-{secrets.token_hex(2).upper()}"
        if code not in invites_dict:
            return code
    return None


@bp.route('/invites', methods=['GET'])
@require_admin()
def list_invites():
    """List all invite codes (admin only)."""
    try:
        data = load_invites()
        invites = data.get('invites', {})
        out = []
        for code, meta in invites.items():
            out.append({
                'code': code,
                'type': meta.get('type'),
                'description': meta.get('description', ''),
                'max_uses': meta.get('max_uses', 1),
                'uses': meta.get('uses', 0),
                'created_at': meta.get('created_at'),
                'created_by': meta.get('created_by'),
            })
        out.sort(key=lambda x: (x.get('created_at') or ''), reverse=True)
        return jsonify(out), 200
    except Exception as e:
        logger.error(f"Error listing invites: {e}")
        return jsonify({'error': 'Failed to list invites'}), 500


@bp.route('/invites', methods=['POST'])
@require_admin()
def create_invite():
    """Create a new invite code for players (or admin) to use at signup."""
    try:
        admin_id = int(get_jwt_identity())
        payload = request.get_json() or {}

        inv_type = (payload.get('type') or 'player').strip().lower()
        if inv_type not in ('admin', 'player'):
            return jsonify({'error': 'type must be admin or player'}), 400

        max_uses = int(payload.get('max_uses', 1))
        if max_uses < 1 or max_uses > 500:
            return jsonify({'error': 'max_uses must be between 1 and 500'}), 400

        description = (payload.get('description') or '').strip()
        custom_code = (payload.get('code') or '').strip() or None

        invites_data = load_invites()
        if 'invites' not in invites_data:
            invites_data['invites'] = {}
        invites = invites_data['invites']

        if custom_code:
            if len(custom_code) < 6 or len(custom_code) > 64:
                return jsonify({'error': 'Custom code must be 6–64 characters'}), 400
            if not re.match(r'^[A-Za-z0-9_-]+$', custom_code):
                return jsonify({
                    'error': 'Custom code may only contain letters, numbers, underscore, and hyphen'
                }), 400
            if custom_code in invites:
                return jsonify({'error': 'That invite code already exists'}), 400
            code = custom_code
        else:
            code = _generate_unique_invite_code(invites)
            if not code:
                return jsonify({'error': 'Could not generate a unique invite code'}), 500

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT username FROM users WHERE id = %s", (admin_id,))
        row = cursor.fetchone()
        cursor.close()
        db.close()
        admin_name = row['username'] if row else str(admin_id)

        invites[code] = {
            'type': inv_type,
            'description': description,
            'max_uses': max_uses,
            'uses': 0,
            'created_at': datetime.utcnow().isoformat() + 'Z',
            'created_by': admin_name,
        }
        # Re-read under the invite lock so a concurrent signup's use count isn't overwritten.
        with _invites_locked():
            fresh = load_invites()
            fresh.setdefault('invites', {})
            if code in fresh['invites']:
                return jsonify({'error': 'That invite code already exists'}), 400
            fresh['invites'][code] = invites[code]
            save_invites(fresh)

        logger.info("Admin %s created invite %s type=%s max_uses=%s", safe_log_value(admin_name), safe_log_value(code),
                    safe_log_value(inv_type), safe_log_value(max_uses))

        invite_out = dict(invites[code])
        invite_out['code'] = code
        return jsonify({
            'message': 'Invite code created',
            'invite': invite_out,
        }), 201

    except Exception as e:
        logger.error(f"Error creating invite: {e}")
        return jsonify({'error': 'Failed to create invite'}), 500


@bp.route('/downtime-requests', methods=['GET'])
@require_admin()
def admin_list_downtime_requests():
    """List character downtime / sheet-change requests (newest first)."""
    try:
        status_filter = (request.args.get('status') or '').strip().lower()
        db = get_db()
        cursor = db.cursor()
        ensure_character_downtime_requests_table(cursor)
        db.commit()

        q = """
            SELECT d.id, d.character_id, d.user_id, d.campaign_id, d.request_text,
                   d.status, d.admin_reason, d.resolved_at, d.resolved_by, d.created_at,
                   ch.name AS character_name, c.name AS campaign_name, u.username AS player_username
            FROM character_downtime_requests d
            JOIN characters ch ON ch.id = d.character_id
            JOIN campaigns c ON c.id = d.campaign_id
            JOIN users u ON u.id = d.user_id
        """
        params = []
        if status_filter in ('pending', 'approved', 'rejected'):
            q += " WHERE LOWER(TRIM(d.status)) = %s"
            params.append(status_filter)
        q += " ORDER BY d.created_at DESC LIMIT 500"
        cursor.execute(q, params)
        rows = cursor.fetchall()
        out = []
        for r in rows:
            out.append({
                'id': r['id'],
                'character_id': r['character_id'],
                'character_name': r['character_name'],
                'user_id': r['user_id'],
                'player_username': r['player_username'],
                'campaign_id': r['campaign_id'],
                'campaign_name': r['campaign_name'],
                'request_text': r['request_text'],
                'status': r['status'],
                'admin_reason': r.get('admin_reason'),
                'resolved_at': r.get('resolved_at'),
                'resolved_by': r.get('resolved_by'),
                'created_at': r['created_at'],
            })
        cursor.close()
        db.close()
        return jsonify({'requests': out, 'total': len(out)}), 200
    except Exception as e:
        logger.error(f"admin_list_downtime_requests: {e}")
        return jsonify({'error': 'Failed to list downtime requests'}), 500


@bp.route('/downtime-requests/<int:req_id>', methods=['PATCH'])
@require_admin()
def admin_resolve_downtime_request(req_id):
    """Approve or reject a downtime request (reason recommended for reject)."""
    try:
        admin_id = int(get_jwt_identity())
        data = request.get_json()
        if not data:
            return jsonify({'error': 'JSON body required'}), 400
        status = (data.get('status') or '').strip().lower()
        if status not in ('approved', 'rejected'):
            return jsonify({'error': 'status must be approved or rejected'}), 400
        reason = (data.get('admin_reason') or '').strip()
        if status == 'rejected' and not reason:
            return jsonify({'error': 'admin_reason is required when rejecting'}), 400

        db = get_db()
        cursor = db.cursor()
        ensure_character_downtime_requests_table(cursor)
        db.commit()

        cursor.execute(
            "SELECT id, status FROM character_downtime_requests WHERE id = %s",
            (req_id,),
        )
        row = cursor.fetchone()
        if not row:
            cursor.close()
            db.close()
            return jsonify({'error': 'Request not found'}), 404
        if (row.get('status') or '').lower() != 'pending':
            cursor.close()
            db.close()
            return jsonify({'error': 'Request is already resolved'}), 409

        now = datetime.utcnow()
        cursor.execute(
            """
            UPDATE character_downtime_requests
            SET status = %s, admin_reason = %s, resolved_at = %s, resolved_by = %s
            WHERE id = %s
            """,
            (status, reason or None, now, admin_id, req_id),
        )
        db.commit()
        cursor.close()
        db.close()
        return jsonify({'message': 'Request updated', 'id': req_id, 'status': status}), 200
    except Exception as e:
        logger.error(f"admin_resolve_downtime_request: {e}")
        return jsonify({'error': 'Failed to update request'}), 500


@bp.route('/characters/<int:character_id>/play-status', methods=['PATCH'])
@require_admin()
def admin_patch_character_play_status(character_id):
    """Suspend or clear suspension for a player character (storytelling / admin hold)."""
    admin_id = int(get_jwt_identity())
    data = request.get_json()
    if not data or 'suspended' not in data:
        return jsonify({'error': 'JSON body with suspended (boolean) is required'}), 400
    suspended = bool(data['suspended'])

    try:
        db = get_db()
        cursor = db.cursor()
        ensure_characters_play_suspension_columns(cursor)
        ensure_characters_is_npc_column(cursor)
        db.commit()

        ph = _sql_ph()
        cursor.execute(
            f"""
            SELECT id, user_id, name, campaign_id, is_npc
            FROM characters WHERE id = {ph}
            """,
            (character_id,),
        )
        ch = cursor.fetchone()
        if not ch:
            cursor.close()
            db.close()
            return jsonify({'error': 'Character not found'}), 404
        if ch.get('is_npc'):
            cursor.close()
            db.close()
            return jsonify({'error': 'Cannot suspend NPC rows this way'}), 400

        owner_id = ch['user_id']
        now = datetime.utcnow()

        if not suspended:
            cursor.execute(
                """
                UPDATE characters SET
                    play_suspended = FALSE,
                    play_suspension_reason_code = NULL,
                    play_suspension_message = NULL,
                    play_suspended_at = NULL,
                    play_suspended_by = NULL,
                    play_suspension_updated_at = %s
                WHERE id = %s
                """,
                (now, character_id),
            )
            log_moderation_action(owner_id, admin_id, 'character_play_clear', {
                'character_id': character_id,
            })
        else:
            reason = (data.get('reason_code') or '').strip()
            if reason not in ALLOWED_REASON_CODES:
                cursor.close()
                db.close()
                return jsonify({
                    'error': 'reason_code must be one of: '
                    + ', '.join(sorted(ALLOWED_REASON_CODES)),
                }), 400
            message = (data.get('message') or '').strip()
            cursor.execute(
                """
                UPDATE characters SET
                    play_suspended = TRUE,
                    play_suspension_reason_code = %s,
                    play_suspension_message = %s,
                    play_suspended_at = %s,
                    play_suspended_by = %s,
                    play_suspension_updated_at = %s
                WHERE id = %s
                """,
                (reason, message or None, now, admin_id, now, character_id),
            )
            log_moderation_action(owner_id, admin_id, 'character_play_suspend', {
                'character_id': character_id,
                'reason_code': reason,
                'message': message,
            })

        db.commit()
        cursor.close()
        db.close()
        return jsonify({'message': 'Play status updated', 'character_id': character_id}), 200
    except Exception as e:
        logger.error(f"admin_patch_character_play_status: {e}")
        return jsonify({'error': 'Failed to update play status'}), 500


def _wod_meta_summary(raw):
    if not raw:
        return {}
    try:
        meta = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    out = {}
    for k in ('clan', 'auspice', 'tradition', 'template', 'sect'):
        if meta.get(k):
            out[k] = meta[k]
    return out


@bp.route('/users/<int:user_id>/debug', methods=['GET'])
@require_admin()
def admin_get_user_debug(user_id):
    """Aggregate user / membership / characters / downtime / moderation (admin tooling)."""
    try:
        db = get_db()
        cursor = db.cursor()
        ensure_users_allow_multi_campaign_play_column(cursor)
        ensure_characters_play_suspension_columns(cursor)
        ensure_character_downtime_requests_table(cursor)
        db.commit()

        cursor.execute(
            """
            SELECT id, username, email, role, is_active, created_at, last_login,
                   display_timezone, player_avatar_url, active_character_id,
                   ban_type, ban_until, ban_reason, banned_by, banned_at,
                   allow_multi_campaign_play
            FROM users WHERE id = %s
            """,
            (user_id,),
        )
        u = cursor.fetchone()
        if not u:
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404

        user_out = {k: u[k] for k in u.keys()}
        user_out['is_active'] = bool(user_out.get('is_active'))
        user_out['allow_multi_campaign_play'] = bool(
            user_out.get('allow_multi_campaign_play') or False
        )

        cursor.execute(
            """
            SELECT cp.campaign_id, cp.joined_at, cp.role AS member_role, c.name AS campaign_name,
                   c.game_system, c.created_by, c.rules_edition
            FROM campaign_players cp
            JOIN campaigns c ON c.id = cp.campaign_id
            WHERE cp.user_id = %s
            ORDER BY cp.joined_at DESC
            """,
            (user_id,),
        )
        memberships = []
        for row in cursor.fetchall():
            memberships.append({
                'campaign_id': row['campaign_id'],
                'campaign_name': row['campaign_name'],
                'game_system': row['game_system'],
                'rules_edition': edition_of(row),
                'joined_at': row['joined_at'],
                'member_role': row.get('member_role'),
                'is_owner': str(row.get('created_by')) == str(user_id),
            })

        cursor.execute(
            """
            SELECT id, name, game_system, created_at, created_by, rules_edition
            FROM campaigns
            WHERE created_by = %s
            ORDER BY created_at DESC
            """,
            (user_id,),
        )
        owned = [dict(row) for row in cursor.fetchall()]

        cursor.execute(
            """
            SELECT id, name, system_type, campaign_id, is_active, sheet_locked, created_at,
                   wod_meta,
                   play_suspended,
                   play_suspension_reason_code, play_suspension_message,
                   play_suspended_at, play_suspended_by
            FROM characters
            WHERE user_id = %s
            ORDER BY created_at DESC
            """,
            (user_id,),
        )
        characters_out = []
        for row in cursor.fetchall():
            characters_out.append({
                'id': row['id'],
                'name': row['name'],
                'system_type': row['system_type'],
                'campaign_id': row['campaign_id'],
                'is_active': bool(row['is_active']),
                'sheet_locked': bool(row.get('sheet_locked')),
                'created_at': row['created_at'],
                'play_suspended': bool(row.get('play_suspended') or False),
                'play_suspension_reason_code': row.get('play_suspension_reason_code'),
                'play_suspension_message': row.get('play_suspension_message'),
                'play_suspended_at': row.get('play_suspended_at'),
                'play_suspended_by': row.get('play_suspended_by'),
                'wod_meta_summary': _wod_meta_summary(row.get('wod_meta')),
            })

        cursor.execute(
            """
            SELECT d.id, d.character_id, d.campaign_id, d.request_text, d.status,
                   d.admin_reason, d.resolved_at, d.created_at
            FROM character_downtime_requests d
            WHERE d.user_id = %s
            ORDER BY d.created_at DESC
            LIMIT 100
            """,
            (user_id,),
        )
        downtime = [dict(r) for r in cursor.fetchall()]

        cursor.execute(
            """
            SELECT id, admin_id, action, details, created_at
            FROM user_moderation_log
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (user_id,),
        )
        mod_log = [dict(r) for r in cursor.fetchall()]

        char_mod = []
        try:
            ids = [c['id'] for c in characters_out]
            if ids:
                ph = ','.join(['%s'] * len(ids))
                cursor.execute(
                    f"""
                    SELECT * FROM character_moderation
                    WHERE character_id IN ({ph})
                    ORDER BY moderated_at DESC
                    LIMIT 100
                    """,
                    tuple(ids),
                )
                char_mod = [dict(r) for r in cursor.fetchall()]
        except Exception:
            char_mod = []

        cursor.close()
        db.close()

        return jsonify({
            'user': user_out,
            'campaign_memberships': memberships,
            'campaigns_owned': owned,
            'characters': characters_out,
            'downtime_requests': downtime,
            'user_moderation_log': mod_log,
            'character_moderation': char_mod,
        }), 200
    except Exception as e:
        logger.error(f"admin_get_user_debug: {e}")
        return jsonify({'error': 'Failed to load debug profile'}), 500


def _row_get(row, key, default=None):
    """sqlite3.Row has no .get; RealDictCursor rows do."""
    try:
        val = row[key]
        return val if val is not None else default
    except (KeyError, TypeError, IndexError):
        return default


def _truthy_db_bool(val, default=False):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    s = str(val).strip().lower()
    if s in ("", "none"):
        return default
    return s in ("1", "true", "yes", "t")


def _campaign_is_active(raw):
    """Campaigns.is_active: default True when column missing or null."""
    if raw is None:
        return True
    return _truthy_db_bool(raw, default=True)


@bp.route('/campaigns', methods=['GET'])
@require_admin()
def list_all_campaigns():
    """List every campaign for admin UI pickers (e.g. membership override)."""
    try:
        db = get_db()
        cursor = db.cursor()
        ensure_campaigns_listing_columns(cursor)
        ensure_campaigns_staff_pause_columns(cursor)
        db.commit()
        cursor.execute(
            """
            SELECT c.id, c.name, c.description, c.game_system, c.status, c.created_at, c.created_by,
                   c.is_active, c.listing_visibility, c.accepting_players, c.max_players,
                   c.admin_inactive_reason, c.admin_inactive_at, c.rules_edition,
                   u.username AS creator_username
            FROM campaigns c
            LEFT JOIN users u ON u.id = c.created_by
            ORDER BY LOWER(COALESCE(c.name, ''))
            """
        )
        rows = cursor.fetchall() or []
        out = []
        for row in rows:
            acc_players = _truthy_db_bool(_row_get(row, "accepting_players"), default=False)
            is_act = _campaign_is_active(_row_get(row, "is_active", True))
            out.append({
                'id': row['id'],
                'name': _row_get(row, 'name', ''),
                'description': _row_get(row, 'description', '') or '',
                'game_system': _row_get(row, 'game_system', '') or '',
                'status': _row_get(row, 'status', 'active') or 'active',
                'created_at': _row_get(row, 'created_at'),
                'created_by': _row_get(row, 'created_by'),
                'creator_username': _row_get(row, 'creator_username', '') or '',
                'is_active': is_act,
                'listing_visibility': _row_get(row, 'listing_visibility', 'private') or 'private',
                'accepting_players': acc_players,
                'max_players': _row_get(row, 'max_players'),
                'rules_edition': edition_of({'rules_edition': _row_get(row, 'rules_edition')}),
                'admin_inactive_reason': _row_get(row, 'admin_inactive_reason', '') or '',
                'admin_inactive_at': _row_get(row, 'admin_inactive_at'),
            })
        cursor.close()
        db.close()
        return jsonify(out), 200
    except Exception as e:
        logger.error(f"list_all_campaigns: {e}")
        return jsonify({'error': 'Failed to list campaigns'}), 500


@bp.route('/users/<int:user_id>/campaign-memberships', methods=['GET'])
@require_admin()
def admin_user_campaign_memberships_list(user_id):
    """Chronicles this user is tied to: roster + created-but-missing-from-roster (legacy)."""
    try:
        db = get_db()
        cursor = db.cursor()
        ensure_campaigns_listing_columns(cursor)
        db.commit()
        cursor.execute("SELECT id FROM users WHERE id = %s", (user_id,))
        if not cursor.fetchone():
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404

        cursor.execute(
            """
            SELECT c.id, c.name, c.game_system, cp.role AS member_role
            FROM campaign_players cp
            INNER JOIN campaigns c ON c.id = cp.campaign_id
            WHERE cp.user_id = %s
            ORDER BY LOWER(COALESCE(c.name, ''))
            """,
            (user_id,),
        )
        seen = set()
        out = []
        for row in cursor.fetchall() or []:
            cid = row['id']
            seen.add(cid)
            out.append({
                'id': cid,
                'name': _row_get(row, 'name', ''),
                'game_system': _row_get(row, 'game_system', '') or '',
                'member_role': _row_get(row, 'member_role', 'player') or 'player',
                'via': 'campaign_players',
            })

        cursor.execute(
            """
            SELECT c.id, c.name, c.game_system
            FROM campaigns c
            WHERE c.created_by = %s
              AND c.id NOT IN (
                  SELECT campaign_id FROM campaign_players WHERE user_id = %s
              )
            ORDER BY LOWER(COALESCE(c.name, ''))
            """,
            (user_id, user_id),
        )
        for row in cursor.fetchall() or []:
            cid = row['id']
            if cid in seen:
                continue
            out.append({
                'id': cid,
                'name': _row_get(row, 'name', ''),
                'game_system': _row_get(row, 'game_system', '') or '',
                'member_role': 'owner',
                'via': 'created_by_only',
            })

        cursor.close()
        db.close()
        return jsonify(out), 200
    except Exception as e:
        logger.error(f"admin_user_campaign_memberships_list: {e}")
        return jsonify({'error': 'Failed to load memberships'}), 500


@bp.route('/users/<int:user_id>/campaigns/<int:campaign_id>/membership', methods=['POST'])
@require_admin()
def admin_user_campaign_membership(user_id, campaign_id):
    """Add or remove campaign_players row (admin-only campaign access override)."""
    admin_id = int(get_jwt_identity())
    data = request.get_json() or {}
    action = (data.get('action') or '').strip().lower()
    if action not in ('add', 'remove'):
        return jsonify({'error': 'action must be "add" or "remove"'}), 400

    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT id FROM users WHERE id = %s", (user_id,))
        if not cursor.fetchone():
            cursor.close()
            db.close()
            return jsonify({'error': 'User not found'}), 404
        cursor.execute("SELECT id FROM campaigns WHERE id = %s", (campaign_id,))
        if not cursor.fetchone():
            cursor.close()
            db.close()
            return jsonify({'error': 'Campaign not found'}), 404

        now = datetime.utcnow()
        db_type = os.getenv('DATABASE_TYPE', 'sqlite').lower()
        if action == 'add':
            if db_type == 'postgresql':
                cursor.execute(
                    """
                    INSERT INTO campaign_players (campaign_id, user_id, joined_at, role)
                    VALUES (%s, %s, %s, 'player')
                    ON CONFLICT (campaign_id, user_id) DO NOTHING
                    """,
                    (campaign_id, user_id, now),
                )
            else:
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO campaign_players (campaign_id, user_id, joined_at, role)
                    VALUES (%s, %s, %s, 'player')
                    """,
                    (campaign_id, user_id, now),
                )
            if cursor.rowcount == 1:
                restore_playing_character(cursor, campaign_id, user_id)
        else:
            keep_playing_character(cursor, campaign_id, user_id)
            cursor.execute(
                """
                DELETE FROM campaign_players
                WHERE campaign_id = %s AND user_id = %s
                """,
                (campaign_id, user_id),
            )

        log_moderation_action(user_id, admin_id, f'campaign_membership_{action}', {
            'campaign_id': campaign_id,
        })
        db.commit()
        cursor.close()
        db.close()
        return jsonify({
            'message': f'Membership {action}ed',
            'user_id': user_id,
            'campaign_id': campaign_id,
        }), 200
    except Exception as e:
        logger.error(f"admin_user_campaign_membership: {e}")
        return jsonify({'error': 'Failed to update membership'}), 500


def _runtime_llm_config():
    return {
        'LM_STUDIO_URL': os.environ.get('LM_STUDIO_URL', 'http://localhost:1234'),
        'LM_STUDIO_API_KEY': os.environ.get('LM_STUDIO_API_KEY', ''),
        'LM_STUDIO_MODEL': os.environ.get('LM_STUDIO_MODEL', '') or '',
        'LM_STUDIO_TIMEOUT': int(os.environ.get('LM_STUDIO_TIMEOUT', '120') or 120),
    }


@bp.route('/ai-settings', methods=['GET', 'PUT'])
@require_admin()
def ai_settings():
    """Admin: LM Studio model override + global master system prompt."""
    from services.ai_runtime_settings import get_app_setting, set_app_setting
    from services.lm_studio_model import get_effective_lm_studio_model_id, invalidate_lm_studio_model_cache

    cfg = _runtime_llm_config()
    if request.method == 'GET':
        return jsonify({
            'lm_studio_model': get_app_setting('lm_studio_model') or '',
            'ai_master_system_prompt': get_app_setting('ai_master_system_prompt') or '',
            'effective_lm_studio_model': get_effective_lm_studio_model_id(cfg),
            'env_lm_studio_model': cfg['LM_STUDIO_MODEL'],
            'lm_studio_url': cfg['LM_STUDIO_URL'],
        }), 200

    data = request.get_json(silent=True) or {}
    out = {}
    if 'lm_studio_model' in data:
        v = data['lm_studio_model']
        if v is None or str(v).strip() == '':
            set_app_setting('lm_studio_model', None)
            out['lm_studio_model'] = ''
        else:
            s = str(v).strip()
            set_app_setting('lm_studio_model', s)
            out['lm_studio_model'] = s
        invalidate_lm_studio_model_cache()
    if 'ai_master_system_prompt' in data:
        v = data['ai_master_system_prompt']
        if v is None:
            set_app_setting('ai_master_system_prompt', None)
        else:
            set_app_setting('ai_master_system_prompt', str(v))
        out['ai_master_system_prompt'] = get_app_setting('ai_master_system_prompt') or ''

    out['effective_lm_studio_model'] = get_effective_lm_studio_model_id(_runtime_llm_config())
    out['ok'] = True
    return jsonify(out), 200


_KEY_FIELDS = {'anthropic': 'anthropic_api_key', 'openai': 'openai_api_key', 'jev': 'jev_api_key'}


def _clean_api_key(raw):
    """None -> delete; '' -> leave unchanged (returns False); else the stripped key or RequestValidationError."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == '':
        return False
    if len(s) > 500 or any(c.isspace() for c in s):
        raise RequestValidationError('API key looks malformed (whitespace or too long)')
    return s


@bp.route('/ai-providers', methods=['GET', 'PUT'])
@require_admin()
def ai_providers():
    """
    Admin: AI role -> provider/model, cloud + Jev API keys (write-only), classifier choice.
    Keys are stored encrypted (services/secret_store.py) and only ever returned masked.
    PUT body (all optional):
      {"roles": {"storyteller_en": {"provider": "lm_studio", "model": ""}, ...},
       "keys": {"anthropic": "sk-..." | "" (keep) | null (delete), "openai": ..., "jev": ...},
       "classifier_provider": "auto"|"laya"|"jev"|"llm", "jev_model": "jev-latest"}
    """
    from services import ai_roles, classifier
    from services.ai_runtime_settings import set_app_setting
    from services.embedding_service import configured_embedding_model
    from services.secret_store import set_secret

    if request.method == 'PUT':
        data = request.get_json(silent=True) or {}
        # Validate the whole body first, then save: a bad field saves nothing.
        ops = []
        try:
            if not isinstance(data, dict):
                raise RequestValidationError('expected a JSON object')
            roles = data.get('roles') or {}
            keys = data.get('keys') or {}
            if not isinstance(roles, dict) or not isinstance(keys, dict):
                raise RequestValidationError('roles and keys must be objects')
            for role, cfg in roles.items():
                if not isinstance(cfg, dict):
                    raise RequestValidationError(f'role {role}: expected an object')
                if role not in ai_roles.ROLES:
                    raise RequestValidationError(f'unknown AI role {role!r}')
                prov, model = cfg.get('provider'), cfg.get('model')
                if (prov is not None and not isinstance(prov, str)) or (model is not None and not isinstance(model, str)):
                    raise RequestValidationError(f'role {role}: provider and model must be strings')
                if prov and prov.strip() and prov.strip() not in ai_roles.ALL_PROVIDERS:
                    raise RequestValidationError(f'unknown provider {prov.strip()!r}')
                if prov and prov.strip() == 'ollama' and not ai_roles.ollama_enabled():
                    raise RequestValidationError('Ollama is off on this install (OLLAMA_URL is empty)')
                ops.append(lambda r=role, p=prov, m=model: ai_roles.set_role_config(r, p, m))
            for name, raw in keys.items():
                if name not in _KEY_FIELDS:
                    raise RequestValidationError(f'unknown key {name!r}')
                key = _clean_api_key(raw)
                if key is not False:
                    ops.append(lambda n=_KEY_FIELDS[name], k=key: set_secret(n, k))
            if 'classifier_provider' in data:
                v = str(data.get('classifier_provider') or 'auto').strip().lower()
                if v not in classifier.PROVIDERS + ('auto',):
                    raise RequestValidationError(f'unknown classifier provider {v!r}')
                ops.append(lambda v=v: set_app_setting(classifier.SETTING_PROVIDER, None if v == 'auto' else v))
            if 'jev_model' in data:
                jm = str(data.get('jev_model') or '').strip() or None
                ops.append(lambda jm=jm: set_app_setting(classifier.SETTING_JEV_MODEL, jm))
        except RequestValidationError as e:
            return jsonify({'error': e.public_message}), 400
        for op in ops:
            op()
        actor = int(get_jwt_identity())
        logger.info(
            "Admin %s updated AI providers (roles=%s, keys=%s, classifier=%s)",
            actor, safe_log_value(list((data.get('roles') or {}).keys())),
            safe_log_value(list((data.get('keys') or {}).keys())),
            safe_log_value(data.get('classifier_provider')),
        )

    snap = ai_roles.settings_snapshot()
    snap['classifier'] = classifier.status()
    snap['embedding_model'] = configured_embedding_model()
    return jsonify(snap), 200


@bp.route('/ai-providers/test', methods=['POST'])
@require_admin()
def ai_providers_test():
    """Admin: tiny real request to one provider with the stored key; never returns the key."""
    from services.ai_roles import test_provider

    data = request.get_json(silent=True) or {}
    return jsonify(test_provider(str(data.get('provider') or ''), (data.get('model') or '').strip() or None)), 200


@bp.route('/classifier/test', methods=['POST'])
@require_admin()
def classifier_test():
    """Admin: classify a sample text with one classifier provider (no fallback)."""
    import time as _time
    from services import classifier

    data = request.get_json(silent=True) or {}
    name = str(data.get('provider') or classifier.resolve_provider_name()).strip().lower()
    if name == 'auto':
        name = classifier.resolve_provider_name('auto')
    if name not in classifier.PROVIDERS:
        return jsonify({'ok': False, 'detail': f'unknown provider {name!r}'}), 400
    text = str(data.get('text') or '*draws her knife and hisses at the Prince*')[:2000]
    t0 = _time.monotonic()
    try:
        res = classifier.build_provider(name).classify(text, {'room': 'OOC'})
        return jsonify({'ok': True, 'provider': name, 'result': res,
                        'ms': int((_time.monotonic() - t0) * 1000)}), 200
    except Exception as e:  # noqa: BLE001
        # Exception text stays in the logs; the admin sees a fixed message.
        logger.warning("Classifier test with %s failed: %s", safe_log_value(name), safe_log_value(e))
        return jsonify({'ok': False, 'provider': name,
                        'detail': 'Classifier test failed; see the backend logs for details.',
                        'ms': int((_time.monotonic() - t0) * 1000)}), 200


@bp.route('/embeddings', methods=['GET'])
@require_admin()
def embeddings_info():
    """Admin: configured embedding model + each ChromaDB collection's model/dimension (read-only)."""
    from services.rag_service import connect_chroma
    from services.vector_store import embeddings_status

    try:
        return jsonify(embeddings_status(connect_chroma({}))), 200
    except Exception as e:  # noqa: BLE001
        logger.error('ChromaDB unavailable: %s', e)
        return jsonify({'error': 'ChromaDB unavailable'}), 503


@bp.route('/embeddings/reembed', methods=['POST'])
@require_admin()
def embeddings_reembed():
    """Admin: rebuild collections embedded with another model (idempotent; force = all)."""
    from services.rag_service import connect_chroma
    from services.vector_store import reembed_collections

    data = request.get_json(silent=True) or {}
    try:
        report = reembed_collections(connect_chroma({}), force=bool(data.get('force')))
    except Exception as e:  # noqa: BLE001
        logger.error("Re-embed failed: %s", e)
        logger.error('Re-embed failed: %s', e)
        return jsonify({'error': 'Re-embed failed'}), 503
    logger.info("Admin %s ran re-embed: %s", get_jwt_identity(), report)
    return jsonify(report), 200


@bp.route('/lm-studio/models', methods=['GET'])
@require_admin()
def list_lm_studio_models_admin():
    """List models from LM Studio OpenAI + native APIs (admin only)."""
    import requests as req

    base = (os.environ.get('LM_STUDIO_URL') or 'http://localhost:1234').rstrip('/')
    ak = (os.environ.get('LM_STUDIO_API_KEY') or '').strip()
    hdrs = {'Content-Type': 'application/json'}
    if ak:
        hdrs['Authorization'] = f'Bearer {ak}'
    openai_data = []
    native_data = []
    err = None
    try:
        r = req.get(f'{base}/v1/models', timeout=15, headers=hdrs)
        if r.status_code == 200:
            openai_data = r.json().get('data') or []
        else:
            err = f'GET /v1/models: {r.status_code}'
    except Exception as e:
        logger.warning("LM Studio GET /v1/models failed: %s", e)
        err = 'LM Studio is not reachable (see the backend logs for details)'
    try:
        r2 = req.get(f'{base}/api/v1/models', timeout=15, headers=hdrs)
        if r2.status_code == 200:
            native_data = r2.json().get('models') or []
    except Exception:
        pass
    return jsonify({
        'lm_studio_url': base,
        'openai_models': openai_data,
        'native_models': native_data,
        'error': err,
    }), 200


@bp.route('/users/<int:user_id>/delete-account', methods=['POST'])
@require_admin()
def delete_user_account_preserve_chats(user_id):
    """Remove a player account and all their characters; keep location chat rows (reassign to archive user)."""
    from services.user_account_delete import delete_player_account_preserving_chats

    try:
        admin_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid admin session'}), 401

    db = get_db()
    try:
        ok, err, stats = delete_player_account_preserving_chats(db, user_id, admin_id)
        if not ok:
            return jsonify({'error': err or 'Delete failed'}), 400
        return jsonify({
            'message': 'User and characters removed. Location chat history is preserved under the archive account.',
            'stats': stats,
        }), 200
    except Exception as e:
        logger.error(f"delete_user_account_preserve_chats: {e}")
        return jsonify({'error': 'Server error during account deletion'}), 500
    finally:
        db.close()


# ---------------------------------------------------------------------------------------------
# Login lockouts + auth audit (v0.9 phase 5; docs/SECURITY_MODEL.md)
# ---------------------------------------------------------------------------------------------

@bp.route('/auth/unlock', methods=['POST'])
@require_admin()
def unlock_login():
    """Clear failed-login counters/locks for a username and/or an IP address."""
    from services.app_security import get_throttle

    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip()[:150]
    try:
        # One exact address: the store deletes by glob pattern, so "*" must never get through.
        ip = parse_ip(data.get('ip'))
    except RequestValidationError as e:
        return jsonify({'error': e.public_message}), 400
    if not username and not ip:
        return jsonify({'error': 'username or ip required'}), 400
    throttle = get_throttle()
    cleared = 0
    if username:
        cleared += throttle.unlock_account(username)
    if ip:
        cleared += throttle.unlock_ip(ip)
    admin_id = int(get_jwt_identity())
    log_moderation_action(None, admin_id, 'auth_unlock', {'username': username or None, 'ip': ip or None,
                                                          'keys_cleared': cleared})
    return jsonify({'message': 'Unlocked', 'keys_cleared': cleared}), 200


@bp.route('/auth-events', methods=['GET'])
@require_admin()
def list_auth_events():
    """Auth audit rows (logins, failures, lockouts, logouts, refresh reuse), newest first.

    Query: limit (1-500, default 100), offset, user_id, username (exact, any case), event, ip.
    Returns {events, limit, offset, has_more}; details carry only non-secret fields.
    """
    try:
        query = parse_auth_events_query(request.args)
    except RequestValidationError as e:
        return jsonify({'error': e.public_message}), 400
    sql, params = build_auth_events_sql(query)
    db = get_db()
    try:
        cursor = db.cursor()
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    finally:
        db.close()
    has_more = len(rows) > query['limit']
    out = [public_auth_event(dict(r)) for r in rows[:query['limit']]]
    return jsonify({'events': out, 'limit': query['limit'], 'offset': query['offset'],
                    'has_more': has_more}), 200


# ---- Backups (docs/BACKUPS.md): back up now, list, download, delete. Restore is only done with
# scripts/sr-backup.sh on the server.

@bp.route('/backups', methods=['GET'])
@require_admin()
def admin_backups_list():
    from services import backups
    return jsonify({
        'backups': backups.list_backups(),
        'status': backups.status(),
        'can_create': backups.can_create(),
        'install': backups.mode(),
        'nightly': backups.nightly_on(),
        'keep': backups._keep(),
    }), 200


@bp.route('/backups', methods=['POST'])
@require_admin()
def admin_backups_create():
    from services import backups
    if not backups.can_create():
        return jsonify({'error': 'On this install, make backups with scripts/sr-backup.sh on the server'}), 409
    if not backups.start_create('manual'):
        return jsonify({'error': 'A backup is already running'}), 409
    log_moderation_action(None, int(get_jwt_identity()), 'backup_create', {})
    return jsonify({'started': True}), 202


@bp.route('/backups/<name>/download', methods=['GET'])
@require_admin()
def admin_backups_download(name):
    from flask import send_file
    from services import backups
    p = backups.path_of(name)
    if not p or not backups.downloadable(name):
        return jsonify({'error': 'Not found'}), 404
    log_moderation_action(None, int(get_jwt_identity()), 'backup_download', {'name': name})
    return send_file(p, as_attachment=True, download_name=name, mimetype='application/x-tar')


@bp.route('/backups/<name>', methods=['DELETE'])
@require_admin()
def admin_backups_delete(name):
    from services import backups
    if not backups.delete(name):
        return jsonify({'error': 'Not found'}), 404
    log_moderation_action(None, int(get_jwt_identity()), 'backup_delete', {'name': name})
    return jsonify({'deleted': name}), 200
