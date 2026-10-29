from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml


class AssistedHandoffRequired(RuntimeError):
    def __init__(self, code: str, url: str, detail: str, *, resume_path: str | None = None,
                 answers: dict[str, str] | None = None):
        super().__init__(f"{code}: {detail}")
        self.packet = {"url": url, "blocker": code, "detail": detail,
                       "resume_path": resume_path, "prefilled_answers": answers or {}}


def validate_navigation_url(url: str, allowed_hosts: set[str], *, fixture_mode: bool = False) -> str:
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    local_fixture = fixture_mode and hostname in {"127.0.0.1", "localhost", "::1"} and parsed.scheme == "http"
    if not local_fixture and parsed.scheme != "https":
        raise ValueError("navigation requires HTTPS")
    if not hostname or parsed.username or parsed.password:
        raise ValueError("invalid navigation URL")
    if not local_fixture and not any(hostname == h or hostname.endswith("." + h) for h in allowed_hosts):
        raise ValueError("navigation host is not allowlisted")
    if local_fixture:
        return url
    try:
        addresses = {entry[4][0] for entry in socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise ValueError("navigation host could not be resolved") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise ValueError("navigation host resolves to a non-public address")
    return url


def open_form(page, url: str, *, allowed_hosts: set[str], fixture_mode: bool = False,
              site_policy_path: str | Path = "config/site_policy.yaml"):
    """Navigate only to explicitly approved public hosts (loopback is test-only)."""
    validate_navigation_url(url, allowed_hosts, fixture_mode=fixture_mode)
    hostname = (urlparse(url).hostname or "").lower()
    if not fixture_mode:
        policy_file = Path(site_policy_path)
        policy = yaml.safe_load(policy_file.read_text(encoding="utf-8")) if policy_file.exists() else {}
        hosts = policy.get("hosts") or {}
        entry = next((value for host, value in hosts.items() if hostname == host or hostname.endswith("." + host)), None)
        if not entry or entry.get("status", policy.get("default", "blocked")) not in {"auto_allowed", "review_only", "dry_run_only"}:
            raise PermissionError("site policy blocks this host")

    def guard(route, request):
        try:
            request_host = (urlparse(request.url).hostname or "").lower()
            local_fixture_request = fixture_mode and request_host in {"127.0.0.1", "localhost", "::1"}
            if request.method not in {"GET", "HEAD"} and not (local_fixture_request and request.method == "POST"):
                route.abort("blockedbyclient")
                return
            if request.is_navigation_request():
                validate_navigation_url(request.url, allowed_hosts, fixture_mode=fixture_mode)
            else:
                validate_navigation_url(request.url, allowed_hosts | {urlparse(request.url).hostname or ""},
                                        fixture_mode=fixture_mode)
        except ValueError:
            route.abort()
        else:
            route.continue_()

    page.context.route("**/*", guard)
    page.goto(url, wait_until="domcontentloaded")
    validate_navigation_url(page.url, allowed_hosts, fixture_mode=fixture_mode)
    return page


FIELD_ALIASES = {
    "name": {"full name", "name"},
    "first_name": {"first name", "first_name", "firstname"},
    "last_name": {"last name", "last_name", "lastname"},
    "email": {"email", "email address"},
    "phone": {"phone", "phone number", "mobile"},
    "school": {"school", "university", "college"},
    "degree": {"degree", "education"},
    "graduation_year": {"graduation year", "expected graduation", "graduation date"},
    "linkedin": {"linkedin", "linkedin profile"},
    "github": {"github", "github profile"},
    "portfolio": {"website", "portfolio"},
}


def _field_key(label: str) -> str | None:
    normalized = " ".join(label.lower().replace("*", "").split()).strip(": ")
    for key, aliases in FIELD_ALIASES.items():
        if normalized in aliases:
            return key
    return None


@dataclass
class FillResult:
    validated: bool
    fields_filled: int
    resume_uploaded: bool
    submitted: bool = False


class ATSFormAdapter:
    """Deterministic fixture-first form mapper. It has no final-submit action."""
    provider = "ATS"

    def prepare(self, page, *, answers: dict[str, str], resume_path: str,
                mode: str = "DRY_RUN") -> FillResult:
        if mode != "DRY_RUN":
            raise PermissionError(f"{self.provider} adapter only permits DRY_RUN")
        fields_filled = 0
        uploaded = False
        for step in range(10):
            url = page.url
            if page.locator("iframe[src*='captcha'], [class*='captcha'], [id*='captcha']").count():
                raise AssistedHandoffRequired("captcha", url, "CAPTCHA detected; manual completion required", resume_path=resume_path, answers=answers)
            if page.locator("input[type=password]").count() or "sign in" in (page.title() or "").lower():
                raise AssistedHandoffRequired("login_required", url, "login or authentication required", resume_path=resume_path, answers=answers)
            for control in page.locator("input, textarea, select").all():
                if not control.is_visible():
                    continue
                input_type = (control.get_attribute("type") or "text").lower()
                required = bool(control.evaluate("el => el.required"))
                if input_type in {"hidden", "submit", "button", "reset", "checkbox", "radio"}:
                    if required and input_type in {"checkbox", "radio"}:
                        raise AssistedHandoffRequired("unsupported_required_control", url, "required checkbox/radio needs review", resume_path=resume_path, answers=answers)
                    continue
                if input_type == "file":
                    if not uploaded:
                        control.set_input_files(resume_path)
                        uploaded = True
                        fields_filled += 1
                    continue
                label = control.evaluate("el => el.labels?.[0]?.innerText || ''")
                label = label or control.get_attribute("aria-label") or control.get_attribute("name") or control.get_attribute("placeholder") or ""
                key = _field_key(label)
                if not key:
                    if required:
                        raise AssistedHandoffRequired("unknown_required_field", url, f"unrecognized required field: {label or '<unlabeled>'}", resume_path=resume_path, answers=answers)
                    continue
                if key not in answers:
                    if required:
                        raise AssistedHandoffRequired("missing_verified_answer", url, f"no verified answer for {key}", resume_path=resume_path, answers=answers)
                    continue
                control.fill(answers[key])
                fields_filled += 1
            invalid = [control for control in page.locator("input, textarea, select").all()
                       if control.is_visible() and control.evaluate("el => el.required && !el.checkValidity()")]
            if invalid:
                raise AssistedHandoffRequired("form_validation_failed", url, "visible required fields are incomplete or invalid", resume_path=resume_path, answers=answers)
            next_button = page.locator("button[data-next-step]").first
            if next_button.count() and next_button.is_visible() and next_button.get_attribute("type") == "button":
                before = page.url
                next_button.click()
                page.wait_for_timeout(25)
                if page.url != before:
                    raise AssistedHandoffRequired("unexpected_navigation", page.url, "multi-step form changed URL; manual review required", resume_path=resume_path, answers=answers)
                continue
            form = page.locator("form").first
            if not form.count() or not form.evaluate("form => form.checkValidity()"):
                raise AssistedHandoffRequired("form_validation_failed", url, "required fields are incomplete or invalid", resume_path=resume_path, answers=answers)
            break
        else:
            raise AssistedHandoffRequired("step_limit_exceeded", page.url, "form exceeded ten steps", resume_path=resume_path, answers=answers)
        return FillResult(validated=True, fields_filled=fields_filled, resume_uploaded=uploaded)


class GreenhouseAdapter(ATSFormAdapter):
    provider = "Greenhouse"


class LeverAdapter(ATSFormAdapter):
    provider = "Lever"


class AshbyAdapter(ATSFormAdapter):
    provider = "Ashby"

