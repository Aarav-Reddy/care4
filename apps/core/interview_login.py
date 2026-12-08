"""Normal Django password authentication for the two public interview accounts."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.backends import BaseBackend, ModelBackend
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from apps.core.demo import demo_uuid
from apps.organizations.models import MembershipStatus, Role, User
from care4.config import DEMO_RUNTIME_MARKER, DEMO_RUNTIME_MARKER_NAME
from care4.safe_files import SafeFileError, read_bounded_regular_file
from care4.types import is_loopback_request

PUBLIC_USERNAME = "C101"
# The operator publishes this credential for the fictional loopback interview.
PUBLIC_PASSWORD = "DemoPassword"  # noqa: S105  # nosec B105
CANDIDATE_ID = demo_uuid("user:care-worker-c201")
STAFF_USERNAME = "S101"
STAFF_PASSWORD = "StaffDemoPassword"  # noqa: S105  # nosec B105
STAFF_ID = demo_uuid("user:staff-walkthrough")
NORTH_ID = demo_uuid("organization:north")
PUBLIC_ACCOUNTS = {PUBLIC_USERNAME: CANDIDATE_ID, STAFF_USERNAME: STAFF_ID}


def interview_runtime() -> bool:
    base = Path(settings.BASE_DIR)
    root = base / ".care4" / "interview-demo"
    if (
        Path(settings.DATA_ROOT) != root
        or settings.CARE4_OPERATIONAL_MODE != "DEMO"
        or not getattr(settings, "CARE4_LOOPBACK_INTERVIEW_LOGIN", False)
        or getattr(settings, "CARE4_CUSTOMER_DEMO", False)
    ):
        return False
    try:
        marker = read_bounded_regular_file(
            trusted_root=base,
            relative_path=f".care4/interview-demo/{DEMO_RUNTIME_MARKER_NAME}",
            maximum_bytes=512,
            purpose="Fictional interview ownership marker",
        )
    except SafeFileError:
        return False
    return marker == DEMO_RUNTIME_MARKER


def eligible_interview_user(user: User) -> bool:
    if (
        user.pk not in {CANDIDATE_ID, STAFF_ID}
        or not user.is_active
        or user.deleted_at is not None
        or user.is_staff
        or user.is_superuser
        or user.groups.exists()
        or user.user_permissions.exists()
    ):
        return False
    if user.pk == STAFF_ID:
        return user.username == STAFF_USERNAME and not user.memberships.exists()
    memberships = user.memberships.filter(status=MembershipStatus.ACTIVE).values_list(
        "organization_id", "role", "organization__is_active"
    )
    return list(memberships[:2]) == [(NORTH_ID, Role.CARE_WORKER, True)]


class InterviewCandidateBackend(BaseBackend):
    """Constrain this public credential before trying other configured backends."""

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        **kwargs: Any,
    ) -> User | None:
        if username is None or username not in PUBLIC_ACCOUNTS:
            return None
        user = User.objects.filter(pk=PUBLIC_ACCOUNTS[username], username=username).first()
        if user is None:
            if interview_runtime():
                raise PermissionDenied
            return None
        if (
            request is not None
            and interview_runtime()
            and is_loopback_request(request)
            and eligible_interview_user(user)
            and password is not None
            and user.check_password(password)
        ):
            return user
        raise PermissionDenied

    def get_user(self, user_id: object) -> User | None:
        user = ModelBackend().get_user(user_id)
        if user is not None and (
            user.pk == STAFF_ID or (user.pk == CANDIDATE_ID and user.username == PUBLIC_USERNAME)
        ):
            if not interview_runtime() or not eligible_interview_user(user):
                return None
        return user


class LocalLoginView(LoginView):
    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        if interview_runtime() and is_loopback_request(self.request):
            for user in User.objects.filter(pk__in=PUBLIC_ACCOUNTS.values()).defer("password"):
                if PUBLIC_ACCOUNTS.get(user.username) == user.pk and eligible_interview_user(user):
                    if user.pk == STAFF_ID:
                        context["public_staff_login"] = (STAFF_USERNAME, STAFF_PASSWORD)
                    else:
                        context["public_candidate_login"] = (PUBLIC_USERNAME, PUBLIC_PASSWORD)
        return context

    def get_success_url(self) -> str:
        destination = super().get_success_url()
        user = self.request.user
        if user.pk == STAFF_ID:
            return reverse("interview_staff_walkthrough")
        if (
            user.pk == CANDIDATE_ID
            and user.username == PUBLIC_USERNAME
            and destination in {reverse("dashboard"), reverse("presenter_hub")}
        ):
            return reverse("simulations:sessions")
        return destination


@require_safe
def staff_walkthrough(request: HttpRequest) -> HttpResponse:
    if (
        not request.user.is_authenticated
        or request.user.pk != STAFF_ID
        or not interview_runtime()
        or not is_loopback_request(request)
        or not eligible_interview_user(request.user)
    ):
        raise PermissionDenied
    response = render(request, "core/interview_staff.html")
    response.headers["Cache-Control"] = "private, no-store"
    return response
