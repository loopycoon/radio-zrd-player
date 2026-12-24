"""Offline tests. No subprocess, permission update or real sudoers access."""

import importlib.util
import os
import stat
import sys
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = "/opt/radio-zrd/check-123456abcdef/app/infra/"
TARGET = "zrd-owner-123456abcdef"
WIZARD = ROOT + "telegram-setup.py"
COMMAND = ("/usr/bin/python3", "-I", "-B", WIZARD, "--initial")
VISUDO = ("/usr/sbin/visudo", "-c")
CHECK = ("/usr/bin/sudo", "-n", "-l", "-U", "zrd-deploy", "--")
NOW = datetime(2026, 12, 31, 23, 58, 59, tzinfo=UTC)
SOURCE = Path(__file__).resolve().parents[1] / "infra/grant-wizard.py"


def inode(number, mode=stat.S_IFREG | 0o600):
    return SimpleNamespace(st_uid=0, st_gid=0, st_dev=11, st_ino=number, st_nlink=1, st_mode=mode)


class GrantWizardTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("grant_wizard", SOURCE)
        grant = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(grant)
        self.grant = grant
        grant.__file__ = ROOT + "grant-wizard.py"
        grant.sys = SimpleNamespace(argv=[grant.__file__],
                                    flags=SimpleNamespace(isolated=1, dont_write_bytecode=1))
        grant.Path = PurePosixPath
        grant.DIRECTORY = PurePosixPath("/etc/sudoers.d")
        grant.signal = Mock()
        grant.datetime = Mock()
        grant.datetime.now.return_value = NOW
        grant.secrets = Mock()
        grant.secrets.token_hex.return_value = "b" * 24
        self.trusted = grant._trusted
        grant._trusted = Mock()
        self.account = SimpleNamespace(pw_name="zrd-deploy", pw_uid=1005)
        self.enterContext(patch.dict(sys.modules, {
            "pwd": SimpleNamespace(getpwnam=lambda _: self.account),
            "fcntl": SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=Mock()),
        }))

        self.files = {}
        self.new = inode(2)
        self.data = b""
        self.queries = []
        self.allow = set()
        self.deny = set()
        grant.os = Mock(path=os.path, O_DIRECTORY=1, O_RDONLY=0, O_NOFOLLOW=2,
                        O_CREAT=4, O_EXCL=8, O_WRONLY=16)
        grant.os.getuid.return_value = grant.os.geteuid.return_value = 0
        grant.os.open.side_effect = self.open_file
        grant.os.fstat.return_value = self.new
        grant.os.stat.side_effect = self.stat_file
        grant.os.write.side_effect = self.write_file
        grant.os.link.side_effect = self.link
        grant.os.unlink.side_effect = lambda name, dir_fd: self.files.pop(name)
        grant.os.fchmod.side_effect = lambda fd, mode: setattr(self.new, "st_mode", stat.S_IFREG | mode)
        grant.subprocess = Mock(DEVNULL=-3)
        grant.subprocess.run.side_effect = self.query

    def open_file(self, name, flags, mode=None, *, dir_fd=None):
        if name == self.grant.DIRECTORY:
            self.assertEqual(flags, 3)
            return 7
        self.assertEqual((flags, mode, dir_fd), (30, 0o600, 7))
        self.assertTrue(name.startswith("." + TARGET + "."))
        self.assertNotIn(name, self.files)
        self.files[name] = self.new
        return 8

    def write_file(self, fd, data):
        self.assertEqual(fd, 8)
        self.data = data
        return len(data)

    def stat_file(self, name, *, dir_fd, follow_symlinks):
        self.assertEqual((dir_fd, follow_symlinks), (7, False))
        if name not in self.files:
            raise FileNotFoundError
        return self.files[name]

    def link(self, source, target, *, src_dir_fd, dst_dir_fd, follow_symlinks):
        self.assertEqual((src_dir_fd, dst_dir_fd, follow_symlinks), (7, 7, False))
        self.assertEqual(target, TARGET)
        if target in self.files:
            raise FileExistsError
        self.files[target] = self.files[source]

    def query(self, argv, **kwargs):
        self.queries.append(argv)
        self.assertEqual(kwargs["cwd"], "/")
        self.assertEqual(set(kwargs["env"]), {"LC_ALL", "PATH", "HOME"})
        self.assertEqual([kwargs[key] for key in ("stdin", "stdout", "stderr")], [-3]*3)
        self.assertFalse(kwargs.get("shell"))
        self.assertGreater(kwargs["timeout"], 0)
        if argv[:2] == VISUDO:
            return SimpleNamespace(returncode=0)
        self.assertEqual(argv[:len(CHECK)], CHECK)
        cmd = argv[len(CHECK):]
        allowed = cmd in self.allow or (TARGET in self.files and cmd == COMMAND and cmd not in self.deny)
        return SimpleNamespace(returncode=0 if allowed else 1)

    def invoke(self, expected):
        with redirect_stdout(StringIO()) as output:
            code = self.grant.main()
        self.assertEqual(code, expected)
        self.assertNotIn("sensitive", output.getvalue())
        return output.getvalue().strip()

    def test_exact_grant_and_policy_checks(self):
        self.assertEqual(self.invoke(0), "wizard_grant=active until_utc=2027-01-01T23:58:59Z")
        self.assertEqual(self.files, {TARGET: self.new})
        self.assertEqual(self.data.decode("ascii"),
                         "zrd-deploy ALL=(root) NOTAFTER=20270101235859Z NOPASSWD: NOSETENV: "
                         "NOLOG_INPUT: NOLOG_OUTPUT: " + " ".join(COMMAND) + "\n")
        self.grant.os.fchown.assert_called_once_with(8, 0, 0)
        self.grant.os.fchmod.assert_called_once_with(8, 0o440)
        self.assertEqual(self.queries[0], VISUDO)
        self.assertEqual(self.queries.count(VISUDO), 2)
        self.assertIn((*VISUDO, "-f", "/etc/sudoers.d/." + TARGET + "." + "b"*24), self.queries)
        for cmd in (COMMAND, (*COMMAND, "--extra"), (*COMMAND[:-1], "--prepare"),
                    ("/bin/sh",), ("/usr/bin/docker",), ("/usr/bin/docker", "ps"),
                    (*COMMAND[:3], ROOT + "connect-telegram.py", "--initial")):
            self.assertEqual(self.queries.count((*CHECK, *cmd)), 2)

    def test_already_existing_file_preserved(self):
        existing = self.files[TARGET] = inode(17)
        self.invoke(2)
        self.assertEqual(self.files, {TARGET: existing})
        self.grant.os.unlink.assert_not_called()
        self.grant.os.write.assert_not_called()

    def test_concurrent_file_not_overwritten(self):
        existing = inode(77)

        def race(*args, **kwargs):
            self.files[TARGET] = existing
            self.link(*args, **kwargs)

        self.grant.os.link.side_effect = race
        self.invoke(2)
        self.assertEqual(self.files, {TARGET: existing})

    def test_unsafe_user_path_or_invocation(self):
        self.grant.sys.argv.append("extra")
        self.invoke(1)
        self.grant.sys.argv.pop()
        self.account.pw_uid = 0
        self.invoke(1)
        self.account.pw_uid = 1005
        self.grant.os.geteuid.return_value = 1005
        self.invoke(1)
        self.grant.os.geteuid.return_value = 0
        self.grant.sys.flags.isolated = 0
        self.invoke(1)
        self.grant.sys.flags.isolated = 1
        for unsafe in ("../check-123456abcdef", "check-ABCDEF123456", "check-*", "check-123"):
            self.grant.__file__ = "/opt/radio-zrd/" + unsafe + "/app/infra/grant-wizard.py"
            self.grant.sys.argv = [self.grant.__file__]
            self.invoke(1)
        self.grant.os.open.assert_not_called()
        self.grant.subprocess.run.assert_not_called()

    def test_untrusted_files_and_parent_directories(self):
        path, parent = Mock(), Mock()
        path.parents = [parent]
        path.lstat.return_value = inode(1)
        parent.lstat.return_value = inode(2, stat.S_IFDIR | 0o755)
        self.trusted(path, script=True)
        for target, key, wrong in ((path, "st_uid", 1005), (path, "st_gid", 8),
                                   (path, "st_mode", stat.S_IFLNK | 0o777),
                                   (path, "st_nlink", 2), (parent, "st_uid", 1005),
                                   (parent, "st_mode", stat.S_IFDIR | 0o775)):
            with patch.object(target.lstat.return_value, key, wrong), self.assertRaises(self.grant.Refused):
                self.trusted(path, script=True)

    def test_existing_broad_rights_or_exact_grant_block_install(self):
        for command in [COMMAND, ("/bin/sh",), ("/usr/bin/docker", "ps"), (*COMMAND, "--extra")]:
            self.allow = {command}
            self.invoke(1)
        self.grant.os.write.assert_not_called()

    def test_precheck_failure_creates_nothing(self):
        self.grant.subprocess.run.side_effect = OSError("sensitive")
        self.invoke(1)
        self.grant.os.write.assert_not_called()

    def test_staged_file_fails_validation(self):
        def fail(argv, **kwargs):
            if argv[:3] == (*VISUDO, "-f"):
                return SimpleNamespace(returncode=1)
            return self.query(argv, **kwargs)

        self.grant.subprocess.run.side_effect = fail
        self.invoke(3)
        self.assertFalse(self.files)
        self.grant.os.link.assert_not_called()

    def test_invalid_installed_policy_rolled_back(self):
        self.deny.add(COMMAND)
        self.invoke(3)
        self.assertFalse(self.files)
        self.assertEqual(self.queries.count(VISUDO), 3)

    def test_broader_post_install_access_rolled_back(self):
        def broad(*args, **kwargs):
            self.link(*args, **kwargs)
            self.allow.add(("/bin/sh",))

        self.grant.os.link.side_effect = broad
        self.invoke(3)
        self.assertFalse(self.files)

    def test_post_check_error_and_interrupt_rollback(self):
        for exc in (OSError("sensitive"), KeyboardInterrupt()):
            def interrupted(argv, **kwargs):
                if argv == VISUDO and TARGET in self.files:
                    raise exc
                return self.query(argv, **kwargs)

            self.grant.subprocess.run.side_effect = interrupted
            self.invoke(3)
            self.assertFalse(self.files)

    def test_foreign_replacement_never_deleted(self):
        replacement = inode(99)

        def replaced(argv, **kwargs):
            if argv == VISUDO and self.files.get(TARGET) is self.new:
                self.files[TARGET] = replacement
                raise OSError("sensitive")
            return self.query(argv, **kwargs)

        self.grant.subprocess.run.side_effect = replaced
        self.assertEqual(self.invoke(4), "wizard_grant=rollback_unverified")
        self.assertEqual(self.files, {TARGET: replacement})


if __name__ == "__main__":
    unittest.main()
