"""
Tests du PLAN de suppression de compte (aucune base requise : le plan est une fonction pure).
Lancer :  python -m unittest tests.test_account_deletion -v
Ils vérifient l'ordre (enfants avant parents), la conservation anonymisée et la sécurité du plan.
Ils NE remplacent PAS un essai réel sur une copie de ta base PostgreSQL (voir PLAN_EXECUTION.md).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import account_deletion as ad  # noqa: E402


def fk(child, ccol, parent='users', pcol='id', notnull=True):
    return dict(child=child, ccol=ccol, notnull=notnull, parent=parent, pcol=pcol)


GRAPH = [
    fk('sessions', 'user_id'),                                   # appartient à l'utilisateur
    fk('projects', 'user_id'),
    fk('project_files', 'project_id', 'projects'),               # dépend d'un projet
    fk('applications', 'job_id', 'jobs'),                        # candidatures reçues par ses offres
    fk('jobs', 'user_id'),
    fk('notifications', 'actor_id', notnull=False),              # « acteur » : on garde la notification d'autrui
    fk('credit_ledger', 'user_id', notnull=False),               # comptabilité : anonymisé
    fk('ai_cost_log', 'user_id', notnull=False),
    fk('users', 'referred_by', notnull=False, parent='users'),   # auto-référence
    fk('comments', 'parent_id', 'comments', notnull=False),      # auto-référence hors users
    fk('comments', 'user_id'),
]


def idx(plan, fragment):
    for i, s in enumerate(plan):
        if fragment in s:
            return i
    raise AssertionError(f'instruction introuvable: {fragment}\n' + '\n'.join(plan))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = ad.build_plan(GRAPH)

    def test_user_row_is_deleted_last(self):
        self.assertTrue(self.plan[-1].startswith('DELETE FROM users WHERE id = :uid'))

    def test_children_before_parents(self):
        self.assertLess(idx(self.plan, 'DELETE FROM project_files'), idx(self.plan, 'DELETE FROM projects'))
        self.assertLess(idx(self.plan, 'DELETE FROM applications'), idx(self.plan, 'DELETE FROM jobs'))

    def test_owned_rows_are_deleted(self):
        for t in ('sessions', 'projects', 'jobs', 'comments'):
            self.assertTrue(any(s.startswith(f'DELETE FROM {t} ') for s in self.plan), t)

    def test_accounting_tables_are_anonymized_not_deleted(self):
        self.assertTrue(any(s.startswith('UPDATE credit_ledger SET user_id = NULL') for s in self.plan))
        self.assertTrue(any(s.startswith('UPDATE ai_cost_log SET user_id = NULL') for s in self.plan))
        self.assertFalse(any(s.startswith('DELETE FROM credit_ledger') for s in self.plan))
        self.assertFalse(any(s.startswith('DELETE FROM ai_cost_log') for s in self.plan))

    def test_other_peoples_references_are_nulled_not_deleted(self):
        self.assertTrue(any(s.startswith('UPDATE notifications SET actor_id = NULL') for s in self.plan))
        self.assertFalse(any(s.startswith('DELETE FROM notifications') for s in self.plan))

    def test_self_references_do_not_loop(self):
        self.assertTrue(any(s.startswith('UPDATE users SET referred_by = NULL') for s in self.plan))
        self.assertTrue(any(s.startswith('UPDATE comments SET parent_id = NULL') for s in self.plan))

    def test_every_statement_targets_only_this_user(self):
        for s in self.plan:
            self.assertIn(':uid', s, s)        # chaque instruction part de l'identifiant de l'utilisateur

    def test_no_duplicate_statements(self):
        self.assertEqual(len(self.plan), len(set(self.plan)))

    def test_cycle_between_tables_terminates(self):
        cyc = [fk('a', 'user_id'), fk('b', 'a_id', 'a'), fk('a', 'b_id', 'b')]
        plan = ad.build_plan(cyc)
        self.assertTrue(plan[-1].startswith('DELETE FROM users'))

    def test_identifier_guard_rejects_sql(self):
        with self.assertRaises(ValueError):
            ad._safe('users; DROP TABLE users')
        self.assertEqual(ad._safe('public.users'), 'public.users')


if __name__ == '__main__':
    unittest.main()
