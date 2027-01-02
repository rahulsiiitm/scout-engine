from __future__ import annotations

import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

playwright = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright

from scout_engine.applications.browser import (
    AshbyAdapter, AssistedHandoffRequired, GreenhouseAdapter, LeverAdapter, open_form, validate_navigation_url,
)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(headless=True)
        yield instance
        instance.close()


def test_greenhouse_fixture_fills_verified_fields_uploads_and_validates(browser, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-fixture")
    page = browser.new_page()
    page.set_content("""<form><label for='email'>Email</label><input id='email' name='email' type='email' required>
      <label for='first'>First name</label><input id='first' name='first_name' required>
      <label for='resume'>Resume</label><input id='resume' type='file' required></form>""")
    result = GreenhouseAdapter().prepare(page, answers={"email": "test@example.com", "first_name": "Test"}, resume_path=str(resume))
    assert result.validated is True
    assert result.fields_filled == 3
    assert result.resume_uploaded is True
    assert result.submitted is False
    page.close()


def test_unsupported_required_field_creates_assisted_packet(browser, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-fixture")
    page = browser.new_page()
    page.set_content("<form><label for='visa'>Will you require sponsorship?</label><input id='visa' required></form>")
    with pytest.raises(AssistedHandoffRequired) as caught:
        GreenhouseAdapter().prepare(page, answers={"email": "test@example.com"}, resume_path=str(resume))
    assert caught.value.packet["blocker"] == "unknown_required_field"
    assert caught.value.packet["resume_path"] == str(resume)
    assert caught.value.packet["prefilled_answers"] == {"email": "test@example.com"}
    page.close()


def test_captcha_stops_without_attempting_to_solve(browser, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-fixture")
    page = browser.new_page()
    page.set_content("<form><div class='g-recaptcha'></div></form>")
    with pytest.raises(AssistedHandoffRequired, match="CAPTCHA detected"):
        GreenhouseAdapter().prepare(page, answers={}, resume_path=str(resume))
    page.close()


def test_live_mode_is_not_available_in_fixture_adapter(browser, tmp_path):
    page = browser.new_page()
    page.set_content("<form></form>")
    with pytest.raises(PermissionError, match="only permits DRY_RUN"):
        GreenhouseAdapter().prepare(page, answers={}, resume_path=str(tmp_path / "resume.pdf"), mode="AUTHORIZED_AUTO")
    page.close()


def test_navigation_url_requires_https_allowlist_and_public_dns(monkeypatch):
    assert validate_navigation_url("https://boards.greenhouse.io/acme", {"greenhouse.io"})
    with pytest.raises(ValueError, match="HTTPS"):
        validate_navigation_url("http://boards.greenhouse.io/acme", {"greenhouse.io"})
    with pytest.raises(ValueError, match="not allowlisted"):
        validate_navigation_url("https://unknown.example/job", {"greenhouse.io"})
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: [(None, None, None, None, ("127.0.0.1", 443))])
    with pytest.raises(ValueError, match="non-public"):
        validate_navigation_url("https://boards.greenhouse.io/acme", {"greenhouse.io"})


def test_open_form_allows_loopback_only_in_fixture_mode(browser, tmp_path):
    (tmp_path / "index.html").write_text("<title>fixture</title>", encoding="utf-8")
    handler = lambda *a, **kw: SimpleHTTPRequestHandler(*a, directory=str(tmp_path), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    page = browser.new_page()
    try:
        url = f"http://127.0.0.1:{server.server_port}/index.html"
        open_form(page, url, allowed_hosts=set(), fixture_mode=True)
        assert page.title() == "fixture"
    finally:
        page.close()
        server.shutdown()
        thread.join(timeout=2)


def test_site_policy_blocks_hosts_even_when_allowlisted(browser, tmp_path):
    policy = tmp_path / "site_policy.yaml"
    policy.write_text("version: 1\ndefault: blocked\nhosts:\n  greenhouse.io:\n    status: blocked\n", encoding="utf-8")
    page = browser.new_page()
    with pytest.raises(PermissionError, match="site policy blocks"):
        open_form(page, "https://boards.greenhouse.io/example", allowed_hosts={"greenhouse.io"}, site_policy_path=policy)
    page.close()


def test_navigation_guard_does_not_expand_allowlist_for_external_subresources(browser, tmp_path):
    (tmp_path / "index.html").write_text("<img src='https://example.com/pixel'>", encoding="utf-8")
    handler = lambda *a, **kw: SimpleHTTPRequestHandler(*a, directory=str(tmp_path), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    page = browser.new_page()
    failed = []
    page.on("requestfailed", lambda request: failed.append(request.url))
    try:
        open_form(page, f"http://127.0.0.1:{server.server_port}/index.html", allowed_hosts=set(), fixture_mode=True)
        page.wait_for_timeout(100)
        assert any(url.startswith("https://example.com/") for url in failed)
    finally:
        page.close()
        server.shutdown()
        thread.join(timeout=2)


def test_hidden_honeypot_field_is_never_filled(browser, tmp_path):
    page = browser.new_page()
    page.set_content("<form><input name='email' type='email' required><input name='website' tabindex='-1' style='display:none'></form>")
    result = GreenhouseAdapter().prepare(page, answers={"email": "test@example.com", "website": "attacker"},
                                        resume_path=str(tmp_path / "resume.pdf"))
    assert result.validated
    assert page.locator("input[name=website]").input_value() == ""
    page.close()


@pytest.mark.parametrize("adapter,markup,answers", [
    (LeverAdapter(), "<form><label>Email</label><input name='email' type='email' required></form>", {"email": "a@example.com"}),
    (AshbyAdapter(), "<form><label for='school'>University</label><input id='school' required></form>", {"school": "IIIT Manipur"}),
])
def test_lever_and_ashby_patterns_fill_deterministically(browser, tmp_path, adapter, markup, answers):
    page = browser.new_page()
    page.set_content(markup)
    result = adapter.prepare(page, answers=answers, resume_path=str(tmp_path / "resume.pdf"))
    assert result.validated is True
    assert result.submitted is False
    page.close()


def test_client_side_multi_step_form_fills_both_steps_without_submit(browser, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-fixture")
    page = browser.new_page()
    page.set_content("""<form>
      <section id='one'><label for='first'>First name</label><input id='first' required>
        <button type='button' data-next-step id='next'>Next</button></section>
      <section id='two' hidden><label for='email'>Email</label><input id='email' type='email' required>
        <input id='resume' type='file' required></section></form>
      <script>document.querySelector('#next').addEventListener('click',()=>{document.querySelector('#one').hidden=true;document.querySelector('#two').hidden=false})</script>""")
    result = GreenhouseAdapter().prepare(page, answers={"first_name": "Test", "email": "test@example.com"}, resume_path=str(resume))
    assert result.validated is True
    assert result.fields_filled == 3
    assert result.resume_uploaded is True
    assert page.locator("#next").count() == 1
    page.close()
