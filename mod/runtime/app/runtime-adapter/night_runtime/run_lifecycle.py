"""Journal confirmed run boundaries without deriving facts from game observations.

The caller is responsible for authenticating the account/save namespace and
establishing that each boundary and any continued run refer to the same game
session. Local journal state alone is not evidence about the running game.
The returned run IDs are compatible with the existing ``run:<uuid>`` format.
"""
import uuid

from .protocol import Rejected


class RunLifecycle:
    def __init__(self, store):
        self.store = store
        # Do not implicitly commit an enclosing transaction or another component's work.
        if store.db.in_transaction:
            raise Rejected('lifecycle_init_inside_transaction')
        with store.transaction():
            store.db.execute('''CREATE TABLE IF NOT EXISTS lifecycle_runs (
                run_id TEXT PRIMARY KEY, account TEXT NOT NULL, save_namespace TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('active','ended')))
            ''')
            store.db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS lifecycle_one_active
                ON lifecycle_runs(account,save_namespace) WHERE state='active'
            ''')
            store.db.execute('''CREATE TABLE IF NOT EXISTS lifecycle_boundaries (
                account TEXT NOT NULL, save_namespace TEXT NOT NULL, boundary_id TEXT NOT NULL,
                kind TEXT NOT NULL, requested_run TEXT, run_id TEXT NOT NULL REFERENCES lifecycle_runs(run_id),
                PRIMARY KEY(account,save_namespace,boundary_id))
            ''')
            columns = {row['name'] for row in store.db.execute('PRAGMA table_info(lifecycle_boundaries)')}
            if 'expected_previous_run' not in columns:
                store.db.execute('ALTER TABLE lifecycle_boundaries ADD COLUMN expected_previous_run TEXT')

    @staticmethod
    def _text(value, name):
        if not isinstance(value, str) or not value.strip():
            raise Rejected('lifecycle_' + name + '_unavailable')
        return value

    def current(self, account, save_namespace):
        """Read the locally active run, not proof that a game session continues."""
        account = self._text(account, 'account')
        save_namespace = self._text(save_namespace, 'save_namespace')
        row = self.store.db.execute(
            "SELECT run_id,state FROM lifecycle_runs WHERE account=? AND save_namespace=? AND state='active'",
            (account, save_namespace)).fetchone()
        return dict(row) if row else None

    def apply(self, kind, account, save_namespace, boundary_id, *, run_id=None, expected_previous_run=None):
        """Apply one caller-confirmed start, continuation, or end atomically.

        Boundary IDs must be stable across retransmissions and unique for
        different boundaries within an account/save namespace. ``continue``
        and ``end`` require an independently established matching run ID.
        A caller-confirmed fresh ``start`` may replace an active run only
        when ``expected_previous_run`` matches it exactly. This parameter
        does not itself prove a fresh start.
        Exact duplicates return the run's *current* state, so replaying an old
        start after an end cannot masquerade as an active run.
        """
        if kind not in ('start', 'continue', 'end'):
            raise Rejected('lifecycle_boundary_kind')
        account = self._text(account, 'account')
        save_namespace = self._text(save_namespace, 'save_namespace')
        boundary_id = self._text(boundary_id, 'boundary_id')
        if kind == 'start':
            if run_id is not None:
                raise Rejected('lifecycle_start_must_not_supply_run')
            if expected_previous_run is not None:
                expected_previous_run = self._text(expected_previous_run, 'expected_previous_run')
        else:
            if expected_previous_run is not None:
                raise Rejected('lifecycle_expected_previous_only_for_start')
            run_id = self._text(run_id, 'run_id')
        db = self.store.db
        with self.store.transaction():
            prior = db.execute('''SELECT kind,requested_run,run_id,expected_previous_run FROM lifecycle_boundaries
                WHERE account=? AND save_namespace=? AND boundary_id=?''',
                (account, save_namespace, boundary_id)).fetchone()
            if prior:
                if (prior['kind'] != kind or prior['requested_run'] != run_id or
                        prior['expected_previous_run'] != expected_previous_run):
                    raise Rejected('lifecycle_boundary_conflict')
                saved = db.execute('SELECT state FROM lifecycle_runs WHERE run_id=?', (prior['run_id'],)).fetchone()
                return dict(run_id=prior['run_id'], state=saved['state'], duplicate=True)
            active = db.execute('''SELECT run_id FROM lifecycle_runs
                WHERE account=? AND save_namespace=? AND state='active' ''',
                (account, save_namespace)).fetchone()
            if kind == 'start':
                if active and expected_previous_run is None:
                    raise Rejected('lifecycle_active_run_conflict')
                if expected_previous_run is not None:
                    if not active or active['run_id'] != expected_previous_run:
                        raise Rejected('lifecycle_previous_run_mismatch')
                    db.execute("UPDATE lifecycle_runs SET state='ended' WHERE run_id=?", (expected_previous_run,))
                selected = 'run:' + str(uuid.uuid4())
                db.execute('INSERT INTO lifecycle_runs VALUES(?,?,?,?)',
                           (selected, account, save_namespace, 'active'))
                state = 'active'
            else:
                selected = run_id
                known = db.execute('SELECT account,save_namespace,state FROM lifecycle_runs WHERE run_id=?',
                                   (selected,)).fetchone()
                if not known:
                    raise Rejected('lifecycle_run_unknown')
                if (known['account'], known['save_namespace']) != (account, save_namespace):
                    raise Rejected('lifecycle_namespace_conflict')
                if known['state'] != 'active' or not active or active['run_id'] != selected:
                    raise Rejected('lifecycle_run_not_active')
                state = 'ended' if kind == 'end' else 'active'
                if kind == 'end':
                    db.execute("UPDATE lifecycle_runs SET state='ended' WHERE run_id=?", (selected,))
            db.execute('''INSERT INTO lifecycle_boundaries
                (account,save_namespace,boundary_id,kind,requested_run,run_id,expected_previous_run)
                VALUES(?,?,?,?,?,?,?)''',
                (account, save_namespace, boundary_id, kind, run_id, selected, expected_previous_run))
            return dict(run_id=selected, state=state, duplicate=False)
