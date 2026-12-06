"""Bounded and canonical input types used by the booking console."""
from datetime import date
import re
import unicodedata

from runtime.errors import BusinessError


def bad(message, code="invalid_input", status=400):
    raise BusinessError(message, status, code=code)


def required(body, field, *, minimum=1, maximum=120):
    value = body.get(field)
    if not isinstance(value, str):
        bad(f"{field} must be text")
    value = value.strip()
    if not minimum <= len(value) <= maximum or any(ord(char) < 32 for char in value):
        bad(f"{field} must contain {minimum} to {maximum} printable characters")
    return value


def identifier(body, field):
    value = required(body,field, maximum=32)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", value):
        bad(f"{field} must be an uppercase terminal or fare code")
    return value


def number(body, field, minimum, maximum):
    value = body.get(field)
    if type(value) is not int or not minimum <= value <= maximum:
        bad(f"{field} must be a whole number in {minimum}–{maximum}")
    return value


def calendar_day(body, field):
    value = required(body, field, minimum=10, maximum=10)
    try:
        result = date.fromisoformat(value)
    except ValueError:
        bad(f"{field} must be a valid YYYY-MM-DD date")
    if result.isoformat() != value:
        bad(f"{field} must be a valid YYYY-MM-DD date")
    return value


def choice(body, field, options):
    result = required(body, field)
    if result not in options:
        bad(f"{field} must be one of {', '.join(options)}")
    return result


def tokens(value):
    value = unicodedata.normalize("NFKC",value).casefold()
    return re.findall(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+", value, re.UNICODE)


def in_range(first, target, last):
    return first <= target < last
