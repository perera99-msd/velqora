"""Idempotent, resumable zero-downtime batch KMS DEK re-wrap CLI.

Scans `vault.user_deks` where `shredded_at IS NULL AND key_version < target_key_version`,
unwraps each DEK using its historical KeyRef, re-wraps under the current KeyRef, and updates
`user_deks` + `vault_keys` in per-user transactions so live reads never suffer downtime.

Usage:
    python key-broker/scripts/rewrap.py --batch-size 100
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Allow running directly as `python key-broker/scripts/rewrap.py`
_BROKER_ROOT = Path(__file__).resolve().parent.parent
if str(_BROKER_ROOT) not in sys.path:
    sys.path.insert(0, str(_BROKER_ROOT))

from app.core.config import KeyRef, settings  # noqa: E402
from app.core.kms import KmsProvider, build_kms_provider  # noqa: E402
from app.core.secrets import SecretBytes  # noqa: E402


async def rewrap_batch(
    *,
    engine: AsyncEngine,
    kms: KmsProvider,
    key_ref_resolver: Callable[[int | None], KeyRef],
    target_key_version: int,
    batch_size: int = 100,
    after_user_id: str | None = None,
    dry_run: bool = False,
) -> tuple[int, str | None]:
    """Re-wrap up to `batch_size` un-shredded user DEKs older than `target_key_version`.

    Returns `(rewrapped_count, last_processed_user_id)` so callers can resume via
    `--after-user-id`.
    """
    target_ref = key_ref_resolver(target_key_version)
    async with engine.connect() as conn:
        if after_user_id:
            res = await conn.execute(
                text(
                    """
                    SELECT user_id::text, wrapped_dek, key_version
                    FROM vault.user_deks
                    WHERE shredded_at IS NULL
                      AND wrapped_dek IS NOT NULL
                      AND key_version < :target_kv
                      AND user_id > CAST(:after_uid AS uuid)
                    ORDER BY user_id ASC
                    LIMIT :lim
                    """
                ),
                {"target_kv": target_key_version, "after_uid": after_user_id, "lim": batch_size},
            )
        else:
            res = await conn.execute(
                text(
                    """
                    SELECT user_id::text, wrapped_dek, key_version
                    FROM vault.user_deks
                    WHERE shredded_at IS NULL
                      AND wrapped_dek IS NOT NULL
                      AND key_version < :target_kv
                    ORDER BY user_id ASC
                    LIMIT :lim
                    """
                ),
                {"target_kv": target_key_version, "lim": batch_size},
            )
        candidates = res.mappings().all()

    rewrapped_count = 0
    last_uid: str | None = after_user_id
    for row in candidates:
        uid = str(row["user_id"])
        old_kv = int(row["key_version"])
        last_uid = uid
        if dry_run:
            rewrapped_count += 1
            continue

        old_ref = key_ref_resolver(old_kv)
        dek = SecretBytes(await kms.unwrap(bytes(row["wrapped_dek"]), old_ref))
        try:
            new_wrapped = await kms.wrap(dek.get_secret_bytes(), target_ref)
        finally:
            dek.clear()

        async with engine.begin() as tx:
            await tx.execute(
                text("SELECT set_config('app.current_user_id', :uid, true)"),
                {"uid": uid},
            )
            upd = await tx.execute(
                text(
                    """
                    UPDATE vault.user_deks
                    SET wrapped_dek = :wdek,
                        key_version = :new_kv
                    WHERE user_id = CAST(:uid AS uuid)
                      AND shredded_at IS NULL
                      AND key_version = :old_kv
                    """
                ),
                {"wdek": new_wrapped, "new_kv": target_key_version, "uid": uid, "old_kv": old_kv},
            )
            if upd.rowcount:
                await tx.execute(
                    text(
                        """
                        UPDATE vault.vault_keys
                        SET key_version = :new_kv,
                            updated_at = now()
                        WHERE user_id = CAST(:uid AS uuid)
                          AND key_version = :old_kv
                        """
                    ),
                    {"new_kv": target_key_version, "uid": uid, "old_kv": old_kv},
                )
                rewrapped_count += 1

    return rewrapped_count, last_uid


async def rewrap_all(
    *,
    engine: AsyncEngine,
    kms: KmsProvider,
    key_ref_resolver: Callable[[int | None], KeyRef],
    target_key_version: int,
    batch_size: int = 100,
    after_user_id: str | None = None,
    dry_run: bool = False,
) -> int:
    """Iterate resumable batches until all active DEKs reach `target_key_version`."""
    total = 0
    cursor = after_user_id
    while True:
        count, next_cursor = await rewrap_batch(
            engine=engine,
            kms=kms,
            key_ref_resolver=key_ref_resolver,
            target_key_version=target_key_version,
            batch_size=batch_size,
            after_user_id=cursor,
            dry_run=dry_run,
        )
        total += count
        if count == 0 or next_cursor == cursor:
            break
        cursor = next_cursor
    return total


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Resumable batch KMS DEK re-wrap tool")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--after-user-id", type=str, default=None)
    parser.add_argument("--target-key-version", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


async def _async_main(args: argparse.Namespace) -> int:
    target_kv = args.target_key_version or settings.kms_current_key_version
    engine: Any = create_async_engine(settings.broker_database_url, pool_pre_ping=True)
    kms = build_kms_provider(settings)
    try:
        total = await rewrap_all(
            engine=engine,
            kms=kms,
            key_ref_resolver=settings.get_key_ref,
            target_key_version=target_kv,
            batch_size=args.batch_size,
            after_user_id=args.after_user_id,
            dry_run=args.dry_run,
        )
        print(f"Rewrap complete: processed={total} target_key_version={target_kv}")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_async_main(_parse_args())))
