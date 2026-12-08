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
      "v": "http://schemas.microsoft.com/appx/manifest/virtualization/windows10",
      "d": "http://schemas.microsoft.com/appx/manifest/desktop/windows10/6"}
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


def test_windows_11_gets_one_key_and_one_folder_and_windows_10_the_whole_package_switches(staged):
    props = manifest(staged).find("p:Properties", NS)
    keys = [k.text for k in props.findall("v:RegistryWriteVirtualization/v:ExcludedKeys/v:ExcludedKey", NS)]
    assert len(keys) == 1 and re.fullmatch(re.escape(CATALOGS) + r"\\\{[0-9a-f-]{36}\}", keys[0]), keys
    dirs = [d.text for d in props.findall("v:FileSystemWriteVirtualization/v:ExcludedDirectories/v:ExcludedDirectory", NS)]
    assert dirs == [r"$(KnownFolder:LocalAppData)\Arcas\addin"]
    assert len(list(props.iter(f"{{{NS['v']}}}RegistryWriteVirtualization"))) == 1
    assert len(list(props.iter(f"{{{NS['v']}}}FileSystemWriteVirtualization"))) == 1
    whole = {e.tag.rsplit("}", 1)[1]: e.text for e in props if e.tag.startswith(f"{{{NS['d']}}}")}
    assert whole == {"RegistryWriteVirtualization": "disabled", "FileSystemWriteVirtualization": "disabled"}


def test_the_package_installs_from_windows_10_1903_the_floor_microsoft_documents_for_its_switches_up_to_22h2(staged):
    root = manifest(staged)
    dep = root.find("p:Dependencies/p:TargetDeviceFamily", NS)
    assert dep.get("Name") == "Windows.Desktop"
    floor = tuple(map(int, dep.get("MinVersion").split(".")))
    assert (10, 0, 18362, 0) <= floor <= (10, 0, 19045, 0), floor
    ignorable = (staged / "AppxManifest.xml").read_text(encoding="utf-8").split('IgnorableNamespaces="')[1].split('"')[0].split()
    assert {"desktop6", "virtualization"} <= set(ignorable), ignorable


def test_the_program_writes_the_manifests_key_and_nothing_else():
    src = (PACKAGE / "Arcas.cs").read_text(encoding="utf-8")
    key = re.search(r'Software\\Microsoft\\Office\\16\.0\\WEF\\TrustedCatalogs\\', src)
    guid = re.search(r'Catalog = "(\{[0-9a-f-]{36}\})"', src).group(1)
    assert key
    xml = (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8")
    assert rf"{CATALOGS}\{guid}</" in xml
    assert re.findall(r"SetValue\(\"(\w+)\"", src) == ["Id", "Url", "Flags"]
    assert len(re.findall(r"CreateSubKey|OpenSubKey|DeleteSubKey|SetValue", src)) == 4


def test_the_program_touches_files_only_to_copy_the_one_add_in_file_into_the_one_folder():
    src = (PACKAGE / "Arcas.cs").read_text(encoding="utf-8")
    assert re.findall(r"\b(File|Directory)\.(\w+)\(", src) == [("Directory", "Exists"), ("Directory", "CreateDirectory"), ("File", "Copy")]
    assert 'string folder = Path.Combine(local, "Arcas", "addin");' in src
    assert "Directory.CreateDirectory(folder);" in src
    assert 'Path.Combine(folder, "arcas.xml"), true);' in src
    assert not re.search(r"FileStream|StreamWriter|FileInfo|DirectoryInfo|Path\.GetTemp|WriteAll|SetEnvironmentVariable", src)


@pytest.mark.parametrize("word", ["X509", "certutil", "TcpListener", "HttpListener", "Socket", "WebClient", "HttpClient",
                                  "WebRequest", "CurrentVersion", "Startup", "Schedule", "Registry.LocalMachine", "Process"])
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


SITE = "https://ricepillow3000.github.io/Arcas/"
PANE_SKIP = {"manifest.xml", "selfcheck.js", "package.json"}


def addresses(path):
    found = []
    for e in ET.parse(path).getroot().iter():
        for text in [e.text or "", *e.attrib.values()]:
            found += re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]*", text)
    return found


def test_every_address_anywhere_in_the_bundled_add_in_file_is_on_the_websites_folder(staged):
    urls = addresses(staged / "addin" / "arcas.xml")
    assert urls and [u for u in urls if not u.startswith(SITE)] == []


def test_every_address_that_check_reads_is_found_in_text_and_in_attributes(tmp_path):
    f = tmp_path / "a.xml"
    f.write_text('<A x="https://one.example/a"><AppDomains><AppDomain>https://two.example</AppDomain></AppDomains></A>', encoding="utf-8")
    assert addresses(f) == ["https://one.example/a", "https://two.example"]


