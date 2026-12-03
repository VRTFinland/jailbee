# Web dashboard design system: Material 3 tokens, headless behaviour, bundled assets

Refines [ADR 0004](0004-web-dashboard-stack.md). The web dashboard's look is one design system written as code: design tokens with Material 3 role names (`--md-*` in `frontend/src/styles/tokens.css`), a small set of UI primitives built only from those tokens, and the `/ui` gallery that shows both under every theme and display profile. See [#167](https://github.com/VRTFinland/jailbee/issues/167).

- **Material 3, primarily tonal elevation.** The design language is Material 3 with tonal surfaces and no ripple. After user testing (2026-11-26), menu-family surfaces (Menu, Select and quick preferences) use shared level-2 shadow elevation and extra-small corners to separate them from the page; desktop Settings drawers also use this elevation, with medium inner corners and an outline-variant open-edge border ([#182](https://github.com/VRTFinland/jailbee/issues/182)); other surfaces stay shadow-free. Light and dark are the tonal palettes of one seed (amended 2026-11-30: the seed is the JailBee amber, the only palette; the original blue seed and the palette pickers were removed in [#204](https://github.com/VRTFinland/jailbee/issues/204)). Hover and pressed states are Material 3 state layers. State transitions last at most 150 ms; drawer entry and its scrim fade use 280 ms emphasized motion. E-ink and reduced motion override these as described below.
- **Token names never hide their value.** Spacing tokens are named by their px size at the default root (`--md-space-16` is 1rem), not by an index.
- **A headless behaviour library is allowed; a styled component library is still not.** Dialogs, menus and selects may take focus trapping, keyboard navigation, ARIA and dismissal from a headless library (Reka UI). It is used only inside the UI primitives, never by views, and it brings no visual styling. ADR 0004's rejection of styled libraries such as Vuetify or PrimeVue stands.
- **The font and icons are bundled.** Inter (variable, latin subset) and the Material Symbols icons the dashboard uses are built into the app. No third-party font host, icon font or CDN: the dashboard renders the same on every device and makes no request to another host.
- **E-ink overrides the design language, split between theme and display profile.** The e-ink theme supplies black-on-white colours and hairlines; the e-ink display profile supplies page turns and suppresses animation, shadows and dimming. E-ink mode switches both together and restores the previous theme when turned off. Under `prefers-reduced-motion`, nothing moves either.
- **A theme or profile difference is a token, or a rule scoped without `:root`.** Custom properties inherit from the nearest `[data-theme]` or `[data-profile]`, so a gallery panel shows its own theme and profile whatever the page's; a rule that cannot be a token is written `[data-profile="eink"] .x`, never `:root[data-profile="eink"] .x`.

## Shared context menus (2026-12-03)

The shared dashboard core owns the complete session/container/repository/global
context tree, section headings, view-only entries and case-sensitive hotkeys
([#213](https://github.com/VRTFinland/jailbee/issues/213)). The terminal and web
frontends render that tree; browser code does not build ancestor menus or choose
item placement. Existing eligibility builders retain policy decisions, including
disabled rows and reasons; dispatch rechecks authorization before execution.
The web decorates nodes with icons and danger marks, and supplies live session
rows and browser-local availability (for example a configured screen lock).
Submenus drill in place with a Back row at all widths, with the same keys in
normal and e-ink profiles. Quick settings remain a separate block above the
context tree. Amended by [#218](https://github.com/VRTFinland/jailbee/issues/218):
container actions share a quick-access group and Agent, Git & PR, Network and
Lifecycle submenus. Every caller explicitly chooses whether ancestor submenus
are useful on its surface. Compact container cards retain live inner links and
a nested full context menu, reusing the card primitive rather than introducing
a second card design. Breadcrumb popovers list siblings, highlight the current
destination and show that level's own menu without ancestors.

## Considered options

- **Keep ADR 0004's own tokens and let each view style its controls.** Rejected. Without shared primitives every view invented its own buttons, rows and dialogs, and the #164 reader chrome drifted from its mockups because the look never reached the implementer.
- **A styled Material library (Vuetify).** Rejected for the reasons in ADR 0004: its shadows, ripples and animations fight the e-ink profile.
- **A refined version of the previous look, or one close to the terminal dashboard.** Compared on identical mockups and not chosen.
- **Fonts and icons from Google Fonts.** Rejected. A third-party host leaks dashboard use and fails offline.

## Consequences

- Old token names stay as aliases of the `--md-*` tokens until every view is migrated; then they are removed.
- The tokens are to be the only easy way: Stylelint is to reject raw colours, font sizes, radii, z-indexes and spacing outside the token file.
- The gallery is the visual reference; its screenshots are to be compared in the e2e suite.
- The built app grows by the font file (about 50 kB) and, once added, the icon components.
- The token file, the gallery and Inter landed first; the primitives, icons, headless library, lint and screenshot comparison follow in the later #167 tickets.
