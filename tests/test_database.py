"""Database tests. They use a temporary file, never your real service_desk.db."""
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import database  # noqa: E402


def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    database.init_db()
    database.init_model_feedback_table()


def add(title="Wifi down", cat="Hardware", conf=90.0, routing="Auto-Categorized"):
    return database.add_ticket("u1", "User One", title, "my laptop cannot connect", cat, "Standard",
                               confidence=conf, routing_status=routing)


def row(ticket_code, column):
    conn = sqlite3.connect(database.DB_PATH)
    value = conn.execute(f"SELECT {column} FROM tickets WHERE ticket_id = ?", (ticket_code,)).fetchone()[0]
    conn.close()
    return value


def test_ticket_ids_are_unique_and_well_formed(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    ids = [add(f"t{i}") for i in range(300)]      # many inserts inside the same second
    assert len(set(ids)) == 300
    assert all(i.startswith("TIC-") and len(i.split("-")) == 4 for i in ids)


def test_new_columns_are_stored(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    code = add(conf=57.5, routing="Pending Verification")
    assert row(code, "confidence") == 57.5
    assert row(code, "routing_status") == "Pending Verification"
    assert row(code, "resolved_at") is None


def test_get_tickets_keeps_the_ten_column_shape_the_app_expects(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    code = add()
    tickets = database.get_tickets()
    assert len(tickets) == 1 and len(tickets[0]) == 10 and tickets[0][1] == code


def test_auto_close_uses_resolution_time_not_creation_time(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    old_but_just_resolved, resolved_long_ago, still_open = add("a"), add("b"), add("c")
    conn = sqlite3.connect(database.DB_PATH)
    long_ago = (datetime.now() - timedelta(days=3)).isoformat(sep=" ")
    conn.execute("UPDATE tickets SET created_at = ?", (long_ago,))   # every ticket was created 3 days ago
    conn.commit()
    pk = {c: conn.execute("SELECT id FROM tickets WHERE ticket_id = ?", (c,)).fetchone()[0]
          for c in (old_but_just_resolved, resolved_long_ago)}
    conn.close()

    database.update_status(pk[old_but_just_resolved], "Resolved")     # resolved just now
    database.update_status(pk[resolved_long_ago], "Resolved")
    conn = sqlite3.connect(database.DB_PATH)
    conn.execute("UPDATE tickets SET resolved_at = ? WHERE id = ?",
                 ((datetime.now() - timedelta(hours=25)).isoformat(sep=" "), pk[resolved_long_ago]))
    conn.commit()
    conn.close()

    database.auto_close_resolved()
    assert row(old_but_just_resolved, "status") == "Resolved"   # the old bug would have closed this one
    assert row(resolved_long_ago, "status") == "Closed"
    assert row(still_open, "status") == "Open"


def test_reopening_clears_the_resolution_time(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    code = add()
    pk = database.get_tickets()[0][0]
    database.update_status(pk, "Resolved")
    assert row(code, "resolved_at") is not None
    database.update_status(pk, "In Progress")
    assert row(code, "resolved_at") is None


def test_review_queue_and_resolution_log_feedback(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    sure = add("sure", routing="Auto-Categorized")
    unsure = add("unsure", cat="Hardware", conf=41.0, routing="Pending Verification")
    queue = database.get_tickets_needing_review()
    assert [q[1] for q in queue] == [unsure]                          # only the uncertain ticket
    pk = queue[0][0]

    assert database.resolve_review(pk, "Access", "Hardware", 41.0)     # agent corrects it
    assert row(unsure, "category") == "Access"
    assert row(unsure, "routing_status") == "Corrected"
    assert database.get_tickets_needing_review() == []

    conn = sqlite3.connect(database.DB_PATH)
    feedback = conn.execute("SELECT ticket_id, predicted_category, actual_category, feedback_type "
                            "FROM model_feedback").fetchall()
    conn.close()
    assert feedback == [(unsure, "Hardware", "Access", "corrected")]
    assert row(sure, "routing_status") == "Auto-Categorized"


def test_migration_adds_columns_to_an_old_database(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT UNIQUE,
        user_id TEXT NOT NULL, user_name TEXT, title TEXT, description TEXT NOT NULL, category TEXT,
        priority TEXT, status TEXT DEFAULT 'Open', created_at TIMESTAMP)""")
    conn.execute("INSERT INTO tickets (ticket_id, user_id, description, status, created_at) "
                 "VALUES ('TIC-101010', 'u', 'old ticket', 'Resolved', '2026-01-01 10:00:00.000000')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(database, "DB_PATH", path)
    database.init_db()
    conn = sqlite3.connect(path)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(tickets)")}
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(tickets)")}
    old_row = conn.execute("SELECT routing_status, resolved_at FROM tickets").fetchone()
    conn.close()
    assert {"confidence", "routing_status", "resolved_at"} <= columns
    assert {"idx_tickets_status", "idx_tickets_user", "idx_tickets_routing"} <= indexes
    assert old_row == ("Auto-Categorized", "2026-01-01 10:00:00.000000")   # resolved_at backfilled