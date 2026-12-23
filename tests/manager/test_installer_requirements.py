"""The installer's system-package step with stand-in commands: nothing is installed and the network is not used.

PATH holds only links to a few basic tools and the stand-ins, so every requirement counts as missing until the fake package
manager "installs" it. The clone source does not exist, so a run that passes this step stops at the clone.
"""

import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from anyps3 import native_build

SCRIPT = Path(__file__).resolve().parents[2]/"scripts/install.sh"
TOOLS = ("bash", "uname", "cat", "mkdir", "touch", "mktemp", "readlink", "rm", "chmod")
REQUIREMENTS = {   # Stand-ins that appear once the packages are "installed"
    "git": "echo cloning; exit 1", "flock": "exit 0", "python3": "exit 0", "c++": "exit 0",
    "ldconfig": "\n".join(f"echo ' lib{name}.so.0 (libc6,x86-64) => x'" for name in (
        "SDL2-2.0", "GL", "EGL", "xkbcommon-x11", "gthread-2.0", "fontconfig", "dbus-1", "xcb-cursor", "xcb-icccm", "xcb-keysyms", "xcb-xkb", "xcb-shape"))}


@unittest.skipUnless(sys.platform == "linux" and os.uname().machine == "x86_64" and os.geteuid(), "needs a normal user on Linux x86-64")
class RequirementTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="anyps3-requirements-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root/"bin"
        self.bin.mkdir()
        for name in TOOLS:
            (self.bin/name).symlink_to(shutil.which(name))
        self.command("ldconfig", "exit 0")   # hides the host's /sbin/ldconfig
        self.ready = self.root/"ready"
        self.ready.mkdir()
        for name, body in REQUIREMENTS.items():
            self.command(name, body, self.ready)
        self.calls = self.root/"calls"

    def command(self, name, body, directory=None):
        path = (directory or self.bin)/name
        path.write_text(f"#!{shutil.which('bash')}\n{body}\n")
        path.chmod(0o755)

    def sudo(self, works=True):
        links = "\n".join(f"rm -f '{self.bin/name}'; '{shutil.which('ln')}' -s '{self.ready/name}' '{self.bin/name}'" for name in REQUIREMENTS)
        self.command("sudo", f"echo \"$*\" >> '{self.calls}'\n[[ $* == *update ]] && exit 0\n{links if works else 'exit 1'}")

    def run_script(self, distribution, *args, answer=None):
        release = self.root/"os-release"
        release.write_text(distribution)
        env = dict(PATH=str(self.bin), HOME=str(self.root/"home"), ANYPS3_INSTALLER_OS_RELEASE=str(release))
        command = [shutil.which("bash"), "-s", "--", "--repo", "/nonexistent", *args]
        script = SCRIPT.read_text()
        if answer is None:   # A new session has no terminal.
            result = subprocess.run(command, input=script, env=env, text=True, capture_output=True, timeout=30, start_new_session=True)
            return result.returncode, result.stdout+result.stderr
        # As with curl | bash: the script is standard input, the answer comes from the terminal.
        (self.root/"script").write_text(script)
        pid, terminal = pty.fork()
        if not pid:
            os.dup2(os.open(self.root/"script", os.O_RDONLY), 0)
            os.execve(command[0], command, env)
        os.write(terminal, answer.encode()+b"\n")
        output = b""
        try:
            while part := os.read(terminal, 4096):
                output += part
        except OSError:
            pass
        os.close(terminal)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), output.decode()

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_each_family_gets_its_own_command(self):
        for text, first in (("ID=cachyos\nID_LIKE=arch\n", "pacman -S --needed --noconfirm git "), ("ID=debian\n", "apt-get install -y git "),
                            ('ID=linuxmint\nID_LIKE="ubuntu debian"\n', "apt-get install -y git "), ("ID=fedora\n", "dnf install -y git "),
                            ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "zypper --non-interactive install git ")):
            with self.subTest(text):
                code, output = self.run_script(text, "--no-system-packages")
                self.assertNotEqual(code, 0)
                self.assertIn("sudo "+first, output)
                self.assertIn("Missing git", output)

    def test_yes_installs_and_continues(self):
        self.sudo()
        _, output = self.run_script("ID=debian\n", "--yes")
        self.assertEqual([call.split()[:2] for call in self.called()], [["apt-get", "update"], ["apt-get", "install"]])
        self.assertIn("Installing AnyPS3 from", output)
        self.assertNotIn("still missing", output)

    def test_nothing_missing_never_asks_or_uses_sudo(self):
        self.sudo()
        for name in REQUIREMENTS:
            (self.bin/name).unlink(missing_ok=True)
            (self.bin/name).symlink_to(self.ready/name)
        _, output = self.run_script("ID=debian\n", "--yes")
        self.assertIn("Installing AnyPS3 from", output)
        self.assertNotIn("Missing on this system", output)
        self.assertEqual(self.called(), [])

    def test_question_is_asked_on_the_terminal(self):
        self.sudo()
        for answer in ("n", ""):
            code, output = self.run_script("ID=fedora\n", answer=answer)
            self.assertIn("Run this command now?", output)
            self.assertNotEqual(code, 0)
            self.assertEqual(self.called(), [])
        _, output = self.run_script("ID=fedora\n", answer="y")
        self.assertEqual(len(self.called()), 1)
        self.assertIn("Installing AnyPS3 from", output)

    def test_no_terminal_unknown_system_and_failed_installation_install_nothing_silently(self):
        self.sudo(works=False)
        code, output = self.run_script("ID=fedora\n")
        self.assertIn("no terminal to ask on", output)
        self.assertNotEqual(code, 0)
        code, output = self.run_script("ID=other\n", "--yes")
        self.assertIn("does not know this distribution", output)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.called(), [])
        code, output = self.run_script("ID=fedora\n", "--yes")
        self.assertIn("reported an error", output)
        self.assertIn("Missing git", output)
        self.assertNotEqual(code, 0)


class LinkTests(unittest.TestCase):
    def test_a_static_glslang_names_its_dependency(self):
        for found, extra in (("/usr/lib/libglslang.so\n", False), ("libglslang.so\n", True)):
            with mock.patch.object(native_build.subprocess, "run", return_value=mock.Mock(stdout=found)):
                self.assertEqual("-lSPIRV-Tools" in native_build.graphics_libraries(), extra)


if __name__ == "__main__":
    unittest.main()
