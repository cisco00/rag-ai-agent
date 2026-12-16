"""
row_policy.py — enforce row-level access INSIDE the database layer.

Rules come from the existing Data Permissions screen (rule_type='row').  For a user whose
role/user has row rules, every table reference in every SQL statement the AI (or any tool)
runs is replaced by a filtered sub-select:

    SELECT * FROM orders o        ->   SELECT * FROM (SELECT * FROM orders WHERE <filter>) AS o

so the AI never sees, aggregates or summarises rows the user is not allowed to see.
Fails CLOSED: if the SQL cannot be parsed or a filter looks unsafe, the query is refused.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)


class RowPolicyError(PermissionError):
    pass


_FORBIDDEN = re.compile(
    r"(;|--|/\*|\*/|\b(select|union|insert|update|delete|drop|alter|attach|pragma|create|"
    r"replace|truncate|exec|execute|into|grant|revoke)\b)", re.IGNORECASE)


def _check_filter(f: str) -> str:
    f = (f or "").strip().rstrip(";")
    if not f or _FORBIDDEN.search(f):
        raise RowPolicyError("A row-access rule for this table is not valid, so the query was blocked.")
    return f


def load_row_policies(org_id: int, role: str, user_id: int) -> Dict[str, List[str]]:
    """{table_lower: [filters]} for this user. Raises on lookup failure (fail closed)."""
    from data_permissions import _get_active_rules, ensure_permission_tables
    ensure_permission_tables()
    out: Dict[str, List[str]] = {}
    for r in _get_active_rules(org_id, role, user_id):
        if r.get("rule_type") != "row" or not r.get("row_filter"):
            continue
        out.setdefault(r["table_name"].lower(), []).append(r["row_filter"])
    return out


def _combined(filters: List[str]) -> str:
    return " AND ".join(f"({_check_filter(f)})" for f in filters)


def restrict_sql(sql: str, policies: Optional[Dict[str, List[str]]], dialect: Optional[str] = None) -> str:
    """Return SQL where every restricted table is replaced by its filtered sub-select."""
    if not policies:
        return sql
    try:
        trees = sqlglot.parse(sql, read=dialect)
    except Exception as exc:
        raise RowPolicyError("This query could not be checked against your data-access rules, so it was blocked.") from exc
    trees = [t for t in trees if t is not None]
    if len(trees) != 1:
        raise RowPolicyError("Only a single statement can be run under data-access rules.")
    tree = trees[0]

    def swap(node: exp.Expression):
        if not isinstance(node, exp.Table):
            return node
        name = (node.name or "").lower()
        # Always restrict, even when a CTE shares the table's name: the CTE body reads the real
        # table, and wrapping a CTE reference as well is harmless (it fails closed if a column is missing).
        if not name or name not in policies:
            return node
        # Policies are keyed by bare table name; a schema-qualified reference is the same table.
        inner = sqlglot.parse_one(f"SELECT * FROM x WHERE {_combined(policies[name])}", read=dialect)
        base = node.copy()
        base.set("alias", None)
        inner.find(exp.From).set("this", base)
        alias = node.alias or node.name
        return exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier(alias)))

    try:
        out = tree.transform(swap)
        return out.sql(dialect=dialect)
    except RowPolicyError:
        raise
    except Exception as exc:
        raise RowPolicyError("This query could not be checked against your data-access rules, so it was blocked.") from exc


def dialect_for(engine) -> Optional[str]:
    name = getattr(getattr(engine, "dialect", None), "name", "") or ""
    return {"postgresql": "postgres", "mysql": "mysql", "sqlite": "sqlite", "mssql": "tsql",
            "oracle": "oracle", "bigquery": "bigquery", "snowflake": "snowflake"}.get(name)


def table_filter(policies: Optional[Dict[str, List[str]]], table: str) -> Optional[str]:
    if not policies:
        return None
    fl = policies.get((table or "").lower())
    return _combined(fl) if fl else None


def apply_to_agent(agent, org_id: int, user: dict) -> None:
    """Attach this user's row policies to the agent's own DB manager. Raises RowPolicyError (fail closed)."""
    try:
        pol = load_row_policies(org_id, (user or {}).get("role", "viewer"), (user or {}).get("id", 0))
    except Exception as exc:
        logger.error("row policy lookup failed: %s", exc)
        raise RowPolicyError("Your data-access rules could not be loaded, so the request was blocked.") from exc
    agent.db.row_policies = pol or None
