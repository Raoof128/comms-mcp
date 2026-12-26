"""Keep host-local session notes out of source releases, even outside a Git checkout."""

import shutil
import tarfile
from pathlib import Path, PurePosixPath

from hatchling.build import build_sdist

ROOT = Path(__file__).resolve().parents[2]


def test_source_distribution_excludes_local_session_notes(tmp_path, monkeypatch):
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    package = tmp_path / "src/comms"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    notes = tmp_path / ".remember"
    (notes / "tmp").mkdir(parents=True)
    (notes / "today.md").write_text("private note", encoding="utf-8")
    (notes / "tmp/cache").touch()
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "dist"
    output.mkdir()
    with tarfile.open(output / build_sdist(str(output))) as archive:
        members = [PurePosixPath(name) for name in archive.getnames()]
    assert any(path.match("*/src/comms/__init__.py") for path in members)
    assert not any(".remember" in path.parts for path in members)
