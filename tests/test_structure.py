import unittest

from tools.check_structure import inspect_dependencies


class DependencyChecks(unittest.TestCase):
    def test_rejects_runtime_cycles_including_deferred_imports(self):
        errors = inspect_dependencies(
            {
                "nexus.one": "def run():\n    from nexus import two\n",
                "nexus.two": "from . import one\n",
            }
        )
        self.assertTrue(any("Circular Python" in error for error in errors))

    def test_type_only_references_do_not_create_runtime_cycles(self):
        errors = inspect_dependencies(
            {
                "nexus.one": (
                    "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
                    "    from nexus import two\n"
                ),
                "nexus.two": "import nexus.one\n",
            }
        )
        self.assertEqual(errors, [])

    def test_services_and_routes_cannot_depend_on_other_routes(self):
        for source in ("nexus.services.catalog", "nexus.routes.files"):
            with self.subTest(source=source):
                errors = inspect_dependencies(
                    {
                        source: "import nexus.routes.clients\n",
                        "nexus.routes.clients": "",
                    }
                )
                self.assertTrue(any("must not import route" in error for error in errors))

    def test_core_does_not_import_application_and_factory_may_assemble_routes(self):
        errors = inspect_dependencies(
            {
                "nexus.storage": "from nexus.application.runtime import Runtime\n",
                "nexus.application.runtime": "",
                "nexus.application.factory": "from nexus.routes import files\n",
                "nexus.routes.files": "",
            }
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("core module", errors[0])
