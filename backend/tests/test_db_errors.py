import db_errors as d

USER_ERROR = (
    "Failed to connect to database: (psycopg.OperationalError) connection is bad: connection to server at "
    '"2600:1f16:729:b92b:fe3c:f60f:d694:464d", port 5432 failed: Network is unreachable Is the server running on that host '
    "and accepting TCP/IP connections? Multiple connection attempts failed. All failures were: - host: "
    "'ep-x-pooler.c-7.us-east-2.aws.neon.tech', port: 5432, hostaddr: '3.18.239.121': connection failed: connection to "
    'server at "3.18.239.121", port 5432 failed: ERROR: password authentication failed for user \'neondb_owner\' - host: '
    "'ep-x-pooler.c-7.us-east-2.aws.neon.tech', port: 5432, hostaddr: '18.189.49.143': connection failed: connection to "
    'server at "18.189.49.143", port 5432 failed: ERROR: password authentication failed for user \'neondb_owner\' - host: '
    "'ep-x-pooler.c-7.us-east-2.aws.neon.tech', port: 5432, hostaddr: '2600:1f16:729:b904::1': connection is bad: connection "
    'to server at "2600:1f16:729:b904::1", port 5432 failed: Network is unreachable Is the server running on that host and '
    "accepting TCP/IP connections? (Background on this error at: https://sqlalche.me/e/21/e3q8)"
)


def test_users_neon_error_is_a_wrong_password_with_short_details():
    e = d.explain(USER_ERROR)
    assert e["title"] == "Wrong username or password"
    assert len(e["technical"]) < 400
    assert "password authentication failed for user 'neondb_owner'" in e["technical"]
    assert e["technical"].count("password authentication failed") == 1        # repeated attempts collapsed
    assert "2600:" not in e["technical"] and "sqlalche.me" not in e["technical"]
    assert any("password" in f.lower() for f in e["fixes"])


def test_detail_string_has_message_steps_and_marker():
    s = d.as_detail(USER_ERROR)
    head, tech = s.split(d.TECH_MARK)
    assert head.startswith("Wrong username or password.") and "What to try:" in head
    assert "psycopg" not in head and tech.strip()


def test_other_common_failures():
    cases = {
        'FATAL:  database "sales" does not exist': "Database name not found",
        'FATAL:  role "bob" does not exist': "Username not found",
        "could not translate host name \"db.nowhere\" to address: Name or service not known": "Server address not found",
        "connection timed out": "The database did not answer in time",
        "connection to server at \"10.0.0.1\", port 5432 failed: Connection refused": "The database refused the connection",
        "(1045, \"Access denied for user 'x'@'1.2.3.4'\")": "Wrong username or password",
        "FATAL: remaining connection slots are reserved": "The database has too many open connections",
        "permission denied for table orders": "Not allowed to use this database",
        "unable to open database file": "Database file not found",
        "SSL connection is required": "Secure connection (SSL) problem",
    }
    for raw, title in cases.items():
        assert d.explain(raw)["title"] == title, raw


def test_unknown_error_still_gives_guidance():
    e = d.explain("something weird")
    assert e["fixes"] and e["technical"] == "something weird"


def test_passwords_are_masked():
    out = d.explain("failed for postgresql://bob:s3cret@host/db password=hunter2")["technical"]
    assert "s3cret" not in out and "hunter2" not in out
