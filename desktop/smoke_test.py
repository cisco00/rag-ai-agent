"""
Functional smoke test for a running Vela desktop backend (stdlib only).

    python desktop/smoke_test.py http://127.0.0.1:8765

Runs the main user journeys that do not need an LLM key and prints PASS/FAIL per check.
Exits 1 if any check fails.
"""
import json
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765").rstrip("/")
results = []


def call(method, path, body=None, raw=None, headers=None, timeout=60):
    data, hdrs = None, dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    if raw is not None:
        data = raw[0]
        hdrs["Content-Type"] = raw[1]
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # connection problems
        return 0, str(e).encode()


def js(b):
    try:
        return json.loads(b)
    except Exception:
        return {}


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""), flush=True)


def multipart(fields, filename, content):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                  f'Content-Type: text/csv\r\n\r\n').encode() + content + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


# ── start-up ────────────────────────────────────────────────────────────────
s, b = call("GET", "/health")
check("health endpoint", s == 200, f"{s} {b[:120]!r}")
s, b = call("GET", "/api/setup/status")
d = js(b)
check("setup wizard is requested (desktop mode, no key yet)", s == 200 and d.get("desktop_mode") and d.get("needs_setup"), f"{s} {d}")
s, b = call("GET", "/api/desktop/status")
check("desktop status endpoint", s == 200, f"{s} {b[:120]!r}")

# ── import a file: must land on the platform store ──────────────────────────
rows = ["order_id,region,status,amount,created"]
for i in range(1, 41):
    rows.append(f"{i},{'West' if i % 2 else 'East'},{'paid' if i % 5 else 'refunded'},{10 + i},2026-12-{(i % 28) + 1:02d}")
body, ctype = multipart({"table_name": "orders_test", "if_exists": "replace"}, "orders.csv", "\n".join(rows).encode())
s, b = call("POST", "/import", raw=(body, ctype), timeout=120)
check("import a CSV file", s == 200, f"{s} {b[:200]!r}")
s, b = call("GET", "/import/destinations")
check("import destinations listed", s == 200, f"{s} {b[:120]!r}")
s, b = call("GET", "/schema")
names = [t.get("name") for t in js(b)] if s == 200 else []
check("imported table appears in table dropdown", "orders_test" in names, f"{s} {names}")

# ── Business Hub (no AI needed) ─────────────────────────────────────────────
s, b = call("POST", "/glossary", {"term": "Net revenue", "definition": "Paid orders only, refunds removed."})
check("glossary: create term", s in (200, 201), f"{s} {b[:200]!r}")
s, b = call("GET", "/glossary")
check("glossary: list", s == 200 and any(t.get("term") == "Net revenue" for t in js(b)), f"{s}")
seg = {"name": "West paid", "table_name": "orders_test", "where_clause": "region = 'West' AND status = 'paid'"}
s, b = call("POST", "/segments/preview", seg)
check("segment: preview counts rows", s == 200 and js(b).get("matching", 0) > 0, f"{s} {b[:200]!r}")
s, b = call("POST", "/segments", seg)
check("segment: save", s in (200, 201), f"{s} {b[:200]!r}")
s, b = call("POST", "/segments", seg)
check("segment: duplicate refused", s == 409, f"{s}")
s, b = call("POST", "/goals", {"name": "Paid orders", "metric_sql": "SELECT COUNT(*) FROM orders_test WHERE status='paid'",
                               "target_value": 10, "direction": "at_least"})
check("goal: create and evaluate", s in (200, 201) and js(b).get("last_status") in ("on_track", "at_risk", "off_track"), f"{s} {b[:200]!r}")
s, b = call("POST", "/goals", {"name": "Empty period", "metric_sql": "SELECT SUM(amount) FROM orders_test WHERE created >= '2099-01-01'",
                               "target_value": 5})
check("goal: empty period reads 0 instead of failing", s in (200, 201) and js(b).get("last_value") == 0, f"{s} {b[:200]!r}")
s, b = call("POST", "/goals/check", {})
check("goals: check all", s == 200, f"{s} {b[:200]!r}")
s, b = call("GET", "/goals/digest")
check("goals: digest", s == 200, f"{s} {b[:200]!r}")
s, b = call("POST", "/decisions", {"title": "Free shipping test", "metric_name": "Paid orders",
                                   "metric_sql": "SELECT COUNT(*) FROM orders_test WHERE status='paid'", "review_on": "2027-01-15"})
check("decision: log with baseline", s in (200, 201) and js(b).get("baseline_value") is not None, f"{s} {b[:200]!r}")
s, b = call("POST", "/whatif/scenario", {"base_revenue": 100000, "base_variable_cost": 40000, "price_change_pct": 5, "elasticity": -1.2})
check("what-if scenario", s == 200, f"{s} {b[:200]!r}")
s, b = call("GET", "/data-health")
check("data health report", s == 200, f"{s} {b[:200]!r}")

# ── other main screens' APIs ────────────────────────────────────────────────
for path, name in [("/bi-overview", "BI overview"), ("/investigations", "investigations list"),
                   ("/insights", "insights"), ("/recommendations", "recommendations"),
                   ("/history", "query history")]:
    s, b = call("GET", path)
    check(name, s in (200, 400) and s != 500, f"{s} {b[:160]!r}")      # 400 = friendly "no database yet"