def test_every_address_in_the_bundled_add_in_file_is_a_file_the_website_publishes(staged):
    site = {p.relative_to(ROOT / "site").as_posix() for p in (ROOT / "site").rglob("*") if p.is_file()}
    pane = {"app/" + p.relative_to(ROOT / "frontend").as_posix() for p in (ROOT / "frontend").rglob("*")
            if p.is_file() and p.relative_to(ROOT / "frontend").as_posix() not in PANE_SKIP}
    missing = [u for u in addresses(staged / "addin" / "arcas.xml") if u[len(SITE):] not in site | pane]
    assert not missing, missing


def test_the_identity_comes_from_the_build_and_the_committed_manifest_names_none(staged):
    committed = (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8")
    assert "{{NAME}}" in committed and "{{PUBLISHER}}" in committed
    ident = manifest(staged).find("p:Identity", NS)
    assert (ident.get("Name"), ident.get("Publisher")) == ("Test.Arcas", "CN=Test")
    assert "{{" not in (staged / "AppxManifest.xml").read_text(encoding="utf-8")


def test_the_store_build_uses_the_name_and_publisher_partner_center_reserved_for_arcas():
    step = next(s for s in yaml.safe_load((ROOT / ".github" / "workflows" / "store-package.yml").read_text(encoding="utf-8"))["jobs"]["package"]["steps"]
                if "build.ps1" in s.get("run", ""))["run"]
    assert "else { 'ricepillow3000.Arcas' }" in step
    assert "else { 'CN=0B6A087A-BA9D-491F-B5BA-510CEE81796C' }" in step
    assert (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8").count("<PublisherDisplayName>ricepillow3000</PublisherDisplayName>") == 1


def test_no_signing_key_or_certificate_is_kept_in_the_repository():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert not [f for f in files if f.lower().endswith((".pfx", ".p12", ".cer", ".snk", ".pvk"))]


def test_the_proof_job_signs_with_a_certificate_made_inside_the_job_and_checks_what_landed():
    path = ROOT / ".github" / "workflows" / "store-package.yml"
    text = path.read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    assert set(flow["jobs"]) == {"package", "proof"}
    assert "secrets." not in text
    prove = (PACKAGE / "prove.ps1").read_text(encoding="utf-8")
    for needed in ("New-SelfSignedCertificate", "Add-AppxPackage", "Remove-AppxPackage", "Get-NetTCPConnection",
                   "Get-FileHash", "Footprint", "HKCU:\\Software", "env:LOCALAPPDATA", "TrustedCatalogs", "Cert:\\LocalMachine", "Cert:\\CurrentUser", r"CurrentVersion\Run"):
        assert needed in prove, needed


def test_the_runners_the_sdk_and_python_are_pinned_and_the_proof_runs_below_and_on_windows_11_era_builds():
    text = (ROOT / ".github" / "workflows" / "store-package.yml").read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    assert "latest" not in text
    assert flow["jobs"]["package"]["runs-on"] == "windows-2025"
    cells = {(c["os"], c["form"]) for c in flow["jobs"]["proof"]["strategy"]["matrix"]["include"]}
    assert cells == {("windows-2022", "shipped"), ("windows-2022", "pre11"), ("windows-2025", "shipped")}
    pythons = [s["with"]["python-version"] for j in flow["jobs"].values() for s in j["steps"] if "setup-python" in s.get("uses", "")]
    assert len(pythons) == 2 and all(re.fullmatch(r"\d+\.\d+\.\d+", v) for v in pythons), pythons
    build = (PACKAGE / "build.ps1").read_text(encoding="utf-8")
    assert r"Windows Kits\10\bin\10.0.26100.0\x64" in build and "is missing on this runner" in build
    assert "Get-ChildItem" not in build.split("$csc")[0]


def test_the_program_checks_the_share_before_it_writes_anything_and_writes_the_key_last():
    src = (PACKAGE / "Arcas.cs").read_text(encoding="utf-8")
    order = [src.index(x) for x in ("Directory.Exists(share)", "return 1;", "CreateDirectory", "File.Copy", "CreateSubKey")]
    assert order == sorted(order), order


PAGES = ("site/support.html", "frontend/support.html", "site/privacy.html", "frontend/privacy.html", "PRIVACY.md")


@pytest.mark.parametrize("page", PAGES)
def test_every_page_that_says_how_to_remove_arcas_names_the_store_versions_leftovers_and_the_steps_to_remove_them(page):
    text = " ".join((ROOT / page).read_text(encoding="utf-8").split())
    key = re.search(r"TrustedCatalogs\\(\{[0-9a-f-]{36}\})", (PACKAGE / "AppxManifest.xml").read_text(encoding="utf-8")).group(1)
    folder = r"%LOCALAPPDATA%\Arcas"
    assert "Microsoft Store" in text and folder in text
    steps = "Trust Center > Trust Center Settings > Trusted Add-in Catalogs" in text.replace("&gt;", ">")
    if page.endswith("privacy.html"):
        assert key in text and "HKEY_CURRENT_USER" in text and 'href="support.html#uninstall"' in text
    else:
        assert steps
        if page == "PRIVACY.md":
            assert key in text and "HKEY_CURRENT_USER" in text
