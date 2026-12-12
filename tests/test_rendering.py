from __future__ import annotations

from nexus.ui.rendering import render_safe_markdown


def test_chat_markdown_escapes_untrusted_html_and_scripts() -> None:
    rendered = render_safe_markdown('<script>alert("x")</script><img src=x onerror="alert(1)">')
    assert "<script>" not in rendered
    assert "<img" not in rendered
    assert "<img" not in rendered
    assert "onerror=&quot;" in rendered
    assert "&lt;script&gt;" in rendered


def test_chat_markdown_removes_remote_images_and_unsafe_link_schemes() -> None:
    rendered = render_safe_markdown(
        "![tracking pixel](https://attacker.example/pixel) "
        "[unsafe](javascript:alert(1)) [safe](https://example.org/path)"
    )
    assert "<img" not in rendered
    assert "attacker.example" not in rendered
    assert "javascript:" not in rendered
    assert 'href="https://example.org/path"' in rendered
