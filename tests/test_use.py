import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "codex-accounts.py"


class UseTests(unittest.TestCase):
    def test_resume_shares_history_and_keeps_auth_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "accounts").mkdir()
            personal = '{"tokens":{"account_id":"personal"}}'
            (home / "auth.json").write_text(personal)
            work = home / "accounts/work.json"
            work.write_text('{"tokens":{"account_id":"work"}}')
            codex = home / "codex"
            codex.write_text("""#!/bin/sh
set -eu
test "$*" = 'resume --no-daemon --disable shell_snapshot -c cli_auth_credentials_store="file" -- thread-id'
test "$CODEX_HOME" != "$CODEX_SQLITE_HOME"
test "$CODEX_SQLITE_HOME" = "$EXPECTED_HOME"
test "$CODEX_HOME/sessions" -ef "$EXPECTED_HOME/sessions"
test "$CODEX_HOME/archived_sessions" -ef "$EXPECTED_HOME/archived_sessions"
grep -q work "$CODEX_HOME/auth.json"
echo '{"tokens":{"account_id":"work","access_token":"refreshed"}}' > "$CODEX_HOME/auth.json"
touch "$CODEX_HOME/sessions/new-turn"
""")
            codex.chmod(0o700)
            env = {**os.environ, "EXPECTED_HOME": str(home)}
            env.pop("CODEX_SQLITE_HOME", None)
            result = subprocess.run(
                [sys.executable, SCRIPT, "--codex-home", home, "--codex-bin", codex,
                 "use", "work", "--resume", "thread-id"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((home / "auth.json").read_text(), personal)
            self.assertIn("refreshed", work.read_text())
            self.assertTrue((home / "sessions/new-turn").is_file())
            self.assertEqual(list((home / "instances").glob("*/auth.json")), [])

    def test_resume_restores_terminal_after_raw_mode_exit(self):
        import pty
        import select
        import shutil
        import time

        if not shutil.which("zsh"):
            self.skipTest("requires zsh")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "accounts").mkdir()
            (home / "accounts/work.json").write_text('{"tokens":{"account_id":"work"}}')
            codex = home / "codex"
            codex.write_text("""#!/usr/bin/env python3
import errno, os, sys, tty
assert sys.argv[2:5] == ["--no-daemon", "--disable", "shell_snapshot"]
tty.setraw(0)
# Simulate a helper taking the foreground and exiting without restoring it.
helper = os.fork()
if helper == 0:
    import signal
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    os.setpgrp()
    try:
        os.tcsetpgrp(0, os.getpgrp())
    except OSError as exc:
        assert exc.errno == errno.ENOTTY
    os._exit(0)
assert os.waitpid(helper, 0)[1] == 0
print("ready for input", flush=True)
assert os.read(0, 100).strip() == b"hello"
with open(os.environ["CODEX_HOME"] + "/auth.json", "w") as auth:
    auth.write('{"tokens":{"account_id":"work","access_token":"updated"}}')
print("resumed successfully")
""")
            codex.chmod(0o700)
            pid, master = pty.fork()
            if pid == 0:
                os.environ.update(PS1="test> ", TERM="dumb", LC_ALL="C", CODEX_HOME=directory,
                                  SCRIPT=str(SCRIPT), PYTHON=sys.executable)
                os.chdir(directory)
                os.execlp("zsh", "zsh", "-f")

            def expect(marker):
                output = b""
                deadline = time.monotonic() + 5
                while marker not in output:
                    if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                        self.fail(f"missing {marker!r} in {output!r}")
                    output += os.read(master, 4096)
                    self.assertNotIn(b"suspended", output)

            try:
                expect(b"test> ")
                os.write(master, (
                    b'before=$(stty -g); "$PYTHON" "$SCRIPT" --codex-bin ./codex use work --resume id'
                    b' && [[ "$(stty -g)" == "$before" ]] && echo restored-tty\n'
                ))
                expect(b"ready for input")
                os.write(master, b"hello\n")
                expect(b"restored-tty")
                self.assertEqual(list((home / "instances").glob("*/auth.json")), [])
                self.assertIn("updated", (home / "accounts/work.json").read_text())
            finally:
                os.close(master)
                os.waitpid(pid, 0)
