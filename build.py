"""Makes dist/ForumKeeper.zip, the download for Windows. Run it with the official Python from python.org: python build.py

None of our own code is compiled. The programs and libraries of Python keep their signatures; its standard library is packed as .pyc files.
pythonw.exe gets another file name, so that people see what to double-click.
"""

import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE, PYTHON = Path(__file__).parent, Path(sys.base_prefix)
DLL = f"python{sys.version_info.major}{sys.version_info.minor}"
NEEDED = ["_ctypes.pyd", "_hashlib.pyd", "_queue.pyd", "_socket.pyd", "_sqlite3.pyd", "_ssl.pyd", "_tkinter.pyd", "select.pyd", "unicodedata.pyd",
          "libcrypto-*.dll", "libffi-*.dll", "libssl-*.dll", "sqlite3.dll", "tcl*.dll", "tk*.dll", "libtommath.dll", "zlib1.dll"]
LEFT_OUT = {"test", "idlelib", "ensurepip", "venv", "turtledemo", "lib2to3", "site-packages", "__pycache__", "pydoc_data", "distutils"}

START = '''"""Python runs this file by itself when it starts. It opens the window of Forum Keeper."""

import os
import sys

# Only our own folder, not the packages that somebody installed on this PC for another Python.
sys.path[:] = [p for p in sys.path if os.path.normcase(p + os.sep).startswith(os.path.normcase(os.path.dirname(sys.executable) + os.sep))]
try:
    from forumkeeper.__main__ import main
    main()
except Exception as e:
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, f"Some files are missing or damaged. Please extract the zip again.\\n파일이 빠졌거나 깨졌습니다. 압축을 다시 풀어 주세요.\\n\\n{type(e).__name__}: {e}", "Forum Keeper", 0x10)
os._exit(0)
'''

FIRST = "1 Extract all first - 압축을 먼저 푸세요.txt"
FIRST_TEXT = '''FORUM KEEPER

1. Close this window. Right-click ForumKeeper.zip and choose "Extract All...".
2. Open the folder "Forum Keeper" that you get.
3. Double-click "Forum Keeper (Python).exe".

Did Windows say that a file such as python312.dll was not found?
Then the program was started inside the zip. Extract it first. You do not need to install Python.

Why is it called "(Python)"? Forum Keeper is written in the programming language Python.
The exe is the official Python program under another name. Our own code is in the folder "app", as text that anybody can read.


포럼 키퍼

1. 이 창을 닫고, ForumKeeper.zip을 마우스 오른쪽 단추로 눌러 "압축 풀기"를 고르세요.
2. 새로 생긴 "Forum Keeper" 폴더를 여세요.
3. "Forum Keeper (Python).exe"를 두 번 누르세요.

python312.dll 같은 파일이 없다고 나오나요?
압축을 풀지 않고 실행해서 그렇습니다. 압축부터 풀어 주세요. 파이썬은 설치하지 않아도 됩니다.

이름에 왜 "(Python)"이 붙었나요? Forum Keeper는 파이썬으로 만들었습니다.
exe 파일은 공식 파이썬 프로그램의 이름만 바꾼 것이고, 우리가 쓴 코드는 "app" 폴더에 누구나 읽을 수 있는 글자로 들어 있습니다.


https://github.com/leewonseok123/discourse-keeper
'''


