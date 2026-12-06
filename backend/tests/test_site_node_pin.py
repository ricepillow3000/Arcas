import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_website_test_refuses_to_run_on_a_node_other_than_the_one_pages_yml_pins(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "test_site.mjs", tmp_path / "tools")
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    (tmp_path / ".github" / "workflows" / "pages.yml").write_text(
        pages.replace("node-version: 22.23.5", "node-version: 22.23.4"), encoding="utf-8"
    )
    run = subprocess.run(["node", "tools/test_site.mjs"], cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode != 0
    assert "22.23.4" in run.stderr and "pages.yml" in run.stderr
