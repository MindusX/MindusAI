"""
account_deletion.py
===================
SUPPRESSION RÉELLE d'un compte et de toutes ses données dans la base PostgreSQL (droit à l'effacement, RGPD art. 17).

Avant ce module, la route /api/user/delete-account vidait seulement la session : le compte et ses données
restaient dans la base alors que la page annonçait « suppression permanente ».

Fonctionnement
--------------
1. Si l'utilisateur a un abonnement Stripe actif, il est ANNULÉ d'abord (sinon la carte serait débitée pour un
   compte supprimé). Si Stripe refuse, la suppression est interrompue et rien n'est effacé.
2. Le graphe des clés étrangères est lu directement dans PostgreSQL (pg_constraint) : il couvre aussi les tables
   créées en SQL brut. Les tables qui stockent un `user_id` SANS clé étrangère (ex. forge_task_state, site_edit_jobs)
   sont ajoutées.
3. Un plan de suppression est construit : les enfants sont supprimés AVANT les parents, jusqu'à la ligne `users`.
   Tout se passe dans UNE transaction : en cas d'erreur, rien n'est supprimé (rollback).

Règles de conservation
----------------------
  - credit_ledger et ai_cost_log : lignes conservées mais ANONYMISÉES (user_id = NULL) pour la comptabilité et le
    suivi des coûts ; elles ne permettent plus d'identifier la personne.
  - Les enregistrements de facturation chez Stripe sont conservés par Stripe (obligations comptables).
  - Les sites déjà déployés sur les comptes d'hébergement de l'utilisateur (Render, Cloudflare…) lui appartiennent :
    ils ne sont pas supprimés à distance.
"""
import logging
import os
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ROOT_TABLE = 'users'
ROOT_PK = 'id'

# Colonnes qui désignent le PROPRIÉTAIRE ou l'AUTEUR d'une ligne : la ligne est supprimée avec le compte.
OWNER_COLS = {
    'user_id', 'owner_id', 'author_id', 'sender_id', 'recipient_id', 'receiver_id', 'follower_id', 'following_id',
    'candidate_id', 'applicant_id', 'creator_id', 'from_user_id', 'to_user_id', 'blocker_id', 'blocked_id',
    'caller_id', 'callee_id', 'requester_id', 'member_id', 'participant_id', 'reporter_id',
}
# Tables dont les lignes sont conservées SANS lien avec la personne (user_id mis à NULL).
ANONYMIZE_TABLES = {'credit_ledger', 'ai_cost_log'}

_IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_\.\"]*$')


def _safe(name: str) -> str:
    """Les noms viennent du catalogue PostgreSQL ; on refuse malgré tout tout ce qui ressemble à du SQL."""
    if not _IDENT.match(name or ''):
        raise ValueError(f"identifiant SQL refusé: {name!r}")
    return name


# ----------------------------------------------------------------------
# PLAN (fonction pure, testable sans base de données)
# ----------------------------------------------------------------------
def build_plan(fks: List[Dict[str, Any]], root: str = ROOT_TABLE, root_pk: str = ROOT_PK,
               anonymize_tables=ANONYMIZE_TABLES, owner_cols=OWNER_COLS) -> List[str]:
    """
    fks : liste de {'child','ccol','notnull','parent','pcol'}.
    Retourne les instructions SQL (paramètre :uid) dans l'ordre d'exécution : enfants avant parents.
    """
    by_parent = defaultdict(list)
    for f in fks:
        by_parent[f['parent']].append(f)

    stmts: List[str] = []
    seen = set()

    def emit(sql: str) -> None:
        if sql not in seen:
            seen.add(sql)
            stmts.append(sql)

    def purge(table: str, where: str, path: tuple) -> None:
        for f in by_parent.get(table, []):
            child, ccol, notnull, pcol = f['child'], f['ccol'], f['notnull'], f['pcol']
            sub = f"SELECT {pcol} FROM {table} WHERE {where}"
            cond = f"{ccol} IN ({sub})"

            if table == root:
                cond = f"{ccol} = :uid"
                owned = notnull or ccol in owner_cols
                if child in anonymize_tables and not notnull:
                    emit(f"UPDATE {child} SET {ccol} = NULL WHERE {cond}")
                elif owned:
                    purge(child, cond, path + (table,))
                else:
                    emit(f"UPDATE {child} SET {ccol} = NULL WHERE {cond}")
                continue

            if child == table:                      # auto-référence (ex. réponse → message parent)
                if notnull:
                    emit(f"DELETE FROM {child} WHERE {cond}")
                else:
                    emit(f"UPDATE {child} SET {ccol} = NULL WHERE {cond}")
                continue
            if child in path:                       # cycle entre tables : on coupe, la transaction échouera proprement si bloqué
                continue
            if notnull:
                purge(child, cond, path + (table,))
            else:
                emit(f"UPDATE {child} SET {ccol} = NULL WHERE {cond}")

        emit(f"DELETE FROM {table} WHERE {where}")

    purge(root, f"{root_pk} = :uid", ())
    return stmts


# ----------------------------------------------------------------------
# LECTURE DU SCHÉMA (PostgreSQL)
# ----------------------------------------------------------------------
_FK_SQL = """
SELECT con.conrelid::regclass::text  AS child,
       att.attname                   AS ccol,
       att.attnotnull                AS notnull,
       con.confrelid::regclass::text AS parent,
       patt.attname                  AS pcol
FROM pg_constraint con
JOIN pg_attribute att  ON att.attrelid  = con.conrelid  AND att.attnum  = con.conkey[1]
JOIN pg_attribute patt ON patt.attrelid = con.confrelid AND patt.attnum = con.confkey[1]
WHERE con.contype = 'f' AND array_length(con.conkey, 1) = 1
  AND con.connamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())
"""

