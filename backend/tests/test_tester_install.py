import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "build-exe.yml").read_text(encoding="utf-8"))["jobs"]


def runs(job):
    return "\n".join(s.get("run", "") for s in JOBS[job]["steps"])


def test_after_a_release_a_stranger_is_played_by_a_job_that_waits_for_it_and_publishes_nothing_itself():
    """AH-355: the Download button had never been clicked by a test after the release went out."""
    tester = JOBS["tester"]
    assert tester["needs"] == "release" or tester["needs"] == ["release"]
    assert tester["if"] == JOBS["release"]["if"]
    assert tester["runs-on"] == "windows-latest"
    assert "permissions" not in tester


def test_the_stranger_takes_the_exe_from_the_website_and_it_is_this_runs_build():
    href = re.search(r'<a class="btn btn-primary" href="([^"]+Arcas\.exe)"', (ROOT / "site" / "index.html").read_text(encoding="utf-8")).group(1)
    script = (ROOT / "e2e" / "site-download.mjs").read_text(encoding="utf-8")
    assert href.removeprefix("https://github.com/ricepillow3000/Arcas") in script
    assert "https://ricepillow3000.github.io/Arcas/" in script
    steps = JOBS["tester"]["steps"]
    assert any(s.get("with", {}).get("name") == "AnomalyHunter-exe" for s in steps)
    assert "node site-download.mjs" in runs("tester")


def test_the_stranger_installs_like_the_new_user_job_and_then_fixes_a_ledger_in_the_pane():
    tester = runs("tester")
    for job in ("new-user", "tester"):
        assert "double-click.ps1" in runs(job), job
        assert "Start-Process explorer.exe" not in runs(job), job
    assert "v0.1.${{ github.run_number }} (*)" in tester
    assert tester.index("double-click.ps1") < tester.index("node run.mjs tester")
    last = JOBS["tester"]["steps"][-1]
    assert last["if"] == "always()" and last["with"]["name"] == "tester-proof"


def test_the_local_gate_runs_the_ledger_walk_too():
    assert re.search(r"for m in \$\{MODES:-[^}]*\btester\b", (ROOT / "e2e" / "all.sh").read_text(encoding="utf-8"))


INSTALL_BAT = (ROOT / "install.bat").read_text(encoding="utf-8").splitlines()
# where a cmd line starts a command: line start, after | & && || (, or after "if [not] exist "x""
_CMD_POS = r'(?:^|[|&(]|\bif\s+(?:not\s+)?exist\s+"[^"]*")\s*(?:call\s+)?'
_BARE_TOOL = re.compile(_CMD_POS + r"(tasklist|findstr|certutil|reg|powershell|py|where|ping)\b"
                        + r'|\bstart\s+(?!""\s+")', re.I)


def test_install_bat_calls_no_windows_tool_by_bare_name():
    """AH-465: install.bat does cd /d "%~dp0", and cmd looks in the current folder first, so a tasklist.bat next to it would run."""
    bare = [f"{n}: {l.strip()}" for n, l in enumerate(INSTALL_BAT, 1)
            if not l.lstrip().lower().startswith("rem ") and _BARE_TOOL.search(l)]
    assert not bare, r'bare tool names (use %SystemRoot%\System32\<tool>.exe, or start "" "<full path>"):' + "\n" + "\n".join(bare)


def _run_value_echo(lines, pyw, tmp_path):
    """AH-465: run the line that adds the Run value through cmd as install.bat does, with the reg exe swapped for echo."""
    idx = next((i for i, l in enumerate(lines) if re.search(r' add "%RUN%" /v AnomalyHunter', l)), None)
    assert idx is not None, "install.bat has no line adding the AnomalyHunter Run value"
    delayed = False  # delayed expansion is on only inside an unclosed setlocal EnableDelayedExpansion
    for l in lines[:idx]:
        t = l.strip().lower()
        if t.startswith("setlocal"):
            delayed = "enabledelayedexpansion" in t
        elif t.startswith("endlocal"):
            delayed = False
    args = re.sub(r'^("%S%\\reg\.exe"|reg)(?= add )', "echo ARGS", lines[idx].strip(), count=1)
    assert args.startswith("echo ARGS"), lines[idx]
    bat = tmp_path / "run_line.bat"
    bat.write_bytes(f'@echo off\r\nset "S=C:\\fake"\r\nset "PYW={pyw}"\r\n{"setlocal EnableDelayedExpansion" + chr(13) + chr(10) if delayed else ""}{args.replace(" >nul", "")}\r\n'.encode())
    # /v:off like a double-clicked install.bat: PYW is set before delayed expansion starts, so a ! in the path is still plain text
    return subprocess.run(["cmd", "/v:off", "/c", str(bat)], cwd=tmp_path, capture_output=True, text=True)


@pytest.mark.parametrize("pyw", [r"C:\x & y\pythonw.exe", r"C:\a!b\pythonw.exe"])
def test_the_run_value_keeps_an_ampersand_or_bang_in_the_install_path(tmp_path, pyw):
    """AH-465: cmd reads the backslash-quote in /d "\"%PYW%\" ..." as a closing quote, so a & in the path cut the value and ran the rest as a command; a ! must survive delayed expansion too."""
    out = _run_value_echo(INSTALL_BAT, pyw, tmp_path)
    assert pyw in out.stdout and "-m anomaly_hunter.server" in out.stdout, out.stdout + out.stderr
    assert "cannot find" not in (out.stdout + out.stderr).lower(), out.stdout + out.stderr
    assert out.stderr.strip() == "", out.stderr


def test_the_run_value_test_fails_on_the_old_unquoted_line(tmp_path):
    """AH-465: a check is trusted only after it is seen failing on the hole; this feeds it the line install.bat had before."""
    old = [r'reg add "%RUN%" /v AnomalyHunter /t REG_SZ /d "\"%PYW%\" -m anomaly_hunter.server" /f >nul']
    out = _run_value_echo(old, r"C:\x & y\pythonw.exe", tmp_path)
    assert not (r"C:\x & y\pythonw.exe" in out.stdout and out.stderr.strip() == "")
