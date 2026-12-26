"""One place that turns technical error text into plain language.

humanize(exc_or_text, status=None, what=None) -> one friendly sentence or two (no jargon, no paths, no SQL)
looks_raw(text)                               -> True when text looks like driver/Python internals
new_ref()                                     -> short reference id; log the raw error with it so support can find it

Rules are matched most-specific first. Anything unmatched falls back to a generic message chosen by HTTP status.
"""
import re
import uuid

from db_errors import TECH_MARK, mask_secrets

_RAW = re.compile(
    r"""\(psycopg|\(sqlite3|\(pymysql|\(pyodbc|sqlalchemy|\[SQL:|\[parameters:|Traceback|\bErrno\b|<class '|
    object\ has\ no\ attribute|\bNoneType\b|\bKeyError\b|\bTypeError\b|\bValueError\b|\bAttributeError\b|\bIndexError\b|
    \bRuntimeError\b|\bAssertionError\b|\bZeroDivisionError\b|JSONDecodeError|Expecting\ value|Expecting\ property\ name|
    \bis\ not\ defined\b|unexpected\ keyword|positional\ argument|ModuleNotFoundError|\bImportError\b|
    OperationalError|IntegrityError|ProgrammingError|DataError|InterfaceError|UndefinedFunction|UndefinedColumn|
    UndefinedTable|\bSyntaxError\b|pydantic|validation\ error\ for|httpx\.|ConnectError|ReadTimeout|ConnectTimeout|
    File\ "|/app/|/usr/local/lib|\.py",\ line|0x[0-9a-f]{6,}|Max\ retries\ exceeded|urllib3|requests\.exceptions|
    asyncio\.|concurrent\.futures|BrokenPipe|ConnectionResetError|list\ index\ out\ of\ range|cannot\ unpack|
    invalid\ literal\ for|string\ indices\ must|unhashable\ type|not\ subscriptable|not\ iterable|can't\ compare|
    must\ be\ str|UnicodeDecodeError|codec\ can't|ParserError|Error\ tokenizing|BadZipFile|\bNaN\b.*\bint\b|
    google\.api_core|grpc|\bStatusCode\.|openai\.|anthropic\.|\bhttpcore\b|\([45]\d\d\)|quota\ exceeded|
    relation\ "|\bLINE\ \d+|resource_exhausted|rate\ limit\ exceeded|no\ such\ (table|column)|
    Error\ code:\ \d+|x-api-key|invalid_request_error|authentication_error|\{'type':|"type":\s*"error"|api_key_invalid""",
    re.I | re.X,
)

_GENERIC_BY_STATUS = {
    400: "We couldn't complete that request. Please check what you entered and try again.",
    401: "Your session has expired or you're not signed in. Please sign in again.",
    403: "You don't have permission to do that. Ask your organization admin for access.",
    404: "We couldn't find what you asked for. It may have been moved or deleted.",
    408: "That took too long. Please try again.",
    409: "That conflicts with something that already exists. Refresh the page and try again.",
    413: "That file or request is too large. Try a smaller one.",
    422: "Some details are missing or not in the right format. Please check and try again.",
    429: "You're doing that too quickly. Please wait a moment and try again.",
    500: "Something went wrong on our side. Please try again in a moment.",
    501: "That feature isn't available in this setup.",
    502: "The service is temporarily unavailable. Please try again in a minute.",
    503: "The service is temporarily unavailable. Please try again in a minute.",
    504: "The service took too long to respond. Please try again.",
}

