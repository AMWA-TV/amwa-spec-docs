import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

SCRIPT = Path(__file__).parents[1] / "scripts" / "lint-json-schemas.py"
SPEC = importlib.util.spec_from_file_location("lint_json_schemas", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class JsonSchemaLintTests(unittest.TestCase):
    def test_recognizes_draft4_schema_uris(self):
        self.assertTrue(
            MODULE.is_draft4_schema(
                {"$schema": "http://json-schema.org/draft-04/schema#"}
            )
        )
        self.assertFalse(
            MODULE.is_draft4_schema(
                {"$schema": "https://json-schema.org/draft/2020-12/schema"}
            )
        )

    def test_resolves_all_supported_type_include_forms(self):
        include = MODULE.Include("schemas/thing.json")
        self.assertEqual(MODULE.schema_include_for_type(include, {}), include)
        self.assertEqual(MODULE.schema_include_for_type("Thing", {"Thing": include}), include)
        self.assertEqual(
            MODULE.schema_include_for_type(
                "Thing", {"Thing": {"type": include}}
            ),
            include,
        )

    def test_resolves_ramls_type_alias_and_example_includes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            api_dir = root / "APIs"
            schema_dir = api_dir / "schemas"
            examples_dir = root / "examples"
            schema_dir.mkdir(parents=True)
            examples_dir.mkdir()
            (schema_dir / "thing.json").write_text(
                '{"type": "object"}\n', encoding="utf-8"
            )
            (examples_dir / "thing.json").write_text("{}\n", encoding="utf-8")
            raml = api_dir / "ThingAPI.raml"
            raml.write_text(
                """#%RAML 1.0

types:
  - Thing: !include schemas/thing.json
/resource:
  get:
    responses:
      200:
        body:
          application/json:
            type: Thing
            example: !include ../examples/thing.json
""",
                encoding="utf-8",
            )
            reporter = MODULE.Reporter(root)

            pairs = MODULE.parse_raml(root, [Path("APIs/ThingAPI.raml")], reporter)

            self.assertEqual(
                pairs,
                {
                    (examples_dir / "thing.json").resolve(): {
                        (schema_dir / "thing.json").resolve()
                    }
                },
            )
            self.assertEqual(reporter.errors, 0)

    def test_reports_missing_raml_includes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            api_dir = root / "APIs"
            api_dir.mkdir()
            (api_dir / "MissingAPI.raml").write_text(
                """#%RAML 1.0

types:
  Missing: !include schemas/missing.json
""",
                encoding="utf-8",
            )
            reporter = MODULE.Reporter(root)

            MODULE.parse_raml(root, [Path("APIs/MissingAPI.raml")], reporter)

            self.assertEqual(reporter.errors, 1)

    def test_fallback_index_maps_example_to_repository_relative_schema(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            examples = root / "examples"
            schemas = root / "APIs" / "schemas"
            examples.mkdir()
            schemas.mkdir(parents=True)
            (examples / "token.json").write_text("{}\n", encoding="utf-8")
            (schemas / "token.json").write_text(
                '{"type": "object"}\n', encoding="utf-8"
            )
            (examples / ".schemas.yml").write_text(
                "token.json: APIs/schemas/token.json\n", encoding="utf-8"
            )
            reporter = MODULE.Reporter(root)

            index = MODULE.load_example_index(root, reporter)

            self.assertEqual(
                index,
                {
                    (examples / "token.json").resolve(): (
                        schemas / "token.json"
                    ).resolve()
                },
            )
            self.assertEqual(reporter.errors, 0)

    def test_schema_validation_setting_reads_lint_env_and_env_overrides_it(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            lint_dir = root / ".lint"
            lint_dir.mkdir()
            (lint_dir / ".env").write_text(
                'SCHEMA_VALIDATION="error"\n', encoding="utf-8"
            )
            reporter = MODULE.Reporter(root)

            with patch.dict("os.environ", {}, clear=True):
                self.assertEqual(MODULE.read_validation_level(root, reporter), "error")
            with patch.dict("os.environ", {"SCHEMA_VALIDATION": "warning"}, clear=True):
                self.assertEqual(MODULE.read_validation_level(root, reporter), "warning")

    def test_run_checks_all_tracked_json_but_skips_dot_directories_and_untracked_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            render_dir = root / ".render"
            render_dir.mkdir()
            (render_dir / "template.json").write_text("{broken", encoding="utf-8")
            vscode_dir = root / ".vscode"
            vscode_dir.mkdir()
            (vscode_dir / "settings.json").write_text(
                '{\n  // comment\n  "a": 1\n}\n', encoding="utf-8"
            )
            (root / "tracked.json").write_text("{broken", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            (root / "untracked.json").write_text("{broken", encoding="utf-8")
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                result = MODULE.run(root)

            self.assertEqual(result, 1)
            self.assertIn("tracked.json", output.getvalue())
            self.assertNotIn(".render/template.json", output.getvalue())
            self.assertNotIn(".vscode/settings.json", output.getvalue())
            self.assertNotIn("untracked.json", output.getvalue())

    def test_rejects_non_finite_numbers_and_duplicate_keys(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nan.json").write_text('{"a": NaN}', encoding="utf-8")
            (root / "infinity.json").write_text("[-Infinity]", encoding="utf-8")
            (root / "duplicate.json").write_text(
                '{"a": {"b": 1, "b": 2}}', encoding="utf-8"
            )
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                result = MODULE.run(root)

            self.assertEqual(result, 1)
            self.assertIn("::error file=nan.json::Invalid JSON: NaN", output.getvalue())
            self.assertIn(
                "::error file=infinity.json::Invalid JSON: -Infinity", output.getvalue()
            )
            self.assertIn(
                "::error file=duplicate.json::Invalid JSON: Duplicate key 'b'",
                output.getvalue(),
            )

    def test_draft4_local_refs_validate_examples_and_respect_warning_mode(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            schema_dir = root / "APIs" / "schemas"
            examples_dir = root / "examples"
            schema_dir.mkdir(parents=True)
            examples_dir.mkdir()
            (schema_dir / "root.json").write_text(
                json.dumps(
                    {
                        "$schema": "http://json-schema.org/draft-04/schema#",
                        "$ref": "definitions.json#/definitions/Thing",
                    }
                ),
                encoding="utf-8",
            )
            (schema_dir / "definitions.json").write_text(
                json.dumps(
                    {
                        "definitions": {
                            "Thing": {
                                "type": "object",
                                "properties": {"name": {"type": "string"}},
                                "required": ["name"],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            (examples_dir / "invalid.json").write_text("{}\n", encoding="utf-8")
            (root / "APIs" / "ThingAPI.raml").write_text(
                """#%RAML 1.0

/resource:
  get:
    responses:
      200:
        body:
          application/json:
            type: !include schemas/root.json
            example: !include ../examples/invalid.json
""",
                encoding="utf-8",
            )
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            output = io.StringIO()

            with (
                patch.dict("os.environ", {"SCHEMA_VALIDATION": "warning"}, clear=True),
                contextlib.redirect_stdout(output),
            ):
                result = MODULE.run(root)

            self.assertEqual(result, 0)
            self.assertIn("::warning file=examples/invalid.json::", output.getvalue())
            self.assertNotIn("Unable to validate against", output.getvalue())

            output = io.StringIO()
            with (
                patch.dict("os.environ", {"SCHEMA_VALIDATION": "error"}, clear=True),
                contextlib.redirect_stdout(output),
            ):
                result = MODULE.run(root)

            self.assertEqual(result, 1)
            self.assertIn("::error file=examples/invalid.json::", output.getvalue())

    def test_schema_errors_are_fatal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            schema_dir = root / "APIs" / "schemas"
            schema_dir.mkdir(parents=True)
            (schema_dir / "invalid.json").write_text(
                '{"type": "not-a-json-schema-type"}\n', encoding="utf-8"
            )
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                result = MODULE.run(root)

            self.assertEqual(result, 1)
            self.assertIn("Draft-04 metaschema", output.getvalue())

    def test_github_annotation_is_escaped(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            reporter = MODULE.Reporter(root)
            path = root / "examples" / "bad,name.json"
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                reporter.emit("error", "Invalid: JSON%\n", path)

            self.assertEqual(reporter.errors, 1)
            self.assertEqual(
                output.getvalue(),
                "::error file=examples/bad%2Cname.json::Invalid: JSON%25%0A\n",
            )


if __name__ == "__main__":
    unittest.main()
