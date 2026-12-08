"""Branded, non-sensitive recovery pages for local demo failures."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def _render_error(
    request: HttpRequest,
    *,
    status: int,
    title: str,
    explanation: str,
) -> HttpResponse:
    response = render(
        request,
        "errors/error.html",
        {"status_code": status, "error_title": title, "explanation": explanation},
        status=status,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def bad_request(request: HttpRequest, exception: Any) -> HttpResponse:
    del exception
    return _render_error(
        request,
        status=400,
        title="That request could not be used",
        explanation="Review the entered information and try the safe workflow again.",
    )


def permission_denied(request: HttpRequest, exception: Any) -> HttpResponse:
    del exception
    return _render_error(
        request,
        status=403,
        title="This page is not available for your role",
        explanation="Return to your workspace or ask an authorized Care4 reviewer for help.",
    )


def page_not_found(request: HttpRequest, exception: Any) -> HttpResponse:
    del exception
    return _render_error(
        request,
        status=404,
        title="We could not find that page",
        explanation="The record may be unavailable, expired, or outside your organization.",
    )


def server_error(request: HttpRequest) -> HttpResponse:
    return _render_error(
        request,
        status=500,
        title="Care4 could not complete that step",
        explanation="No success was recorded. Return to the workspace and retry once.",
    )