# (regex on lowercased text, friendly message). First match wins.
_RULES = [
    # ── AI provider ──────────────────────────────────────────────────────────
    (r"api[_ ]key[_ ]invalid|api key not valid|invalid api key|incorrect api key|invalid x-api-key|invalid authentication|"
     r"key expired|unauthenticated|authentication_error|permission_denied.*api",
     "The AI key was rejected. Check the key in Settings, or replace it if it expired or was revoked."),
    (r"resource_exhausted|quota|insufficient_quota|billing|payment required|\b402\b",
     "The AI provider's usage limit has been reached. Check your plan or billing with the provider, or try again later."),
    (r"rate.?limit|too many requests|\b429\b",
     "The AI service is busy right now. Please wait about a minute and try again."),
    (r"context.?length|maximum context|too many tokens|prompt is too long|reduce the length|token limit",
     "Your question or data is too long for the AI to handle at once. Try a shorter question or fewer columns."),
    (r"model.{0,40}(not found|does not exist|not supported|deprecated)|not_found_error.*model|unknown model",
     "The selected AI model isn't available. Pick a different model in Settings."),
    (r"content.?filter|safety|blocked.*(prompt|response)|responsible ai|harm_category",
     "The AI declined to answer that request. Try rephrasing it."),
    (r"overloaded|\b529\b|service unavailable.*(ai|model)|model is currently",
     "The AI service is temporarily overloaded. Please try again in a minute."),
    # ── Query / data problems ────────────────────────────────────────────────
    (r"(relation|table) \"?([\w.]+)\"? does not exist|no such table: ?([\w.]+)",
     "That table doesn't exist in the connected database. It may have been renamed or removed. Refresh the table list and try again."),
    (r"column \"?([\w.]+)\"? does not exist|no such column: ?([\w.]+)|unknown column",
     "A column in that request doesn't exist in the data. It may have been renamed. Refresh the table list and try again."),
    (r"could not identify an equality operator for type json|type json.*(equality|compare|distinct|group)",
     "One of the columns holds structured (JSON) data, which can't be compared or grouped. It was skipped."),
    (r"invalid input syntax for type|out of range for type|cannot cast|invalid input value for enum",
     "A value doesn't match the format its column expects (for example text in a number column)."),
    (r"syntax error at or near|incorrect syntax near|you have an error in your sql syntax|\bnear \"[^\"]+\": syntax error",
     "The database couldn't understand the query. Rephrase your question, or check the SQL for a typo."),
    (r"division by zero",
     "A calculation divided by zero. Some rows have a zero where a number was expected."),
    (r"statement timeout|canceling statement|query (was )?(cancel|interrupt)|query timeout|timed out.*quer",
     "That query took too long and was stopped. Try narrowing the date range or filtering the data."),
    (r"duplicate key value|unique constraint|already exists|\bis not unique\b|uniqueviolation",
     "That already exists. Use a different name, or edit the existing one."),
    (r"foreign key|violates foreign|constraint failed.*foreign",
     "That can't be saved or removed because it depends on something that is missing or still in use."),
    (r"null value in column|not null constraint|notnullviolation|may not be null",
     "A required field was left empty. Please fill in all required details."),
    (r"permission denied for|insufficient privilege|must be owner",
     "The database account isn't allowed to read that data. Ask the database owner for access."),
    (r"read-?only",
     "That database is read-only, so changes can't be saved to it."),
    # ── Files ────────────────────────────────────────────────────────────────
    (r"unicodedecodeerror|codec can't decode|invalid (start|continuation) byte",
     "We couldn't read the text in that file. Save it as a UTF-8 CSV (in Excel: Save As > CSV UTF-8) and upload again."),
    (r"error tokenizing data|parsererror|expected \d+ fields",
     "That file looks malformed: some rows have a different number of columns than the header. Open it, fix those rows and upload again."),
    (r"badzipfile|not a zip file|excel file format cannot be determined|file is not a zip|not a valid (xlsx|excel)",
     "That doesn't look like a valid Excel file. Re-save it as .xlsx or .csv and try again."),
    (r"no columns to parse|empty.*(data|file)|emptydataerror",
     "That file appears to be empty."),
    (r"json.*(decode|expecting)|expecting value|jsondecodeerror",
     "We received data in an unexpected format. Please try again; if it keeps happening, contact support."),
    # ── Network / outside services ───────────────────────────────────────────
    (r"max retries exceeded|connecttimeout|readtimeout|timed out|timeout|connectionerror|connecterror|"
     r"name or service not known|temporary failure in name resolution|connection reset|broken pipe|remote end closed",
     "We couldn't reach an outside service in time. Check your connection and try again in a moment."),
    (r"ssl|certificate verify failed|tls",
     "A secure connection to an outside service failed. Please try again; if it keeps happening, contact support."),
    # ── Python slips (our bugs) ──────────────────────────────────────────────
    (r"nonetype|has no attribute|keyerror|typeerror|attributeerror|indexerror|valueerror|is not defined|"
     r"unexpected keyword|positional argument|list index|cannot unpack|unhashable|not subscriptable|not iterable|"
     r"invalid literal|string indices|assertionerror|runtimeerror|modulenotfound|importerror",
     "Something unexpected happened while processing that. Please try again; if it keeps happening, contact support."),
]
_RULES = [(re.compile(p, re.I | re.S), m) for p, m in _RULES]

_PREFIX = re.compile(r"^\s*(Failed to|Could not|Couldn't|Unable to|Error (while|during|when)|Cannot)\s+([^:]{3,70}):\s", re.I)


def strip_status_prefix(text: str) -> str:
    """str(HTTPException) gives '400: message'; the status number is noise for people."""
    return re.sub(r"^\s*[1-5]\d\d:\s+", "", text)