_PLAIN_USER_ID_SQL = """
SELECT c.table_name, c.column_name, (c.is_nullable = 'NO') AS notnull
FROM information_schema.columns c
JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE'
WHERE c.table_schema = current_schema()
  AND c.column_name = 'user_id'
  AND c.data_type IN ('integer', 'bigint', 'smallint')
"""


def load_fk_graph(session) -> List[Dict[str, Any]]:
    from sqlalchemy import text
    fks = [dict(child=_safe(r[0]), ccol=_safe(r[1]), notnull=bool(r[2]), parent=_safe(r[3]), pcol=_safe(r[4]))
           for r in session.execute(text(_FK_SQL)).fetchall()]
    covered = {(f['child'].split('.')[-1].strip('"'), f['ccol']) for f in fks if f['parent'].split('.')[-1].strip('"') == ROOT_TABLE}
    for table, col, notnull in session.execute(text(_PLAIN_USER_ID_SQL)).fetchall():
        if table == ROOT_TABLE or (table, col) in covered:
            continue
        fks.append(dict(child=_safe(table), ccol=_safe(col), notnull=bool(notnull), parent=ROOT_TABLE, pcol=ROOT_PK))
    return fks


# ----------------------------------------------------------------------
# STRIPE
# ----------------------------------------------------------------------
def cancel_stripe_subscription(user_id: int) -> Dict[str, Any]:
    """Annule l'abonnement Stripe de l'utilisateur. ok=False => ne pas supprimer le compte (sinon facturation fantôme)."""
    try:
        from models import Subscription
        sub = Subscription.query.filter_by(user_id=user_id).first()
        sub_id = getattr(sub, 'stripe_subscription_id', None) if sub else None
        if not sub_id:
            return {'ok': True, 'cancelled': False}
        api_key = os.environ.get('STRIPE_SECRET_KEY')
        if not api_key:
            return {'ok': False, 'error': 'stripe_not_configured'}
        import stripe
        stripe.api_key = api_key
        try:
            stripe.Subscription.cancel(sub_id)
        except Exception as e:
            msg = str(e).lower()
            if 'no such subscription' in msg or 'resource_missing' in msg or 'already been canceled' in msg:
                return {'ok': True, 'cancelled': False}
            logger.error(f"Stripe: annulation impossible pour user {user_id}: {e}")
            return {'ok': False, 'error': 'stripe_cancel_failed'}
        return {'ok': True, 'cancelled': True}
    except Exception as e:
        logger.error(f"cancel_stripe_subscription: {e}")
        return {'ok': False, 'error': 'stripe_cancel_failed'}


# ----------------------------------------------------------------------
# SUPPRESSION
# ----------------------------------------------------------------------
def _notify_deleted(email: str, first_name: str, by_admin: bool) -> None:
    """E-mail de confirmation APRÈS la suppression. Ne bloque et ne fait jamais échouer la suppression."""
    try:
        e = (email or '').strip()
        if not e or '@' not in e or 'noreply' in e.lower() or 'no-reply' in e.lower():
            return
        import mailer
        if mailer.is_configured():
            mailer.send_account_deleted_email(e, first_name, by_admin=by_admin)
    except Exception as ex:
        logger.warning(f"e-mail de suppression non envoyé: {type(ex).__name__}")


def delete_account(user_id: int, by_admin: bool = False) -> Dict[str, Any]:
    """
    Supprime le compte et ses données. Retourne {'success': bool, 'status': http, 'error': code, 'statements': n}.
    Refuse de supprimer le Super Admin (verrouillage de la plateforme).
    """
    from models import db, User
    from sqlalchemy import text

    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return {'success': False, 'status': 400, 'error': 'invalid_user'}

    user = db.session.get(User, user_id) if hasattr(db.session, 'get') else User.query.get(user_id)
    if not user:
        return {'success': False, 'status': 404, 'error': 'user_not_found'}

    try:
        from payments_handlers import is_super_admin
        if is_super_admin(user_id):
            return {'success': False, 'status': 403, 'error': 'super_admin_protected'}
    except Exception:
        pass

    # Coordonnées lues AVANT la suppression : après, la ligne n'existe plus.
    notify_email = (getattr(user, 'custom_email', None) or getattr(user, 'email', None) or '')
    notify_name = ((getattr(user, 'first_name', None) or getattr(user, 'name', None) or getattr(user, 'username', None) or '')
                   .strip().split(' ')[0])

    stripe_res = cancel_stripe_subscription(user_id)
    if not stripe_res.get('ok'):
        return {'success': False, 'status': 502, 'error': stripe_res.get('error', 'stripe_cancel_failed')}

    try:    # le jeton donné à Mindus Forge est révoqué chez GitHub / GitLab (au mieux ; n'empêche jamais la suppression)
        import git_connection
        git_connection.revoke_remote(user_id)
    except Exception as e:
        logger.warning(f"révocation du jeton Git ignorée: {type(e).__name__}")

    try:
        db.session.rollback()                                  # repart d'une transaction propre
        plan = build_plan(load_fk_graph(db.session))
        for sql in plan:
            db.session.execute(text(sql), {'uid': user_id})
        db.session.commit()
        logger.warning(f"🗑️ Compte supprimé définitivement : user_id={user_id} ({len(plan)} instructions)")
        _notify_deleted(notify_email, notify_name, by_admin)
        return {'success': True, 'status': 200, 'statements': len(plan),
                'subscription_cancelled': bool(stripe_res.get('cancelled'))}
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Suppression du compte {user_id} annulée (rollback) : {e}")
        return {'success': False, 'status': 500, 'error': 'deletion_failed'}
