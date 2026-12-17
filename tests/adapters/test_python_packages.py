"""Required libraries: read from the project file, else from the metadata of the installed package."""

from importlib import metadata

from varstar.adapters.python_packages import installed_packages, required_packages


def project(tmp_path, name="varstar"):
    path = tmp_path / "pyproject.toml"
    path.write_text(f'[project]\nname = "{name}"\ndependencies = ["numpy>=1", "not-there-at-all"]\n')
    return path


def test_library_added_to_the_project_after_the_installation(tmp_path):
    packages = installed_packages(project(tmp_path))
    assert packages["numpy"] and packages["not-there-at-all"] is None


def test_metadata_when_there_is_no_project_file(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata, "requires", lambda name: ["scipy", 'pytest; extra == "dev"'])
    assert required_packages(tmp_path / "absent.toml") == ["scipy"]
    assert required_packages(project(tmp_path, "another")) == ["scipy"]


def test_nothing_known_when_varstar_is_not_installed(tmp_path, monkeypatch):
    def absent(name):
        raise metadata.PackageNotFoundError(name)
    monkeypatch.setattr(metadata, "requires", absent)
    assert installed_packages(tmp_path / "absent.toml") == {}
