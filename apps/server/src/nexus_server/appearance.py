import hashlib
import re
from datetime import UTC, datetime
from time import time

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.db import UiAppearance
from nexus_server.problem import ApiProblem, ErrorResponse

MAX_CUSTOM_CSS_BYTES = 65536
SINGLETON_ID = 1

router = APIRouter(prefix="/api/v1/appearance")
WRITE = [Depends(require_write_header)]

_AT_IMPORT_RE = re.compile(r"@import(?![a-z0-9_-])")
_EXPRESSION_RE = re.compile(r"(?<![a-z0-9_-])expression\s*\(")
_LEGACY_BINDING_RE = re.compile(r"(?<![a-z0-9_-])(?:-moz-binding|behavior)\s*:")
_SCRIPT_SCHEME_RE = re.compile(r"(?:javascript|vbscript)\s*:")
_URL_CALL_RE = re.compile(r"(?<![a-z0-9_-])url\s*\(", re.IGNORECASE)
_IMAGE_SET_RE = re.compile(r"(?<![a-z0-9_-])(?:-webkit-)?image-set\s*\(", re.IGNORECASE)
_SAFE_RASTER_DATA_URI_RE = re.compile(
    r"^data:image/(?:png|jpeg|jpg|webp|gif|avif);base64,[a-z0-9+/=\s]+$",
    re.IGNORECASE,
)


class AppearanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    custom_css: str = Field(default="", max_length=MAX_CUSTOM_CSS_BYTES)


class AppearanceConfig(BaseModel):
    enabled: bool
    custom_css: str
    updated_at: datetime | None
    updated_by: str | None
    etag: str
    max_bytes: int = MAX_CUSTOM_CSS_BYTES


def compute_etag(enabled: bool, custom_css: str) -> str:
    payload = f"{int(enabled)}:{custom_css}".encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def _decode_css_escape(source: str, index: int) -> tuple[str, int]:
    """Decode one CSS backslash escape starting at the backslash index."""
    length = len(source)
    nxt = index + 1
    if nxt >= length:
        return "\ufffd", length
    ch = source[nxt]
    if ch == "\n":
        return "", nxt + 1
    if ch in "0123456789abcdefABCDEF":
        end = nxt
        while (
            end < length and end - nxt < 6 and source[end] in "0123456789abcdefABCDEF"
        ):
            end += 1
        codepoint = int(source[nxt:end], 16)
        if end < length and source[end] in " \t\n\f":
            end += 1
        if codepoint == 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            return "\ufffd", end
        return chr(codepoint), end
    return ch, nxt + 1


def _strip_comments_and_decode_escapes(css: str) -> str:
    """Return a comment-free, escape-decoded copy of CSS for security scanning."""
    out: list[str] = []
    i = 0
    length = len(css)
    quote: str | None = None
    while i < length:
        ch = css[i]
        if quote is not None:
            if ch == "\\":
                decoded, i = _decode_css_escape(css, i)
                out.append(decoded)
                continue
            if ch == quote:
                quote = None
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < length and css[i + 1] == "*":
            end = css.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            decoded, i = _decode_css_escape(css, i)
            out.append(decoded)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_paren_content(source: str, open_paren_index: int) -> tuple[str, int]:
    """Extract balanced content inside parentheses starting at open_paren_index."""
    depth = 1
    i = open_paren_index + 1
    length = len(source)
    quote: str | None = None
    start = i
    while i < length and depth > 0:
        ch = source[i]
        if quote is not None:
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return source[start:i], i + 1
        i += 1
    return source[start:], length


def _is_safe_css_url(raw_target: str) -> bool:
    target = raw_target.strip()
    if len(target) >= 2 and target[0] == target[-1] and target[0] in ('"', "'"):
        target = target[1:-1].strip()
    if not target or target.startswith("#"):
        return True
    if target.startswith("/") and not target.startswith("//"):
        return True
    if _SAFE_RASTER_DATA_URI_RE.fullmatch(target):
        return True
    return False


