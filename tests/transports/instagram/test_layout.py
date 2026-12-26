"""R-IG12: a caption keeps the spacing its author gave it."""

import pytest

from comms.transports.instagram.layout import laid_out, spacing


@pytest.mark.parametrize(
    ("given", "posted"),
    [
        ("One\n\nTwo\n\n#tag", "One\n\nTwo\n\n#tag"),  # already right: untouched
        ("One\nTwo", "One\nTwo"),  # a single break is never doubled for the author
        ("One\r\n\r\nTwo", "One\n\nTwo"),
        ("One\u2029\u2029Two\u2028Three", "One\n\nTwo\nThree"),
        ("One\\n\\nTwo", "One\n\nTwo"),  # escaped twice on the way here
        ("One\\r\\nTwo", "One\nTwo"),
        ("C:\\new\nTwo", "C:\\new\nTwo"),  # real breaks survived: a backslash is the author's
        ("One  \n \t \nTwo", "One\n\nTwo"),  # a blank line of spaces
        ("One\n\n\n\n\n\nTwo", "One\n\n\nTwo"),
        ("\n\nOne\n", "One"),
        ("سلام\n\nدنیا\u200c", "سلام\n\nدنیا\u200c"),  # the zero-width non-joiner stays
        ("One\n\u2800\nTwo", "One\n\u2800\nTwo"),  # an invisible spacer is the author's
    ],
)
def test_laid_out(given, posted):
    assert laid_out(given) == posted
    assert laid_out(posted) == posted


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", (0, 0, None)),
        ("One", (1, 1, None)),
        ("One\nTwo", (2, 1, "NO_BLANK_LINES")),
        ("One\nTwo\n\nThree", (3, 2, None)),
    ],
)
def test_spacing(text, expected):
    assert spacing(text) == expected
