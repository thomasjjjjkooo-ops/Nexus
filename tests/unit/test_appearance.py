import pytest

from nexus_server.appearance import (
    MAX_CUSTOM_CSS_BYTES,
    compute_etag,
    validate_custom_css,
)
from nexus_server.problem import ApiProblem


def test_validate_allows_standard_css_comments_same_origin_and_raster_data_urls():
    css = (
        "/* https://example.com in a comment is fine */\r\n"
        ":root {\r\n"
        "  --accent: #2563eb;\r\n"
        "  --bg-pattern: url('/assets/pattern.png');\r\n"
        '  --tiny: url("data:image/png;base64,iVBORw0KGgo=");\r\n'
        "  clip-path: url(#clip-shape);\r\n"
        "}\n"
    )
    normalized = validate_custom_css(css)
    assert "\r" not in normalized
    assert "--accent: #2563eb;" in normalized


@pytest.mark.parametrize(
    "payload",
    [
        '@import url("https://evil.example/a.css");',
        '@import "local.css";',
        "@\\69 mport 'evil.css';",
        "body { background: url(https://evil.example/pixel.png); }",
        "body { background: url('http://evil.example/pixel.png'); }",
        "body { background: url(//evil.example/pixel.png); }",
        "body { background: \\75 rl(https://evil.example/a.png); }",
        "body { background: url(data:image/svg+xml;base64,PHN2Zz4=); }",
        "body { background: url(data:text/html;base64,PGh0bWw+); }",
        "body { background: image-set('https://evil.example/a.png' 1x); }",
        "body { width: expression(alert(1)); }",
        "body { behavior: url(#default#VML); }",
        "body { -moz-binding: url('/xbl.xml'); }",
        "body { background: url(javascript:alert(1)); }",
        "body { content: '</style><script>alert(1)</script>'; }",
        "/* unclosed </style> */",
        "body { color: red; }\x00",
    ],
)
def test_validate_rejects_unsafe_css_constructs(payload):
    with pytest.raises(ApiProblem) as exc_info:
        validate_custom_css(payload)
    assert exc_info.value.status == 400
    assert exc_info.value.code == "custom_css_invalid"


def test_validate_enforces_byte_size_limit():
    oversized = "a" * (MAX_CUSTOM_CSS_BYTES + 1)
    with pytest.raises(ApiProblem) as exc_info:
        validate_custom_css(oversized)
    assert exc_info.value.status == 400
    assert exc_info.value.code == "custom_css_invalid"

    # Multi-byte UTF-8 comment should also respect byte limit
    multibyte = "/* " + ("中" * (MAX_CUSTOM_CSS_BYTES // 3 + 5)) + " */"
    with pytest.raises(ApiProblem) as exc_info:
        validate_custom_css(multibyte)
    assert exc_info.value.status == 400


def test_compute_etag_changes_with_enabled_or_css():
    a = compute_etag(False, ":root { --accent: #111; }")
    b = compute_etag(True, ":root { --accent: #111; }")
    c = compute_etag(True, ":root { --accent: #222; }")
    assert len(a) == 16
    assert a != b
    assert b != c
