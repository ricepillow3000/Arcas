"""AH-269: site/arcas.xml is the add-in file for the pane on the website (the Microsoft Store package points desktop Excel at it; a manual upload works too). It is a manifest of its own: the PC's
(frontend/manifest.xml) names 127.0.0.1 and its tests pin it. This one names the website, and only files the site publishes."""
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402

SITE = "https://ricepillow3000.github.io/Arcas/"
WEB = ROOT / "site" / "arcas.xml"
PC = ROOT / "frontend" / "manifest.xml"
BT = "{http://schemas.microsoft.com/office/officeappbasictypes/1.0}"
GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def parse(path):
    return ET.parse(path).getroot()


def tag(e):
    return e.tag.rsplit("}", 1)[-1]


def urls(root):
    return [v for e in root.iter() for v in [*e.attrib.values(), e.text or ""] if v.strip().startswith(("http:", "https:", "//"))]


def test_it_has_its_own_id_and_the_pc_manifests_name_and_provider():
    web, pc = parse(WEB), parse(PC)
    assert GUID.fullmatch(web.findtext("{*}Id")) and web.findtext("{*}Id") != pc.findtext("{*}Id"), "Excel tells add-ins apart by Id"
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", web.findtext("{*}Version"))
    for name in ("ProviderName", "DefaultLocale"):
        assert web.findtext("{*}" + name) == pc.findtext("{*}" + name), name
    for name in ("DisplayName", "Description"):
        assert web.find("{*}" + name).get("DefaultValue") == pc.find("{*}" + name).get("DefaultValue"), name
    assert web.find("{*}DisplayName").get("DefaultValue") == "Arcas"
    assert web.findtext("{*}Permissions") == "ReadWriteDocument"
    assert [h.get("Name") for h in web.find("{*}Hosts")] == ["Workbook"]
    assert web.find("{*}AppDomains") is None, "the pane and its engine are one origin, so no other domain is trusted"


def test_every_address_is_https_on_the_site_and_a_file_the_build_publishes():
    published = build_site.expected()
    found = urls(parse(WEB))
    assert len(found) >= 8, found
    for u in found:
        p = urlsplit(u)
        assert p.scheme == "https" and u.startswith(SITE), f"{u} is not https on the site"
        assert not p.query and not p.fragment, u
        assert u[len(SITE):] in published, f"{u} is not a file the build publishes"


def test_the_pane_and_its_icons_are_the_ones_under_app():
    root = parse(WEB)
    assert root.find("{*}DefaultSettings/{*}SourceLocation").get("DefaultValue") == SITE + "app/taskpane.html"
    assert root.find("{*}IconUrl").get("DefaultValue") == SITE + "app/assets/crest4-32.png"
    assert root.find("{*}HighResolutionIconUrl").get("DefaultValue") == SITE + "app/assets/crest4-64.png"
    assert root.find("{*}SupportUrl").get("DefaultValue") == SITE + "support.html"


def test_it_is_the_pc_manifest_with_only_the_id_version_and_addresses_changed():
    pc = PC.read_text(encoding="utf-8").replace("https://127.0.0.1:5055/", SITE + "app/").replace("https://github.com/ricepillow3000/Arcas", SITE + "support.html")

    def flat(root):
        return [(tag(e), sorted(e.attrib.items()), (e.text or "").strip()) for e in root.iter() if tag(e) not in ("Id", "Version")]
    assert flat(ET.fromstring(pc.encode())) == flat(parse(WEB))


def test_every_resource_is_defined_once_and_used_and_every_use_is_defined():
    root = parse(WEB)
    res = root.find(".//{*}Resources")
    defined = [e.get("id") for e in res.iter() if tag(e) in ("Image", "Url", "String")]
    assert len(defined) == len(set(defined)) and defined
    used = {v for e in root.find(".//{*}VersionOverrides/{*}Hosts").iter() for k, v in e.attrib.items() if k == "resid"}
    assert used <= set(defined), used - set(defined)
    assert set(defined) - used - {"Tip"} == set(), "a resource nothing uses"


def test_string_lengths_stay_inside_microsofts_limits():
    root = parse(WEB)
    assert len(root.find("{*}DisplayName").get("DefaultValue")) <= 125
    assert len(root.find("{*}Description").get("DefaultValue")) <= 250
    for e in root.iter(f"{BT}String"):
        assert len(e.get("DefaultValue")) <= (250 if e.get("id") == "Tip" else 125), e.get("id")
    assert len(root.find(f".//{BT}String[@id='Name']").get("DefaultValue")) <= 32, "a group or button label"


def test_the_icons_are_png_files_of_the_size_the_manifest_asks_for():
    root = parse(WEB)
    want = {"IconUrl": 32, "HighResolutionIconUrl": 64}
    want.update({f"Icon{n}": n for n in (16, 32, 80)})
    got = {tag(e): e.get("DefaultValue") for e in root.iter() if tag(e) in ("IconUrl", "HighResolutionIconUrl")}
    got.update({e.get("id"): e.get("DefaultValue") for e in root.iterfind(f".//{BT}Images/{BT}Image")})
    assert set(got) == set(want), got
    for name, size in want.items():
        b = (ROOT / "frontend" / got[name][len(SITE + "app/"):]).read_bytes()
        assert b[1:4] == b"PNG" and struct.unpack(">II", b[16:24]) == (size, size), f"{name} is not a {size} px PNG"
