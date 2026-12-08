from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from care4.types import Care4Request


@login_required
@require_POST
def switch_organization(request: Care4Request) -> HttpResponse:
    organization_id = request.POST.get("organization_id", "")
    membership = request.user.memberships.filter(
        organization_id=organization_id, status="ACTIVE", organization__is_active=True
    ).first()
    if membership is None:
        return redirect("dashboard")
    request.session.cycle_key()
    request.session["active_organization_uuid"] = str(membership.organization_id)
    candidate = request.POST.get("next", "")
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(candidate)
    return redirect(reverse("dashboard"))
