"""Serve the fixed public model and browser runtime for the loopback demo."""

import hashlib
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.views.decorators.http import require_GET

from apps.organizations.models import MembershipStatus, Role
from apps.organizations.policies import require_action
from apps.simulations.interview_voice import can_dictate_turn
from apps.simulations.models import SimulationSession
from care4.asr_assets import ASSETS as ASR_ASSETS
from care4.safe_files import SafeFileError, read_bounded_regular_file
from care4.types import Care4Request, is_loopback_request
from care4.voice_assets import ASSETS

WORKER_NAME = "worker.js"
_MEDIA_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".wasm": "application/wasm",
    ".onnx": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".f32": "application/octet-stream",
}


def _local_candidate(request: Care4Request, *, training_playback: bool = False) -> bool:
    return (
        is_loopback_request(request)
        and (
            settings.CARE4_OPERATIONAL_MODE == "DEMO"
            or (
                training_playback
                and settings.CARE4_OPERATIONAL_MODE == "TRAINING"
                and getattr(settings, "SAMPLE_VOICE_REVIEW_ENABLED", False)
            )
        )
        and not getattr(settings, "CARE4_CUSTOMER_DEMO", False)
        and request.active_organization.synthetic_speech_enabled
        and request.user.memberships.filter(
            organization=request.active_organization,
            status=MembershipStatus.ACTIVE,
            role=Role.CARE_WORKER,
        ).exists()
    )


def _asset_bytes(
    name: str,
    *,
    assets: dict[str, tuple[str, int, str]] = ASSETS,
    worker: str = "static/js/kitten-worker.js",
) -> bytes:
    if name == WORKER_NAME:
        return read_bounded_regular_file(
            trusted_root=Path(settings.BASE_DIR),
            relative_path=worker,
            maximum_bytes=512 * 1024,
            allow_empty=False,
            purpose="Local voice worker",
        )
    if name not in assets:
        raise Http404
    relative_path, size, digest = assets[name]
    content = read_bounded_regular_file(
        trusted_root=Path(settings.BASE_DIR),
        relative_path=relative_path,
        maximum_bytes=size,
        allow_empty=False,
        purpose="Local voice asset",
    )
    if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
        raise SafeFileError("Local voice asset failed verification")
    return content


def open_voice_available(request: Care4Request, language: str) -> bool:
    if language.split("-", 1)[0].lower() != "en" or not _local_candidate(
        request, training_playback=True
    ):
        return False
    try:
        for name in (WORKER_NAME, *ASSETS):
            _asset_bytes(name)
    except OSError:
        return False
    return True


@require_GET
@require_action("simulation.participate")
def local_voice_asset(request: Care4Request, name: str) -> HttpResponse:
    if request.META.get("QUERY_STRING") or not _local_candidate(request, training_playback=True):
        raise Http404
    try:
        content = _asset_bytes(name)
    except OSError as exc:
        raise Http404 from exc
    return _private_response(content, name)


def _private_response(content: bytes = b"", name: str = "", *, status: int = 200) -> HttpResponse:
    response = HttpResponse(
        content,
        status=status,
        content_type=_MEDIA_TYPES[Path(name).suffix] if name else None,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def local_dictation_available(request: Care4Request, session: SimulationSession) -> bool:
    if (
        not _local_candidate(request)
        or session.candidate_id != request.user.pk
        or session.organization_id != request.active_organization.pk
        or not can_dictate_turn(session)
    ):
        return False
    try:
        for name in (WORKER_NAME, *ASR_ASSETS):
            _asset_bytes(name, assets=ASR_ASSETS, worker="static/js/asr-worker.js")
    except OSError:
        return False
    return True


@require_GET
@require_action("simulation.participate")
def local_asr_asset(request: Care4Request, name: str) -> HttpResponse:
    from apps.core.demo import demo_uuid

    if (
        request.META.get("QUERY_STRING")
        or request.META.get("CONTENT_LENGTH") not in {None, "", "0"}
        or not _local_candidate(request)
        or name not in {"ready", WORKER_NAME, *ASR_ASSETS}
    ):
        raise Http404
    session = (
        SimulationSession.objects.filter(
            id=demo_uuid("session:synthetic-speech-ordinary"),
            candidate=request.user,
            organization=request.active_organization,
        )
        .select_related("notice_acceptance", "organization", "scenario_set__profile_version")
        .first()
    )
    if session is None:
        raise Http404
    if name == "ready":
        if not local_dictation_available(request, session):
            raise Http404
        return _private_response(status=204)
    if not can_dictate_turn(session):
        raise Http404
    try:
        content = _asset_bytes(name, assets=ASR_ASSETS, worker="static/js/asr-worker.js")
    except OSError as exc:
        raise Http404 from exc
    return _private_response(content, name)
