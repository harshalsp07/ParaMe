from pathlib import Path
import importlib
import re
import sys

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

MIGRATIONS_DIR = BACKEND_DIR / "db" / "migrations"


class FakeTransaction:
    def __init__(self, conn: "FakeAsyncConnection"):
        self._conn = conn
        self._snapshot: set[str] | None = None
        self._events_snapshot: int = 0

    async def __aenter__(self):
        self._snapshot = set(self._conn.applied_versions)
        self._events_snapshot = len(self._conn.applied_sql)
        self._conn.tx_depth += 1
        self._conn.tx_count += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._conn.tx_depth -= 1
        if exc_type is not None:
            self._conn.applied_versions = set(self._snapshot or ())
            del self._conn.applied_sql[self._events_snapshot :]
            self._conn.rollbacks += 1
        else:
            self._conn.commits += 1
        return False


class FakeAsyncConnection:
    def __init__(
        self,
        initial_versions: set[str] | None = None,
        fail_on_substring: str | None = None,
    ):
        self.applied_versions: set[str] = set(initial_versions or ())
        self.fail_on_substring = fail_on_substring
        self.ddl_calls: list[str] = []
        self.applied_sql: list[tuple[str, int]] = []
        self.tx_depth = 0
        self.tx_count = 0
        self.commits = 0
        self.rollbacks = 0

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)

    async def execute(self, sql: str, *args):
        normalized = " ".join(sql.split()).upper()
        if normalized.startswith("CREATE TABLE IF NOT EXISTS SCHEMA_MIGRATIONS"):
            self.ddl_calls.append(sql)
            return "CREATE TABLE"
        if normalized.startswith("INSERT INTO SCHEMA_MIGRATIONS"):
            assert len(args) == 1
            assert self.tx_depth >= 1, "version insert must happen inside a transaction"
            self.applied_versions.add(args[0])
            return "INSERT 0 1"
        if self.fail_on_substring and self.fail_on_substring in sql:
            raise RuntimeError(f"simulated failure on {self.fail_on_substring}")
        assert self.tx_depth >= 1, "migration SQL must run inside a transaction"
        self.applied_sql.append((sql, self.tx_depth))
        return "OK"

    async def fetch(self, sql: str, *args):
        assert "FROM schema_migrations" in sql
        return [{"version": v} for v in sorted(self.applied_versions)]


