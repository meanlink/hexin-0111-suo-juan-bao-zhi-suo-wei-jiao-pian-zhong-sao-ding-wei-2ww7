# Persistent state

SQLite uses WAL and foreign keys. Each successful command writes one runtime event inside the same transaction as its domain changes. The audit process appends a deterministic digest to its ordered event chain without storing request bodies.

File-backed connections are initialized once and reused per thread (`storage.connect`), so repeated commands do not repay the WAL setup and migration check on every call; the pooled connection's `close()` is a no-op and commands commit at transaction exit. Use `storage.connect(path, pooled=False)` or `storage.borrow()` for a standalone connection, in particular when reading a snapshot file that is replaced atomically.

The storage process creates a consistent SQLite backup and checks its integrity before atomically replacing `latest.snapshot`. Copy it outside the active volume before removing the volume. Restore to a separate database while the service is stopped, open the copy and run `PRAGMA integrity_check` before switching the configured path.

Migration `06_crease_sides.sql` introduces the `creases` table and rebuilds `rulers` with a `(strip, side, edition)` key, mounted flag and covered frame span. Rows carried over from the old single-ruler table are backfilled with the new `(frame, pixel)` marker digest inside the same migration transaction by `storage.backfill_ruler_digests`.

Schema initialization applies the root domain schema once. Ordered migration files are named by their intended application order and are applied under a write lock.
