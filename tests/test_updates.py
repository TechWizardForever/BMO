"""Signed updates from Git, with backup and switch-back (installer plan I5).

Real git and real SSH signing keys in a temporary folder: a 'public' repository, an installed copy, and
tags signed with the release key, another key, or none. Nothing leaves the folder; pip is never run.
"""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import updates as up
from chat_source import chat_source, method_source  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@x", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def sh(*argv, cwd=None):
    done = subprocess.run(argv, cwd=cwd, env=GIT_ENV, capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(f"{argv}: {done.stderr}")
    return done.stdout


@unittest.skipUnless(shutil.which("git") and shutil.which("ssh-keygen"), "git and ssh-keygen needed")
class UpdateTests(unittest.TestCase):
    def setUp(self):
        # Linux's way of updating wherever the tests run; the Windows tests switch to Windows' (windows_updater)
        linux = unittest.mock.patch.object(up, "WINDOWS", False)
        linux.start()
        self.addCleanup(linux.stop)
        self.dir = Path(tempfile.mkdtemp())
        self.release_key, self.other_key = self.key("release"), self.key("other")
        self.origin, self.pub, self.app = self.dir / "origin.git", self.dir / "published", self.dir / "app"
        self.data = self.dir / "data"
        sh("git", "init", "-q", "--bare", str(self.origin))
        sh("git", "init", "-q", "-b", "main", str(self.pub))
        self.write("1.0.0", signers=True)
        sh("git", "add", "-A", cwd=self.pub)
        sh("git", "commit", "-qm", "1.0.0", cwd=self.pub)
        sh("git", "remote", "add", "origin", str(self.origin), cwd=self.pub)
        sh("git", "push", "-q", "origin", "main", cwd=self.pub)
        sh("git", "clone", "-q", "-b", "main", str(self.origin), str(self.app))
        (self.data / "memory").mkdir(parents=True)
        (self.data / "models").mkdir()
        (self.data / "models" / "big.bin").write_bytes(b"x" * 1000)
        with sqlite3.connect(self.data / "memory" / "conversation.sqlite3") as db:
            db.execute("create table m (t text)")
            db.execute("insert into m values ('hello')")
        self.pip_calls = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def key(self, name):
        path = self.dir / name
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path))
        return path

    def write(self, version, *, signers=False, self_test_ok=True, lock="numpy==1.26.4\n", apt=""):
        (self.pub / "installer").mkdir(exist_ok=True)
        (self.pub / "config.py").write_text(f'APP_VERSION = "supervisor-v{version}-test"\n')
        (self.pub / "self_test.py").write_text("raise SystemExit(0)\n" if self_test_ok else "raise SystemExit(1)\n")
        (self.pub / "installer" / "requirements.lock").write_text(lock)
        (self.pub / "installer" / "apt-packages.txt").write_text(apt)
        if signers:
            public = (self.release_key.with_suffix(".pub")).read_text().strip()
            (self.pub / "installer" / "allowed_signers").write_text(f'bmo-release namespaces="git" {public}\n')

    def release(self, version, *, key="release", subject="Faster wake", **kwargs):
        self.write(version, **kwargs)
        sh("git", "commit", "-qam", version, cwd=self.pub)
        if key is None:
            sh("git", "tag", "-a", f"v{version}", "-m", subject, cwd=self.pub)
        else:
            signing = {"release": self.release_key, "other": self.other_key}[key]
            sh("git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={signing}", "tag", "-s", f"v{version}",
               "-m", subject, cwd=self.pub)
        sh("git", "push", "-q", "origin", "main", "--tags", cwd=self.pub)

    def run_fake_pip(self, argv, **kwargs):
        if "pip" in argv:
            self.pip_calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")
        kwargs.setdefault("env", None)
        return subprocess.run(argv, **kwargs)

    def updater(self, clock=None):
        kwargs = {"clock": clock} if clock else {}
        return up.Updater(self.app, self.data, run=self.run_fake_pip, python=sys.executable, **kwargs)

    def head(self):
        return sh("git", "rev-parse", "HEAD", cwd=self.app).strip()

    # --- checking ---
    def test_a_signed_newer_release_is_offered(self):
        self.release("1.1.0")
        found = self.updater().check()
        self.assertEqual((found.status, found.update.tag, found.update.subject), ("available", "v1.1.0", "Faster wake"))
        self.assertIn("Version 1.1.0 is available. Faster wake. Say, Hey BMO, yes", up.spoken_check(found))

    def test_wrong_key_or_no_signature_is_refused(self):
        self.release("1.1.0", key="other")
        self.assertEqual(self.updater().check().status, "unsigned")
        self.release("1.2.0", key=None)
        found = self.updater().check()
        self.assertEqual((found.status, found.detail), ("unsigned", "v1.2.0"))
        self.assertIn("isn't signed", up.spoken_check(found))

    def test_the_newest_signed_one_wins_over_a_newer_unsigned_one(self):
        self.release("1.1.0")
        self.release("1.2.0", key="other")
        self.assertEqual(self.updater().check().update.tag, "v1.1.0")

    def test_up_to_date_local_changes_no_key(self):
        self.assertEqual(self.updater().check().status, "current")
        (self.app / "config.py").write_text('APP_VERSION = "supervisor-v1.0.0-edited"\n')
        self.assertEqual(self.updater().check().status, "local_changes")
        sh("git", "checkout", "-q", "config.py", cwd=self.app)
        (self.app / "installer" / "allowed_signers").write_text("# none yet\n")
        sh("git", "commit", "-qam", "no key", cwd=self.app)
        self.assertEqual(self.updater().check().status, "no_release_key")

    def test_a_new_key_in_the_update_does_not_count_yet(self):
        # The keys come from the running version: an update can't vouch for itself.
        self.write("1.1.0")
        public = self.other_key.with_suffix(".pub").read_text().strip()
        (self.pub / "installer" / "allowed_signers").write_text(f'evil namespaces="git" {public}\n')
        sh("git", "commit", "-qam", "1.1.0", cwd=self.pub)
        sh("git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={self.other_key}", "tag", "-s", "v1.1.0", "-m",
           "x", cwd=self.pub)
        sh("git", "push", "-q", "origin", "main", "--tags", cwd=self.pub)
        self.assertEqual(self.updater().check().status, "unsigned")

    # --- installing ---
    def test_install_backs_up_checks_out_and_waits_for_the_first_start(self):
        before = self.head()
        self.release("1.1.0")
        updater = self.updater()
        result = updater.install(updater.check().update)
        self.assertTrue(result["ok"], result)
        self.assertEqual(sh("git", "describe", "--tags", cwd=self.app).strip(), "v1.1.0")
        state = updater.state()
        self.assertEqual((state["status"], state["from"]), (up.VERIFYING, before))
        backup = Path(state["backup"])
        self.assertFalse((backup / "models").exists())
        with sqlite3.connect(backup / "memory" / "conversation.sqlite3") as db:
            self.assertEqual(db.execute("select t from m").fetchall(), [("hello",)])
        self.assertEqual(self.pip_calls, [])  # the package list didn't change
        self.assertEqual(updater.mark_ready(), "I'm updated to version 1.1.0.")
        self.assertIsNone(updater.mark_ready())

    def test_disk_full_writing_recovery_state_leaves_old_checkout_active(self):
        self.release("1.1.0")
        before = self.head()
        updater = self.updater()
        found = updater.check()
        with unittest.mock.patch.object(updater, "save", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(updater.install(found.update), {"ok": False, "reason": "update-state"})
        self.assertEqual(self.head(), before)
        self.assertEqual(self.pip_calls, [])

    def test_disk_full_writing_verification_state_restores_old_checkout(self):
        self.release("1.1.0")
        before = self.head()
        updater = self.updater()
        found = updater.check()
        save = updater.save

        def save_until_full(record):
            if record["status"] != up.INSTALLING:
                raise OSError(28, "No space left on device")
            save(record)

        with unittest.mock.patch.object(updater, "save", side_effect=save_until_full):
            self.assertEqual(updater.install(found.update),
                             {"ok": False, "reason": "update-state", "rolled_back": True})
        self.assertEqual(self.head(), before)
        self.assertEqual(updater.state()["status"], up.INSTALLING)
        self.assertTrue(updater.roll_back_unfinished())

    def test_unreadable_release_package_list_blocks_update(self):
        self.release("1.1.0")
        before = self.head()
        updater = self.updater()
        found = updater.check()
        read_text = Path.read_text

        def read(path, *args, **kwargs):
            if path.name == "apt-packages.txt":
                raise PermissionError("Package list unreadable")
            return read_text(path, *args, **kwargs)

        progress = unittest.mock.Mock()
        with unittest.mock.patch.object(Path, "read_text", read):
            result = updater.install(found.update, progress)
        self.assertEqual(result["reason"], "system-packages")
        self.assertTrue(result["rolled_back"])
        self.assertEqual(self.head(), before)
        progress.assert_any_call("system", "failed", "I couldn't read or check this release's Linux package list")

    def test_download_launch_failure_is_reported_as_failed(self):
        from systems import downloads

        updater = self.updater()
        updater.save({"status": up.STARTED, "to_version": [1, 1, 0], "system_packages_checked": True})
        progress = unittest.mock.Mock()
        with unittest.mock.patch.object(downloads, "reopen_for_new_extras", return_value=[downloads.VISION_BRAIN]), \
                unittest.mock.patch.object(downloads, "DownloadState"), \
                unittest.mock.patch.object(downloads, "space_short_gb", return_value=0), \
                unittest.mock.patch.object(downloads, "start_in_background", side_effect=OSError("can't launch")):
            self.assertIn("I couldn't start the new downloads", updater.mark_ready(progress))
        progress.assert_any_call("downloads", "failed", "Could not start")
        self.assertEqual(updater.state()["status"], up.OK)

    @unittest.skipIf(os.name == "nt", "Linux packages: apt and its administrator prompt")
    def test_legacy_updater_installs_missing_packages_before_announcing_ready(self):
        updater = self.updater()
        (self.app / "installer").mkdir(exist_ok=True)
        (self.app / "installer" / "apt-packages.txt").write_text(
            "# comment\ngit coreutils\nbmo-test-not-a-real-package  # never installed\n")
        updater.save({"status": up.VERIFYING, "to_version": [1, 1, 0], "started_at": updater.clock()})
        self.assertEqual(updater.missing_system_packages(), ["bmo-test-not-a-real-package"])
        approved = subprocess.CompletedProcess([], 0, "", "")
        with unittest.mock.patch.object(updater, "_run", return_value=approved) as run, \
                unittest.mock.patch.object(updater, "missing_system_packages",
                                           side_effect=[["cmake", "build-essential"], []]):
            self.assertEqual(updater.mark_ready(), "I'm updated to version 1.1.0.")
            self.assertIsNone(updater.mark_ready())
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ["/usr/bin/pkexec", "--disable-internal-agent"])
        self.assertEqual(argv[-2:], ["cmake", "build-essential"])

    @unittest.skipIf(os.name == "nt", "Linux packages: apt and its administrator prompt")
    def test_declined_linux_package_authorization_rolls_back(self):
        self.release("1.1.0", apt="bmo-test-not-a-real-package\n")
        before = self.head()
        updater = self.updater()
        found = updater.check()
        calls = []

        def run(argv, **kwargs):
            if argv[0] == "/usr/bin/pkexec":
                calls.append(argv)
                return subprocess.CompletedProcess(argv, 126, "", "")
            return self.run_fake_pip(argv, **kwargs)

        progress = unittest.mock.Mock()
        with unittest.mock.patch.object(updater, "_run", side_effect=run):
            result = updater.install(found.update, progress)
        self.assertEqual(result["reason"], "system-packages")
        self.assertTrue(result["rolled_back"])
        self.assertEqual(self.head(), before)
        self.assertEqual(len(calls), 1)
        progress.assert_any_call("system", "failed", "Linux package installation was not authorized")
        self.assertFalse(any(item.args[0] == "test" for item in progress.call_args_list))

    def test_one_authorization_then_verification_and_restart(self):
        self.release("1.1.0", apt="cmake build-essential\n", lock="numpy==2.0.0\n")
        updater = self.updater()
        calls = []
        installed = False

        def run(argv, **kwargs):
            nonlocal installed
            if argv[0] == "dpkg-query":
                status = "cmake install ok installed\nbuild-essential install ok installed\n" if installed else ""
                return subprocess.CompletedProcess(argv, 0, status, "")
            if argv[0] == "/usr/bin/pkexec":
                self.assertFalse(self.pip_calls)
                calls.append(argv)
                installed = True
                return subprocess.CompletedProcess(argv, 0, "", "")
            return self.run_fake_pip(argv, **kwargs)

        progress = unittest.mock.Mock()
        with unittest.mock.patch.object(updater, "_run", side_effect=run):
            self.assertTrue(updater.install(updater.check().update, progress)["ok"])
            self.assertEqual(updater.state()["status"], up.VERIFYING)
            self.assertEqual(updater.mark_ready(progress), "I'm updated to version 1.1.0.")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-2:], ["cmake", "build-essential"])
        self.assertEqual([item.args[0] for item in progress.call_args_list if item.args[1] == "done"],
                         ["signature", "backup", "checkout", "system", "python", "test", "restart"])

    def test_a_changed_package_list_is_installed(self):
        self.release("1.1.0", lock="numpy==1.26.4\nrequests==2.34.2\n")
        updater = self.updater()
        self.assertTrue(updater.install(updater.check().update)["ok"])
        self.assertEqual(len(self.pip_calls), 2)
        self.assertIn("--no-deps", self.pip_calls[1])

    def test_a_failing_self_test_goes_back_at_once(self):
        before = self.head()
        self.release("1.1.0", self_test_ok=False)
        updater = self.updater()
        result = updater.install(updater.check().update)
        self.assertEqual(result, {"ok": False, "reason": "self-test", "rolled_back": True})
        self.assertEqual(self.head(), before)
        self.assertIn("didn't work, because the new version failed its self-test", updater.mark_ready())
        self.assertIsNone(updater.mark_ready())  # said once

    def test_the_supervisor_puts_back_a_crashing_version(self):
        before = self.head()
        self.release("1.1.0")
        updater = self.updater()
        updater.install(updater.check().update)
        self.assertTrue(updater.roll_back_after_crash())
        self.assertEqual(self.head(), before)
        self.assertFalse(updater.roll_back_after_crash())  # nothing left to undo
        self.assertIn("crashed", updater.mark_ready())
        self.release("1.2.0")
        updater.install(updater.check().update)
        updater.mark_started()
        self.assertTrue(updater.roll_back_after_crash())  # a crash in the setup still counts
        self.assertEqual(self.head(), before)

    def test_a_failed_rollback_says_so(self):
        # 2026-10-31: roll_back ignored both steps and always announced "I went back".
        import subprocess as sp
        self.release("1.1.0")
        updater = self.updater()
        updater.install(updater.check().update)
        real_git = updater.git
        updater.git = lambda *args, **kw: (sp.CompletedProcess(args, 1, "", "error") if args[:1] == ("checkout",)
                                           else real_git(*args, **kw))
        self.assertFalse(updater.roll_back_after_crash())
        state = updater.state()
        self.assertEqual((state["status"], state["rollback_failed"]), (up.FAILED, "checkout"))
        said = updater.mark_ready()
        self.assertIn("going back to the version before failed too", said)
        self.assertIn("my folder couldn't be switched back", said)
        self.assertIsNone(updater.mark_ready())  # said once
        # the packages step
        updater.git = real_git
        self.release("1.2.0")
        updater.install(updater.check().update)
        updater._packages = lambda before, after: False
        self.assertFalse(updater.roll_back(None, "the new version crashed"))
        self.assertEqual(updater.state()["rollback_failed"], "packages")

    def test_a_long_setup_never_undoes_an_update(self):
        # 2026-10-27: give it all the time it needs. The other PC's setup (downloads, Enter, the screen)
        # comes before "ready", and its 1.30 Supervisor puts back a version still "verifying" after 15 minutes.
        def old_supervisor_rolls_back(updater):  # what 1.31.0 and before check every 30 s while BMO runs
            record = updater.state()
            return record.get("status") == "verifying" and updater.clock() - record["started_at"] > 15 * 60
        self.release("1.1.0")
        now = [1000.0]
        updater = self.updater(clock=lambda: now[0])
        updater.install(updater.check().update)
        updater.mark_started()  # the new version is up and showing the setup screen
        now[0] += 10 * 3600
        self.assertFalse(old_supervisor_rolls_back(updater))
        self.assertEqual(updater.state()["status"], up.STARTED)
        self.assertEqual(updater.mark_ready(), "I'm updated to version 1.1.0.")
        updater.mark_started()  # a later start leaves a finished update alone
        self.assertEqual(updater.state()["status"], up.OK)

    def test_only_three_backups_are_kept(self):
        updater = self.updater()
        for n in range(5):
            updater.backup(f"b{n}")
        self.assertEqual(len(list((self.data / "update-backups").iterdir())), up.KEEP_BACKUPS)

    def windows_updater(self, calls):
        keygen = shutil.which("ssh-keygen")

        def run(argv, **kwargs):
            calls.append(list(argv))
            return self.run_fake_pip(argv, **kwargs)

        patches = [unittest.mock.patch.object(up, "WINDOWS", True),
                   unittest.mock.patch.object(up, "_windows_keygen", return_value=keygen)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return up.Updater(self.app, self.data, run=run, python=sys.executable), keygen

    def test_on_windows_the_signature_is_checked_and_the_rest_waits_for_the_restart(self):
        """2026-12-23: MinGit has no ssh-keygen (BMO's own OpenSSH checks it), and Windows keeps a running program's
        files locked, so the packages, the downloads and the self-test come at the restart (systems/windows_update.py)."""
        self.release("1.1.0", lock="numpy==2.0.0\n")
        calls, steps = [], []
        updater, keygen = self.windows_updater(calls)
        found = updater.check()
        result = updater.install(found.update, lambda *step: steps.append(step))
        self.assertEqual((result["ok"], result["finish_at_start"]), (True, True))
        checks = [argv for argv in calls if "verify-tag" in argv]
        self.assertTrue(checks and all(f"gpg.ssh.program={keygen}" in argv for argv in checks))
        self.assertEqual(self.pip_calls, [])   # nothing replaced while he runs
        for row in ("system", "python", "test"):
            self.assertIn((row, "skipped", "At the restart"), steps)
        record = updater.state()
        self.assertEqual((record["status"], record["finish_at_start"]), (up.INSTALLING, True))
        self.assertIn("1.1.0", (self.app / "config.py").read_text())   # checked out

        from systems import windows_update
        self.assertTrue(windows_update.due(updater))
        fetched = []
        self.assertTrue(windows_update.finish(updater, install_missing=lambda log: fetched.append(True))["ok"])
        self.assertEqual([Path(argv[-1]).name for argv in self.pip_calls],
                         ["build-tools.lock", "requirements.lock", "windows.lock"])
        self.assertEqual(fetched, [True])
        record = updater.state()
        self.assertEqual(record["status"], up.VERIFYING)   # checked at his first start, as on Linux
        self.assertNotIn("finish_at_start", record)
        self.assertFalse(windows_update.due(updater))

    def test_on_windows_a_self_test_that_fails_at_the_restart_puts_the_old_version_back(self):
        old_head = self.head()
        self.release("1.1.0", self_test_ok=False)
        updater, _ = self.windows_updater([])
        self.assertTrue(updater.install(updater.check().update)["ok"])
        from systems import windows_update
        result = windows_update.finish(updater, install_missing=lambda log: None)
        self.assertEqual((result["ok"], result["reason"], result["rolled_back"]), (False, "self-test", True))
        self.assertEqual(self.head(), old_head)
        record = updater.state()
        self.assertEqual((record["status"], record["reason"]), (up.ROLLED_BACK, "the new version failed its self-test"))
        self.assertIn("so I went back to the version before", updater.mark_ready())   # said at his next start


class WordsTests(unittest.TestCase):
    def test_update_requests(self):
        for text in ("check for updates", "Check for any updates.", "are there any updates", "update yourself",
                     "can you check for updates"):
            self.assertTrue(up.is_update_request(text), text)
        for text in ("update my resume", "what's the update on the weather", "check the weather"):
            self.assertFalse(up.is_update_request(text), text)

    def test_wiring(self):
        chat = chat_source()
        self.assertIn("if self._handle_update_command(command):", chat)
        self.assertIn('tag="UPDATE"', chat)  # installing needs "Hey BMO, yes"
        self.assertIn("self._announce_update_result()", chat)
        run = method_source('run', source=chat)
        self.assertLess(run.index("self._update_started()"), run.index("self._first_boot()"))
        sup = (ROOT / "supervisor.py").read_text()
        self.assertIn("if _update_rolled_back():", sup)  # after a crash
        self.assertNotIn("crashed=False", sup)  # no time limit


@unittest.skipUnless(shutil.which("git") and shutil.which("ssh-keygen"), "git and ssh-keygen needed")
class StuckUpdates(UpdateTests):
    """2026-12-13: an update that stalls, or is cut off, goes back; a failed backup leaves nothing behind."""

    def stalled(self, what):
        def run(argv, **kwargs):
            if what in " ".join(map(str, argv)):
                raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
            return self.run_fake_pip(argv, **kwargs)
        return run

    def test_a_stalled_step_is_put_back(self):
        for what in ("pip", "self_test.py"):
            self.setUp()
            self.release("1.1.0", lock="numpy==2.0.0\n")
            updater = up.Updater(self.app, self.data, run=self.stalled(what), python=sys.executable)
            before = self.head()
            result = updater.install(updater.check().update)
            # pip stalls going back too (its old list): the code is back, said as not fully restored, never hanging.
            self.assertEqual((result["ok"], result["reason"], result["rolled_back"]),
                             (False, "stalled", what != "pip"), what)
            self.assertEqual(self.head(), before, what)
            self.assertIn("a step of it stopped answering", updater.mark_ready())

    def test_an_install_cut_off_is_put_back_at_the_next_start(self):
        self.release("1.1.0")
        updater = self.updater()
        before = self.head()
        found = updater.check()
        with unittest.mock.patch.object(updater, "_self_test", side_effect=KeyboardInterrupt):  # the power went
            with self.assertRaises(KeyboardInterrupt):
                updater.install(found.update)
        self.assertNotEqual(self.head(), before)
        self.assertEqual(updater.state()["status"], up.INSTALLING)
        self.assertTrue(updater.roll_back_unfinished())
        self.assertEqual(self.head(), before)
        self.assertFalse(updater.roll_back_unfinished())  # once
        self.assertIn("the update stopped before it finished", updater.mark_ready())

    def test_rollback_retries_python_after_checkout_already_succeeded(self):
        self.release("1.1.0", lock="numpy==2.0.0\n")
        updater = self.updater()
        before = self.head()
        self.assertTrue(updater.install(updater.check().update)["ok"])
        with unittest.mock.patch.object(updater, "_packages", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                updater.roll_back_after_crash()
        self.assertEqual(self.head(), before)
        self.pip_calls.clear()
        self.assertTrue(updater.roll_back_after_crash())
        self.assertTrue(any(str(self.app / "installer" / "requirements.lock") in argv for argv in self.pip_calls))

    def test_backup_keeps_nested_databases_and_preserves_damaged_ones(self):
        nested = Path("projects/work/workspace/backups")
        folder = self.data / nested
        folder.mkdir(parents=True)
        with sqlite3.connect(folder / "good.sqlite3") as db:
            db.execute("create table kept (value text)")
            db.execute("insert into kept values ('project row')")
        (folder / "broken.sqlite3").write_bytes(b"damaged sqlite file")
        self.release("1.1.0")
        updater = self.updater()
        self.assertTrue(updater.install(updater.check().update)["ok"])
        backup = Path(updater.state()["backup"])
        with sqlite3.connect(backup / nested / "good.sqlite3") as db:
            self.assertEqual(db.execute("select value from kept").fetchall(), [("project row",)])
        self.assertEqual((backup / nested / "broken.sqlite3").read_bytes(), b"damaged sqlite file")

    def test_backup_leaves_out_bmos_own_python(self):
        # 2026-12-23: 164 MB of Python in each of the three backups an update keeps.
        (self.data / "python" / "versions").mkdir(parents=True)
        (self.data / "python" / "versions" / "python3.12").write_bytes(b"x" * 100)
        (self.data / "memory").mkdir(parents=True, exist_ok=True)
        (self.data / "memory" / "kept.txt").write_text("kept")
        backup = self.updater().backup("b")
        self.assertFalse((backup / "python").exists())
        self.assertEqual((backup / "memory" / "kept.txt").read_text(), "kept")

    def test_a_failed_backup_leaves_nothing_and_changes_nothing(self):
        self.release("1.1.0")
        (self.data / "engine" / "saved-chats").mkdir(parents=True)
        (self.data / "engine" / "saved-chats" / "slot.bin").write_bytes(b"x" * 100)
        (self.data / "engine" / "brain-files.json").write_text("{}")
        updater = self.updater()
        before = self.head()
        def full(source, destination, **kwargs):
            Path(destination).mkdir(parents=True, exist_ok=True)
            (Path(destination) / "part.bin").write_bytes(b"x")
            raise OSError(28, "No space left on device")
        with unittest.mock.patch("systems.updates.shutil.copytree", side_effect=full):
            for _ in range(3):
                self.assertEqual(updater.install(updater.check().update), {"ok": False, "reason": "backup"})
        self.assertEqual(self.head(), before)
        self.assertEqual(list((self.data / "update-backups").iterdir()), [])
        made = updater.backup("test")
        self.assertTrue((made / "engine" / "brain-files.json").exists())
        self.assertFalse((made / "engine" / "saved-chats").exists())
        self.assertTrue((made / up.DONE_MARK).exists())
        (self.data / "update-backups" / "20260101-000000-half").mkdir()  # an old one cut off by the power
        updater.backup("again")
        self.assertFalse((self.data / "update-backups" / "20260101-000000-half").exists())


if __name__ == "__main__":
    unittest.main()
