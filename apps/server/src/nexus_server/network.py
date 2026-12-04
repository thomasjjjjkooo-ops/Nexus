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