def validate_custom_css(css: str) -> str:
    normalized = css.replace("\r\n", "\n").replace("\r", "\n")
    if "\x00" in normalized:
        raise ApiProblem(
            400, "custom_css_invalid", "Custom CSS must not contain null bytes."
        )
    if len(normalized.encode("utf-8")) > MAX_CUSTOM_CSS_BYTES:
        raise ApiProblem(
            400,
            "custom_css_invalid",
            f"Custom CSS exceeds the {MAX_CUSTOM_CSS_BYTES // 1024} KiB size limit.",
        )
    if "</style" in normalized.lower():
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "Custom CSS must not contain closing </style tags.",
        )

    decoded = _strip_comments_and_decode_escapes(normalized)
    lowered = decoded.lower()

    if "</style" in lowered:
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "Custom CSS must not contain closing </style tags.",
        )
    if _AT_IMPORT_RE.search(lowered):
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "External @import rules are not allowed in custom CSS.",
        )
    if _EXPRESSION_RE.search(lowered):
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "Legacy CSS expression() functions are not allowed.",
        )
    if _LEGACY_BINDING_RE.search(lowered):
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "Legacy browser binding properties are not allowed.",
        )
    if _SCRIPT_SCHEME_RE.search(lowered):
        raise ApiProblem(
            400,
            "custom_css_invalid",
            "Script URLs are not allowed in custom CSS.",
        )

    for match in _URL_CALL_RE.finditer(decoded):
        inner, _ = _extract_paren_content(decoded, match.end() - 1)
        if not _is_safe_css_url(inner):
            raise ApiProblem(
                400,
                "custom_css_invalid",
                "External or unsupported url() targets are not allowed. Use same-origin paths or raster data:image URIs.",
            )

    for match in _IMAGE_SET_RE.finditer(decoded):
        inner, _ = _extract_paren_content(decoded, match.end() - 1)
        for quoted in re.findall(r"""(?:"([^"]*)"|'([^']*)')""", inner):
            candidate = quoted[0] or quoted[1]
            if not _is_safe_css_url(candidate):
                raise ApiProblem(
                    400,
                    "custom_css_invalid",
                    "External or unsupported image-set() targets are not allowed.",
                )

    return normalized


def _to_config(row: UiAppearance | None) -> AppearanceConfig:
    if row is None:
        return AppearanceConfig(
            enabled=False,
            custom_css="",
            updated_at=None,
            updated_by=None,
            etag=compute_etag(False, ""),
        )
    return AppearanceConfig(
        enabled=row.enabled,
        custom_css=row.custom_css,
        updated_at=(
            datetime.fromtimestamp(row.updated_at, tz=UTC)
            if row.updated_at is not None
            else None
        ),
        updated_by=row.updated_by,
        etag=compute_etag(row.enabled, row.custom_css),
    )


@router.get(
    "/custom.css",
    operation_id="getCustomCss",
    responses={
        200: {
            "content": {"text/css": {"schema": {"type": "string"}}},
            "description": "Active custom stylesheet",
        }
    },
)
def get_custom_css(request: Request) -> Response:
    with Session(request.app.state.engine) as database:
        row = database.get(UiAppearance, SINGLETON_ID)
        content = row.custom_css if (row is not None and row.enabled) else ""
    return Response(
        content=content,
        media_type="text/css; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "",
    operation_id="getAppearance",
    responses=AUTH_ERRORS,
)
def get_appearance(request: Request, _admin: Admin) -> AppearanceConfig:
    with Session(request.app.state.engine) as database:
        row = database.get(UiAppearance, SINGLETON_ID)
        return _to_config(row)


@router.put(
    "",
    operation_id="updateAppearance",
    dependencies=WRITE,
    responses=AUTH_ERRORS
    | {400: {"model": ErrorResponse, "description": "Invalid custom CSS"}},
)
def update_appearance(
    payload: AppearanceInput, request: Request, admin: Admin
) -> AppearanceConfig:
    validated_css = validate_custom_css(payload.custom_css)
    now = int(time())
    with Session(request.app.state.engine) as database:
        row = database.get(UiAppearance, SINGLETON_ID)
        if row is None:
            row = UiAppearance(
                id=SINGLETON_ID,
                enabled=payload.enabled,
                custom_css=validated_css,
                updated_at=now,
                updated_by=admin.username,
            )
            database.add(row)
        else:
            row.enabled = payload.enabled
            row.custom_css = validated_css
            row.updated_at = now
            row.updated_by = admin.username
        subject = "custom_css" if payload.enabled else "custom_css:disabled"
        database.add(audit_event(admin.username, "appearance.update", subject))
        config = _to_config(row)
        database.commit()
        return config


@router.delete(
    "",
    operation_id="resetAppearance",
    dependencies=WRITE,
    responses=AUTH_ERRORS,
)
def reset_appearance(request: Request, admin: Admin) -> AppearanceConfig:
    now = int(time())
    with Session(request.app.state.engine) as database:
        row = database.get(UiAppearance, SINGLETON_ID)
        if row is None:
            row = UiAppearance(
                id=SINGLETON_ID,
                enabled=False,
                custom_css="",
                updated_at=now,
                updated_by=admin.username,
            )
            database.add(row)
        else:
            row.enabled = False
            row.custom_css = ""
            row.updated_at = now
            row.updated_by = admin.username
        database.add(audit_event(admin.username, "appearance.reset", "custom_css"))
        config = _to_config(row)
        database.commit()
        return config
