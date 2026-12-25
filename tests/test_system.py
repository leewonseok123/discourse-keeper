import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

import build
import forumkeeper.__main__
from forumkeeper import system

# A second program: waits for "go", asks whether it is the only one, and stays until it is told to end.
OTHER = """
import sys, tkinter
sys.path.insert(0, sys.argv[1])
from forumkeeper import system
title, name, patience, window = sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5] == "window"
print("ready", flush=True)
sys.stdin.readline()
got = system.only_one(title, name, patience)
if got and window:
    root = tkinter.Tk()
    root.withdraw()             # nothing on the screen
    root.title(title)
    root.wm_frame()
    root.update_idletasks()
print(got, flush=True)
sys.stdin.readline()
"""


class Program:
    def __init__(self, test: unittest.TestCase, title: str, name: str, patience: float, window: bool = False):
        self.process = subprocess.Popen([sys.executable, "-c", OTHER, str(Path(__file__).parents[1]), title, name, str(patience), "window" if window else ""],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        test.addCleanup(self.end)
        self.said = queue.Queue()
        threading.Thread(target=lambda: [self.said.put(line.strip()) for line in self.process.stdout], daemon=True).start()
        test.assertEqual(self.said.get(timeout=20), "ready")

    def go(self) -> None:
        self.process.stdin.write("\n")
        self.process.stdin.flush()

    def answer(self, seconds: float = 20) -> str:
        return self.said.get(timeout=seconds)

    def end(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(10)
        self.process.stdin.close()
        self.process.stdout.close()


@unittest.skipUnless(system.WINDOWS, "only Windows keeps the program from opening twice")
class OnlyOne(unittest.TestCase):
    def setUp(self):
        # Names of our own, so that a real Forum Keeper on this PC is not involved.
        self.title = self.name = f"ForumKeeperTest-{uuid.uuid4().hex}"

    def test_of_three_started_at_the_same_moment_one_opens(self):
        programs = [Program(self, self.title, self.name, 1.0) for _ in range(3)]
        for p in programs:
            p.go()
        self.assertEqual(sorted(p.answer() for p in programs), ["False", "False", "True"])

    def test_says_so_when_the_other_one_is_there_without_a_window(self):
        first = Program(self, self.title, self.name, 1.0)
        first.go()
        self.assertEqual(first.answer(), "True")
        with mock.patch.object(system, "tell") as told:
            self.assertFalse(system.only_one(self.title, self.name, 0.3, "still closing"))
        told.assert_called_once_with(self.title, "still closing")

    def test_the_one_that_waits_opens_when_the_first_one_ends(self):
        first, second = Program(self, self.title, self.name, 10), Program(self, self.title, self.name, 10)
        first.go()
        self.assertEqual(first.answer(), "True")
        second.go()
        with self.assertRaises(queue.Empty):
            second.answer(0.7)
        first.go()
        self.assertEqual(second.answer(), "True")

    def test_gives_way_at_once_to_a_program_that_has_its_window(self):
        first, second = Program(self, self.title, self.name, 10, window=True), Program(self, self.title, self.name, 30)
        first.go()
        self.assertEqual(first.answer(), "True")
        second.go()
        self.assertEqual(second.answer(10), "False")


class Start(unittest.TestCase):
    def test_the_packed_program_sees_only_its_own_folder(self):
        top = os.path.abspath(os.sep)
        ours = os.path.join(top, "Our Folder")
        mine = [os.path.join(ours, name) for name in ("python312.zip", "lib", "app")]
        others = [os.path.join(ours + " 2", "lib"), os.path.join(top, "Users", "x", "site-packages")]
        with mock.patch.object(sys, "path", mine + others), mock.patch.object(sys, "executable", os.path.join(ours, "Forum Keeper (Python).exe")), \
                mock.patch.object(forumkeeper.__main__, "main") as main, mock.patch("os._exit"), mock.patch("ctypes.windll", create=True):
            exec(build.START, {})
            self.assertEqual(sys.path, mine)
        main.assert_called_once()


@unittest.skipUnless(sys.platform == "win32", "signatures are checked by Windows")
class Signatures(unittest.TestCase):
    def test_names_what_is_not_signed(self):
        with tempfile.TemporaryDirectory(prefix="묶음 folder ") as folder:
            inside = Path(folder) / "lib"
            inside.mkdir()
            shutil.copy2(Path(sys.base_prefix) / "python3.dll", Path(folder) / "python3.dll")      # signed by the Python foundation
            (inside / "homemade.pyd").write_bytes(b"MZ not signed by anybody")
            (inside / "notes.txt").write_text("not a program")
            self.assertEqual(build.unsigned(Path(folder)), ["homemade.pyd"])


if __name__ == "__main__":
    unittest.main()