def test_migrations_idempotent_and_pgbouncer_args(monkeypatch):
    from db import migrate, session

    assert migrate.discover_migrations() == [
        "0001_init.sql",
        "0002_digital_self.sql",
        "0003_usage_ledger_unique.sql",
        "0004_better_auth.sql",
        "0005_latency_breakdown.sql",
        "0006_connectors_and_temporal_memory.sql",
        "0007_multitenancy_consent_and_billing.sql",
        "0008_memory_os_and_identity.sql",
        "0009_turnledger_sessions.sql",
        "0010_billing_credits_devices_privacy.sql",
        "0011_rls_app_role_policies.sql",
        "0012_api_key_expiry_and_dead_letters.sql",
        "0013_dead_letter_backoff_and_worker.sql",
        "0014_memory_os_v3_beliefs_and_relationships.sql",
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
        "0019_public_postcard_stage_rls.sql",
        "0020_public_assets_pulse_rls.sql",
    ]

    assert (
        session.normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )
    assert (
        session.normalize_database_url("postgresql://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )
    assert (
        session.normalize_database_url("postgres://u:p@ep-pooler.neon.tech/neondb?sslmode=require")
        == "postgresql+asyncpg://u:p@ep-pooler.neon.tech/neondb?ssl=require"
    )
    assert (
        session.normalize_database_url(
            "postgresql://u:p@ep-pooler.neon.tech/neondb?sslmode=require&channel_binding=require"
        )
        == "postgresql+asyncpg://u:p@ep-pooler.neon.tech/neondb?ssl=require"
    )
    assert (
        session.normalize_database_url("postgresql+asyncpg://u:p@host:5432/db?ssl=verify-full")
        == "postgresql+asyncpg://u:p@host:5432/db?ssl=verify-full"
    )
    assert (
        session.normalize_database_url("sqlite+aiosqlite:///:memory:")
        == "sqlite+aiosqlite:///:memory:"
    )

    orig_engine = session.engine
    orig_session_local = session.AsyncSessionLocal
    orig_get_db = session.get_db
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@ep-pooler.neon.tech/neondb?sslmode=require")
    try:
        reloaded = importlib.reload(session)
        assert reloaded.engine.url.drivername == "postgresql+asyncpg"
        assert reloaded.engine.url.query.get("ssl") == "require"
        assert "sslmode" not in reloaded.engine.url.query

        pool = reloaded.engine.pool
        assert pool.size() == 5
        assert pool._max_overflow == 3
        assert pool._pre_ping is False
        assert pool._recycle == 180

        captured = {}

        def fake_create_async_engine(url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            return object()

        monkeypatch.setattr(reloaded, "create_async_engine", fake_create_async_engine)
        reloaded.build_engine("postgres://user:pass@ep-pooler.neon.tech/neondb?sslmode=require")
        assert captured["url"] == "postgresql+asyncpg://user:pass@ep-pooler.neon.tech/neondb?ssl=require"
        assert captured["kwargs"]["pool_size"] == 5
        assert captured["kwargs"]["max_overflow"] == 3
        assert captured["kwargs"]["pool_pre_ping"] is False
        assert captured["kwargs"]["pool_recycle"] == 180
        assert captured["kwargs"]["connect_args"] == {
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
        }

        captured.clear()
        reloaded.build_engine("sqlite+aiosqlite:///:memory:")
        assert captured["url"] == "sqlite+aiosqlite:///:memory:"
        assert captured["kwargs"]["connect_args"] == {}
    finally:
        monkeypatch.undo()
        session.engine = orig_engine
        session.AsyncSessionLocal = orig_session_local
        session.get_db = orig_get_db


def test_to_asyncpg_dsn():
    from asyncpg.connect_utils import _parse_connect_dsn_and_args
    from db import migrate

    dsn_neon = migrate.to_asyncpg_dsn(
        "postgres://u:p@ep-pooler.neon.tech/db?sslmode=require&channel_binding=require&prepared_statement_cache_size=0"
    )
    assert dsn_neon == "postgresql://u:p@ep-pooler.neon.tech/db?sslmode=require"

    dsn_from_sa = migrate.to_asyncpg_dsn(
        "postgresql+asyncpg://u:p@ep-pooler.neon.tech/db?ssl=require"
    )
    assert dsn_from_sa == "postgresql://u:p@ep-pooler.neon.tech/db?sslmode=require"

    _, params = _parse_connect_dsn_and_args(
        dsn=dsn_from_sa,
        host=None,
        port=None,
        user=None,
        password=None,
        passfile=None,
        database=None,
        ssl=None,
        direct_tls=None,
        server_settings=None,
        target_session_attrs=None,
        krbsrvname=None,
        gsslib=None,
    )
    assert params.sslmode.name == "require"
    assert params.server_settings is None

    assert (
        migrate.to_asyncpg_dsn("postgresql+asyncpg://u:p@localhost:5432/db")
        == "postgresql://u:p@localhost:5432/db"
    )


@pytest.mark.asyncio
async def test_apply_migrations_idempotent_and_transaction_per_file():
    from db import migrate

    conn = FakeAsyncConnection()

    first = await migrate.apply_migrations(conn)
    assert first == [
        "0001_init.sql",
        "0002_digital_self.sql",
        "0003_usage_ledger_unique.sql",
        "0004_better_auth.sql",
        "0005_latency_breakdown.sql",
        "0006_connectors_and_temporal_memory.sql",
        "0007_multitenancy_consent_and_billing.sql",
        "0008_memory_os_and_identity.sql",
        "0009_turnledger_sessions.sql",
        "0010_billing_credits_devices_privacy.sql",
        "0011_rls_app_role_policies.sql",
        "0012_api_key_expiry_and_dead_letters.sql",
        "0013_dead_letter_backoff_and_worker.sql",
        "0014_memory_os_v3_beliefs_and_relationships.sql",
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
        "0019_public_postcard_stage_rls.sql",
        "0020_public_assets_pulse_rls.sql",
    ]
    assert len(conn.ddl_calls) == 1
    assert conn.tx_count == 20
    assert conn.commits == 20
    assert conn.rollbacks == 0
    assert conn.applied_versions == {
        "0001_init.sql",
        "0002_digital_self.sql",
        "0003_usage_ledger_unique.sql",
        "0004_better_auth.sql",
        "0005_latency_breakdown.sql",
        "0006_connectors_and_temporal_memory.sql",
        "0007_multitenancy_consent_and_billing.sql",
        "0008_memory_os_and_identity.sql",
        "0009_turnledger_sessions.sql",
        "0010_billing_credits_devices_privacy.sql",
        "0011_rls_app_role_policies.sql",
        "0012_api_key_expiry_and_dead_letters.sql",
        "0013_dead_letter_backoff_and_worker.sql",
        "0014_memory_os_v3_beliefs_and_relationships.sql",
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
        "0019_public_postcard_stage_rls.sql",
        "0020_public_assets_pulse_rls.sql",
    }
    assert len(conn.applied_sql) == 20

    second = await migrate.apply_migrations(conn)
    assert second == []
    assert conn.tx_count == 20
    assert conn.commits == 20
    assert len(conn.applied_sql) == 20

    partial_conn = FakeAsyncConnection(initial_versions={"0001_init.sql"})
    partial = await migrate.apply_migrations(partial_conn)
    assert partial == [
        "0002_digital_self.sql",
        "0003_usage_ledger_unique.sql",
        "0004_better_auth.sql",
        "0005_latency_breakdown.sql",
        "0006_connectors_and_temporal_memory.sql",
        "0007_multitenancy_consent_and_billing.sql",
        "0008_memory_os_and_identity.sql",
        "0009_turnledger_sessions.sql",
        "0010_billing_credits_devices_privacy.sql",
        "0011_rls_app_role_policies.sql",
        "0012_api_key_expiry_and_dead_letters.sql",
        "0013_dead_letter_backoff_and_worker.sql",
        "0014_memory_os_v3_beliefs_and_relationships.sql",
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
        "0019_public_postcard_stage_rls.sql",
        "0020_public_assets_pulse_rls.sql",
    ]
    assert partial_conn.tx_count == 19
    assert partial_conn.commits == 19
    assert partial_conn.applied_versions == {
        "0001_init.sql",
        "0002_digital_self.sql",
        "0003_usage_ledger_unique.sql",
        "0004_better_auth.sql",
        "0005_latency_breakdown.sql",
        "0006_connectors_and_temporal_memory.sql",
        "0007_multitenancy_consent_and_billing.sql",
        "0008_memory_os_and_identity.sql",
        "0009_turnledger_sessions.sql",
        "0010_billing_credits_devices_privacy.sql",
        "0011_rls_app_role_policies.sql",
        "0012_api_key_expiry_and_dead_letters.sql",
        "0013_dead_letter_backoff_and_worker.sql",
        "0014_memory_os_v3_beliefs_and_relationships.sql",
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
        "0019_public_postcard_stage_rls.sql",
        "0020_public_assets_pulse_rls.sql",
    }


@pytest.mark.asyncio
async def test_apply_migrations_rolls_back_on_error(tmp_path: Path):
    from db import migrate

    (tmp_path / "0001_ok.sql").write_text("CREATE TABLE IF NOT EXISTS t1 (id int);", encoding="utf-8")
    (tmp_path / "0002_boom.sql").write_text("SELECT BOOM;", encoding="utf-8")
    (tmp_path / "0003_later.sql").write_text("CREATE TABLE IF NOT EXISTS t3 (id int);", encoding="utf-8")

    conn = FakeAsyncConnection(fail_on_substring="BOOM")
    with pytest.raises(RuntimeError, match="BOOM"):
        await migrate.apply_migrations(conn, migrations_dir=tmp_path)

    assert conn.applied_versions == {"0001_ok.sql"}
    assert conn.tx_count == 2
    assert conn.commits == 1
    assert conn.rollbacks == 1
    assert len(conn.applied_sql) == 1
    assert "t1" in conn.applied_sql[0][0]


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\n]*", "", sql)
    return sql


def test_sql_lint_migrations():
    sql_0001 = _strip_sql_comments((MIGRATIONS_DIR / "0001_init.sql").read_text(encoding="utf-8"))
    sql_0002 = _strip_sql_comments((MIGRATIONS_DIR / "0002_digital_self.sql").read_text(encoding="utf-8"))
    sql_0003 = _strip_sql_comments((MIGRATIONS_DIR / "0003_usage_ledger_unique.sql").read_text(encoding="utf-8"))

    for name, sql in [
        ("0001_init.sql", sql_0001),
        ("0002_digital_self.sql", sql_0002),
        ("0003_usage_ledger_unique.sql", sql_0003),
    ]:
        if name != "0003_usage_ledger_unique.sql":
            create_tables = re.findall(r"CREATE\s+TABLE\b[^\n(]*", sql, flags=re.IGNORECASE)
            assert create_tables, f"{name} should define tables"
            for stmt in create_tables:
                assert "IF NOT EXISTS" in stmt.upper(), f"{name} missing IF NOT EXISTS in: {stmt}"

        create_indexes = re.findall(r"CREATE\s+(?:UNIQUE\s+)?INDEX\b[^\n;]*", sql, flags=re.IGNORECASE)
        for stmt in create_indexes:
            assert "IF NOT EXISTS" in stmt.upper(), f"{name} missing IF NOT EXISTS in: {stmt}"
            assert "CONCURRENTLY" not in stmt.upper(), f"{name} cannot use CONCURRENTLY inside transaction"

    # Base tables preserved in 0001_init.sql
    for table in ("personas", "persona_memories", "voice_samples", "conversation_logs", "takeover_sessions"):
        assert re.search(rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{table}\b", sql_0001, flags=re.IGNORECASE)
    assert "clerk_user_id" in sql_0001

    # No unguarded vector(768) regressions in 0002_digital_self.sql
    assert re.search(r"\bvector\s*\(\s*768\s*\)", sql_0002, flags=re.IGNORECASE) is None

    # halfvec(768) and halfvec_cosine_ops appear only inside a guarded pgvector >= 0.7.0 DO $$ block
    do_blocks = re.findall(r"DO\s+\$\$.*?\$\$;", sql_0002, flags=re.IGNORECASE | re.DOTALL)
    halfvec_blocks = [b for b in do_blocks if "halfvec" in b.lower()]
    assert len(halfvec_blocks) == 1
    guard = halfvec_blocks[0]
    assert "pg_extension" in guard
    assert "extname = 'vector'" in guard
    assert re.search(r"minor_ver\s*>=\s*7", guard)
    assert re.search(r"DROP\s+INDEX\s+IF\s+EXISTS\s+idx_persona_memories_vector", guard, flags=re.IGNORECASE)
    assert "halfvec(768)" in guard
    assert "halfvec_cosine_ops" in guard

    sql_0002_without_do = re.sub(r"DO\s+\$\$.*?\$\$;", "", sql_0002, flags=re.IGNORECASE | re.DOTALL)
    assert "halfvec" not in sql_0002_without_do.lower()

    # Required additions and tables in 0002_digital_self.sql
    assert re.search(r"GENERATED\s+ALWAYS\s+AS\s*\(\s*to_tsvector\s*\(\s*'english'\s*,\s*narrative_text\s*\)\s*\)\s*STORED", sql_0002, flags=re.IGNORECASE)
    assert re.search(r"USING\s+gin\s*\(\s*fts\s*\)", sql_0002, flags=re.IGNORECASE)

    for col in ("active_avatar_id", "active_voice_version", "consent_verified_at", "consent_embedding_key"):
        assert re.search(rf"ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+{col}\b", sql_0002, flags=re.IGNORECASE)
    assert "fk_personas_active_avatar" in sql_0002

    for table in ("avatars", "voice_models", "songs", "jobs", "usage_ledger", "latency_samples", "voice_takes"):
        assert re.search(rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{table}\b", sql_0002, flags=re.IGNORECASE)

    # Pre-flight ruling #1: iris_key on avatars
    avatars_block = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+avatars\s*\((.*?)\);", sql_0002, flags=re.IGNORECASE | re.DOTALL)
    assert avatars_block is not None
    assert re.search(r"\biris_key\s+text\b", avatars_block.group(1), flags=re.IGNORECASE)
    assert re.search(r"UNIQUE\s*\(\s*persona_id\s*,\s*version\s*\)", avatars_block.group(1), flags=re.IGNORECASE)

    # songs must include expressions_key and 'animating' status
    songs_block = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+songs\s*\((.*?)\);", sql_0002, flags=re.IGNORECASE | re.DOTALL)
    assert songs_block is not None
    assert re.search(r"\bexpressions_key\s+text\b", songs_block.group(1), flags=re.IGNORECASE)
    for status in ("queued", "lyrics", "composing", "separating", "converting", "mixing", "animating", "ready", "failed"):
        assert f"'{status}'" in songs_block.group(1)

    # usage_ledger index on (month, provider)
    assert re.search(r"ON\s+usage_ledger\s*\(\s*month\s*,\s*provider\s*\)", sql_0002, flags=re.IGNORECASE)

    # 0003_usage_ledger_unique.sql partial unique index for idempotent writes
    assert re.search(
        r"CREATE\s+UNIQUE\s+INDEX\s+IF\s+NOT\s+EXISTS\s+idx_usage_ledger_provider_job_id\s+"
        r"ON\s+usage_ledger\s*\(\s*provider\s*,\s*job_id\s*\)\s+"
        r"WHERE\s+job_id\s+IS\s+NOT\s+NULL",
        sql_0003,
        flags=re.IGNORECASE,
    )


def test_schema_sql_matches_all_migrations():
    schema_sql = (BACKEND_DIR / "db" / "schema.sql").read_text(encoding="utf-8")
    schema_tables = {
        m.group(1).strip('"').lower()
        for m in re.finditer(
            r"CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+([a-zA-Z0-9_.\"]+)",
            schema_sql,
            flags=re.IGNORECASE,
        )
    }
    expected_tables: set[str] = set()
    for mig in sorted(MIGRATIONS_DIR.glob("*.sql")):
        mig_sql = mig.read_text(encoding="utf-8")
        assert f"Source migration: {mig.name}" in schema_sql, (
            f"backend/db/schema.sql missing migration {mig.name}"
        )
        for m in re.finditer(
            r"CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+([a-zA-Z0-9_.\"]+)",
            mig_sql,
            flags=re.IGNORECASE,
        ):
            expected_tables.add(m.group(1).strip('"').lower())

    missing = sorted(expected_tables - schema_tables)
    assert not missing, f"backend/db/schema.sql missing tables: {missing}"

    mig_nums = sorted(
        int(m.group(1))
        for mig in MIGRATIONS_DIR.glob("*.sql")
        if (m := re.match(r"^(\d+)_", mig.name))
    )
    first_num = f"{mig_nums[0]:04d}"
    last_num = f"{mig_nums[-1]:04d}"
    header_match = re.search(
        r"DATABASE SCHEMA\s*\((\d{4})\s*-\s*(\d{4})\)",
        schema_sql,
    )
    assert header_match is not None, "backend/db/schema.sql missing version range banner"
    assert (header_match.group(1), header_match.group(2)) == (first_num, last_num), (
        f"backend/db/schema.sql banner says ({header_match.group(1)} - {header_match.group(2)}), "
        f"expected ({first_num} - {last_num})"
    )
