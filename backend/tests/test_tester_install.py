import re
from pathlib import Path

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
