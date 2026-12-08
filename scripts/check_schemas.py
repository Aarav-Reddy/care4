"""Validate Care4 schemas and canonical JSON policy/ontology artifacts offline."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urldefrag, urljoin

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource

_REPOSITORY_IMPORT_ROOT = Path(__file__).absolute().parent.parent
if str(_REPOSITORY_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_IMPORT_ROOT))

from care4.scenario_graph import scenario_graph_issues  # noqa: E402

if TYPE_CHECKING:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        canonical_json_bytes,
        iter_regular_files,
        read_bytes,
        relative_name,
        require_list,
        require_mapping,
        run,
        selected_data_root,
        sha256_hex,
        strict_json_load,
    )
else:
    from _check_common import (
        REPO_ROOT,
        CheckInputError,
        Findings,
        JsonValue,
        canonical_json_bytes,
        iter_regular_files,
        read_bytes,
        relative_name,
        require_list,
        require_mapping,
        run,
        selected_data_root,
        sha256_hex,
        strict_json_load,
    )

SCHEMA_ROOT = REPO_ROOT / "schemas/v1"
ONTOLOGY_ROOT = REPO_ROOT / "ontology/v1"
POLICY_ROOT = REPO_ROOT / "policies"

REQUIRED_SCHEMAS = {
    "aggregate-fairness-input.schema.json",
    "assessment-comparison-details.schema.json",
    "assessment-package.schema.json",
    "assessment-plan-snapshot.schema.json",
    "assessment-reconciliation.schema.json",
    "assignment-support-review.schema.json",
    "audit-event.schema.json",
    "build-manifest.schema.json",
    "candidate-assessment-export.schema.json",
    "candidate-participation-export.schema.json",
    "candidate-readiness-export.schema.json",
    "candidate-retest-export.schema.json",
    "candidate-training-export.schema.json",
    "care-recipient-profile.schema.json",
    "communication-style-profile.schema.json",
    "consent-grant.schema.json",
    "deletion-result.schema.json",
    "generated-scenario-instance.schema.json",
    "media-metadata.schema.json",
    "ontology-version.schema.json",
    "outcome-observation.schema.json",
    "privacy-export.schema.json",
    "profile-source-item.schema.json",
    "redacted-result-summary.schema.json",
    "redacted-result-summary-export.schema.json",
    "readiness-record.schema.json",
    "routine-interaction-annotation.schema.json",
    "rubric.schema.json",
    "runtime-support.schema.json",
    "scenario-template.schema.json",
    "simulation-session.schema.json",
    "speech-presentation-safety.schema.json",
    "speech-presentation-variant.schema.json",
    "subject-consent-export.schema.json",
    "system-draft-disposition.schema.json",
    "system-draft-observation.schema.json",
    "synthetic-utterance-browser-plan.schema.json",
    "synthetic-utterance-plan.schema.json",
    "training-plan.schema.json",
    "verification-report.schema.json",
}
REQUIRED_ONTOLOGY = {
    "scenario_ontology.json",
    "rubric.json",
    "speech_presentation_variants.json",
    "training_modules.json",
}
REQUIRED_POLICIES = {
    "build_manifest.v1.json",
    "capabilities.v1.json",
    "data_inventory.v1.json",
    "runtime-support.v1.json",
    "speech-presentation-safety.v1.json",
}
ONTOLOGY_SCHEMA_BY_FILENAME = {
    "scenario_ontology.json": "ontology-version.schema.json",
    "rubric.json": "rubric.schema.json",
    "speech_presentation_variants.json": "speech-presentation-variant.schema.json",
    "training_modules.json": "training-module-catalog.schema.json",
}
POLICY_SCHEMA_BY_FILENAME = {
    "build_manifest.v1.json": "build-manifest.schema.json",
    "capabilities.v1.json": "capability-manifest.schema.json",
    "data_inventory.v1.json": "data-inventory.schema.json",
    "runtime-support.v1.json": "runtime-support.schema.json",
    "speech-presentation-safety.v1.json": "speech-presentation-safety.schema.json",
}
VERSION_FIELD_BY_SCHEMA = {
    "assessment-package.schema.json": "package_schema_version",
    "audit-event.schema.json": "version",
}
BUILD_MANIFEST_PATH = POLICY_ROOT / "build_manifest.v1.json"
ROOT_AGENTS_PATH = REPO_ROOT / "AGENTS.md"
VERIFICATION_REPORT_PATH = selected_data_root() / "reports" / "verification-latest.json"
VERIFICATION_REPORT_LABEL = VERIFICATION_REPORT_PATH.relative_to(REPO_ROOT).as_posix()
MAX_DIGESTED_ARTIFACT_BYTES = 8 * 1024 * 1024
VERIFICATION_STATUSES = frozenset(
    {"PASS", "FAIL", "SKIPPED", "UNAVAILABLE", "TIMED_OUT", "NOT_RUN"}
)


def _walk_json_objects(value: JsonValue) -> Iterable[dict[str, JsonValue]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json_objects(child)


def _walk_json_nodes(
    value: JsonValue, path: tuple[str | int, ...] = ()
) -> Iterable[tuple[dict[str, JsonValue], tuple[str | int, ...]]]:
    if isinstance(value, dict):
        yield value, path
        for key, child in value.items():
            yield from _walk_json_nodes(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_json_nodes(child, (*path, index))


def _check_schema_shape(path: Path, schema: dict[str, JsonValue], findings: Findings) -> None:
    schema_declaration = schema.get("$schema")
    if not isinstance(schema_declaration, str) or "2020-12" not in schema_declaration:
        findings.error(f"{relative_name(path)} must declare JSON Schema draft 2020-12")
    schema_id = schema.get("$id")
    if not isinstance(schema_id, str) or not schema_id.strip():
        findings.error(f"{relative_name(path)} must declare a non-empty $id")
    if not isinstance(schema.get("title"), str) or not schema["title"]:
        findings.error(f"{relative_name(path)} must declare a title")
    if path.name != "common.schema.json":
        version_field = VERSION_FIELD_BY_SCHEMA.get(path.name, "schema_version")
        required = schema.get("required")
        properties = schema.get("properties")
        if not isinstance(required, list) or version_field not in required:
            findings.error(f"{relative_name(path)} must require {version_field}")
        if not isinstance(properties, dict) or version_field not in properties:
            findings.error(f"{relative_name(path)} must define {version_field}")
    for node, node_path in _walk_json_nodes(schema):
        in_conditional_refinement = any(
            segment in {"if", "then", "else"} for segment in node_path if isinstance(segment, str)
        )
        is_object_schema = (
            node.get("type") == "object" and "properties" in node and not in_conditional_refinement
        )
        if not is_object_schema:
            continue
        additional = node.get("additionalProperties")
        unevaluated = node.get("unevaluatedProperties")
        has_declared_dynamic_values = isinstance(additional, dict)
        if additional is not False and unevaluated is not False and not has_declared_dynamic_values:
            findings.error(
                f"{relative_name(path)} has an object schema that does not close unknown fields"
            )
            break


def _load_schemas(
    findings: Findings,
) -> tuple[dict[str, dict[str, JsonValue]], Registry[Any]]:
    try:
        schema_files = iter_regular_files(SCHEMA_ROOT, suffixes=(".schema.json",))
    except CheckInputError as exc:
        findings.error(str(exc))
        return {}, Registry()
    found_names = {path.name for path in schema_files}
    for missing in sorted(REQUIRED_SCHEMAS - found_names):
        findings.error(f"schemas/v1/{missing} is missing")
    schemas_by_id: dict[str, dict[str, JsonValue]] = {}
    registry: Registry[Any] = Registry()
    for path in schema_files:
        try:
            schema = require_mapping(strict_json_load(path), context=relative_name(path))
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        _check_schema_shape(path, schema, findings)
        try:
            Draft202012Validator.check_schema(cast(dict[str, Any], schema))
        except SchemaError:
            findings.error(f"{relative_name(path)} is not a valid draft 2020-12 schema")
            continue
        schema_id = schema.get("$id")
        if not isinstance(schema_id, str) or not schema_id:
            continue
        if schema_id in schemas_by_id:
            findings.error(f"duplicate schema $id in {relative_name(path)}")
            continue
        schemas_by_id[schema_id] = schema
        try:
            resource = Resource.from_contents(cast(dict[str, Any], schema))
            registry = registry.with_resource(schema_id, resource)
        except Exception as exc:
            findings.error(f"{relative_name(path)} cannot be registered ({type(exc).__name__})")
    return schemas_by_id, registry


def _check_schema_references(
    schemas_by_id: dict[str, dict[str, JsonValue]], findings: Findings
) -> None:
    known_ids = set(schemas_by_id)
    for schema_id, schema in sorted(schemas_by_id.items()):
        for node in _walk_json_objects(schema):
            reference = node.get("$ref")
            if not isinstance(reference, str) or reference.startswith("#"):
                continue
            resolved, _fragment = urldefrag(urljoin(schema_id, reference))
            if resolved not in known_ids:
                findings.error(f"schema {schema_id} has an unresolved non-local $ref")


def _schema_by_filename(
    schemas_by_id: dict[str, dict[str, JsonValue]], filename: str
) -> dict[str, JsonValue] | None:
    for schema_id, schema in schemas_by_id.items():
        if schema_id.rstrip("/").endswith(f"/{filename}") or schema_id.endswith(filename):
            return schema
    return None


def _validate_instance(
    instance: JsonValue,
    schema: dict[str, JsonValue],
    registry: Registry[Any],
    *,
    context: str,
    findings: Findings,
) -> None:
    try:
        validator = Draft202012Validator(
            cast(dict[str, Any], schema),
            registry=registry,
            format_checker=FormatChecker(),
        )
        errors = list(validator.iter_errors(cast(Any, instance)))
    except NoSuchResource:
        findings.error(f"{context} validation encountered an unresolved schema reference")
        return
    except Exception as exc:
        findings.error(f"{context} validation failed internally ({type(exc).__name__})")
        return
    errors.sort(key=lambda error: (str(error.json_path), str(error.validator)))
    for error in errors[:20]:
        location = "$"
        if error.absolute_path:
            location += "".join(
                f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path
            )
        findings.error(f"{context} violates schema at {location} ({error.validator})")
    if len(errors) > 20:
        findings.error(f"{context} has {len(errors) - 20} additional schema violations")


def _check_unique_codes(values: JsonValue, *, context: str, findings: Findings) -> None:
    try:
        items = require_list(values, context=context)
    except CheckInputError as exc:
        findings.error(str(exc))
        return
    seen: set[str] = set()
    for index, raw_item in enumerate(items):
        if not isinstance(raw_item, dict):
            findings.error(f"{context}[{index}] must be an object")
            continue
        identifier = raw_item.get(
            "id",
            raw_item.get(
                "code",
                raw_item.get(
                    "criterion_code",
                    raw_item.get("module_code", raw_item.get("template_id")),
                ),
            ),
        )
        if not isinstance(identifier, str) or not identifier:
            findings.error(f"{context}[{index}] needs a non-empty id or code")
        elif identifier in seen:
            findings.error(f"{context} contains duplicate identifier {identifier!r}")
        else:
            seen.add(identifier)


def _validate_catalogs(
    schemas_by_id: dict[str, dict[str, JsonValue]],
    registry: Registry[Any],
    findings: Findings,
) -> int:
    try:
        ontology_files = iter_regular_files(ONTOLOGY_ROOT, suffixes=(".json",))
    except CheckInputError as exc:
        findings.error(str(exc))
        return 0
    found_names = {path.name for path in ontology_files}
    for missing in sorted(REQUIRED_ONTOLOGY - found_names):
        findings.error(f"ontology/v1/{missing} is missing")
    loaded: dict[str, JsonValue] = {}
    for path in ontology_files:
        try:
            loaded[path.name] = strict_json_load(path)
            canonical_json_bytes(loaded[path.name])
        except CheckInputError as exc:
            findings.error(str(exc))
    for instance_name, instance in sorted(loaded.items()):
        if not isinstance(instance, dict):
            continue
        declared_schema_id = instance.get("schema_id")
        if not isinstance(declared_schema_id, str):
            findings.error(f"ontology/v1/{instance_name} needs schema_id")
            continue
        declared_schema = schemas_by_id.get(declared_schema_id)
        if declared_schema is None:
            findings.error(f"ontology/v1/{instance_name} declares an unknown schema_id")
            continue
        expected_filename = ONTOLOGY_SCHEMA_BY_FILENAME.get(instance_name)
        expected_schema = (
            _schema_by_filename(schemas_by_id, expected_filename)
            if expected_filename is not None
            else None
        )
        if expected_schema is None or declared_schema is not expected_schema:
            findings.error(f"ontology/v1/{instance_name} does not declare its canonical schema")
            continue
        _validate_instance(
            instance,
            declared_schema,
            registry,
            context=f"ontology/v1/{instance_name}",
            findings=findings,
        )
    ontology = loaded.get("scenario_ontology.json")
    if isinstance(ontology, dict):
        templates = ontology.get("templates")
        _check_unique_codes(
            templates, context="ontology/v1/scenario_ontology.json templates", findings=findings
        )
        template_schema = _schema_by_filename(schemas_by_id, "scenario-template.schema.json")
        if template_schema is None:
            findings.error("cannot locate scenario-template schema by $id")
        elif isinstance(templates, list):
            for index, template in enumerate(templates):
                _validate_instance(
                    template,
                    template_schema,
                    registry,
                    context=f"scenario_ontology.templates[{index}]",
                    findings=findings,
                )
                if isinstance(template, dict):
                    for issue in scenario_graph_issues(template):
                        findings.error(f"scenario graph integrity: {issue}")
    rubric = loaded.get("rubric.json")
    if isinstance(rubric, dict):
        _check_unique_codes(
            rubric.get("criteria"),
            context="ontology/v1/rubric.json criteria",
            findings=findings,
        )
    training = loaded.get("training_modules.json")
    if isinstance(training, dict):
        if not isinstance(training.get("schema_version"), str):
            findings.error("ontology/v1/training_modules.json needs schema_version")
        if not isinstance(training.get("schema_id"), str):
            findings.error("ontology/v1/training_modules.json needs schema_id")
        _check_unique_codes(
            training.get("modules"),
            context="ontology/v1/training_modules.json modules",
            findings=findings,
        )
    return len(loaded)


def _validate_examples(
    schemas_by_id: dict[str, dict[str, JsonValue]],
    registry: Registry[Any],
    findings: Findings,
) -> int:
    examples_root = SCHEMA_ROOT / "examples"
    if not examples_root.exists():
        return 0
    try:
        examples = iter_regular_files(examples_root, suffixes=(".example.json",))
    except CheckInputError as exc:
        findings.error(str(exc))
        return 0
    for path in examples:
        schema_filename = path.name.removesuffix(".example.json") + ".schema.json"
        schema = _schema_by_filename(schemas_by_id, schema_filename)
        if schema is None:
            findings.error(f"{relative_name(path)} has no matching schema")
            continue
        try:
            instance = strict_json_load(path)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        _validate_instance(
            instance,
            schema,
            registry,
            context=relative_name(path),
            findings=findings,
        )
    return len(examples)


def _validate_policy_json(
    schemas_by_id: dict[str, dict[str, JsonValue]],
    registry: Registry[Any],
    findings: Findings,
) -> int:
    try:
        policy_files = iter_regular_files(POLICY_ROOT, suffixes=(".json",))
    except CheckInputError as exc:
        findings.error(str(exc))
        return 0
    found_names = {path.name for path in policy_files}
    for missing in sorted(REQUIRED_POLICIES - found_names):
        findings.error(f"policies/{missing} is missing")
    for path in policy_files:
        try:
            value = strict_json_load(path)
            policy = require_mapping(value, context=relative_name(path))
            canonical_json_bytes(value)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        declared_schema_id = policy.get("schema_id")
        if not isinstance(declared_schema_id, str):
            findings.error(f"{relative_name(path)} needs schema_id")
            continue
        declared_schema = schemas_by_id.get(declared_schema_id)
        if declared_schema is None:
            findings.error(f"{relative_name(path)} declares an unknown schema_id")
            continue
        expected_filename = POLICY_SCHEMA_BY_FILENAME.get(path.name)
        expected_schema = (
            _schema_by_filename(schemas_by_id, expected_filename)
            if expected_filename is not None
            else None
        )
        if expected_schema is None or declared_schema is not expected_schema:
            findings.error(f"{relative_name(path)} does not declare its canonical schema")
            continue
        _validate_instance(
            policy,
            declared_schema,
            registry,
            context=relative_name(path),
            findings=findings,
        )
    return len(policy_files)


def _artifact_digest(path: Path) -> str:
    return sha256_hex(read_bytes(path, maximum_bytes=MAX_DIGESTED_ARTIFACT_BYTES))


def _latest_verification_results(findings: Findings) -> list[dict[str, str]] | None:
    if VERIFICATION_REPORT_PATH.is_symlink():
        findings.error("latest verification report is a symlink")
        return None
    if not VERIFICATION_REPORT_PATH.exists():
        return None
    try:
        report = require_mapping(
            strict_json_load(
                VERIFICATION_REPORT_PATH,
                maximum_bytes=4 * 1024 * 1024,
            ),
            context=VERIFICATION_REPORT_LABEL,
        )
        commands = require_list(
            report.get("commands"),
            context=f"{VERIFICATION_REPORT_LABEL} commands",
        )
    except CheckInputError as exc:
        findings.error(str(exc))
        return None
    if not commands or len(commands) > 128:
        findings.error("latest verification report must contain between 1 and 128 commands")
        return None
    results: list[dict[str, str]] = []
    for index, value in enumerate(commands):
        if not isinstance(value, dict):
            findings.error(f"latest verification report command {index} must be an object")
            return None
        command = value.get("command")
        status = value.get("status")
        if not isinstance(command, str) or not command or len(command) > 1_000:
            findings.error(f"latest verification report command {index} has an invalid command")
            return None
        if not isinstance(status, str) or status not in VERIFICATION_STATUSES:
            findings.error(f"latest verification report command {index} has an invalid status")
            return None
        if command.endswith("scripts/check_schemas.py"):
            # This checker validates the manifest, so its own prior result is
            # intentionally excluded from the manifest/report freshness link.
            continue
        results.append({"command": command, "status": status})
    return results


def _check_build_manifest_freshness(findings: Findings) -> None:
    try:
        manifest = require_mapping(
            strict_json_load(BUILD_MANIFEST_PATH),
            context="policies/build_manifest.v1.json",
        )
    except CheckInputError as exc:
        findings.error(str(exc))
        return

    expected_scalar_digests = {
        "root_agents_sha256": ROOT_AGENTS_PATH,
        "dependency_lock_sha256": REPO_ROOT / "requirements.lock.txt",
        "ontology_sha256": ONTOLOGY_ROOT / "scenario_ontology.json",
        "rubric_sha256": ONTOLOGY_ROOT / "rubric.json",
        "capability_manifest_sha256": POLICY_ROOT / "capabilities.v1.json",
        "runtime_support_policy_sha256": POLICY_ROOT / "runtime-support.v1.json",
        "speech_presentation_catalog_sha256": (ONTOLOGY_ROOT / "speech_presentation_variants.json"),
        "speech_presentation_safety_policy_sha256": (
            POLICY_ROOT / "speech-presentation-safety.v1.json"
        ),
    }
    for field, path in expected_scalar_digests.items():
        try:
            actual = _artifact_digest(path)
        except CheckInputError as exc:
            findings.error(str(exc))
            continue
        if manifest.get(field) != actual:
            findings.error(f"build manifest {field} is stale")

    recorded_schema_digests = manifest.get("schema_digests")
    if not isinstance(recorded_schema_digests, list):
        findings.error("build manifest schema_digests must be an array")
    else:
        recorded: dict[str, str] = {}
        for value in recorded_schema_digests:
            if not isinstance(value, dict):
                continue
            recorded_path = value.get("path")
            digest = value.get("sha256")
            if isinstance(recorded_path, str) and isinstance(digest, str):
                recorded[recorded_path] = digest
        expected: dict[str, str] = {}
        for path in sorted(SCHEMA_ROOT.glob("*.schema.json"), key=relative_name):
            relative = relative_name(path)
            try:
                expected[relative] = _artifact_digest(path)
            except CheckInputError as exc:
                findings.error(str(exc))
        if recorded != expected:
            findings.error("build manifest schema_digests do not match the schema set")

    expected_migrations = sorted(
        f"{path.parents[1].name}.{path.stem}"
        for path in (REPO_ROOT / "apps").glob("*/migrations/[0-9][0-9][0-9][0-9]_*.py")
    )
    if manifest.get("migrations") != expected_migrations:
        findings.error("build manifest migration inventory is stale")

    latest_results = _latest_verification_results(findings)
    if latest_results is not None and manifest.get("verification_results") != latest_results:
        findings.error(
            "build manifest verification_results do not match the latest verification report"
        )


def main() -> int:
    findings = Findings()
    schemas_by_id, registry = _load_schemas(findings)
    _check_schema_references(schemas_by_id, findings)
    catalog_count = _validate_catalogs(schemas_by_id, registry, findings)
    example_count = _validate_examples(schemas_by_id, registry, findings)
    policy_count = _validate_policy_json(schemas_by_id, registry, findings)
    _check_build_manifest_freshness(findings)
    return findings.report(
        "schema and canonical artifact validation",
        passed_detail=(
            f"{len(schemas_by_id)} schemas, {catalog_count} catalogs, "
            f"{example_count} examples, {policy_count} policies"
        ),
    )


if __name__ == "__main__":
    run(main)
