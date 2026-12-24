import json
from math import isfinite
from typing import Annotated

from pydantic import AfterValidator, HttpUrl


def validate_web_url(url: HttpUrl) -> HttpUrl:
    if any(
        part is not None
        for part in (url.username, url.password, url.query, url.fragment)
    ):
        raise ValueError(
            "Use a URL without credentials, query parameters, or a fragment."
        )
    if len(str(url)) > 2048:
        raise ValueError("Use a URL with no more than 2048 characters.")
    return url


WebURL = Annotated[HttpUrl, AfterValidator(validate_web_url)]


def _finite_number(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError("Non-finite JSON number.")
    return number


def gateway_json(data: bytes | bytearray) -> object:
    """Decode bounded JSON that must be safe to re-encode for an HTTP peer."""
    text = data.decode("utf-8-sig")
    value = json.loads(text, parse_constant=_finite_number, parse_float=_finite_number)
    if "\\u" in text:
        # The stdlib accepts isolated UTF-16 surrogates in escape sequences.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value
