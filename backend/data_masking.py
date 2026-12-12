"""
data_masking.py — mask personal / secret data before it is sent to an AI provider.

Only what the *model sees* is masked.  Stored results and what the user sees in
the UI stay untouched.  Masked values become stable pseudonyms such as
``<EMAIL#3fa2c1>``: the same input always maps to the same token within a
deployment, so the model can still count distinct customers, group and compare
without ever seeing the real value.

Two layers:
  * column-name rules  — values of columns like email, phone, first_name, ssn,
                         password, address ... are replaced wholesale
  * pattern rules      — emails, card numbers (Luhn-checked), SSNs, IBANs,
                         phone numbers, IP addresses and API keys/passwords
                         found anywhere in free text

Settings (environment):
  LLM_MASKING=off          turn masking off (default: on)
  LLM_MASK_COLUMNS=a,b     extra column-name keywords to treat as sensitive
  LLM_MASK_SALT=...        stable salt so tokens survive restarts (default: random per process)
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from typing import Any, Dict, List

_RANDOM_SALT = secrets.token_hex(16)

# ── column-name rules ────────────────────────────────────────────────────────
_SENSITIVE_TOKENS = {
    "email", "mail", "phone", "mobile", "tel", "telephone", "fax", "ssn", "sin", "nin",
    "passport", "password", "passwd", "pwd", "secret", "token", "apikey", "cvv", "cvc",
    "iban", "swift", "dob", "birthdate", "birthday", "surname", "firstname", "lastname",
    "fullname", "givenname", "middlename", "address", "street", "zip", "zipcode",
    "postcode", "postal", "ip", "ipaddress", "pan", "creditcard", "cardnumber",
}
_SENSITIVE_PHRASES = (
    "social_security", "tax_id", "national_id", "driver_license", "drivers_license",
    "license_number", "account_number", "routing_number", "bank_account", "credit_card",
    "card_number", "date_of_birth", "birth_date", "api_key", "access_key", "private_key",
    "first_name", "last_name", "full_name", "given_name", "family_name", "middle_name",
)
_PERSON_NAME = re.compile(
    r"(?:^|_)(?:customer|client|user|employee|patient|contact|owner|person|member|"
    r"student|applicant|guest|passenger|driver|rep|agent)_?name(?:$|_)")
# columns that are aggregates / counts of sensitive things, not the thing itself
_AGGREGATE_TOKENS = {"count", "total", "sum", "avg", "average", "min", "max", "num",
                     "number_of", "rate", "pct", "percent", "ratio", "distinct", "unique"}


def _norm_tokens(col: str) -> List[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(col))        # camelCase -> snake
    return [t for t in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if t]


def enabled() -> bool:
    return os.getenv("LLM_MASKING", "on").strip().lower() not in ("off", "0", "false", "no")


def is_sensitive_column(col: Any) -> bool:
    toks = _norm_tokens(str(col))
    if not toks or _AGGREGATE_TOKENS.intersection(toks):
        return False
    joined = "_".join(toks)
    if _PERSON_NAME.search(joined) or any(p in joined for p in _SENSITIVE_PHRASES):
        return True
    if _SENSITIVE_TOKENS.intersection(toks) or "".join(toks) in _SENSITIVE_TOKENS:
        return True
    extra = [e.strip().lower() for e in os.getenv("LLM_MASK_COLUMNS", "").split(",") if e.strip()]
    return any(e in joined for e in extra)


# ── tokens ───────────────────────────────────────────────────────────────────
def _token(kind: str, raw: str) -> str:
    salt = os.getenv("LLM_MASK_SALT") or _RANDOM_SALT
    digest = hmac.new(salt.encode(), raw.strip().lower().encode(), hashlib.sha256).hexdigest()[:6]
    return f"<{kind}#{digest}>"


# ── pattern rules ────────────────────────────────────────────────────────────
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_CARD = re.compile(r"(?<![\d.])(?:\d[ \-]?){12,18}\d(?![\d])")
_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_PHONE = re.compile(r"(?<![\w.])(?:\+\d[\d\s().\-]{7,}\d|\(?\d{3}\)?[\-. ]\d{3}[\-. ]\d{4})(?![\w])")
_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_KEYLIKE = re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_\-]{20,}|"
                      r"AQ\.[A-Za-z0-9_\-]{16,}|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})")
_SECRET_ASSIGN = re.compile(r"(?i)\b(api[_\-]?key|secret|token|password|passwd)(\s*[:=]\s*)(['\"]?)([^\s'\",;]{4,})")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _card_sub(m: "re.Match[str]") -> str:
    digits = re.sub(r"\D", "", m.group(0))
    if 13 <= len(digits) <= 19 and _luhn(digits):
        return _token("CARD", digits)
    return m.group(0)


def _phone_sub(m: "re.Match[str]") -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return _token("PHONE", digits) if 9 <= len(digits) <= 15 else m.group(0)


def mask_text(text: Any) -> str:
    """Mask sensitive patterns in free text.  Safe to call repeatedly."""
    s = text if isinstance(text, str) else str(text)
    if not enabled() or not s:
        return s
    s = _KEYLIKE.sub(lambda m: _token("SECRET", m.group(0)), s)
    s = _SECRET_ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{_token('SECRET', m.group(4))}", s)
    s = _EMAIL.sub(lambda m: _token("EMAIL", m.group(0)), s)
    s = _SSN.sub(lambda m: _token("SSN", m.group(0)), s)
    s = _IBAN.sub(lambda m: _token("IBAN", m.group(0)), s)
    s = _CARD.sub(_card_sub, s)
    s = _PHONE.sub(_phone_sub, s)
    s = _IPV4.sub(lambda m: _token("IP", m.group(0)), s)
    return s


# ── structured data ──────────────────────────────────────────────────────────
def mask_value(column: Any, value: Any) -> Any:
    """Mask one cell, using its column name first and patterns second."""
    if value is None or isinstance(value, bool) or not enabled():
        return value
    if is_sensitive_column(column):
        return _token(str(column).upper()[:12] or "MASKED", str(value))
    return mask_text(value) if isinstance(value, str) else value


def mask_obj(obj: Any, key: Any = None) -> Any:
    """Recursively mask rows / dicts / lists / strings; returns a new object."""
    if not enabled():
        return obj
    if isinstance(obj, dict):
        return {k: mask_obj(v, k) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v, key) for v in obj]
    if isinstance(obj, (str, int, float)) and not isinstance(obj, bool):
        return mask_value(key, obj) if key is not None else (mask_text(obj) if isinstance(obj, str) else obj)
    return obj


def mask_for_llm(result: Any) -> str:
    """Tool result -> the text the model should see."""
    if not enabled():
        return str(result)
    if isinstance(result, (dict, list, tuple)):
        return str(mask_obj(result))
    return mask_text(str(result))


def mask_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Safety net at the provider boundary: tool-role messages are data, so mask them."""
    if not enabled():
        return messages
    out = []
    for m in messages:
        if m.get("role") == "tool" and isinstance(m.get("content"), str):
            m = {**m, "content": mask_text(m["content"])}
        out.append(m)
    return out
