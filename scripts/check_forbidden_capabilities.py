"""Enforce Care4's disabled/prohibited capability boundary in active code."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        iter_regular_files,
        read_text,
        relative_name,
        require_list,
        require_mapping,
        run,
        strict_json_load,
    )
else:
    from _check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        iter_regular_files,
        read_text,
        relative_name,
        require_list,
        require_mapping,
        run,
        strict_json_load,
    )

MANIFEST_PATH = REPO_ROOT / "policies/capabilities.v1.json"
VALID_STATUSES = {
    "ACTIVE_LOCAL",
    "DISABLED",
    "PROHIBITED",
    "FUTURE_REVIEW_REQUIRED",
}
REQUIRED_NON_ACTIVE = {
    "accent_scoring",
    "analytics",
    "automatic_assignment",
    "automatic_hire",
    "automatic_reject",
    "candidate_audio_capture",
    "candidate_camera_capture",
    "candidate_voice_analysis",
    "care_recipient_raw_audio_playback_to_candidate",
    "covert_recording",
    "diagnosis",
    "emotion_recognition",
    "external_http_clients",
    "face_recognition",
    "facial_analysis",
    "generated_voice_export",
    "general_model_training",
    "personality_inference",
    "remote_api_endpoints",
    "remote_text_to_speech",
    "runtime_package_download",
    "scraping",
    "telemetry",
    "voiceprint_creation",
}
REQUIRED_ACTIVE_LOCAL = {
    code: {
        "runtime_support": "UNAVAILABLE_SERVER_SIDE",
        "fallback_capability": "text_simulation",
    }
    for code in (
        "non_identifying_local_synthetic_speech",
        "candidate_microphone_capture",
        "local_speech_to_text",
    )
}
REMOVED_CAPABILITY_CODES = {"neutral_text_to_speech"}
SUPPORTED_MODES = {"DEMO", "TRAINING", "SHADOW"}
LOCAL_SYNTHETIC_SPEECH_ASSET = "static/js/local-synthetic-speech.js"
LOCAL_SYNTHETIC_SPEECH_CORE_ASSET = "static/js/synthetic-speech-core.js"
LOCAL_SYNTHETIC_SPEECH_ASSETS = {
    LOCAL_SYNTHETIC_SPEECH_ASSET,
    LOCAL_SYNTHETIC_SPEECH_CORE_ASSET,
}
LOCAL_SYNTHETIC_SPEECH_TEMPLATE = "templates/simulations/session.html"
LOCAL_SYNTHETIC_SPEECH_CONTROLLER = "data-synthetic-speech-controller"
MODEL_PLAYBACK_ASSET = "static/js/open-voice-playback.js"
MODEL_WORKER_ASSET = "static/js/kitten-worker.js"
PRIVATE_VOICE_ASSET = "static/js/private-voice.js"
PRIVATE_VOICE_TEMPLATE = "templates/core/private_voice.html"
ROUTINE_CAPTURE_ASSETS = {
    "static/js/routine-capture-core.js",
    "static/js/routine-capture.js",
}
ROUTINE_CAPTURE_TEMPLATE = "templates/care_profiles/capture.html"
ROUTINE_CAPTURE_REFERENCE_MARKERS = {
    "js/routine-capture-core.js",
    "js/routine-capture.js",
}

FORBIDDEN_IMPORTS = {
    "aiohttp",
    "anthropic",
    "boto3",
    "botocore",
    "cohere",
    "ftplib",
    "google.analytics",
    "google.cloud",
    "http.client",
    "httpx",
    "openai",
    "paramiko",
    "pip",
    "requests",
    "sentry_sdk",
    "smtplib",
    "socket",
    "telemetry",
    "urllib.request",
    "urllib3",
}
SUBPROCESS_CALLS = {
    "os.popen",
    "os.system",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.popen",
    "subprocess.run",
}
DOWNLOAD_COMMAND = re.compile(
    r"(?:\b(?:pip|pip3)\b.*\binstall\b|\b(?:curl|wget)\b|python(?:3)?\s+-m\s+pip\s+install)",
    flags=re.IGNORECASE,
)
FORBIDDEN_CALL_IDENTIFIERS = {
    "accent_score",
    "assign_automatically",
    "auto_assign",
    "auto_hire",
    "auto_reject",
    "automatic_assign",
    "automatic_hire",
    "automatic_reject",
    "candidate_audio_capture",
    "candidate_voice_analysis",
    "care_recipient_raw_audio_playback_to_candidate",
    "clone_voice",
    "diagnose",
    "emotion_score",
    "exact_voice_clone",
    "face_recognition",
    "facial_analysis",
    "generated_voice_export",
    "infer_personality",
    "personality_score",
    "remote_text_to_speech",
    "train_general_model",
    "voiceprint",
}
REMOTE_SETTING_MARKERS = (
    "api_endpoint",
    "api_url",
    "analytics_endpoint",
    "model_endpoint",
    "telemetry_endpoint",
)
RESOURCE_URL = re.compile(
    r"<(?:script|img|link|iframe|audio|video|source)\b[^>]*\b(?:src|href)\s*=\s*"
    r"[\"'](?:https?:)?//",
    flags=re.IGNORECASE,
)
CSS_REMOTE_URL = re.compile(r"url\(\s*[\"']?(?:https?:)?//", flags=re.IGNORECASE)
JS_REMOTE_IMPORT = re.compile(
    r"\bimport(?:\s+[^;]*?\s+from\s+|\s*\()\s*[\"'](?:https?:)?//",
    flags=re.IGNORECASE,
)
JS_EXTERNAL_REQUEST = re.compile(
    r"\b(?:fetch|open)\s*\(\s*[\"'](?:https?:)?//", flags=re.IGNORECASE
)
CSS_REMOTE_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?[\"'](?:https?:)?//", flags=re.IGNORECASE)
JS_PROHIBITED_APIS = {
    "navigator.sendBeacon": "telemetry-capable sendBeacon",
    "new EventSource": "event-stream network client",
    "new WebSocket": "websocket network client",
    "RTCPeerConnection": "peer-to-peer network capability",
}
LOCAL_SPEECH_REQUIRED_MARKERS = (
    "speechSynthesis",
    "SpeechSynthesisUtterance",
    "localService === true",
)
LOCAL_SPEECH_PROHIBITED_PATTERNS = (
    (re.compile(r"\b(?:window\.)?fetch\s*\("), "server or remote speech request"),
    (re.compile(r"\bXMLHttpRequest\b"), "server or remote speech request"),
    (re.compile(r"\bnavigator\.sendBeacon\b"), "telemetry or network request"),
    (re.compile(r"\bnew\s+EventSource\b"), "event-stream network request"),
    (re.compile(r"\bnew\s+WebSocket\b"), "websocket network request"),
    (re.compile(r"\bgetUserMedia\b"), "candidate media capture"),
    (
        re.compile(r"\bMediaRecorder\b"),
        "candidate audio capture or generated-audio recording",
    ),
    (
        re.compile(
            r"\bnew\s+Audio\b|createElement\s*\(\s*[\"']audio[\"']\s*\)",
            flags=re.IGNORECASE,
        ),
        "raw or generated audio playback",
    ),
    (
        re.compile(r"\b(?:AudioContext|OfflineAudioContext)\b"),
        "audio processing or capture",
    ),
    (re.compile(r"\bcreateObjectURL\b"), "generated audio export"),
    (re.compile(r"\b(?:new\s+)?Blob\s*\("), "generated audio persistence or export"),
    (
        re.compile(r"\.download\b|setAttribute\s*\(\s*[\"']download[\"']"),
        "generated audio download",
    ),
    (
        re.compile(r"\b(?:localStorage|sessionStorage|indexedDB)\b"),
        "speech data persistence",
    ),
)
HTML_AUDIO_ELEMENT = re.compile(r"<(?:audio|source)\b", flags=re.IGNORECASE)
HTML_DOWNLOAD_ATTRIBUTE = re.compile(r"\bdownload(?:\s|=|>)", flags=re.IGNORECASE)


def _manifest_capabilities(findings: Findings) -> dict[str, dict[str, JsonValue]]:
    try:
        manifest = require_mapping(
            strict_json_load(MANIFEST_PATH), context=relative_name(MANIFEST_PATH)
        )
    except CheckInputError as exc:
        findings.error(str(exc))
        return {}
    if manifest.get("schema_version") != "1.0":
        findings.error("capability manifest must use schema_version 1.0")
    if manifest.get("manifest_version") != "1.6":
        findings.error("capability manifest must use manifest_version 1.6")
    if manifest.get("default_operational_mode") != "DEMO":
        findings.error("capability manifest default operational mode must be DEMO")
    raw_modes = manifest.get("supported_operational_modes")
    if (
        not isinstance(raw_modes, list)
        or any(not isinstance(mode, str) for mode in raw_modes)
        or set(raw_modes) != SUPPORTED_MODES
        or len(raw_modes) != len(SUPPORTED_MODES)
    ):
        findings.error("capability manifest must support only DEMO, TRAINING, and SHADOW")
    try:
        raw_capabilities = require_list(
            manifest.get("capabilities"), context="capability manifest capabilities"
        )
    except CheckInputError as exc:
        findings.error(str(exc))
        return {}
    capabilities: dict[str, dict[str, JsonValue]] = {}
    for index, raw in enumerate(raw_capabilities):
        if not isinstance(raw, dict):
            findings.error(f"capability manifest capabilities[{index}] must be an object")
            continue
        item: dict[str, JsonValue] = {str(key): value for key, value in raw.items()}
        code = item.get("code")
        status = item.get("status")
        active = item.get("active")
        if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,79}", code):
            findings.error(f"capability manifest capabilities[{index}] has an invalid code")
            continue
        if code in capabilities:
            findings.error(f"capability manifest repeats code {code!r}")
            continue
        if code in REMOVED_CAPABILITY_CODES:
            findings.error(f"capability manifest retains removed capability {code}")
        if status not in VALID_STATUSES:
            findings.error(f"capability {code} has an unsupported status")
        if not isinstance(active, bool):
            findings.error(f"capability {code} active must be boolean")
        elif active != (status == "ACTIVE_LOCAL"):
            findings.error(f"capability {code} active flag conflicts with its status")
        for field in ("description", "data_flow", "governance_note"):
            if not isinstance(item.get(field), str) or not str(item[field]).strip():
                findings.error(f"capability {code} needs a non-empty {field}")
        data_flow = item.get("data_flow")
        if status == "ACTIVE_LOCAL" and data_flow != "LOCAL_ONLY":
            findings.error(f"active local capability {code} must have LOCAL_ONLY data flow")
        elif status == "PROHIBITED" and data_flow != "NO_DATA_FLOW":
            findings.error(f"prohibited capability {code} must have NO_DATA_FLOW")
        elif status in {"DISABLED", "FUTURE_REVIEW_REQUIRED"} and data_flow not in {
            "LOCAL_ONLY",
            "NOT_IMPLEMENTED",
            "NO_DATA_FLOW",
        }:
            findings.error(f"inactive capability {code} declares a non-local data flow")
        capabilities[code] = item
    for code in sorted(REQUIRED_NON_ACTIVE):
        capability = capabilities.get(code)
        if capability is None:
            findings.error(f"capability manifest omits required capability {code}")
        elif capability.get("status") == "ACTIVE_LOCAL" or capability.get("active") is not False:
            findings.error(f"prohibited or external capability {code} is active")
    for code, expected_fields in sorted(REQUIRED_ACTIVE_LOCAL.items()):
        capability = capabilities.get(code)
        if capability is None:
            findings.error(f"capability manifest omits required active local capability {code}")
            continue
        if (
            capability.get("status") != "ACTIVE_LOCAL"
            or capability.get("active") is not True
            or capability.get("data_flow") != "LOCAL_ONLY"
        ):
            findings.error(f"required local capability {code} is not ACTIVE_LOCAL")
        for field, expected in expected_fields.items():
            if capability.get(field) != expected:
                findings.error(f"capability {code} has invalid {field}")
    for code in (
        "self_voice_pronunciation_analysis",
        "self_voice_synthesis",
        "self_voice_extended_enrollment",
    ):
        if capabilities.get(code, {}).get("status") != "ACTIVE_LOCAL":
            findings.error(f"missing private local voice capability {code}")
    if capabilities.get("exact_voice_cloning", {}).get("status") != "FUTURE_REVIEW_REQUIRED":
        findings.error("exact fidelity claim requires independent review")
    return capabilities


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _import_is_forbidden(name: str) -> bool:
    return any(name == blocked or name.startswith(f"{blocked}.") for blocked in FORBIDDEN_IMPORTS)


def _assignment_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Attribute):
        return [target.attr]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for item in target.elts:
            names.extend(_assignment_names(item))
        return names
    return []


def _literal_strings(node: ast.AST) -> list[str]:
    return [
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    ]


def _check_python(path: Path, findings: Findings) -> None:
    try:
        content = read_text(path, maximum_bytes=2 * 1024 * 1024)
        tree = ast.parse(content, filename=relative_name(path))
    except (CheckInputError, SyntaxError) as exc:
        findings.error(f"{relative_name(path)} cannot be safely parsed ({type(exc).__name__})")
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _import_is_forbidden(alias.name):
                    findings.error(
                        f"{relative_name(path)}:{node.lineno} imports network/vendor module "
                        f"{alias.name}"
                    )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported_names = [f"{module}.{alias.name}".strip(".") for alias in node.names]
            if _import_is_forbidden(module) or any(
                _import_is_forbidden(name) for name in imported_names
            ):
                findings.error(
                    f"{relative_name(path)}:{node.lineno} imports a network/vendor module"
                )
        elif isinstance(node, ast.Call):
            called = _dotted_name(node.func).casefold()
            final_identifier = called.rsplit(".", maxsplit=1)[-1]
            if final_identifier in FORBIDDEN_CALL_IDENTIFIERS:
                findings.error(
                    f"{relative_name(path)}:{node.lineno} calls prohibited-capability "
                    f"identifier {final_identifier}"
                )
            if called in SUBPROCESS_CALLS:
                command_text = " ".join(
                    literal
                    for argument in (*node.args, *(item.value for item in node.keywords))
                    for literal in _literal_strings(argument)
                )
                if DOWNLOAD_COMMAND.search(command_text):
                    findings.error(
                        f"{relative_name(path)}:{node.lineno} invokes a runtime download command"
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.casefold() in FORBIDDEN_CALL_IDENTIFIERS:
                findings.error(
                    f"{relative_name(path)}:{node.lineno} defines prohibited-capability "
                    f"identifier {node.name}"
                )
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            for target in targets:
                for name in _assignment_names(target):
                    lowered = name.casefold()
                    if any(marker in lowered for marker in REMOTE_SETTING_MARKERS):
                        if isinstance(value, ast.Constant) and bool(value.value):
                            findings.error(
                                f"{relative_name(path)}:{node.lineno} configures a remote endpoint"
                            )
                    if lowered in {"host", "bind_host", "runserver_host"}:
                        unsafe_bind = ["0", "0", "0", "0"]
                        if (
                            isinstance(value, ast.Constant)
                            and isinstance(value.value, str)
                            and value.value.split(".") == unsafe_bind
                        ):
                            findings.error(
                                f"{relative_name(path)}:{node.lineno} defaults to unsafe "
                                "host binding"
                            )


def _active_python_files(findings: Findings) -> list[Path]:
    result: list[Path] = []
    for root_name in ("care4", "apps"):
        root = REPO_ROOT / root_name
        try:
            files = iter_regular_files(root, suffixes=(".py",))
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        for path in files:
            parts = set(path.relative_to(root).parts)
            if "tests" in parts or path.name.startswith("test_"):
                continue
            result.append(path)
    manage = REPO_ROOT / "manage.py"
    if manage.exists():
        result.append(manage)
    return sorted(result, key=relative_name)


def _check_browser_assets(findings: Findings) -> int:
    scanned = 0
    local_speech_assets_seen: set[str] = set()
    local_speech_contents: list[str] = []
    local_speech_controller_seen = False
    for root_name in ("templates", "static"):
        root = REPO_ROOT / root_name
        if not root.exists():
            findings.error(f"{root_name}/ is missing")
            continue
        try:
            files = iter_regular_files(root, suffixes=(".html", ".css", ".js"))
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        for path in files:
            scanned += 1
            try:
                logical_path = path.relative_to(REPO_ROOT).as_posix()
            except ValueError:
                logical_path = "<outside-repository>"
            try:
                content = read_text(path, maximum_bytes=2 * 1024 * 1024)
            except CheckInputError as exc:
                findings.error(str(exc))
                continue
            if (
                RESOURCE_URL.search(content)
                or CSS_REMOTE_URL.search(content)
                or CSS_REMOTE_IMPORT.search(content)
            ):
                findings.error(f"{relative_name(path)} loads an external browser resource")
            if path.suffix == ".js":
                if JS_REMOTE_IMPORT.search(content):
                    findings.error(f"{relative_name(path)} imports external JavaScript")
                if JS_EXTERNAL_REQUEST.search(content):
                    findings.error(f"{relative_name(path)} requests an external URL")
                for indicator, description in JS_PROHIBITED_APIS.items():
                    if indicator in content:
                        findings.error(f"{relative_name(path)} contains {description}")
                speech_markers_present = any(
                    marker in content for marker in ("speechSynthesis", "SpeechSynthesisUtterance")
                )
                if logical_path in LOCAL_SYNTHETIC_SPEECH_ASSETS:
                    local_speech_assets_seen.add(logical_path)
                    local_speech_contents.append(content)
                    for pattern, description in LOCAL_SPEECH_PROHIBITED_PATTERNS:
                        if pattern.search(content):
                            findings.error(f"{relative_name(path)} contains {description}")
                elif logical_path in {MODEL_PLAYBACK_ASSET, MODEL_WORKER_ASSET}:
                    # Permit the sound output device and the worker's one public-file GET.
                    # Apply the same capture, persistence, export and network bans elsewhere.
                    bounded = content
                    if logical_path == MODEL_PLAYBACK_ASSET:
                        bounded = bounded.replace("window.AudioContext", "soundDevice")
                        bounded = bounded.replace(
                            'window.fetch(path + "voice-delivery/", {mode: "same-origin", '
                            'redirect: "error", cache: "no-store"})',
                            "checkCurrentStyle()",
                            1,
                        )
                    else:
                        bounded = bounded.replace(
                            'fetch(url, { mode: "same-origin", redirect: "error" })',
                            "readLocalFile()",
                            1,
                        )
                    for pattern, description in LOCAL_SPEECH_PROHIBITED_PATTERNS:
                        if pattern.search(bounded):
                            findings.error(f"{relative_name(path)} contains {description}")
                elif speech_markers_present:
                    findings.error(
                        f"{relative_name(path)} uses browser speech outside "
                        f"{LOCAL_SYNTHETIC_SPEECH_ASSET} or "
                        f"{LOCAL_SYNTHETIC_SPEECH_CORE_ASSET}"
                    )
                if logical_path in {
                    "static/js/candidate-push-to-talk.js",
                    "static/js/candidate-pcm-worklet.js",
                    "static/js/asr-worker.js",
                }:
                    bounded = content
                    if logical_path.endswith("/candidate-push-to-talk.js"):
                        bounded = re.sub(
                            r'win\.fetch\("/local-asr/ready",\s*\{\s*'
                            r'credentials: "same-origin",\s*mode: "same-origin",\s*'
                            r'cache: "no-store",\s*redirect: "error",\s*'
                            r"signal: current\.request\.signal,?\s*\}\)",
                            "readEligibility()",
                            bounded,
                            count=1,
                        )
                        bounded = bounded.replace("win.AudioContext", "soundInput")
                        bounded = bounded.replace("?.getUserMedia", "?.hasMicrophone", 1)
                        bounded = re.sub(
                            r"win\.navigator\.mediaDevices\.getUserMedia\(\{\s*"
                            r"audio: \{channelCount: 1, echoCancellation: false, "
                            r"noiseSuppression: false, autoGainControl: false\},\s*"
                            r"video: false,?\s*\}\)",
                            "openApprovedMicrophone()",
                            bounded,
                            count=1,
                        )
                    if logical_path.endswith("/asr-worker.js"):
                        bounded = bounded.replace(
                            'fetch(url, {mode: "same-origin", redirect: "error"})',
                            "readPublicWeight()",
                            1,
                        )
                    for pattern, description in LOCAL_SPEECH_PROHIBITED_PATTERNS:
                        if pattern.search(bounded):
                            findings.error(f"{relative_name(path)} contains {description}")
                    if re.search(
                        r"SpeechRecognition|webkitSpeechRecognition|FormData|XMLHttpRequest",
                        content,
                    ):
                        findings.error(f"{relative_name(path)} uses an unapproved dictation API")
                if logical_path == PRIVATE_VOICE_ASSET:
                    # Audit only the one same-origin fetch and audio-only microphone call.
                    bounded = re.sub(
                        r'win\.fetch\(path, \{method: "POST", credentials: "same-origin", '
                        r'cache: "no-store",\s*mode: "same-origin", redirect: "error", '
                        r"headers, body, \.\.\.extra\}\)",
                        "privateVoiceRequest()",
                        content,
                        count=1,
                    )
                    bounded = re.sub(
                        r"win\.navigator\.mediaDevices\.getUserMedia\(\{audio: \{channelCount: 1,"
                        r"\s*echoCancellation: false, noiseSuppression: false, "
                        r"autoGainControl: false\}, video: false\}\)",
                        "openPrivateMicrophone()",
                        bounded,
                        count=1,
                    ).replace("new win.AudioContext()", "privateAudioDevice()")
                    for pattern, description in LOCAL_SPEECH_PROHIBITED_PATTERNS:
                        if pattern.search(bounded):
                            findings.error(f"{relative_name(path)} contains {description}")
                if "MediaRecorder" in content or (
                    "getUserMedia" in content
                    and logical_path
                    not in {"static/js/candidate-push-to-talk.js", PRIVATE_VOICE_ASSET}
                ):
                    if logical_path not in ROUTINE_CAPTURE_ASSETS:
                        findings.error(
                            f"{relative_name(path)} exposes browser capture outside the "
                            "exact routine-recording asset allowlist"
                        )
            elif path.suffix == ".html":
                if "js/private-voice.js" in content and logical_path != PRIVATE_VOICE_TEMPLATE:
                    findings.error(
                        f"{logical_path} loads private voice outside its enrollment page"
                    )
                if logical_path == PRIVATE_VOICE_TEMPLATE and (
                    HTML_AUDIO_ELEMENT.search(content) or HTML_DOWNLOAD_ATTRIBUTE.search(content)
                ):
                    findings.error(f"{logical_path} exposes reusable private audio")
                if LOCAL_SYNTHETIC_SPEECH_CONTROLLER in content:
                    local_speech_controller_seen = True
                    if logical_path != LOCAL_SYNTHETIC_SPEECH_TEMPLATE:
                        findings.error(
                            f"{relative_name(path)} places the local-speech controller outside "
                            f"{LOCAL_SYNTHETIC_SPEECH_TEMPLATE}"
                        )
                    if HTML_AUDIO_ELEMENT.search(content):
                        findings.error(
                            f"{relative_name(path)} embeds raw or reusable audio in "
                            "candidate simulation"
                        )
                    if HTML_DOWNLOAD_ATTRIBUTE.search(content):
                        findings.error(
                            f"{relative_name(path)} exposes generated voice download or export"
                        )
                if (
                    "js/candidate-push-to-talk.js" in content
                    and logical_path != LOCAL_SYNTHETIC_SPEECH_TEMPLATE
                ):
                    findings.error(f"{logical_path} loads C-201 dictation outside the session page")
                referenced_capture_assets = {
                    marker for marker in ROUTINE_CAPTURE_REFERENCE_MARKERS if marker in content
                }
                if referenced_capture_assets and logical_path != ROUTINE_CAPTURE_TEMPLATE:
                    findings.error(
                        f"{relative_name(path)} references routine-recording JavaScript outside "
                        f"{ROUTINE_CAPTURE_TEMPLATE}"
                    )
    for expected_asset in sorted(LOCAL_SYNTHETIC_SPEECH_ASSETS):
        if expected_asset not in local_speech_assets_seen:
            findings.error(f"{expected_asset} is missing")
    combined_local_speech = "\n".join(local_speech_contents)
    for marker in LOCAL_SPEECH_REQUIRED_MARKERS:
        if marker not in combined_local_speech:
            findings.error(f"approved local-speech core/controller omit required marker {marker}")
    if not local_speech_controller_seen:
        findings.error(
            f"{LOCAL_SYNTHETIC_SPEECH_TEMPLATE} omits {LOCAL_SYNTHETIC_SPEECH_CONTROLLER}"
        )
    return scanned


def main() -> int:
    findings = Findings()
    capabilities = _manifest_capabilities(findings)
    python_files = _active_python_files(findings)
    for path in python_files:
        _check_python(path, findings)
    asset_count = _check_browser_assets(findings)
    return findings.report(
        "forbidden capability policy",
        passed_detail=(
            f"{len(capabilities)} manifest entries, {len(python_files)} active Python files, "
            f"{asset_count} browser assets"
        ),
    )


if __name__ == "__main__":
    run(main)
