"""Queries for proxy-verdict audit shifts, labels, slips and confirmations."""
from uuid import uuid4

from src.enums import SlipKind, SlipStatus


SHIFT_SUMMARY = "id, desk, sampling_rate, draw_seed, opened_at, opened_by"
ITEM_SUMMARY = "id, shift_id, item_ref, proxy_verdict, sampling_rate, sampled, sampled_at"
SLIP_SUMMARY = """s.id, s.item_id, s.kind, s.stratum, s.status, s.reviewer_id,
    u.username AS reviewer, s.sampling_rate, s.weight, s.reassignments,
    s.outcome, s.settled_at, s.created_at"""
CONFIRMATION_SUMMARY = """c.id, c.kind, c.item_id, c.slip_id, c.reviewer_id,
    u.username AS reviewer, c.source, c.client_key, c.outcome,
    c.saw_proxy_verdict, c.accepted, c.confirmed_at"""


def insert_shift(conn, desk, rate, seed, actor_id):
    return conn.execute(
        f"""INSERT INTO audit_shifts(id, desk, sampling_rate, draw_seed, opened_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING {SHIFT_SUMMARY}""",
        (uuid4(), desk, rate, seed, actor_id),
    ).fetchone()


def retrieve_shift(conn, shift_id, lock=False):
    statement = f"SELECT {SHIFT_SUMMARY} FROM audit_shifts WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (shift_id,)).fetchone()


