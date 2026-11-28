import pytest

from gentoo_chan import gentoo


@pytest.fixture
def tree(tmp_path, monkeypatch):
    repos, vdb = tmp_path / "repos", tmp_path / "pkg"
    pkg = repos / "gentoo" / "sci-misc" / "frob"
    pkg.mkdir(parents=True)
    for v in ("1.2.0", "1.10.0", "9999"):
        (pkg / f"frob-{v}.ebuild").write_text("")
    (pkg / "metadata.xml").write_text(
        '<pkgmetadata><use><flag name="vulkan">Use <pkg>media-libs/vulkan-loader</pkg> backend</flag></use></pkgmetadata>')
    cache = repos / "gentoo" / "metadata" / "md5-cache" / "sci-misc"
    cache.mkdir(parents=True)
    (cache / "frob-1.2.0").write_text("DESCRIPTION=Frobnicates things\nKEYWORDS=amd64 ~arm64\nIUSE=+vulkan cuda cpu_flags_x86_avx2\n")
    (cache / "frob-1.10.0").write_text("DESCRIPTION=Frobnicates things\nKEYWORDS=~amd64\nIUSE=+vulkan cuda\n")
    (cache / "frob-9999").write_text("DESCRIPTION=Frobnicates things\nIUSE=+vulkan cuda\n")
    ov = repos / "overlay" / "sci-misc" / "frob"  # overlay without md5-cache
    ov.mkdir(parents=True)
    (ov / "frob-2.0.ebuild").write_text('DESCRIPTION="Overlay frob"\nKEYWORDS="~amd64"\nIUSE="rocm ${CPU_FLAGS[*]}"\n')
    (repos / "gentoo" / "profiles").mkdir()
    (repos / "gentoo" / "profiles" / "use.desc").write_text("cuda - Enable NVIDIA CUDA support\nrocm - Enable ROCm\n")
    inst = vdb / "sci-misc" / "frob-1.2.0"
    inst.mkdir(parents=True)
    (inst / "USE").write_text("abi_x86_64 amd64 vulkan cpu_flags_x86_avx2\n")
    monkeypatch.setattr(gentoo, "REPOS", repos)
    monkeypatch.setattr(gentoo, "VDB", vdb)
    gentoo._global_flags.cache_clear()
    yield
    gentoo._global_flags.cache_clear()


def test_describe(tree):
    out = gentoo.describe("frob")
    assert "== sci-misc/frob" in out and "Frobnicates things" in out
    assert "repo gentoo: 1.2.0 [stabil], 1.10.0 [~amd64 (testing)], 9999 [live (git)]" in out
    assert "repo overlay: 2.0 [~amd64 (testing)]" in out
    assert "installiert: 1.2.0, aktive USE: vulkan" in out
    assert "vulkan – Use media-libs/vulkan-loader backend" in out
    assert "cuda – Enable NVIDIA CUDA support" in out and "rocm – Enable ROCm" in out
    assert "cpu_flags" not in out


@pytest.mark.parametrize("q", ["sci-misc/frob", "=sci-misc/frob-1.2.0", "frob:0", "fro"])
def test_query_forms(tree, q):
    assert "== sci-misc/frob" in gentoo.describe(q)


def test_not_found(tree):
    assert "Kein Paket" in gentoo.describe("nichtda")
