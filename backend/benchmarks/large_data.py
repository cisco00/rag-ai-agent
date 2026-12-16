"""
Large-data benchmark for Vela's data paths.

    python benchmarks/large_data.py 1000000            # SQLite file in a temp dir
    BENCH_CONN="postgresql://user:pw@host/db" python benchmarks/large_data.py 1000000   # your real DB

Builds an `orders`-like table of N rows (when using SQLite; with BENCH_CONN it only reads the
existing `bench_orders` table, or creates it if missing) and times what users actually trigger.
Prints a table of seconds and peak memory so numbers can be compared across sizes and databases.
"""
import os
import resource
import sys
import tempfile
import time

import logging

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("LLM_API_KEY", "bench-not-used")
logging.disable(logging.CRITICAL)      # keep the output to the table

from database import DatabaseManager          # noqa: E402
import data_health                            # noqa: E402
from row_policy import restrict_sql           # noqa: E402

REGIONS = ["West", "East", "North", "South", "Central"]
rows_out = []


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def timed(label, fn, note=""):
    t = time.perf_counter()
    try:
        res = fn()
        ok = ""
    except Exception as exc:                  # a slow/failed step is itself a finding
        res, ok = None, f"FAILED: {str(exc)[:70]}"
    dt = time.perf_counter() - t
    rows_out.append((label, dt, rss_mb(), ok or note))
    print(f"  {label:<46}{dt:>9.2f}s   peak RSS {rss_mb():>7.0f} MB  {ok or note}", flush=True)
    return res


def make_chunk(n, start, rng):
    days = rng.integers(0, 730, n)
    return pd.DataFrame({
        "id": np.arange(start, start + n),
        "created": (pd.Timestamp("2025-01-01") + pd.to_timedelta(days, unit="D")).strftime("%Y-%m-%d"),
        "region": rng.choice(REGIONS, n),
        "product": ["P%02d" % p for p in rng.integers(0, 50, n)],
        "customer_id": rng.integers(0, max(10, n // 10 + start // 10), n),
        "status": rng.choice(["paid", "paid", "paid", "refunded", "pending"], n),
        "amount": np.round(rng.gamma(2.0, 60.0, n), 2),
        "qty": rng.integers(1, 9, n),
    })


def main(n):
    rng = np.random.default_rng(7)
    conn = os.environ.get("BENCH_CONN")
    if not conn:
        path = os.path.join(tempfile.mkdtemp(), "bench.db")
        conn = f"sqlite:///{path}"
    print(f"\nRows: {n:,}   Database: {conn.split('://')[0]}\n")
    db = DatabaseManager(connection_string=conn)
    t = "bench_orders"

    if t not in db.list_tables():
        chunk, first = 250_000, True
        t0 = time.perf_counter()
        for start in range(0, n, chunk):
            df = make_chunk(min(chunk, n - start), start, rng)
            df.to_sql(t, db.engine, if_exists="replace" if first else "append", index=False, chunksize=50_000)
            first = False
        rows_out.append(("load table (generate + insert)", time.perf_counter() - t0, rss_mb(), ""))
        print(f"  {'load table (generate + insert)':<46}{time.perf_counter() - t0:>9.2f}s   peak RSS {rss_mb():>7.0f} MB")
        with db.engine.begin() as c:
            from sqlalchemy import text
            c.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{t}_region ON {t}(region)"))
        db.close()
        db = DatabaseManager(connection_string=conn)      # fresh schema view after creating the table

    timed("COUNT(*)", lambda: db.execute_query(f"SELECT COUNT(*) AS n FROM {t}"))
    timed("SUM by region (GROUP BY, 5 groups)", lambda: db.execute_query(
        f"SELECT region, SUM(amount) AS revenue FROM {t} WHERE status='paid' GROUP BY region"))
    timed("monthly revenue (GROUP BY month, 24 groups)", lambda: db.execute_query(
        f"SELECT substr(created,1,7) AS month, SUM(amount) AS revenue FROM {t} GROUP BY 1 ORDER BY 1"))
    timed("top 10 customers (GROUP BY 100k+ groups)", lambda: db.execute_query(
        f"SELECT customer_id, SUM(amount) AS s FROM {t} GROUP BY customer_id ORDER BY s DESC LIMIT 10"))
    timed("SELECT * LIMIT 200 (what the AI tool returns)", lambda: db.execute_query(
        f"SELECT * FROM {t}", max_rows=200))
    timed("AI tool 'SELECT *' with no LIMIT, max_rows=200", lambda: db.execute_query(
        f"SELECT * FROM {t} WHERE amount > 10", max_rows=200))

    pol = {t: ["region = 'West'"]}
    timed("row-policy rewrite alone (per query)", lambda: restrict_sql(
        f"SELECT region, SUM(amount) FROM {t} GROUP BY region", pol, "sqlite"))
    db.row_policies = pol
    timed("SUM by region WITH row-level policy", lambda: db.execute_query(
        f"SELECT region, SUM(amount) AS revenue FROM {t} GROUP BY region"))
    db.row_policies = None

    timed("data health check (nulls, duplicates, stale)", lambda: data_health.assess_table(db, t))
    timed("table stats (row count + nulls)", lambda: db.get_table_stats(t))
    timed("goal metric: SELECT SUM(amount) (scalar)", lambda: db.execute_query(f"SELECT SUM(amount) AS s FROM {t}", max_rows=1))
    timed("full table into pandas (get_table_data)", lambda: len(db.get_table_data(t)),
          "used by correlation/forecast/profiling tools")
    db.close()
    print("\nSlowest steps:")
    for lab, dt, _, note in sorted(rows_out, key=lambda r: -r[1])[:4]:
        print(f"  {dt:8.2f}s  {lab}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000)
