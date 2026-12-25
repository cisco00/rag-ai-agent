"""Turn raw database-driver errors into something a non-engineer can act on.

explain(exc_or_text, db_type=None, host=None) -> dict(title, message, fixes[], technical)
as_detail(...) -> one string for API errors:  "<message>\n\nWhat to try:\n- ...\n\n[[technical]]\n<details>"
The frontend splits on the [[technical]] marker to show details in a collapsible block.
"""
import re

TECH_MARK = "[[technical]]"

_PASSWORD_IN_URL = re.compile(r"(://[^:/@\s]+:)[^@\s]+@")
_PASSWORD_KV = re.compile(r"(password\s*=\s*)\S+", re.I)


def mask_secrets(text: str) -> str:
    text = _PASSWORD_IN_URL.sub(r"\1***@", text or "")
    return _PASSWORD_KV.sub(r"\1***", text)


def _clean_technical(text: str) -> str:
    """Drop the repeated 'Network is unreachable' IPv6 noise and the SQLAlchemy help link; keep the real reasons."""
    text = mask_secrets(text)
    text = re.sub(r"\(Background on this error at: \S+\)", "", text)
    parts = re.split(r"\s+-\s+host:\s+", text)
    head, attempts = parts[0], parts[1:]
    reasons, seen = [], set()
    for a in attempts:
        m = re.search(r"(ERROR:[^\n]*?|FATAL:[^\n]*?)(?=\s+-\s+host:|\s*$)", a)
        reason = (m.group(1) if m else a).strip()
        if "Network is unreachable" in a and "ERROR" not in a:
            continue
        if reason not in seen:
            seen.add(reason)
            reasons.append(reason)
    out = head.strip()
    if "Network is unreachable" in head and reasons:
        out = "Multiple connection attempts failed."
    if reasons:
        out += "\nReason reported by the server: " + "; ".join(reasons)
    return re.sub(r"[ \t]+", " ", out).strip()


# (regex, title, message, fixes)  -- first match wins, most specific first
_RULES = [
    (r"password authentication failed|access denied for user|login failed for user|\b28P01\b|\b1045\b|\b18456\b",
     "Wrong username or password",
     "The database was found, but it rejected the username or password.",
     ["Re-copy the password from your database provider. If you reset it recently, the old one no longer works.",
      "Check the username too (for Neon it is often `neondb_owner`).",
      "If the password contains symbols like @ / : # ? %, paste it as-is into the Password box; do not edit it."]),
    (r'database "[^"]*" does not exist|unknown database|\b1049\b|cannot open database',
     "Database name not found",
     "The server is reachable, but there is no database with that name.",
     ["Check the spelling and capitals of the database name.",
      "Open your provider's dashboard and copy the exact database name."]),
    (r'role "[^"]*" does not exist',
     "Username not found",
     "The server is reachable, but it does not know that username.",
     ["Check the username in your provider's dashboard.", "Make sure you are using the same project the database belongs to."]),
    (r"could not translate host name|name or service not known|nodename nor servname|getaddrinfo failed|temporary failure in name resolution|unknown mysql server host|\b2005\b",
     "Server address not found",
     "The host name could not be found, so we never reached the database.",
     ["Check the host for typos and remove `https://` or any trailing slash.",
      "Copy the host from your provider's dashboard.",
      "If the database was deleted or paused, restore it first."]),
    (r"timeout expired|timed out|\b2003\b.*(timed out|110)|connection timed out",
     "The database did not answer in time",
     "We reached out, but the server did not respond.",
     ["Check that the database is running (some free plans pause after being idle; try again in a few seconds).",
      "Check the port number.",
      "If the database has an IP allow-list, add this server's address to it."]),
    (r"connection refused|can't connect to (mysql )?server|\b2003\b|actively refused",
     "The database refused the connection",
     "The address is reachable but nothing is accepting database connections there.",
     ["Check the port (PostgreSQL usually 5432, MySQL 3306, SQL Server 1433).",
      "Make sure the database server is running and allows outside connections."]),
    (r"ssl.*(required|error|handshake)|server does not support ssl|no pg_hba\.conf entry.*(no )?encryption|sslmode",
     "Secure connection (SSL) problem",
     "The server and this app could not agree on an encrypted connection.",
     ["Most cloud databases need SSL on. Add `?sslmode=require` to the connection details if you use a connection string.",
      "If your provider says SSL is not supported, turn it off in its settings."]),
    (r"too many connections|remaining connection slots|connection limit",
     "The database has too many open connections",
     "The server is full and cannot accept another connection right now.",
     ["Wait a minute and try again.", "Close other tools connected to the same database, or use your provider's pooled connection."]),
    (r"permission denied|insufficient privilege|\b1044\b|not authorized",
     "Not allowed to use this database",
     "The login worked, but that user does not have permission to read this database.",
     ["Ask the database owner to grant read access (SELECT) to this user.", "Try a different user that has access."]),
    (r"unable to open database file|no such file|file is not a database|is a directory",
     "Database file not found",
     "The database file could not be opened.",
     ["Check the file path and that the file exists on the server running Vela.", "Make sure it is a valid SQLite file."]),
    (r"no module named|could not load .*driver|can't load plugin|no such dialect|unsupported db_type|unsupported.*dialect",
     "This database type is not supported here",
     "Vela does not have the driver for that database type installed.",
     ["Choose a supported type (PostgreSQL, MySQL, SQL Server or SQLite).", "Contact support if you need another type."]),
]


def explain(exc, db_type: str | None = None, host: str | None = None) -> dict:
    raw = str(exc) if exc is not None else ""
    low = raw.lower()
    for pattern, title, message, fixes in _RULES:
        if re.search(pattern, low, re.I | re.S):
            break
    else:
        title = "We couldn't connect to the database"
        message = "Something went wrong while connecting. The technical details below may help."
        fixes = ["Check the host, port, database name, username and password.",
                 "Make sure the database is running and reachable from the internet."]
    return {
        "title": title,
        "message": message,
        "fixes": fixes,
        "technical": _clean_technical(raw),
    }


def as_detail(exc, db_type: str | None = None, host: str | None = None) -> str:
    e = explain(exc, db_type, host)
    fixes = "\n".join(f"- {f}" for f in e["fixes"])
    return f"{e['title']}. {e['message']}\n\nWhat to try:\n{fixes}\n\n{TECH_MARK}\n{e['technical']}"