_KNOWN = [
    (re.compile(r"^\s*No database( or file)? configured", re.I),
     "There's no data to query yet. Upload a file or connect a database on the Data page, then ask again. "
     "If you uploaded a file before, it may have been cleared when the server restarted, so please upload it again."),
]


def rewrite_known(text: str) -> str:
    """Replace a few terse developer-style messages with ones that tell people what to do next."""
    for rx, msg in _KNOWN:
        if rx.search(text or ""):
            return msg
    return text


def new_ref() -> str:
    return uuid.uuid4().hex[:8]


def looks_raw(text) -> bool:
    if not isinstance(text, str):
        return False
    if TECH_MARK in text:          # already in the friendly format from db_errors.as_detail
        return False
    return bool(_RAW.search(text))


def _db_connection_hint(text: str):
    """Reuse the detailed database-connection rules when the text is clearly a connection failure."""
    import db_errors
    low = text.lower()
    if not re.search(r"psycopg|connection (to server|refused|is bad)|authentication failed|access denied for user|"
                     r"could not translate host|could not connect|can't connect to|login failed|operationalerror", low):
        return None
    for pattern, title, message, _fixes in db_errors._RULES:
        if re.search(pattern, low, re.I | re.S):
            return f"{title}. {message}"
    return None


def _text_of(err) -> str:
    """Text to classify. Bare Python exceptions keep their class name so KeyError('x') is recognised."""
    if err is None:
        return ""
    if isinstance(err, str):
        return err
    user_message = getattr(err, "user_message", None)       # our own RAGAgentError family
    if user_message:
        return str(user_message)
    detail = getattr(err, "detail", None)                    # HTTPException
    if isinstance(detail, str):
        return detail
    return f"{type(err).__name__}: {err}"


def humanize(err, status: int | None = None, ref: str | None = None) -> str:
    """Friendly one-to-two sentence version of any error or error text. Never returns raw internals."""
    text = strip_status_prefix(_text_of(err))
    text = mask_secrets(text)
    if TECH_MARK in text:
        return text.split(TECH_MARK)[0].strip()
    if text.strip() and not looks_raw(text):
        return text.strip()          # already written for humans

    low = text.lower()
    body = _db_connection_hint(text)
    if not body:
        for rx, msg in _RULES:
            if rx.search(low):
                body = msg
                break
    if not body:
        body = _GENERIC_BY_STATUS.get(status or 500) or _GENERIC_BY_STATUS[500]

    # keep the human context of "Failed to create dashboard: <raw>" as "We couldn't create dashboard."
    m = _PREFIX.match(text)
    if m and not _RAW.search(m.group(3)):
        lead = f"We couldn't {m.group(3).strip().rstrip('.')}. "
        if body.startswith("We couldn't"):
            lead = ""
        if body.lower().startswith(("something unexpected", "something went wrong", "we couldn't complete")):
            body = body.split(". ", 1)[-1] if ". " in body else body
            body = "Please try again; if it keeps happening, contact support."
        return lead + body + (f" (Ref {ref})" if ref else "")
    return body + (f" (Ref {ref})" if ref and (status or 500) >= 500 else "")


def validation_message(errors: list[dict]) -> str:
    """Friendly sentence for FastAPI/pydantic validation errors."""
    pretty = []
    for e in errors[:5]:
        loc = [str(p) for p in e.get("loc", []) if p not in ("body", "query", "path", "header")]
        field = (loc[-1] if loc else "A field").replace("_", " ").strip()
        field = field[:1].upper() + field[1:]
        msg = str(e.get("msg", "")).strip()
        low = msg.lower()
        typ = str(e.get("type", ""))
        if typ == "missing" or "field required" in low:
            what = "is required"
        elif "valid email" in low:
            what = "must be a valid email address"
        elif "at least" in low and "character" in low:
            n = re.search(r"at least (\d+)", low)
            what = f"must be at least {n.group(1)} characters" if n else "is too short"
        elif "at most" in low and "character" in low:
            n = re.search(r"at most (\d+)", low)
            what = f"must be at most {n.group(1)} characters" if n else "is too long"
        elif "valid integer" in low or "valid number" in low or "valid float" in low:
            what = "must be a number"
        elif "valid boolean" in low:
            what = "must be yes or no"
        elif "valid url" in low:
            what = "must be a valid web address"
        elif "valid date" in low or "valid datetime" in low:
            what = "must be a valid date"
        elif "input should be" in low:
            what = msg[0].lower() + msg[1:]
        else:
            what = "isn't valid"
        pretty.append(f"{field} {what}")
    more = f" (and {len(errors) - 5} more)" if len(errors) > 5 else ""
    return "Please check these details: " + "; ".join(pretty) + more + "."
