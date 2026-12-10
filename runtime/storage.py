"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"

# 已完成迁移与 PRAGMA 初始化的连接按线程复用，避免每个命令重复支付
# WAL 建连、迁移检查与文件同步的固定开销（校尺延迟预算的关键路径）。
_POOL = threading.local()


def _pool_bucket():
    bucket = getattr(_POOL, "connections", None)
    if bucket is None:
        bucket = {}
        _POOL.connections = bucket
    return bucket


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def backfill_ruler_digests(conn):
    """06 迁移把旧 rulers 表的行带入新表，摘要需按 (frame,pixel) 元组重算。"""
    pending = conn.execute(
        "SELECT strip, side, edition FROM rulers WHERE marker_digest=''"
    ).fetchall()
    if not pending:
        return
    from hashlib import sha256

    def digest(points):
        return sha256(repr(points).encode()).hexdigest()

    for row in pending:
        points = [
            (item["frame"], item["pixel"])
            for item in conn.execute(
                "SELECT frame, pixel FROM markers WHERE strip=? ORDER BY frame",
                (row["strip"],),
            )
        ]
        conn.execute(
            "UPDATE rulers SET marker_digest=? WHERE strip=? AND side=? AND edition=?",
            (digest(points), row["strip"], row["side"], row["edition"]),
        )


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known and not migrations and conn.execute(
        "SELECT 1 FROM service_metadata WHERE name='schema:domain'"
    ).fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        backfill_ruler_digests(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


class _PooledConnection:
    """文件库连接的线程内复用包装：close 降级为空操作，连接随线程存活。

    其余属性与方法全部代理给底层 sqlite3 连接，因此对调用方透明，
    既有的 closing(connect(...)) 用法不会误关池化句柄。
    """

    def __init__(self, raw):
        object.__setattr__(self, "_raw", raw)

    def close(self):
        # 池化连接由进程/线程生命周期管理，单次借用结束不真正关闭。
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        # 与 sqlite3 连接的上下文语义一致：退出 with 块不关闭连接。
        return False

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_raw"), name)

    def __setattr__(self, name, value):
        setattr(object.__getattribute__(self, "_raw"), name, value)


def _open_connection(path):
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    initialize(conn)
    return conn


def connect(path=None, *, pooled=True):
    """取一个已初始化的连接。文件库连接默认按线程复用，close 为空操作。

    pooled=False 时每次返回独立、可真实关闭的连接，用于读取会被原子替换
    的快照文件（其路径不变但 inode 已更换，不能命中按路径缓存的句柄）。
    """
    path = Path(path) if path is not None else location()
    key = str(path)
    if key == ":memory:" or not pooled:
        if key != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        return _open_connection(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    bucket = _pool_bucket()
    conn = bucket.get(key)
    if conn is None:
        conn = _PooledConnection(_open_connection(key))
        bucket[key] = conn
    return conn


@contextmanager
def borrow(path=None):
    """借出一个用于在线备份的连接；文件库复用池化连接且不关闭它。

    池化连接上没有长事务（命令在 transaction 退出时即提交），SQLite 备份
    可安全读取已提交状态。:memory: 库无池，按需新建并在用完后关闭。
    """
    path = Path(path) if path is not None else location()
    if str(path) == ":memory:":
        conn = _open_connection(":memory:")
        try:
            yield conn
        finally:
            conn.close()
        return
    yield connect(path)


@contextmanager
def transaction(path=None, *, write=True):
    conn = connect(path)
    reuse = str(Path(path) if path is not None else location()) != ":memory:"
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    finally:
        if not reuse:
            conn.close()
