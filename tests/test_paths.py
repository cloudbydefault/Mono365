from pathlib import Path

import pytest

from mono365.core.paths import AppPaths, application_data_root


def test_macos_application_data_path() -> None:
    result = application_data_root(platform="darwin", home=Path("/Users/tester"))

    assert result == Path("/Users/tester/Library/Application Support/Mono365")


def test_windows_application_data_path() -> None:
    result = application_data_root(
        platform="win32",
        home=Path("C:/Users/tester"),
        environ={"LOCALAPPDATA": "C:/Users/tester/AppData/Local"},
    )

    assert result == Path("C:/Users/tester/AppData/Local/Mono365")


def test_windows_path_requires_local_app_data() -> None:
    with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
        application_data_root(
            platform="win32",
            home=Path("C:/Users/tester"),
            environ={},
        )


def test_ensure_directories_creates_expected_layout(tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "Mono365")

    paths.ensure_directories()

    assert {path.name for path in paths.root.iterdir()} == {
        "cache",
        "config",
        "logs",
        "reports",
    }
    assert paths.deployment_file == tmp_path / "Mono365" / "deployment.json"
