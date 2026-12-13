from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "codex-accounts.py"


class AddTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.live = self.home / "auth.json"
        self.live.write_text('{"tokens":{"account_id":"personal"}}')
        self.root = self.home / "accounts"
        self.codex = self.home / "codex"
        self.codex.write_text("""#!/bin/sh
set -eu
test "$1" = login
test "$2" = --device-auth
echo "$CODEX_HOME"
echo '{"tokens":{"account_id":"work"}}' > "$CODEX_HOME/auth.json"
""")
        self.codex.chmod(0o700)

    def add(self, *args):
        return subprocess.run(
            [sys.executable, SCRIPT, "--codex-home", self.home, "--codex-bin", self.codex, "add", *args],
            text=True, capture_output=True,
        )

    def test_isolated_login_preserves_existing_files(self):
        original = self.live.read_bytes()
        self.assertEqual(self.add("personal", "--current").returncode, 0)
        result = self.add("work", "--device-auth")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.splitlines()[0]).parent, self.home.resolve())
        self.assertFalse(Path(result.stdout.splitlines()[0]).exists())
        self.assertEqual(self.live.read_bytes(), original)
        self.assertEqual((self.root / "personal.json").read_bytes(), original)
        work = self.root / "work.json"
        self.assertIn('"work"', work.read_text())
        self.assertEqual(work.stat().st_mode & 0o777, 0o600)

    def test_rejects_duplicate_name_identity_and_invalid_names(self):
        self.assertEqual(self.add("one", "--current").returncode, 0)
        self.assertNotEqual(self.add("one", "--device-auth").returncode, 0)
        for name in ("two", "../escape", ".hidden", ""):
            self.assertNotEqual(self.add(name, "--current").returncode, 0)
        self.assertEqual(list(self.root.iterdir()), [self.root / "one.json"])
        self.assertEqual((self.root / "one.json").read_bytes(), self.live.read_bytes())

    def test_failed_or_invalid_login(self):
        for body in ("exit 1", 'echo invalid > "$CODEX_HOME/auth.json"'):
            self.codex.write_text("#!/bin/sh\n" + body)
            self.assertNotEqual(self.add("work").returncode, 0)
            self.assertFalse((self.root / "work.json").exists())
