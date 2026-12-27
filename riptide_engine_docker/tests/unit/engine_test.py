import unittest
from unittest.mock import patch

from docker.errors import APIError, StreamParseError
from riptide.tests.stubs import ProjectStub

from riptide_engine_docker.engine import DockerEngine


class PullImagesTest(unittest.TestCase):
    def setUp(self) -> None:
        client = self.enterContext(patch("riptide_engine_docker.engine.docker.from_env")).return_value
        self.pull = client.api.pull
        self.engine = DockerEngine()
        self.system = self.enterContext(patch("platform.system", return_value="Linux"))
        self.project = ProjectStub.make_project(
            {"app": {"services": {"web": {"image": "local/web"}}, "commands": {"cli": {"image": "tools:1"}}}}
        )
        self.project.freeze()
        self.updates: list[str] = []

    def test_missing_manifest_warns_once_and_pulls_the_next_image(self):
        message = "manifest for local/web:latest not found: manifest unknown"
        self.pull.side_effect = [
            [{"errorDetail": {"message": message}, "error": message}],
            [{"status": "Downloading", "progress": "1/2"}, {"status": "Downloaded"}],
        ]

        self.engine.pull_images(self.project, "\r", self.updates.append)

        self.assertTrue(self.pull.call_args.kwargs["decode"])
        self.assertEqual([call.args[0] for call in self.pull.call_args_list], ["local/web:latest", "tools:1"])
        self.assertEqual(
            self.updates,
            [
                "[service/web] Pulling 'local/web':\n",
                "\r    Warning: Image not found in repository.\n",
                "[command/cli] Pulling 'tools:1':\n",
                "\r    Downloading : 1/2",
                "\r    Downloaded",
                "\r    Done!\n",
                "Done!\n\n",
            ],
        )

    def test_missing_image_with_error_detail_only(self):
        for detail in ({"message": "failed to resolve reference: local/web: not found"}, {"code": 404}):
            with self.subTest(detail=detail):
                self.pull.side_effect = [[{"errorDetail": detail}], []]
                updates: list[str] = []
                self.engine.pull_images(self.project, "", updates.append)
                self.assertIn("    Warning: Image not found in repository.\n", updates)
                self.assertIn("    Done!\n", updates)

    def test_other_pull_errors_are_not_reported_as_success(self):
        for event, message in (
            ({"error": "unauthorized"}, "unauthorized"),
            ({"errorDetail": {"message": "denied"}}, "denied"),
            ({"error": "failed to resolve reference: registry host not found"}, "registry host not found"),
        ):
            with self.subTest(event=event):
                self.pull.return_value = [event]
                with self.assertRaisesRegex(APIError, message):
                    self.engine.pull_images(self.project, "", self.updates.append)
                self.assertNotIn("    Done!\n", self.updates)

    def test_non_linux_progress_does_not_hide_errors(self):
        self.system.return_value = "Darwin"
        self.pull.side_effect = [[{"error": "No such image: local/web"}], [{"status": "Downloading"}]]
        self.engine.pull_images(self.project, "", self.updates.append)
        self.assertIn("    Warning: Image not found in repository.\n", self.updates)
        self.assertIn("    Pulling image...", self.updates)

    def test_missing_image_reported_as_http_404(self):
        self.pull.side_effect = [APIError("404 Client Error: Not Found"), []]
        self.engine.pull_images(self.project, "", self.updates.append)
        self.assertIn("    Warning: Image not found in repository.\n", self.updates)
        self.assertEqual(self.pull.call_count, 2)

    def test_incomplete_progress_is_not_a_success(self):
        self.pull.side_effect = [StreamParseError("incomplete JSON"), [{"progressDetail": {}}]]
        self.engine.pull_images(self.project, "", self.updates.append)
        self.assertIn("    Warning: Could not read image pull status.\n", self.updates)
        self.assertEqual(self.updates.count("    Done!\n"), 1)