def standard_library(target: Path) -> None:
    with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        compiled = Path(folder) / "x.pyc"
        for f in sorted((PYTHON / "Lib").rglob("*.py")):
            name = f.relative_to(PYTHON / "Lib")
            if not LEFT_OUT & set(name.parts):
                py_compile.compile(str(f), cfile=str(compiled), dfile=str(name), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                z.write(compiled, name.with_suffix(".pyc").as_posix())


def third_party(certificates) -> str:
    line = "\n\n" + "=" * 100 + "\n\n"
    tcl = next((PYTHON / "tcl").glob("tk[0-9]*/license.terms"))
    return line.join([
        f"Forum Keeper itself is under the MIT licence, see LICENSE.txt. It comes with these works of others. Their programs and libraries are as their makers signed them; the standard library of Python is packed as .pyc files:\n\n"
        f"- Python {sys.version.split()[0]} from python.org, with OpenSSL, SQLite, libffi and zlib. pythonw.exe has another file name here.\n"
        f"- Tcl/Tk, which draws the window\n"
        f"- The list of certificate authorities of Mozilla (app/forumkeeper/cacert.pem), as packed by certifi {certificates.__version__}, "
        f"under the Mozilla Public License 2.0: https://mozilla.org/MPL/2.0/ and https://github.com/certifi/python-certifi",
        "PYTHON\n\n" + (PYTHON / "LICENSE.txt").read_text(encoding="utf-8"), "TCL/TK\n\n" + tcl.read_text(encoding="utf-8")])


def unsigned(folder: Path) -> list[str]:
    """The programs and libraries in a folder whose signature Windows does not accept."""
    script = ("$ErrorActionPreference = 'Stop'; Get-ChildItem -LiteralPath $env:FK_FOLDER -Recurse -File | Where-Object { '.exe', '.dll', '.pyd' -contains $_.Extension } | "
              "Get-AuthenticodeSignature | ForEach-Object { '{0} {1}' -f $_.Status, (Split-Path $_.Path -Leaf) }")
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}     # that of a newer PowerShell would break the one of Windows
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env={**env, "FK_FOLDER": str(folder)}, capture_output=True, text=True, check=True, timeout=60)
    checked = [line.split(" ", 1) for line in done.stdout.splitlines() if line]
    if len(checked) != sum(f.suffix.lower() in (".exe", ".dll", ".pyd") for f in folder.rglob("*")):
        raise RuntimeError(f"The signatures could not be checked. {done.stderr}")
    return [name for status, name in checked if status != "Valid"]


def build() -> Path:
    import certifi
    dist, out = HERE / "dist", HERE / "dist" / "Forum Keeper"
    if dist.exists():
        shutil.rmtree(dist)
    (out / "lib").mkdir(parents=True)
    for name in (f"{DLL}.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(PYTHON / name, out / name)
    shutil.copy2(PYTHON / "pythonw.exe", out / "Forum Keeper (Python).exe")
    for name in NEEDED:
        for f in (PYTHON / "DLLs").glob(name):
            shutil.copy2(f, out / "lib")
    standard_library(out / f"{DLL}.zip")
    for folder in (*(PYTHON / "tcl").glob("tcl[0-9].*"), *(PYTHON / "tcl").glob("tk[0-9].*")):
        shutil.copytree(folder, out / "tcl" / folder.name, ignore=shutil.ignore_patterns("tzdata", "demos", "msgs", "images", "http1.0", "opt0.4"))
    (out / f"{DLL}._pth").write_text(f"{DLL}.zip\nlib\napp\nimport site\n", encoding="ascii")
    # Or .pth files that somebody installed for another Python would run before any line of ours.
    (out / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="ascii")
    shutil.copytree(HERE / "forumkeeper", out / "app" / "forumkeeper", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(certifi.where(), out / "app" / "forumkeeper" / "cacert.pem")
    (out / "app" / "sitecustomize.py").write_text(START, encoding="utf-8")
    shutil.copy2(HERE / "LICENSE", out / "LICENSE.txt")
    (out / "THIRD-PARTY.txt").write_text(third_party(certifi), encoding="utf-8")
    (dist / FIRST).write_text(FIRST_TEXT, encoding="utf-8-sig")
    if bad := unsigned(out):                    # the README promises that they are as their makers signed them
        sys.exit(f"Not signed: {', '.join(sorted(bad))}")
    target = dist / "ForumKeeper.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(dist.rglob("*")):
            if f.is_file() and f != target:
                z.write(f, f.relative_to(dist).as_posix())
    return target


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("The download for Windows can be made only on Windows.")
    made = build()
    print(f"{made} ({made.stat().st_size / 1e6:.1f} MB)")
