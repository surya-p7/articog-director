"""Explicit PostgreSQL migration command: python -m director.repositories.migrate."""
from __future__ import annotations

import asyncio

from director.core.config import Settings
from director.core.errors import StorageUnavailable
from director.repositories.postgres_schema import (
    CREATE_SCHEMA,
    MIGRATION_1,
    MIGRATION_2,
    MIGRATION_3,
    MIGRATION_4,
    MIGRATION_5,
    MIGRATION_LOCK,
    SCHEMA_VERSION,
    VERSION_QUERY,
)


async def migrate(settings: Settings) -> None:
    import asyncpg

    if settings.storage_backend != "postgres" or settings.database_url is None:
        raise ValueError("Configure PostgreSQL storage before running migrations")
    conn = None
    try:
        conn = await asyncpg.connect(
            settings.database_url.get_secret_value(),
            timeout=settings.database_timeout_s,
            command_timeout=settings.database_timeout_s,
        )
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", MIGRATION_LOCK)
            await conn.execute(CREATE_SCHEMA)
            version = await conn.fetchval(VERSION_QUERY)
            if version is None:
                await conn.execute(MIGRATION_1)
                version = 1
            if version == 1:
                await conn.execute(MIGRATION_2)
                version = 2
            if version == 2:
                await conn.execute(MIGRATION_3)
                version = 3
            if version == 3:
                await conn.execute(MIGRATION_4)
                version = 4
            if version == 4:
                await conn.execute(MIGRATION_5)
                version = 5
            if version != SCHEMA_VERSION:
                raise StorageUnavailable("Unsupported database schema version; migration required.")
    except (asyncpg.PostgresError, OSError, TimeoutError):
        raise StorageUnavailable("Database migration failed.") from None
    finally:
        if conn is not None:
            await conn.close(timeout=settings.database_timeout_s)


def main() -> None:
    try:
        asyncio.run(migrate(Settings()))
    except StorageUnavailable as exc:
        raise SystemExit(exc.message) from None
    print(f"Director database schema {SCHEMA_VERSION} ready.")


if __name__ == "__main__":
    main()
