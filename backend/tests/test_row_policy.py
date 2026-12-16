import sqlite3
import pytest

from row_policy import RowPolicyError, restrict_sql, table_filter

POL = {"orders": ["region = 'West'"]}


def _db(tmp_path):
    p = tmp_path / "t.db"
    c = sqlite3.connect(p)
    c.execute("create table orders(id integer primary key, region text, amount real, cust_id int)")
    c.execute("create table customers(id integer primary key, name text)")
    c.executemany("insert into orders(region,amount,cust_id) values (?,?,?)",
                  [("West", 10, 1), ("West", 20, 2), ("East", 1000, 1), ("North", 500, 2)])
    c.executemany("insert into customers(name) values (?)", [("a",), ("b",)])
    c.commit()
    return c


def q(c, sql):
    return c.execute(restrict_sql(sql, POL, "sqlite")).fetchall()


def test_no_policy_leaves_sql_untouched():
    assert restrict_sql("select * from orders", None) == "select * from orders"
    assert restrict_sql("select * from orders", {}) == "select * from orders"


def test_basic_and_aggregate_are_restricted(tmp_path):
    c = _db(tmp_path)
    assert q(c, "SELECT SUM(amount) FROM orders")[0][0] == 30          # East/North never counted
    assert len(q(c, "SELECT * FROM orders")) == 2
    assert q(c, 'SELECT COUNT(*) FROM "orders"')[0][0] == 2


def test_alias_join_subquery_cte_union(tmp_path):
    c = _db(tmp_path)
    assert q(c, "SELECT SUM(o.amount) FROM orders o")[0][0] == 30
    assert q(c, "SELECT SUM(o.amount) FROM customers c JOIN orders o ON o.cust_id=c.id")[0][0] == 30
    assert q(c, "SELECT COUNT(*) FROM customers WHERE id IN (SELECT cust_id FROM orders)")[0][0] == 2
    assert q(c, "WITH big AS (SELECT * FROM orders) SELECT SUM(amount) FROM big")[0][0] == 30
    assert q(c, "SELECT amount FROM orders UNION ALL SELECT amount FROM orders")[0][0] in (10, 20)
    assert len(q(c, "SELECT amount FROM orders UNION ALL SELECT amount FROM orders")) == 4
    assert q(c, "SELECT (SELECT SUM(amount) FROM orders)")[0][0] == 30     # scalar sub-select


def test_cte_named_like_protected_table_is_not_a_bypass(tmp_path):
    c = _db(tmp_path)
    # A CTE called 'orders' must never turn into an unrestricted read. (SQLite itself rejects such
    # self-referencing CTEs; Postgres reads the real table inside.) Either an error or 30 is fine, 1530 is not.
    try:
        rows = q(c, "WITH orders AS (SELECT * FROM orders) SELECT SUM(amount) FROM orders")
    except sqlite3.OperationalError:
        return
    assert rows[0][0] == 30


def test_schema_qualified_reference_is_restricted(tmp_path):
    c = _db(tmp_path)
    assert q(c, "SELECT SUM(amount) FROM main.orders")[0][0] == 30


def test_fails_closed():
    with pytest.raises(RowPolicyError):
        restrict_sql("SELECT FROM WHERE ((", POL, "sqlite")
    with pytest.raises(RowPolicyError):
        restrict_sql("SELECT 1; SELECT 2", POL, "sqlite")
    with pytest.raises(RowPolicyError):
        restrict_sql("SELECT * FROM orders", {"orders": ["1=1; DROP TABLE orders"]}, "sqlite")
    with pytest.raises(RowPolicyError):
        restrict_sql("SELECT * FROM orders", {"orders": ["x IN (SELECT 1)"]}, "sqlite")


def test_unrestricted_tables_pass_through(tmp_path):
    c = _db(tmp_path)
    assert q(c, "SELECT COUNT(*) FROM customers")[0][0] == 2


def test_database_manager_enforces_policy(tmp_path):
    _db(tmp_path).close()
    from database import DatabaseManager
    db = DatabaseManager(connection_string=f"sqlite:///{tmp_path/'t.db'}")
    try:
        assert db.execute_query("SELECT SUM(amount) AS s FROM orders")[0]["s"] == 1530
        db.row_policies = POL
        assert db.execute_query("SELECT SUM(amount) AS s FROM orders")[0]["s"] == 30
        assert len(db.get_table_data("orders")) == 2
        stats = db.get_table_stats("orders")
        assert "error" in stats and "row_count" not in stats and "total_rows" not in stats
        assert table_filter(POL, "ORDERS") == "(region = 'West')"
    finally:
        db.close()


def test_other_users_manager_is_unaffected(tmp_path):
    _db(tmp_path).close()
    from database import DatabaseManager
    a = DatabaseManager(connection_string=f"sqlite:///{tmp_path/'t.db'}")
    b = DatabaseManager(connection_string=f"sqlite:///{tmp_path/'t.db'}")
    try:
        a.row_policies = POL
        assert b.row_policies is None
        assert b.execute_query("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 4
    finally:
        a.close(); b.close()
