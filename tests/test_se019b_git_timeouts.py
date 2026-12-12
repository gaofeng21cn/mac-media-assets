from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import repository_media  # noqa: E402


class RepositoryMediaGitTimeoutTests(unittest.TestCase):
    def test_se019b_legacy_blob_paths_passes_explicit_timeout(self) -> None:
        fake_completed = subprocess.CompletedProcess(
            args=["git"],
            returncode=0,
            stdout=b"100644 blob deadbeef\trecords/demo.json\0",
        )
        with mock.patch.object(repository_media.subprocess, "run", return_value=fake_completed) as mocked_run:
            paths = repository_media.legacy_blob_paths(Path("/tmp/repo"), "HEAD")
        self.assertEqual(paths, {"records/demo.json"})
        _, kwargs = mocked_run.call_args
        self.assertEqual(kwargs.get("timeout"), 30)

    def test_se019b_staged_media_kills_process_on_wait_timeout(self) -> None:
        fake_proc = mock.MagicMock()
        fake_proc.stdout.read.return_value = b"\x89PNG\r\n\x1a\n00000000"
        fake_proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="git", timeout=10), 0]
        with mock.patch.object(repository_media.subprocess, "Popen", return_value=fake_proc):
            is_media = repository_media.staged_media(Path("/tmp/repo"), "blob_without_ext", "deadbeef")
        self.assertTrue(is_media)
        fake_proc.terminate.assert_called_once()
        fake_proc.kill.assert_called_once()
        self.assertEqual(fake_proc.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