def latest_shifts(conn, limit, offset):
    return conn.execute(
        f"SELECT {SHIFT_SUMMARY} FROM audit_shifts ORDER BY opened_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def insert_item(conn, shift, item_ref, verdict, sampled):
    return conn.execute(
        """INSERT INTO audit_items(id, shift_id, item_ref, proxy_verdict, sampling_rate, sampled)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4(), shift["id"], item_ref, verdict, shift["sampling_rate"], sampled),
    ).fetchone()


def retrieve_item(conn, item_id, lock=False):
    statement = "SELECT * FROM audit_items WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (item_id,)).fetchone()


def retrieve_item_detail(conn, item_id):
    return conn.execute(
        """SELECT i.*, sh.desk FROM audit_items i
        JOIN audit_shifts sh ON sh.id=i.shift_id WHERE i.id=%s""",
        (item_id,),
    ).fetchone()


def find_item(conn, shift_id, item_ref):
    return conn.execute(
        "SELECT * FROM audit_items WHERE shift_id=%s AND item_ref=%s",
        (shift_id, item_ref),
    ).fetchone()


def items_by_shift(conn, shift_id, limit, offset):
    return conn.execute(
        f"SELECT {ITEM_SUMMARY} FROM audit_items WHERE shift_id=%s ORDER BY sampled_at, id LIMIT %s OFFSET %s",
        (shift_id, limit, offset),
    ).fetchall()


def insert_slip(conn, item_id, kind, stratum, reviewer_id=None, sampling_rate=None, weight=None):
    return conn.execute(
        f"""WITH inserted AS (
            INSERT INTO audit_slips(id, item_id, kind, stratum, reviewer_id, sampling_rate, weight)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
        ) SELECT {SLIP_SUMMARY} FROM inserted s LEFT JOIN users u ON u.id=s.reviewer_id""",
        (uuid4(), item_id, kind, stratum, reviewer_id, sampling_rate, weight),
    ).fetchone()


def insert_complaint(conn, item_id, stratum):
    return conn.execute(
        f"""WITH inserted AS (
            INSERT INTO audit_slips(id, item_id, kind, stratum)
            VALUES (%s,%s,'complaint',%s)
            ON CONFLICT (item_id) WHERE kind='complaint' DO NOTHING
            RETURNING *
        ) SELECT {SLIP_SUMMARY} FROM inserted s LEFT JOIN users u ON u.id=s.reviewer_id""",
        (uuid4(), item_id, stratum),
    ).fetchone()


def retrieve_slip(conn, slip_id, lock=False):
    statement = f"""SELECT {SLIP_SUMMARY} FROM audit_slips s
        LEFT JOIN users u ON u.id=s.reviewer_id WHERE s.id=%s"""
    if lock:
        statement += " FOR UPDATE OF s"
    return conn.execute(statement, (slip_id,)).fetchone()


def retrieve_complaint(conn, item_id):
    return conn.execute(
        f"""SELECT {SLIP_SUMMARY} FROM audit_slips s LEFT JOIN users u ON u.id=s.reviewer_id
        WHERE s.item_id=%s AND s.kind='complaint'""",
        (item_id,),
    ).fetchone()


def slips_for_item(conn, item_id):
    return conn.execute(
        f"""SELECT {SLIP_SUMMARY} FROM audit_slips s
        LEFT JOIN users u ON u.id=s.reviewer_id WHERE s.item_id=%s
        ORDER BY s.created_at, s.id""",
        (item_id,),
    ).fetchall()


def list_slips(conn, status, shift_id, limit, offset):
    clauses = []
    args = []
    if status is not None:
        clauses.append("s.status=%s")
        args.append(status)
    if shift_id is not None:
        clauses.append("i.shift_id=%s")
        args.append(shift_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"""SELECT {SLIP_SUMMARY} FROM audit_slips s
        LEFT JOIN users u ON u.id=s.reviewer_id
        JOIN audit_items i ON i.id=s.item_id
        {where} ORDER BY s.created_at, s.id LIMIT %s OFFSET %s""",
        (*args, limit, offset),
    ).fetchall()


def open_blind(conn, item_id):
    return conn.execute(
        f"""SELECT {SLIP_SUMMARY} FROM audit_slips s LEFT JOIN users u ON u.id=s.reviewer_id
        WHERE s.item_id=%s AND s.kind=%s AND s.status=%s FOR UPDATE OF s""",
        (item_id, SlipKind.BLIND.value, SlipStatus.OPEN.value),
    ).fetchone()


def settle_slip(conn, slip_id, reviewer_id, outcome):
    return conn.execute(
        """UPDATE audit_slips SET status='settled', outcome=%s, settled_at=clock_timestamp(),
            reviewer_id=COALESCE(reviewer_id, %s)
        WHERE id=%s AND status='open' RETURNING id""",
        (outcome, reviewer_id, slip_id),
    ).fetchone()


def reassign_slip(conn, slip_id, reviewer_id):
    conn.execute(
        """UPDATE audit_slips SET reviewer_id=%s, reassignments=reassignments+1
        WHERE id=%s AND status='open'""",
        (reviewer_id, slip_id),
    )


def blind_entries(conn, shift_id=None, desk=None):
    """Blind slips joined to their label and shift, for the weighted estimate."""
    clauses = ["s.kind=%s"]
    args = [SlipKind.BLIND.value]
    if shift_id is not None:
        clauses.append("i.shift_id=%s")
        args.append(shift_id)
    if desk is not None:
        clauses.append("sh.desk=%s")
        args.append(desk)
    return conn.execute(
        f"""SELECT s.id, s.item_id, s.stratum, s.weight, s.status, s.outcome,
            s.reassignments, i.shift_id, sh.desk
        FROM audit_slips s
        JOIN audit_items i ON i.id=s.item_id
        JOIN audit_shifts sh ON sh.id=i.shift_id
        WHERE {' AND '.join(clauses)}
        ORDER BY s.created_at, s.id""",
        tuple(args),
    ).fetchall()


def add_view(conn, item_id, reviewer_id, source, client_key=None):
    return conn.execute(
        f"""WITH inserted AS (
            INSERT INTO audit_confirmations(kind, item_id, reviewer_id, source, client_key)
            VALUES ('view',%s,%s,%s,%s) RETURNING *
        ) SELECT {CONFIRMATION_SUMMARY} FROM inserted c LEFT JOIN users u ON u.id=c.reviewer_id""",
        (item_id, reviewer_id, source, client_key),
    ).fetchone()


def find_view(conn, item_id, reviewer_id, client_key):
    return conn.execute(
        f"""SELECT {CONFIRMATION_SUMMARY} FROM audit_confirmations c
        LEFT JOIN users u ON u.id=c.reviewer_id
        WHERE c.kind='view' AND c.item_id=%s AND c.reviewer_id=%s AND c.client_key=%s""",
        (item_id, reviewer_id, client_key),
    ).fetchone()


def find_complaint_view(conn, item_id, reviewer_id):
    return conn.execute(
        f"""SELECT {CONFIRMATION_SUMMARY} FROM audit_confirmations c
        LEFT JOIN users u ON u.id=c.reviewer_id
        WHERE c.kind='view' AND c.source='complaint' AND c.item_id=%s AND c.reviewer_id=%s""",
        (item_id, reviewer_id),
    ).fetchone()


def has_view(conn, item_id, reviewer_id):
    return conn.execute(
        """SELECT 1 FROM audit_confirmations
        WHERE kind='view' AND item_id=%s AND reviewer_id=%s LIMIT 1""",
        (item_id, reviewer_id),
    ).fetchone() is not None


def view_before(conn, item_id, reviewer_id, sequence):
    """Earliest view confirmation strictly earlier in the confirmation log."""
    return conn.execute(
        """SELECT id FROM audit_confirmations
        WHERE kind='view' AND item_id=%s AND reviewer_id=%s AND id < %s
        ORDER BY id LIMIT 1""",
        (item_id, reviewer_id, sequence),
    ).fetchone()


def add_receipt(conn, slip_id, item_id, reviewer_id, outcome, client_key, saw, accepted):
    return conn.execute(
        f"""WITH inserted AS (
            INSERT INTO audit_confirmations(
                kind, item_id, slip_id, reviewer_id, client_key, outcome, saw_proxy_verdict, accepted)
            VALUES ('receipt',%s,%s,%s,%s,%s,%s,%s) RETURNING *
        ) SELECT {CONFIRMATION_SUMMARY} FROM inserted c LEFT JOIN users u ON u.id=c.reviewer_id""",
        (item_id, slip_id, reviewer_id, client_key, outcome, saw, accepted),
    ).fetchone()


def find_receipt(conn, slip_id, client_key):
    return conn.execute(
        f"""SELECT {CONFIRMATION_SUMMARY} FROM audit_confirmations c
        LEFT JOIN users u ON u.id=c.reviewer_id
        WHERE c.kind='receipt' AND c.slip_id=%s AND c.client_key=%s""",
        (slip_id, client_key),
    ).fetchone()


def classify_receipt(conn, confirmation_id, saw, accepted):
    conn.execute(
        "UPDATE audit_confirmations SET saw_proxy_verdict=%s, accepted=%s WHERE id=%s",
        (saw, accepted, confirmation_id),
    )


def retrieve_confirmation(conn, confirmation_id):
    return conn.execute(
        f"""SELECT {CONFIRMATION_SUMMARY} FROM audit_confirmations c
        LEFT JOIN users u ON u.id=c.reviewer_id WHERE c.id=%s""",
        (confirmation_id,),
    ).fetchone()


def choose_reviewer(conn, item_id, exclude_id):
    """Pick the least-loaded reviewer who has not seen this label's verdict.

    A reviewer who already confirmed a view of the proxy verdict cannot take the
    blind slip, so they are excluded alongside the current holder.
    """
    return conn.execute(
        """SELECT u.id, u.username FROM users u
        LEFT JOIN audit_slips s ON s.reviewer_id=u.id AND s.status='open' AND s.kind='blind'
        WHERE u.role='reviewer' AND u.active AND u.id<>%s
          AND NOT EXISTS (
              SELECT 1 FROM audit_confirmations c
              WHERE c.kind='view' AND c.item_id=%s AND c.reviewer_id=u.id)
        GROUP BY u.id, u.username ORDER BY count(s.id), u.username LIMIT 1""",
        (exclude_id, item_id),
    ).fetchone()


def any_reviewer(conn):
    return conn.execute(
        """SELECT u.id, u.username FROM users u
        LEFT JOIN audit_slips s ON s.reviewer_id=u.id AND s.status='open' AND s.kind='blind'
        WHERE u.role='reviewer' AND u.active
        GROUP BY u.id, u.username ORDER BY count(s.id), u.username LIMIT 1"""
    ).fetchone()


def claim_blind(conn, slip_id, reviewer_id):
    """Assign an unassigned open blind slip, but only to an unexposed reviewer."""
    return conn.execute(
        """UPDATE audit_slips SET reviewer_id=%s
        WHERE id=%s AND status='open' AND reviewer_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM audit_confirmations c
              WHERE c.kind='view' AND c.reviewer_id=%s
                AND c.item_id=audit_slips.item_id)
        RETURNING id""",
        (reviewer_id, slip_id, reviewer_id),
    ).fetchone()
