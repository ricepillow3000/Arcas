"""AH-276: Arcas from the Microsoft Store. The package only tells desktop Excel where the add-in file lives: one
registry key (Excel's trusted catalog) and one folder holding the website's add-in file. Microsoft approves the
unvirtualizedResources capability per app, so the less it names the likelier a yes: these tests fail when the package
gains a capability, an extension, a file, a listener, a certificate or a Run value."""
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import store_stage

PACKAGE = ROOT / "packaging" / "store"
NS = {"p": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
      "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
      "v": "http://schemas.microsoft.com/appx/manifest/virtualization/windows10"}
CATALOGS = r"HKEY_CURRENT_USER\Software\Microsoft\Office\16.0\WEF\TrustedCatalogs"
BUILT_BY_THE_BUILD = {"Arcas.exe", "Assets/StoreLogo.png", "Assets/Square44x44Logo.png", "Assets/Square150x150Logo.png"}


@pytest.fixture
def staged(tmp_path):
    store_stage.stage(tmp_path / "pkg", "Test.Arcas", "CN=Test")
    return tmp_path / "pkg"


def manifest(staged):
    return ET.parse(staged / "AppxManifest.xml").getroot()


def test_the_package_asks_for_full_trust_and_unvirtualized_resources_and_nothing_else(staged):
    caps = [c.get("Name") for c in manifest(staged).findall("p:Capabilities/*", NS)]
    assert sorted(caps) == ["runFullTrust", "unvirtualizedResources"]


def test_the_package_has_one_app_and_no_extension_service_or_startup_task(staged):
    root = manifest(staged)
    apps = root.findall("p:Applications/p:Application", NS)
    assert len(apps) == 1
    assert apps[0].get("EntryPoint") == "Windows.FullTrustApplication"
    assert not list(root.iter(f"{{{NS['p']}}}Extension")) and not list(root.iter(f"{{{NS['p']}}}Extensions"))
    assert not [e for e in root.iter() if "Extension" in e.tag or "StartupTask" in e.tag or "Service" in e.tag]


def test_registry_virtualization_is_off_for_exactly_the_one_catalog_key_and_files_for_one_folder(staged):
    props = manifest(staged).find("p:Properties", NS)
    keys = [k.text for k in props.findall("v:RegistryWriteVirtualization/v:ExcludedKeys/v:ExcludedKey", NS)]
    assert len(keys) == 1 and re.fullmatch(re.escape(CATALOGS) + r"\\\{[0-9a-f-]{36}\}", keys[0]), keys
    dirs = [d.text for d in props.findall("v:FileSystemWriteVirtualization/v:ExcludedDirectories/v:ExcludedDirectory", NS)]
    assert dirs == [r"$(KnownFolder:LocalAppData)\Arcas"]
    assert not [e for e in props.iter() if e.tag.endswith("}RegistryWriteVirtualization") and e.text and e.text.strip()]
    assert len(list(props.iter(f"{{{NS['v']}}}RegistryWriteVirtualization"))) == 1
    assert len(list(props.iter(f"{{{NS['v']}}}FileSystemWriteVirtualization"))) == 1


def test_a_package_that_turns_virtualization_off_for_everything_would_be_caught():
    wide = '<Properties xmlns:d="x"><d:RegistryWriteVirtualization>disabled</d:RegistryWriteVirtualization></Properties>'
    assert [e for e in ET.fromstring(wide).iter() if e.tag.endswith("}RegistryWriteVirtualization") and e.text and e.text.strip()]


def test_the_package_needs_a_windows_that_honours_the_exclusions(staged):
    dep = manifest(staged).find("p:Dependencies/p:TargetDeviceFamily", NS)
    assert dep.get("Name") == "Windows.Desktop"
    assert tuple(map(int, dep.get("MinVersion").split("."))) >= (10, 0, 19041, 0)


