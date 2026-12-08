"""Repository-wide accessibility and form-submission UI contracts."""

from __future__ import annotations

from pathlib import Path

from django import forms
from django.test import SimpleTestCase

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
TEMPLATE_ROOT = REPOSITORY_ROOT / "templates"
FORM_SAFETY = REPOSITORY_ROOT / "static" / "js" / "form-safety.js"
STYLESHEET = REPOSITORY_ROOT / "static" / "css" / "care4.css"


class AccessibilityUiReliabilityTests(SimpleTestCase):
    def test_every_template_with_a_mutating_form_receives_global_submission_safety(
        self,
    ) -> None:
        base_source = (TEMPLATE_ROOT / "base.html").read_text(encoding="utf-8")
        self.assertEqual(base_source.count("js/form-safety.js"), 1)
        self.assertIn("src=\"{% static 'js/form-safety.js' %}\" defer", base_source)

        templates_with_post_forms: list[str] = []
        for path in sorted(TEMPLATE_ROOT.rglob("*.html")):
            source = path.read_text(encoding="utf-8")
            if 'method="post"' not in source:
                continue
            templates_with_post_forms.append(path.relative_to(REPOSITORY_ROOT).as_posix())
            if path.name != "base.html":
                self.assertIn(
                    '{% extends "base.html" %}',
                    source,
                    f"{path} must inherit the global form-safety asset",
                )
        self.assertGreater(len(templates_with_post_forms), 20)

        script = FORM_SAFETY.read_text(encoding="utf-8")
        self.assertIn('querySelectorAll("form")', script)
        self.assertIn("filter(mutatesServerState)", script)
        self.assertIn('addEventListener("pageshow"', script)
        self.assertNotIn("form[data-submit-once]", script)

    def test_bound_forms_keep_valid_values_when_another_field_is_invalid(self) -> None:
        class SyntheticIntakeForm(forms.Form):
            display_code = forms.CharField()
            source_note = forms.CharField()

        form = SyntheticIntakeForm(
            data={"display_code": "", "source_note": "Synthetic family report"}
        )
        self.assertFalse(form.is_valid())
        rendered = form.as_div()
        self.assertIn('id="id_display_code_error"', rendered)
        self.assertIn('aria-invalid="true"', rendered)
        self.assertIn('value="Synthetic family report"', rendered)

    def test_all_tables_have_a_bounded_scroll_container_and_runtime_semantics(self) -> None:
        sources = [path.read_text(encoding="utf-8") for path in TEMPLATE_ROOT.rglob("*.html")]
        table_count = sum(source.count("<table") for source in sources)
        scroll_container_count = sum(source.count('class="table-scroll') for source in sources)
        self.assertGreater(table_count, 0)
        self.assertEqual(table_count, scroll_container_count)

        script = FORM_SAFETY.read_text(encoding="utf-8")
        self.assertIn('setAttribute("tabindex", "0")', script)
        self.assertIn('setAttribute("role", "region")', script)
        self.assertIn('setAttribute("scope", "col")', script)
        self.assertIn('setAttribute("scope", "row")', script)

    def test_css_keeps_focus_reflow_motion_and_forced_color_safeguards(self) -> None:
        css = STYLESHEET.read_text(encoding="utf-8")
        self.assertIn("outline: .2rem solid var(--focus-inner)", css)
        self.assertIn("box-shadow: 0 0 0 .42rem var(--focus)", css)
        self.assertIn("@media (forced-colors: active)", css)
        self.assertIn("outline: .2rem solid CanvasText", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("@media (max-width: 38rem)", css)
        self.assertIn("html { min-width: 0", css)
        self.assertIn("overscroll-behavior-inline: contain", css)

    def test_errors_and_ordinary_updates_have_distinct_live_region_policies(self) -> None:
        source = FORM_SAFETY.read_text(encoding="utf-8")
        self.assertIn("normalizeLiveRegions", source)
        self.assertIn('setAttribute("aria-live", "polite")', source)
        self.assertIn('setAttribute("aria-live", "assertive")', source)
        self.assertIn('setAttribute("aria-atomic", "true")', source)
        self.assertIn('setAttribute("data-error-summary", "true")', source)
        self.assertIn('link.setAttribute("href", `#${entry.control.id}`)', source)
