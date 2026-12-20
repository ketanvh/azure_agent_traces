from app.db import connect, run_migrations


def test_migrations_create_database_and_are_idempotent(tmp_path) -> None:
    db = tmp_path / "app.db"
    connection = connect(db)
    run_migrations(connection)

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert "settings" in tables
    assert "conversation_notes" in tables
    assert "conversation_dataset_overrides" in tables

    run_migrations(connection)
    applied = connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert applied == 2
    connection.close()