def test_the_program_writes_the_manifests_key_and_nothing_else():
    src = (PACKAGE / "Arcas.cs").read_text(encoding="utf-8")
    key = re.search(r'Software\\Microsoft\\Office\\16\.0\\WEF\\TrustedCatalogs\\', src)
    guid = re.search(r'Catalog = "(\{[0-9a-f-]{36}\})"', src).group(1)
    assert key
    xml = (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8")
    assert rf"{CATALOGS}\{guid}</" in xml
    assert re.findall(r"SetValue\(\"(\w+)\"", src) == ["Id", "Url", "Flags"]
    assert len(re.findall(r"CreateSubKey|OpenSubKey|DeleteSubKey|SetValue", src)) == 4


@pytest.mark.parametrize("word", ["X509", "certutil", "TcpListener", "HttpListener", "Socket", "WebClient", "HttpClient",
                                  "WebRequest", "CurrentVersion", "Startup", "Schedule", "Registry.LocalMachine"])
def test_the_program_installs_no_certificate_run_value_listener_or_download(word):
    assert word not in (PACKAGE / "Arcas.cs").read_text(encoding="utf-8")


def test_the_package_holds_the_manifest_and_the_assets_it_names_and_nothing_more(staged):
    root = manifest(staged)
    named = {root.find("p:Applications/p:Application", NS).get("Executable"),
             root.find("p:Properties/p:Logo", NS).text.replace("\\", "/")}
    named |= {v.get(a).replace("\\", "/") for v in root.iter(f"{{{NS['uap']}}}VisualElements")
              for a in ("Square150x150Logo", "Square44x44Logo")}
    assert named == BUILT_BY_THE_BUILD
    held = {p.relative_to(staged).as_posix() for p in staged.rglob("*") if p.is_file()}
    assert held == {"AppxManifest.xml", "addin/arcas.xml"}


def test_the_bundled_add_in_file_is_the_websites_byte_for_byte(staged):
    assert (staged / "addin" / "arcas.xml").read_bytes() == (ROOT / "site" / "arcas.xml").read_bytes()


def test_the_bundled_add_in_file_keeps_every_address_on_the_websites_app_folder(staged):
    text = (staged / "addin" / "arcas.xml").read_text(encoding="utf-8")
    urls = set(re.findall(r'DefaultValue="(https?://[^"]*)"', text))
    assert urls and all(u.startswith("https://ricepillow3000.github.io/Arcas/") for u in urls), urls


def test_the_identity_comes_from_the_build_and_the_committed_manifest_names_none(staged):
    committed = (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8")
    assert "{{NAME}}" in committed and "{{PUBLISHER}}" in committed
    ident = manifest(staged).find("p:Identity", NS)
    assert (ident.get("Name"), ident.get("Publisher")) == ("Test.Arcas", "CN=Test")
    assert "{{" not in (staged / "AppxManifest.xml").read_text(encoding="utf-8")


def test_no_signing_key_or_certificate_is_kept_in_the_repository():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert not [f for f in files if f.lower().endswith((".pfx", ".p12", ".cer", ".snk", ".pvk"))]


def test_the_proof_job_signs_with_a_certificate_made_inside_the_job_and_checks_what_landed():
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "store-package.yml").read_text(encoding="utf-8"))
    assert set(flow["jobs"]) == {"package", "proof"}
    assert all(j["runs-on"] == "windows-latest" for j in flow["jobs"].values())
    text = (ROOT / ".github" / "workflows" / "store-package.yml").read_text(encoding="utf-8")
    assert "secrets." not in text
    prove = (PACKAGE / "prove.ps1").read_text(encoding="utf-8")
    for needed in ("New-SelfSignedCertificate", "Add-AppxPackage", "Remove-AppxPackage", "Get-NetTCPConnection",
                   "Get-FileHash", "TrustedCatalogs", "Cert:\\LocalMachine", "Cert:\\CurrentUser", r"CurrentVersion\Run"):
        assert needed in prove, needed
    build = (PACKAGE / "build.ps1").read_text(encoding="utf-8")
    assert "makeappx.exe" in build and "Windows Kits" in build
