"""Role-aware traversal of the real fictional demo surface."""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.db import transaction
from django.test import Client, override_settings
from django.urls import Resolver404, resolve

from apps.core.demo import demo_uuid, seed_demo
from apps.organizations.models import Organization, User
from tests.domain_support import Care4DomainTestCase


class _SurfaceParser(HTMLParser):
    def __init__(self, current_path: str) -> None:
        super().__init__(convert_charrefs=True)
        self.current_path = current_path
        self.links: set[str] = set()
        self.forms: list[tuple[str, str, dict[str, str]]] = []
        self.visible_identifier_fields: set[str] = set()
        self._current_form: dict[str, object] | None = None

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self.links.add(str(values["href"]))
        if tag == "form":
            method = str(values.get("method") or "get").casefold()
            action = str(values.get("action") or self.current_path)
            self._current_form = {
                "method": method,
                "action": action,
                "hidden": {},
                "submits": [],
            }
        if tag == "input":
            field_type = str(values.get("type") or "text").casefold()
            name = str(values.get("name") or "")
            if field_type in {"text", "search"} and name.casefold().endswith(("_uuid", "_id")):
                self.visible_identifier_fields.add(name)
            if self._current_form is not None and name:
                if field_type == "hidden":
                    hidden = self._current_form["hidden"]
                    assert isinstance(hidden, dict)
                    hidden[name] = str(values.get("value") or "")
                elif field_type == "submit":
                    submits = self._current_form["submits"]
                    assert isinstance(submits, list)
                    submits.append((name, str(values.get("value") or "")))
        if tag == "button" and self._current_form is not None:
            button_type = str(values.get("type") or "submit").casefold()
            name = str(values.get("name") or "")
            if button_type == "submit" and name:
                submits = self._current_form["submits"]
                assert isinstance(submits, list)
                submits.append((name, str(values.get("value") or "")))

    def handle_endtag(self, tag: str) -> None:
        if tag != "form" or self._current_form is None:
            return
        method = str(self._current_form["method"])
        action = str(self._current_form["action"])
        hidden = self._current_form["hidden"]
        submits = self._current_form["submits"]
        assert isinstance(hidden, dict)
        assert isinstance(submits, list)
        payloads = [dict(hidden)]
        if submits:
            payloads = [{**hidden, name: value} for name, value in submits]
        self.forms.extend((method, action, payload) for payload in payloads)
        self._current_form = None


def _local_path(value: str) -> str | None:
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        return None
    if parsed.path.startswith("/static/"):
        return None
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


@override_settings(CARE4_OPERATIONAL_MODE="DEMO")
class SeededRoleSurfaceCrawlerTests(Care4DomainTestCase):
    max_pages_per_role = 180

    def _client_for(self, user: User, organization: Organization) -> Client:
        client = Client()
        client.force_login(user)
        session = client.session
        session["active_organization_uuid"] = str(organization.id)
        session.save()
        return client

    def _crawl_role(self, *, username: str, organization: Organization) -> None:
        user = User.objects.get(username=username)
        client = self._client_for(user, organization)
        pending = ["/"]
        visited: set[str] = set()
        post_targets: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, str]] = {}
        while pending:
            path = pending.pop(0)
            if path in visited:
                continue
            self.assertLess(
                len(visited),
                self.max_pages_per_role,
                f"{username} surface exceeded its bounded crawl budget",
            )
            visited.add(path)
            response = client.get(path, follow=True)
            self.assertEqual(
                response.status_code,
                200,
                f"{username} visible GET {path} ended at {response.status_code}",
            )
            self.assertFalse(
                any(
                    location.startswith("/sign-in/") for location, _code in response.redirect_chain
                ),
                f"{username} visible GET {path} unexpectedly required sign-in",
            )
            content_type = response.headers.get("Content-Type", "")
            if not content_type.startswith("text/html"):
                continue
            parser = _SurfaceParser(path)
            parser.feed(response.content.decode("utf-8", errors="strict"))
            self.assertFalse(
                parser.visible_identifier_fields,
                f"{username} saw raw identifier inputs at {path}: "
                f"{sorted(parser.visible_identifier_fields)}",
            )
            for href in parser.links:
                local = _local_path(href)
                if local is not None and local not in visited and "#" not in local:
                    pending.append(local)
            for method, action, payload in parser.forms:
                local = _local_path(action)
                self.assertIsNotNone(local, f"{username} saw an external form action at {path}")
                assert local is not None
                try:
                    resolve(urlsplit(local).path)
                except Resolver404 as exc:
                    self.fail(f"{username} saw unresolved form action {local} at {path}: {exc}")
                if method == "post" and local != "/sign-out/":
                    identity = (local, tuple(sorted(payload.items())))
                    post_targets[identity] = payload

        for target, payload_items in sorted(post_targets):
            payload = post_targets[(target, payload_items)]
            savepoint = transaction.savepoint()
            try:
                response = client.post(target, payload)
                self.assertNotIn(
                    response.status_code,
                    {403, 404, 405, 500},
                    f"{username} rendered POST target {target} but received "
                    f"{response.status_code} with invalid bounded input",
                )
            finally:
                transaction.savepoint_rollback(savepoint)

    def test_every_seeded_role_can_traverse_every_rendered_action(self) -> None:
        seed_demo()
        north = Organization.objects.get(id=demo_uuid("organization:north"))
        for username in (
            "demo-owner-north",
            "demo-privacy-north",
            "demo-scenario-reviewer-north",
            "demo-second-reviewer-north",
            "demo-assignment-reviewer-north",
            "demo-auditor-north",
            "demo-family-contributor-north",
            "demo-recipient-a104",
            "demo-care-worker-c201",
            "demo-care-worker-c202",
            "demo-care-worker-c203",
        ):
            with self.subTest(username=username):
                self._crawl_role(username=username, organization=north)
