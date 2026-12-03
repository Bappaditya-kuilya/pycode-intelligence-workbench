"""Regression tests for issue #44: non-UTF-8-encodable parser input must be
rejected through the structured SyntaxErrorInfo path instead of escaping as
a raw UnicodeEncodeError (which the analysis route then reported as HTTP 500).

- A JSON string with a lone surrogate (e.g. "\\ud800") cannot be encoded as
  UTF-8, so SafeASTParser.parse_code() used to raise before its try block.
- Valid non-ASCII source (e.g. "café") must keep parsing normally.
- Oversized source keeps its existing size-limit rejection.
"""

from fastapi.testclient import TestClient

from app.analyzers.ast_parser import SafeASTParser

NON_UTF8_MESSAGE = "Source code contains characters that cannot be encoded as UTF-8."


# ---------------------------------------------------------------------------
# Parser-unit regressions
# ---------------------------------------------------------------------------


def test_lone_surrogate_returns_structured_validation_error():
    """A lone high surrogate is rejected as a structured validation error."""
    tree, err = SafeASTParser.parse_code("\ud800")

    assert tree is None
    assert err is not None
    assert err.line == 1
    assert err.column == 1
    assert err.message == NON_UTF8_MESSAGE
    assert err.snippet is None


def test_lone_low_surrogate_returns_structured_validation_error():
    """A lone low surrogate is rejected the same way."""
    tree, err = SafeASTParser.parse_code("x = '\udc00'\n")

    assert tree is None
    assert err is not None
    assert err.message == NON_UTF8_MESSAGE


def test_surrogate_inside_otherwise_valid_code_is_rejected():
    """A surrogate embedded in valid code is rejected, not partially parsed."""
    tree, err = SafeASTParser.parse_code("x = 1\nname = '\ud800'\n")

    assert tree is None
    assert err is not None
    assert err.message == NON_UTF8_MESSAGE


def test_valid_non_ascii_source_parses_normally():
    """Valid non-ASCII UTF-8 source (accented characters) still parses."""
    tree, err = SafeASTParser.parse_code('name = "café"\n')

    assert err is None
    assert tree is not None


def test_valid_non_ascii_multilingual_source_parses_normally():
    """Valid non-ASCII source in other scripts still parses."""
    tree, err = SafeASTParser.parse_code('greeting = "héllo wörld 🌍"\n')

    assert err is None
    assert tree is not None


def test_oversized_source_still_rejected_with_size_message():
    """Oversized source keeps its existing size-limit rejection."""
    oversized = "x = 1\n" * 17_000
    assert len(oversized.encode("utf-8")) > SafeASTParser.MAX_CODE_BYTES

    tree, err = SafeASTParser.parse_code(oversized)

    assert tree is None
    assert err is not None
    assert "exceeds maximum allowed size" in err.message


# ---------------------------------------------------------------------------
# API regressions (POST /api/analyze)
# ---------------------------------------------------------------------------


def test_api_lone_surrogate_returns_structured_error_not_500(client: TestClient):
    """Lone-surrogate input gets a structured 422 validation error, not HTTP 500.

    Pydantic rejects the lone surrogate at the request boundary; the echoed
    input is sanitized so rendering the 422 payload cannot crash.
    """
    # Send the surrogate as a JSON escape: httpx's json= helper encodes the
    # body as UTF-8 itself and cannot carry a lone surrogate, so post raw bytes.
    raw_body = b'{"title": "T", "code": "\\ud800"}'
    response = client.post(
        "/api/analyze",
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    data = response.json()
    assert data["detail"]
    assert data["detail"][0]["type"] == "string_unicode"
    # The echoed input is sanitized to the replacement character.
    assert data["detail"][0]["input"] == "?"
    assert "UnicodeEncodeError" not in response.text
    assert "surrogates not allowed" not in response.text
    assert "\ud800" not in response.text


def test_api_valid_non_ascii_source_analyzes_successfully(client: TestClient):
    """Valid non-ASCII source still analyzes successfully over the API."""
    response = client.post(
        "/api/analyze", json={"title": "T", "code": 'name = "café"\n'}
    )

    assert response.status_code == 200
    assert response.json()["success"] is True


def test_api_oversized_source_returns_structured_size_error(client: TestClient):
    """Oversized source is rejected through the structured error path."""
    oversized = "x = 1\n" * 17_000
    response = client.post("/api/analyze", json={"title": "T", "code": oversized})

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is False
    assert "exceeds maximum allowed size" in data["error"]["message"]
