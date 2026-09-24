from pathlib import Path

from mono365.core.settings import AppSettings, ReportSourceMode, SettingsStore


def test_missing_settings_returns_safe_defaults(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "config" / "settings.json").load()

    assert settings == AppSettings(
        report_source_mode=ReportSourceMode.LOCAL,
        external_report_source=None,
        confirm_destructive_actions=True,
    )


def test_settings_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "config" / "settings.json")
    expected = AppSettings(
        report_source_mode=ReportSourceMode.EXTERNAL,
        external_report_source="/external/reports",
        confirm_destructive_actions=False,
    )

    store.save(expected)

    assert store.load() == expected
    assert not store.path.with_suffix(".json.tmp").exists()


def test_local_mode_and_remembered_external_path_round_trip(
    tmp_path: Path,
) -> None:
    store = SettingsStore(tmp_path / "config" / "settings.json")
    expected = AppSettings(
        report_source_mode=ReportSourceMode.LOCAL,
        external_report_source="/remembered/shared/reports",
    )

    store.save(expected)

    assert store.load() == expected


def test_v01_report_source_is_migrated_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        '{"report_source": "/reports", "future_option": true}',
        encoding="utf-8",
    )

    settings = SettingsStore(path).load()

    assert settings.report_source_mode is ReportSourceMode.EXTERNAL
    assert settings.external_report_source == "/reports"
    assert settings.confirm_destructive_actions is True


def test_unknown_settings_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"future_option": true}', encoding="utf-8")

    assert SettingsStore(path).load() == AppSettings()


def test_graph_configuration_round_trip_without_tokens(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    settings = AppSettings(
        graph_tenant_id="11111111-1111-4111-8111-111111111111",
        graph_client_id="22222222-2222-4222-8222-222222222222",
    )

    store.save(settings)
    raw = store.path.read_text(encoding="utf-8")

    assert store.load() == settings
    assert "access_token" not in raw
    assert "refresh_token" not in raw
    assert "client_secret" not in raw
