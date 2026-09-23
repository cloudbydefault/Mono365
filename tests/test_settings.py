from pathlib import Path

from mono365.core.settings import AppSettings, SettingsStore


def test_missing_settings_returns_safe_defaults(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "config" / "settings.json").load()

    assert settings == AppSettings(
        report_source=None,
        confirm_destructive_actions=True,
    )


def test_settings_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "config" / "settings.json")
    expected = AppSettings(
        report_source="/external/reports",
        confirm_destructive_actions=False,
    )

    store.save(expected)

    assert store.load() == expected
    assert not store.path.with_suffix(".json.tmp").exists()


def test_unknown_settings_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        '{"report_source": "/reports", "future_option": true}',
        encoding="utf-8",
    )

    settings = SettingsStore(path).load()

    assert settings.report_source == "/reports"
    assert settings.confirm_destructive_actions is True
