"""Lint tracked JSON files, Draft-04 schemas, and RAML-linked examples."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml


@dataclass(frozen=True)
class Include:
    path: str


class RamlLoader(yaml.SafeLoader):
    pass


def _include_constructor(loader: RamlLoader, node: yaml.Node) -> Include:
    if not isinstance(node, yaml.ScalarNode):
        raise yaml.constructor.ConstructorError(
            None, None, "!include must contain a file path", node.start_mark
        )
    return Include(loader.construct_scalar(node))


RamlLoader.add_constructor("!include", _include_constructor)


class Reporter:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.errors = 0
        self.warnings = 0
        self.notices = 0

    def _relative(self, path: Path | None) -> str | None:
        if path is None:
            return None
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    @staticmethod
    def _escape(value: str) -> str:
        return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    # GitHub decodes %3A and %2C only in annotation properties, not in messages.
    @staticmethod
    def _escape_property(value: str) -> str:
        return Reporter._escape(value).replace(":", "%3A").replace(",", "%2C")

    def emit(self, level: str, message: str, path: Path | None = None) -> None:
        if level == "error":
            self.errors += 1
        elif level == "warning":
            self.warnings += 1
        else:
            self.notices += 1

        relative = self._relative(path)
        properties = f" file={self._escape_property(relative)}" if relative else ""
        print(f"::{level}{properties}::{self._escape(message)}")

    def summary(self) -> None:
        print(
            "JSON/schema lint: "
            f"{self.errors} error(s), {self.warnings} warning(s), "
            f"{self.notices} notice(s)"
        )


def tracked_files(root: Path) -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return [Path(os.fsdecode(item)) for item in result.stdout.split(b"\0") if item]


# Dot-directories such as .render/, .github/ and .vscode/ hold tooling files,
# which may be JSON with comments rather than strict JSON.
def is_in_dot_directory(path: Path) -> bool:
    return any(part.startswith(".") for part in path.parts[:-1])


def is_api_schema(path: Path) -> bool:
    return len(path.parts) >= 3 and path.parts[:2] == ("APIs", "schemas")


def is_draft4_schema(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    schema_uri = value.get("$schema")
    if not isinstance(schema_uri, str):
        return False
    parsed = urlsplit(schema_uri.strip())
    return (
        parsed.scheme.lower() in {"http", "https"}
        and (parsed.hostname or "").lower() == "json-schema.org"
        and parsed.path.rstrip("/") == "/draft-04/schema"
    )


def reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key!r}")
        result[key] = value
    return result


def load_json_file(
    path: Path,
    reporter: Reporter,
    loaded: dict[Path, Any],
    invalid: set[Path],
    *,
    report_missing: bool = True,
) -> Any | None:
    path = path.resolve()
    if path in loaded:
        return loaded[path]
    if path in invalid:
        return None
    if not path.is_file():
        if report_missing:
            reporter.emit("error", "JSON file does not exist", path)
        invalid.add(path)
        return None
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_constant,
        )
    except (OSError, UnicodeError, ValueError) as exc:
        reporter.emit("error", f"Invalid JSON: {exc}", path)
        invalid.add(path)
        return None
    loaded[path] = value
    return value


def resolve_local_path(root: Path, base: Path, include: Include) -> Path:
    target = (base.parent / include.path).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"!include escapes the repository: {include.path}") from exc
    return target


def iter_includes(value: Any) -> Iterable[Include]:
    if isinstance(value, Include):
        yield value
    elif isinstance(value, Mapping):
        for key, child in value.items():
            yield from iter_includes(key)
            yield from iter_includes(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from iter_includes(child)


def iter_mappings(value: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from iter_mappings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from iter_mappings(child)


def normalize_raml_types(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, (list, tuple)):
        types: dict[str, Any] = {}
        for declaration in value:
            if isinstance(declaration, Mapping):
                types.update(declaration)
        return types
    return {}


def schema_include_for_type(
    type_value: Any,
    types: Mapping[str, Any],
    seen: frozenset[str] = frozenset(),
) -> Include | None:
    if isinstance(type_value, Include):
        return type_value
    if isinstance(type_value, str):
        if type_value in seen or type_value not in types:
            return None
        return schema_include_for_type(
            types[type_value], types, seen | {type_value}
        )
    if isinstance(type_value, Mapping) and "type" in type_value:
        return schema_include_for_type(type_value["type"], types, seen)
    return None


def includes_in_examples(body: Mapping[str, Any]) -> Iterable[Include]:
    for key in ("example", "examples"):
        if key in body:
            yield from iter_includes(body[key])


def parse_raml(
    root: Path,
    raml_paths: Iterable[Path],
    reporter: Reporter,
) -> dict[Path, set[Path]]:
    pairs: dict[Path, set[Path]] = {}
    reported_missing: set[tuple[Path, str]] = set()

    for relative_raml in raml_paths:
        raml_path = (root / relative_raml).resolve()
        try:
            document = yaml.load(raml_path.read_text(encoding="utf-8"), Loader=RamlLoader)
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            reporter.emit("error", f"Unable to parse RAML YAML: {exc}", raml_path)
            continue

        include_paths: dict[str, Path | None] = {}
        for include in iter_includes(document):
            if include.path not in include_paths:
                try:
                    included = resolve_local_path(root, raml_path, include)
                except ValueError as exc:
                    reporter.emit("error", str(exc), raml_path)
                    include_paths[include.path] = None
                    continue
                include_paths[include.path] = included
                if not included.is_file():
                    marker = (raml_path, include.path)
                    if marker not in reported_missing:
                        reporter.emit(
                            "error",
                            f"RAML !include file does not exist: {include.path}",
                            raml_path,
                        )
                        reported_missing.add(marker)

        if not isinstance(document, Mapping):
            continue
        types = normalize_raml_types(document.get("types", {}))

        for node in iter_mappings(document):
            body_container = node.get("body")
            if not isinstance(body_container, Mapping):
                continue
            if "example" in body_container or "examples" in body_container:
                bodies = [body_container]
            else:
                bodies = [item for item in body_container.values() if isinstance(item, Mapping)]

            for body in bodies:
                if "example" not in body and "examples" not in body:
                    continue
                schema_include = schema_include_for_type(body.get("type"), types)
                if schema_include is None:
                    continue
                schema_path = include_paths.get(schema_include.path)
                if schema_path is None or not schema_path.is_file():
                    continue
                for example_include in includes_in_examples(body):
                    example_path = include_paths.get(example_include.path)
                    if (
                        example_path is None
                        or not example_path.is_file()
                        or example_path.suffix.lower() != ".json"
                    ):
                        continue
                    pairs.setdefault(example_path, set()).add(schema_path)

    return pairs


def example_index_path(root: Path, key: Any, reporter: Reporter) -> Path | None:
    if not isinstance(key, str) or not key.strip():
        reporter.emit("error", "Example index keys must be non-empty file names", root / "examples/.schemas.yml")
        return None

    key_path = Path(key)
    if key_path.is_absolute():
        reporter.emit("error", f"Example index path must be relative: {key}", root / "examples/.schemas.yml")
        return None
    if key_path.parts and key_path.parts[0] == "examples":
        target = (root / key_path).resolve()
    else:
        target = (root / "examples" / key_path).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        reporter.emit("error", f"Example index path escapes examples/: {key}", root / "examples/.schemas.yml")
        return None
    return target


def load_example_index(
    root: Path,
    reporter: Reporter,
) -> dict[Path, Path]:
    index_path = root / "examples/.schemas.yml"
    if not index_path.is_file():
        return {}
    try:
        data = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        reporter.emit("error", f"Unable to parse examples/.schemas.yml: {exc}", index_path)
        return {}
    if data is None:
        return {}
    if not isinstance(data, Mapping):
        reporter.emit("error", "examples/.schemas.yml must contain a mapping", index_path)
        return {}

    examples_root = (root / "examples").resolve()
    index: dict[Path, Path] = {}
    for key, schema_value in data.items():
        example_path = example_index_path(root, key, reporter)
        if example_path is None:
            continue
        if not example_path.is_file():
            reporter.emit("error", f"Indexed example does not exist: {key}", index_path)
            continue
        try:
            example_path.relative_to(examples_root)
        except ValueError:
            reporter.emit("error", f"Indexed example must be inside examples/: {key}", index_path)
            continue
        if not isinstance(schema_value, str) or not schema_value.strip():
            reporter.emit("error", f"Schema path for {key} must be a non-empty string", index_path)
            continue
        schema_path = (root / schema_value).resolve()
        try:
            schema_path.relative_to(root.resolve())
        except ValueError:
            reporter.emit("error", f"Schema path for {key} escapes the repository: {schema_value}", index_path)
            continue
        if not schema_path.is_file():
            reporter.emit("error", f"Indexed schema does not exist: {schema_value}", index_path)
            continue
        index[example_path] = schema_path
    return index


def schema_description(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_jsonschema() -> tuple[Any, Any, Any] | None:
    try:
        from jsonschema import Draft4Validator
        from jsonschema.exceptions import SchemaError
        from referencing import Registry
    except ImportError:
        return None
    return Draft4Validator, Registry, SchemaError


def validate_schema(
    schema_path: Path,
    schema: Any,
    reporter: Reporter,
    jsonschema_api: tuple[Any, Any, Any],
) -> bool:
    Draft4Validator, _, SchemaError = jsonschema_api
    try:
        Draft4Validator.check_schema(schema)
    except SchemaError as exc:
        location = "/".join(str(part) for part in exc.absolute_path)
        suffix = f" at {location}" if location else ""
        reporter.emit(
            "error",
            f"Schema does not match the Draft-04 metaschema{suffix}: {exc.message}",
            schema_path,
        )
        return False
    return True


def make_local_registry(
    root: Path,
    jsonschema_api: tuple[Any, Any, Any],
) -> Any:
    Registry = jsonschema_api[1]
    from referencing.exceptions import NoSuchResource
    from referencing.jsonschema import DRAFT4

    def retrieve(uri: str) -> Any:
        parsed = urlsplit(uri)
        if parsed.scheme != "file" or parsed.netloc:
            raise NoSuchResource(ref=uri)
        target = Path(unquote(parsed.path)).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError as exc:
            raise NoSuchResource(ref=uri) from exc
        if not target.is_file():
            raise NoSuchResource(ref=uri)
        try:
            contents = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise NoSuchResource(ref=uri) from exc
        return DRAFT4.create_resource(contents)

    return Registry(retrieve=retrieve)


def validate_example(
    root: Path,
    example_path: Path,
    schema_path: Path,
    example: Any,
    schema: Any,
    reporter: Reporter,
    jsonschema_api: tuple[Any, Any, Any],
    validation_level: str,
) -> None:
    Draft4Validator = jsonschema_api[0]
    registry = make_local_registry(root, jsonschema_api)
    resolver = registry.resolver(base_uri=schema_path.resolve().as_uri())
    from referencing.exceptions import Unresolvable

    try:
        validator = Draft4Validator(schema, registry=registry, _resolver=resolver)
        errors = sorted(
            validator.iter_errors(example),
            key=lambda error: tuple(str(part) for part in error.absolute_path),
        )
    except Unresolvable as exc:
        reporter.emit(
            validation_level,
            f"Unable to validate against {schema_description(schema_path, root)}: {exc}",
            example_path,
        )
        return

    for error in errors:
        location = "/".join(str(part) for part in error.absolute_path)
        suffix = f" at {location}" if location else ""
        reporter.emit(
            validation_level,
            f"Does not validate against {schema_description(schema_path, root)}{suffix}: {error.message}",
            example_path,
        )


def read_validation_level(root: Path, reporter: Reporter) -> str | None:
    value = os.environ.get("SCHEMA_VALIDATION")
    if value is None:
        env_file = root / ".lint/.env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                candidate = line.strip()
                if not candidate or candidate.startswith("#"):
                    continue
                candidate = re.sub(r"^export\s+", "", candidate)
                name, separator, raw_value = candidate.partition("=")
                if not separator or name.strip() != "SCHEMA_VALIDATION":
                    continue
                value = raw_value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                else:
                    value = value.split("#", 1)[0].strip()
                break
    normalized = (value or "warning").strip().lower()
    if normalized not in {"warning", "error"}:
        reporter.emit(
            "error",
            "SCHEMA_VALIDATION must be either 'warning' or 'error'",
            root / ".lint/.env",
        )
        return None
    return normalized


def run(root: Path) -> int:
    root = root.resolve()
    reporter = Reporter(root)
    validation_level = read_validation_level(root, reporter)
    if validation_level is None:
        reporter.summary()
        return 1

    try:
        tracked = tracked_files(root)
    except (OSError, subprocess.CalledProcessError) as exc:
        reporter.emit("error", f"Unable to list tracked files with git ls-files: {exc}")
        reporter.summary()
        return 1

    json_paths = sorted(
        path for path in tracked
        if path.suffix.lower() == ".json" and not is_in_dot_directory(path)
    )
    loaded: dict[Path, Any] = {}
    invalid: set[Path] = set()
    schemas: set[Path] = set()

    for relative in json_paths:
        absolute = (root / relative).resolve()
        value = load_json_file(absolute, reporter, loaded, invalid)
        if value is None and absolute in invalid:
            continue
        if is_api_schema(relative) or is_draft4_schema(value):
            schemas.add(absolute)
            if is_api_schema(relative) and not (isinstance(value, Mapping) and value.get("$schema")):
                reporter.emit(
                    "notice",
                    "Add a $schema declaration for Draft-04 validation",
                    absolute,
                )

    jsonschema_api = load_jsonschema()
    if jsonschema_api is None:
        reporter.emit(
            "error",
            "Python package 'jsonschema' is required for Draft-04 schema validation",
        )
        reporter.summary()
        return 1

    schema_validity: dict[Path, bool] = {}
    for schema_path in sorted(schemas):
        if schema_path in loaded:
            schema_validity[schema_path] = validate_schema(
                schema_path, loaded[schema_path], reporter, jsonschema_api
            )

    raml_paths = [
        path for path in tracked
        if path.suffix.lower() == ".raml" and path.parts and path.parts[0] == "APIs"
    ]
    raml_pairs = parse_raml(root, raml_paths, reporter)
    fallback_pairs = load_example_index(root, reporter)

    pairs: dict[Path, set[Path]] = {path: set(schemas_for_example) for path, schemas_for_example in raml_pairs.items()}
    for example_path, fallback_schema in fallback_pairs.items():
        if example_path in raml_pairs:
            if fallback_schema not in raml_pairs[example_path]:
                reporter.emit(
                    "warning",
                    "examples/.schemas.yml conflicts with the RAML pairing; the RAML schema is used",
                    example_path,
                )
            continue
        pairs.setdefault(example_path, set()).add(fallback_schema)

    for example_path, schema_paths in pairs.items():
        for schema_path in schema_paths:
            if schema_path not in loaded and schema_path not in invalid:
                load_json_file(schema_path, reporter, loaded, invalid)
            if schema_path not in loaded:
                continue
            schema = loaded[schema_path]
            if schema_path not in schemas:
                schemas.add(schema_path)
            if schema_path not in schema_validity:
                schema_validity[schema_path] = validate_schema(
                    schema_path, schema, reporter, jsonschema_api
                )
            if not schema_validity[schema_path]:
                continue
            if example_path not in loaded and example_path not in invalid:
                load_json_file(example_path, reporter, loaded, invalid)
            if example_path not in loaded:
                continue
            example = loaded[example_path]
            validate_example(
                root,
                example_path,
                schema_path,
                example,
                schema,
                reporter,
                jsonschema_api,
                validation_level,
            )

    example_paths = {
        (root / relative).resolve()
        for relative in json_paths
        if relative.parts and relative.parts[0] == "examples"
    }
    paired_examples = set(pairs)
    for example_path in sorted(example_paths):
        if example_path not in paired_examples:
            reporter.emit("notice", "No schema is known for this JSON example", example_path)

    reporter.summary()
    return 1 if reporter.errors else 0


def main() -> int:
    return run(Path.cwd())


if __name__ == "__main__":
    sys.exit(main())
