"""Offline package lookup in the local Portage tree (repos, md5-cache, installed db)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

REPOS = Path("/var/db/repos")
VDB = Path("/var/db/pkg")
MAX_PACKAGES = 4
MAX_FLAGS = 40
_VER = re.compile(r"-(\d[\w.+]*?)(-r\d+)?$")


def _split_pf(pf: str) -> tuple[str, str]:
    """'llama-cpp-0.8.0-r1' -> ('llama-cpp', '0.8.0-r1')"""
    m = _VER.search(pf)
    if not m:
        return pf, ""
    return pf[:m.start()], pf[m.start() + 1:]


def _ver_key(v: str) -> list:
    if v.startswith("9999"):
        return [10 ** 9]
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-_]", v.replace("-r", ".r"))
            if x and not x.startswith("r")]


def _md5(repo: Path, cat: str, pf: str) -> dict[str, str]:
    p = repo / "metadata" / "md5-cache" / cat / pf
    if p.is_file():
        return dict(line.split("=", 1) for line in p.read_text(errors="replace").splitlines() if "=" in line)
    return {}


def _from_ebuild(ebuild: Path) -> dict[str, str]:
    text = ebuild.read_text(errors="replace")
    out = {}
    for key in ("DESCRIPTION", "KEYWORDS", "IUSE", "SLOT"):
        m = re.search(rf'^{key}="([^"]*)"', text, re.M | re.S)
        if m:
            out[key] = " ".join(t for t in m.group(1).split() if "$" not in t)
    return out


def _flag_descs(pkg_dir: Path) -> dict[str, str]:
    p = pkg_dir / "metadata.xml"
    if not p.is_file():
        return {}
    try:
        root = ET.parse(p).getroot()
    except ET.ParseError:
        return {}
    return {f.get("name"): " ".join("".join(f.itertext()).split()) for f in root.iter("flag")}


@lru_cache(maxsize=1)
def _global_flags() -> dict[str, str]:
    p = REPOS / "gentoo" / "profiles" / "use.desc"
    out = {}
    if p.is_file():
        for line in p.read_text(errors="replace").splitlines():
            if line and not line.startswith("#") and " - " in line:
                k, v = line.split(" - ", 1)
                out[k.strip()] = v.strip()
    return out


def _installed(cat: str, name: str) -> list[tuple[str, set[str]]]:
    d = VDB / cat
    out = []
    if d.is_dir():
        for e in d.iterdir():
            n, v = _split_pf(e.name)
            if n == name:
                use = set((e / "USE").read_text().split()) if (e / "USE").is_file() else set()
                out.append((v, use))
    return out


def find_packages(query: str) -> list[tuple[str, str, list[Path]]]:
    """Returns [(cat, name, [package dirs in repos])]. Accepts 'cat/name' or 'name' or a name part."""
    query = query.strip().lstrip("=<>~").split(":")[0]
    query = _split_pf(query)[0] if re.search(r"-\d", query) else query
    cat_q, _, name_q = query.rpartition("/")
    found: dict[tuple[str, str], list[Path]] = {}
    if not REPOS.is_dir():
        return []
    for repo in sorted(REPOS.iterdir()):
        cats = [repo / cat_q] if cat_q else [c for c in repo.iterdir() if c.is_dir() and "-" in c.name]
        for c in cats:
            p = c / name_q
            if p.is_dir() and any(p.glob("*.ebuild")):
                found.setdefault((c.name, name_q), []).append(p)
    if not found and not cat_q:  # fall back to substring match
        for repo in sorted(REPOS.iterdir()):
            for p in repo.glob(f"*-*/*{name_q}*"):
                if p.is_dir() and any(p.glob("*.ebuild")):
                    found.setdefault((p.parent.name, p.name), []).append(p)
    return [(c, n, dirs) for (c, n), dirs in sorted(found.items())]


def describe(query: str, arch: str = "amd64") -> str:
    pkgs = find_packages(query)
    if not pkgs:
        return f"Kein Paket gefunden für {query!r}."
    out = []
    if len(pkgs) > MAX_PACKAGES:
        out.append(f"{len(pkgs)} Treffer, zeige {MAX_PACKAGES}: " + ", ".join(f"{c}/{n}" for c, n, _ in pkgs[:12]))
    for cat, name, dirs in pkgs[:MAX_PACKAGES]:
        lines = [f"== {cat}/{name}"]
        desc = ""
        iuse: list[str] = []
        flag_text: dict[str, str] = {}
        for d in dirs:
            repo = d.parent.parent
            versions = []
            for eb in d.glob("*.ebuild"):
                pf = eb.stem
                meta = _md5(repo, cat, pf) or _from_ebuild(eb)
                desc = desc or meta.get("DESCRIPTION", "")
                kws = meta.get("KEYWORDS", "").split()
                kw = next((k for k in kws if k.lstrip("~-") == arch), "")
                state = {"": "keyword fehlt", arch: "stabil", f"~{arch}": f"~{arch} (testing)",
                         f"-{arch}": "nicht für " + arch}.get(kw, kw)
                if _split_pf(pf)[1].startswith("9999"):
                    state = "live (git)"
                versions.append((_split_pf(pf)[1], state))
                for f in meta.get("IUSE", "").split():
                    f = f.lstrip("+-")
                    if f not in iuse:
                        iuse.append(f)
            flag_text.update(_flag_descs(d))
            versions.sort(key=lambda v: _ver_key(v[0]))
            lines.append(f"  repo {repo.name}: " + ", ".join(f"{v} [{s}]" for v, s in versions))
        if desc:
            lines.insert(1, f"  {desc}")
        noisy = re.compile(r"(cpu_flags_|amdgpu_targets_|cuda_targets_|python_|llvm_slot_|abi_)")
        inst = _installed(cat, name)
        for v, use in inst:
            active = [f for f in iuse if f in use and not noisy.match(f)]
            lines.append(f"  installiert: {v}" + (f", aktive USE: {' '.join(active)}" if iuse else ""))
        if not inst:
            lines.append("  nicht installiert")
        # skip expanded CPU/GPU target flags, they are long and rarely interesting
        shown = [f for f in iuse if not noisy.match(f)]
        if shown:
            lines.append("  USE-Flags:")
            glob = _global_flags()
            for f in shown[:MAX_FLAGS]:
                text = flag_text.get(f) or glob.get(f, "")
                lines.append(f"    {f}" + (f" – {text[:110]}" if text else ""))
            if len(shown) > MAX_FLAGS:
                lines.append(f"    … {len(shown) - MAX_FLAGS} weitere")
        out.append("\n".join(lines))
    return "\n\n".join(out)
