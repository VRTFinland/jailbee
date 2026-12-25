# Material Symbols

Copyright Google LLC. Licensed under the Apache License, Version 2.0; the full
licence is in `LICENSE` alongside this notice. The gallery links to both files,
which are shipped in the production build.

Source: https://github.com/google/material-design-icons
Revision: `10ecc14790612ca8fd164e3f4ffe9c16fc50d5b7`

The table below lists every bundled icon. Apart from those marked in-house,
the vectors are Material Symbols **Outlined**, optical size 24, weight
400, unfilled, from `symbols/web/<symbol>/materialsymbolsoutlined/<symbol>_24px.svg`.
The pin uses the filled `push_pin` variant from the same source. Only the SVG
wrapper was replaced; the path geometry is unchanged. No icon font,
external sprite or runtime request to Google is used.

The in-house glyphs are JailBee's own, not Material Symbols.

| Dashboard name | Material Symbol |
| --- | --- |
| home | home |
| visibility | visibility |
| pin | push_pin (filled) |
| density-small | density_small |
| collapse-content | collapse_content |
| expand-content | expand_content |
| edit-square | edit_square |
| active | bolt |
| all | view_list |
| cards | grid_view |
| chat | chat_bubble |
| question | question_mark |
| menu | more_vert |
| back | chevron_left |
| forward | chevron_right |
| close | close |
| delete | delete |
| expand | expand_more |
| collapse | expand_less |
| page-up | arrow_upward |
| page-down | arrow_downward |
| jump | low_priority |
| start | vertical_align_top |
| end | vertical_align_bottom |
| settings | settings |
| cpu | memory_alt |
| memory | memory |
| add | add |
| remove | remove |
| waiting | front_hand |
| working | pending |
| idle | pause_circle |
| error | error |
| running | play_circle |
| stopped | stop_circle |
| booting | power_settings_new |
| autostart | rocket_launch |
| job | terminal |
| success | check_circle |
| failure | cancel |
| outbox | outbox |
| delete-sweep | delete_sweep |
| open-in-new | open_in_new |
| upload | upload |
| link | link |
| link-off | link_off |
| sync | sync |
| merge | merge |
| download | download |
| alt-route | alt_route |
| difference | difference |
| fork | fork_right |
| commit | commit |
| edit | edit |
| key | key |
| smart-toy | smart_toy |
| shield | shield |
| lock-open | lock_open |
| restart | restart_alt |
| history | history |
| article | article |
| content-copy | content_copy |
| save | save |
| photo-camera | photo_camera |
| dns | dns |
| hard-drive | hard_drive |
| eject | eject |
| hub | hub |
| more-horiz | more_horiz |
| build | build |
| stethoscope | stethoscope |
| data-usage | data_usage |
| layers | layers |
| group | group |
| notifications | notifications |
| help | help |
| logout | logout |
| keyboard | keyboard |
| deployed-code | deployed_code |
| folder-open | folder_open |
| call-split | call_split |
| filter | filter_list |
| refresh | refresh |
| folder | folder |
| code | code |
| child | subdirectory_arrow_right |
| mail | mail |
| warning | warning |
| swap-horiz | swap_horiz |
| speed | speed |
| pane-right | dock_to_left |
| pane-bottom | dock_to_bottom |
| check | check |
| lock | lock |
| globe | public |
| campaign | none (in-house) |
| theme-toggle | none (in-house) |

## Component API

Import `Icon` from `components/ui/Icon.vue`. `name` is a typed dashboard name
from the table above. `size` is `small`, `medium` (default) or `large`, using
`--md-icon-small`, `--md-icon-medium` and `--md-icon-large` (1, 1.5 and 2rem).
The vectors are filled with `currentColor`, the surrounding text colour, in
every theme and display profile: colour belongs to the theme (ADR 0007), and
the e-ink theme's text tokens are already black.

Supply `label="Settings"` for a standalone meaningful image. Omit `label` for a
decorative icon, including one inside a button that already has an accessible
name. Icons never take keyboard focus. Agent states should still have visible
text labels; the icon is not a substitute for the state name.
