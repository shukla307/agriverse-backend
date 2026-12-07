"""
Indian mobile numbers (decision §15).

We store exactly one format: +91 followed by 10 digits, the first being 6-9.
The app already cleans what the farmer types; the server checks again because
a check in the app alone can always be skipped.
"""

import re

INDIAN_MOBILE = re.compile(r"^\+91[6-9]\d{9}$")


def is_indian_mobile(phone: str | None) -> bool:
    return bool(phone) and bool(INDIAN_MOBILE.match(phone))


def clean_indian_mobile(raw: str | None) -> str | None:
    """What a person types on the web deletion form → "+91XXXXXXXXXX", or None. Same rules as the app's S2
    (phone_number.dart): spaces / dashes ignored, a leading 0, 91 or +91 dropped, then 10 digits starting 6–9."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    phone = f"+91{digits}"
    return phone if is_indian_mobile(phone) else None