s, b = call("POST", "/export/pdf", {"query": "Revenue by region", "response": "West leads.", "status": "success",
                                    "visualization": {"type": "table", "data": [{"region": "West", "revenue": 10}]}}, timeout=120)
check("PDF export", s == 200 and b[:4] == b"%PDF", f"{s} {b[:80]!r}")

# ── data catalog ────────────────────────────────────────────────────────────
s, b = call("GET", "/catalog/overview")
tabs = {t["table_name"]: t for t in js(b).get("tables", [])} if s == 200 else {}
check("catalog lists the imported table with its row count", "orders_test" in tabs and tabs["orders_test"]["rows"] == 40, f"{s} {b[:200]!r}")
s, b = call("GET", "/catalog/tables/orders_test")
cols = {c["column_name"]: c for c in js(b).get("columns", [])} if s == 200 else {}
check("catalog shows every column with its type", {"order_id", "region", "amount"} <= set(cols) and cols.get("amount", {}).get("data_type"), f"{s} {b[:200]!r}")
s, b = call("PUT", "/catalog/tables/orders_test", {"description": "One row per order", "owner": "Ops", "tags": ["Sales", "sales", "core"]})
check("catalog: save a table note and tags", s == 200 and js(b).get("tags") == ["sales", "core"], f"{s} {b[:200]!r}")
s, b = call("GET", "/catalog/export?format=csv")
check("catalog: CSV export", s == 200 and b"orders_test" in b and b"One row per order" in b, f"{s} {b[:120]!r}")
s, b = call("GET", "/catalog/tables/does_not_exist")
check("catalog: unknown table is a clean 404", s == 404, f"{s} {b[:120]!r}")

# ── fact check (no LLM key here: the model layers must degrade gracefully, the code layers must still work) ──
west = sum(10 + i for i in range(1, 41) if i % 2)
east = sum(10 + i for i in range(1, 41) if not i % 2)
sql = "SELECT region, SUM(amount) AS revenue FROM orders_test GROUP BY region"
good = f"West made ${west:,.2f} and East made ${east:,.2f}."
s, b = call("POST", "/fact-check", {"question": "revenue by region", "response": good, "sql_query": sql}, timeout=120)
d = js(b)
check("fact check: correct figures verify", s == 200 and d.get("numbers_checked") and d.get("verified_figures", 0) >= 2 and d.get("status") == "ok", f"{s} {b[:300]!r}")
bad = f"West made ${east:,.2f}. Expansion unlocks $15,000 of new spend."
s, b = call("POST", "/fact-check", {"question": "revenue by region", "response": bad, "sql_query": sql}, timeout=120)
d = js(b)
check("fact check: wrong-category and invented figures are flagged", s == 200 and d.get("status") == "issues" and len(d.get("flags", [])) >= 2, f"{s} {b[:300]!r}")
s, b = call("POST", "/fact-check", {"question": "revenue last month", "response": "It was $1.", "sql_query": "SELECT SUM(amount) FROM orders_test"}, timeout=120)
check("fact check: SQL rule finds the missing date filter", s == 200 and any(f["kind"] == "sql" for f in js(b).get("flags", [])), f"{s} {b[:300]!r}")
s, b = call("POST", "/fact-check", {"question": "x", "response": ""})
check("fact check: empty answer is rejected cleanly", s == 422, f"{s} {b[:120]!r}")

# ── internal database: schema version and backups ──────────────────────────
s, b = call("GET", "/health")
sch = js(b).get("schema") or {}
check("health reports an up-to-date database schema", s == 200 and sch.get("up_to_date") is True, f"{s} {b[:200]!r}")
s, b = call("POST", "/api/desktop/backup", {})
made = js(b).get("name", "")
check("backup now creates a backup file", s == 200 and made.endswith(".sqlite") and js(b).get("bytes", 0) > 10000, f"{s} {b[:200]!r}")
s, b = call("GET", "/api/desktop/backups")
check("backup list includes the new backup", s == 200 and any(x.get("name") == made for x in js(b).get("backups", [])), f"{s} {b[:200]!r}")
s, b = call("GET", f"/api/desktop/backups/{made}")
check("backup file downloads as a real SQLite database", s == 200 and b[:15] == b"SQLite format 3", f"{s} {b[:40]!r}")

# ── AI query without a key must fail politely, not crash ────────────────────
s, b = call("POST", "/query", {"query": "How many orders are there?"}, timeout=120)
check("AI query without a key gives a clear error (no crash)", s in (200, 400, 401, 402, 422, 429, 503), f"{s} {b[:200]!r}")

# ── key validation stays on (run last: it changes the live configuration) ───
s, b = call("POST", "/api/desktop/configure", {"llm_provider": "openai"})
check("setup wizard refuses to finish without a key", s == 422, f"{s} {b[:200]!r}")
s, b = call("POST", "/api/desktop/configure", {"llm_provider": "openai", "llm_api_key": "sk-test-not-a-real-key-0000"})
check("setup wizard accepts a key once one is entered", s == 200, f"{s} {b[:200]!r}")

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
