# Mono365 UI guidelines

Short rules for dialogs and views. Apply before shipping UI that operators use for
production actions.

## Layout and sizing

- Every dialog must render correctly at its **default** size without clipped or
  overlapping controls.
- Define sensible **minimum** dimensions; remain resizable when content can grow.
- Prefer natural `sizeHint` / `minimumSizeHint` and spacing over fixed heights on
  group boxes.
- Test **default**, **minimum**, and **expanded** window sizes on macOS (native font
  metrics differ from Linux CI).

## Mode-specific content

- Hide panels that do not apply to the current mode. Do not merely disable large
  sections that still consume vertical space.
- Use `QStackedWidget` or equivalent when modes are mutually exclusive.

## Controls

- Avoid horizontally expanding small inputs (`QSpinBox`, short numeric fields). Use
  `QSizePolicy.Fixed` and a modest maximum width.
- Helper text: muted style, `wordWrap` enabled, placed directly under the related
  control.

## Tabs

- Tabbed admin views must use the Mono365 dark `QTabWidget` / `QTabBar` theme from
  `mono365/ui/theme.py` and must not fall back to native light/white tabs on macOS.

## Action Center scope preview

- Keep Action Center metadata compact: tenant, operator, targets, and operation ID only.
- Action-specific previews (password reset, TAP, offboarding, and similar) belong in a
  bounded, read-only **Scope preview** area (`QGroupBox` + read-only `QPlainTextEdit`),
  not in the metadata label.
- Size the scope preview with sensible min/max height and vertical scrolling so long
  summaries (for example v0.8 offboarding) do not clip on macOS.
- Hide the execution results table until an execution exists; do not reserve space for an
  empty results grid during preview.

## Scroll areas

- Use a `QScrollArea` when form content can exceed typical laptop height.
- Set `widgetResizable(True)`; keep primary action buttons outside the scroll area.
- Match the dark theme on the viewport (`PageScrollContent`, `SettingsScrollArea`).

## Quality gate

Before live mutation testing on a changed dialog:

1. Visual smoke test on macOS at default size.
2. Confirm no overlap/clipping with Strong, Passphrase, and Manual password-reset modes.
3. Temporary Access Pass uses its own options dialog before Action Center preview; confirm that layout at default size.
4. Offboarding uses `OffboardingOptionsDialog` after live discovery; confirm default/minimum size, group/license tables, and Action Center Step results on macOS.
5. For one-time credential result dialogs, visually verify Copy / Copy all layout on macOS before release.
6. Confirm scrollbars appear only when needed.

Credential actions (password reset and TAP) always use an options dialog first, then
Action Center preview, typed confirmation, and execution.
