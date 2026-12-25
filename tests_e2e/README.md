# Web dashboard browser tests

Run `make web-test` for the Vitest component/view tests and `make web-e2e`
for this suite. The latter builds the production app, type-checks the suite
and drives a fresh real dashboard server in the installed Chrome. No live
Incus or agent is needed. Dependencies belong to the `e2e` uv group.

A test belongs here only when it needs a real browser or server: layout
geometry, computed CSS, scrolling, the real WebSocket and HTTP contract, the
service worker, media. Rendering, component state, keyboard handling and a
server message turned into DOM belong in Vitest. There,
`frontend/src/test-harness.ts` mounts the whole app over a fake socket and a
fetch router, `test-builders.ts` builds protocol messages, and `test-data/`
holds server output recorded by `tests/web_samples.py` (the transcript corpus,
rendered answer scenarios, builder samples). `tests/test_web_samples.py` fails
while that recording is stale; `uv run python -m tests.web_samples` renews it.

## Tiers

`make web-e2e` is the everyday tier: every test except the whole
`test_gallery_snapshots.py` module (marker `snapshots`): the gallery
screenshot comparisons and the checks of their capture helpers, which also
capture the full gallery and matter only when that capture code changes.
`make web-e2e-full` runs every test, and is what CI runs.

When to run what:

Use the [browser inputs in CLAUDE.md](../CLAUDE.md#testing) to decide when
browser checks are needed; the web CI paths are a minimum, not a complete
list of dependencies.

- A single change to browser inputs: `make web-test` and
  `make web-e2e-related`. It prints the base
  it compares against: the merge-base with the upstream, or with the first
  available ref among local `dev`, local `main` and `origin/HEAD`. Set `BASE=ref`
  to compare directly with a ref, or if no default can be resolved. Tracked
  changes and nonignored untracked paths are included. Shared changes run the
  entire everyday tier regardless of `E2E_FILES` or `E2E_MARK`, except TypeScript
  unit tests (`*.test.ts`, `*.spec.ts`) do not trigger the full tier. Otherwise
  matching is best effort by test name or component text, plus the explicit
  backend mapping in `scripts/e2e_related.py` (`BACKEND_TESTS`); no matches
  runs nothing. Add missed cases with `make web-e2e E2E_FILES="..."`
  and `E2E_ARGS='-k ...'`, or run `make web-e2e` if you cannot narrow the
  scope confidently. Snapshot checks remain separate.
- A visual change (styles, design tokens, primitives, `GalleryView.vue`) or a
  change to the capture or comparison code (`test_gallery_snapshots.py`,
  `image_snapshots.py`): also the snapshot cases for the touched area,
  `make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py E2E_ARGS='-k ...'`.
- A batch of merged work with changed browser inputs: `make web-test` and the
  whole everyday tier (`make web-e2e`), plus the affected snapshots if applicable.
- A [release with changed browser inputs](../docs/releasing.md#cutting-a-release):
  `make web-e2e-full`.

The snapshot tier is about two thirds of the suite's cost: one gallery case
takes about 90 s even on an idle worker, most of it in Chrome's
`captureBeyondViewport` screenshots of the 24-panel `/ui` page (about 2 s per
group). A cheaper capture path (a viewport screenshot when a group fits, or
hiding the other panels) changes text rasterization in some references, so
it would mean regenerating them; the capture path stays as described below.

Both tiers pass `--dist worksteal`, so with `E2E_ARGS='-n 4'` an idle worker
takes tests still queued on a busy one. Under the default `--dist load`, the
last long gallery cases once queued on one worker, which then ran for 55
minutes after the others had finished.

## Load

`python -m tests.load_env --kind e2e` shows the timing scale and worker limit
(`pytest` and `vitest` are the other kinds). The scale uses CPU pressure and
widens deadlines, not polling intervals or assertion tolerances. Override it
with `JAILBEE_TEST_TIME_SCALE=1` through `8`. Override the automatic worker
count with `JAILBEE_TEST_WORKERS=N`; `E2E_ARGS='-n 2'` still takes precedence
for e2e. Automatic pools use the smaller of the CPU quota/affinity and
memory headroom after reclaimable file cache is excluded. Without a usable
cgroup memory limit, the resolver uses Linux `MemAvailable` or macOS physical
memory. Fractional CPU quotas round down, with a minimum of one worker. CPU
pressure changes deadlines, not worker counts. Plain pytest stays serial and
plain `npm test` does not auto-scale. `make web-test` passes the resolved
worker count to Vitest as `--maxWorkers` and exports the scale consumed by
`frontend/vite.config.ts`; in CI the worker default is left to Vitest unless
overridden with `JAILBEE_TEST_WORKERS`.

```bash
make test-loaded                         # default: Python suite
make test-loaded LOADED_SUITE=web-test   # browser unit tests
make test-loaded LOADED_CPUS=4 LOADED_SUITE='make web-e2e E2E_ARGS="-n 2"'
make web-e2e-gallery                     # all gallery images, in serial batches
make web-e2e-gallery GALLERY_GROUPS=buttons,overlays
```

`make test-loaded` runs the suite without terminal input. Run the full
gallery target in the background: it can exceed a 600-second
foreground tool call. It prints a timestamped log path under `E2E_OUTPUT`.
Pass `UPDATE=1` only to regenerate intentional changes; review the PNG diff.
Do not add retries or relax assertions, pixel tolerances, or geometry checks
for load failures. Wait for the observable condition instead.

## Gallery screenshot references

`test_gallery_snapshots.py` compares every group of the labelled gallery
panels (surfaces, type scale, icons, buttons, switches, status chips, list
rows, …) for all three themes (light, dark,
e-ink) and both display profiles (normal, e-ink) at the 1280px desktop width,
and also at the 390px phone width: one committed PNG
per group, named
`<width>-<palette>-<theme>-<profile>-<group>.png`, under
`tests_e2e/snapshots/`. Capturing per group keeps one recoloured chip or icon
a large share of its image. The phone has touch/coarse-pointer emulation;
the desktop has a fine pointer. Only the gallery is compared, not variable
live dashboard data or the surrounding app chrome.

Capture settings are fixed: device scale factor 1, CSS-pixel screenshots,
844px baseline viewport height, en-US locale, light OS colour preference, reduced
motion, disabled screenshot animations and hidden carets. Before capturing each
group, the harness explicitly grows the viewport if necessary, scrolls that
group to the top, moves the pointer away and waits two frames. This avoids
Playwright's implicit mobile viewport resize shifting a tall group's clip into
the next group. Overlay checks restore the 844px baseline. The test waits for
the bundled Inter font. Token labels use DejaVu Sans Mono explicitly because
the app's platform monospace stack otherwise differs across Linux installs;
install `fonts-dejavu-core` locally if missing (the web workflow installs it).
Each group is temporarily translated to an integer
pixel origin and its capture dimensions are rounded outward, then its original
transform is restored. Fractional document offsets therefore cannot shift the
captured content; a six-case regression checks this across themes and widths.
No application stylesheet, screenshot tolerance or CSP is changed.
Portalled overlays are cropped from a viewport screenshot, not a document-space
CDP clip: at large scroll offsets that clip can capture the underlying gallery.
During a portal capture, the underlying gallery has zero opacity (restored in
`finally`), so its changing text cannot leak through rounded corners. Opacity
preserves focus on gallery triggers, including the metric popover; visibility
would blur them and dismiss that popover. A phone/desktop regression changes
the gallery background and requires identical portal pixels and restored opacity.
Switching capture paths can change Chrome's text rasterization (LCD subpixel
versus grayscale) on composited sticky headers and focused controls. Review
those localized pixel differences before regenerating affected references;
unchanged geometry is not by itself evidence that a snapshot update is safe.

Pillow compares each pixel with the colour range its 3×3 neighbourhood spans
in the other image, both ways round, in R, G, B and the colour differences
R−G, G−B and B−R. An unrelated change elsewhere on the page can move a group
by a fraction of a pixel and re-shade its curved edges; such a pixel is a
blend of colours beside it and stays in range. A recoloured chip or icon, or
a thin stroke that appears or vanishes, does not. Two budgets apply to how far
pixels fall outside that range: at most 20 pixels per group image by more than
24/255, and a mean of at most 0.25/255. Dimensions must match exactly. The
first budget is an absolute count, not a fraction, so a single recoloured 16px
icon (about 36 pixels) or chip (about a thousand) fails however large its
group. The mean cap catches broad, low-amplitude colour drift (a uniform shift
is out of range on every flat area).
Do not loosen these limits merely to accept an intended visual change.

For an intentional design change:

```bash
make web-e2e-snapshots
# Review the changed PNGs, then verify without updating:
make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py
```

The regeneration target builds the app and runs only the eighteen capture
cases with `--update-gallery-snapshots`. It rewrites only the references that
no longer match (unchanged groups keep their bytes, so a design change churns
only what it touched) and writes them losslessly at Pillow's maximum,
deterministic PNG compression. Lossy quantisation (pngquant) is not used: its
error would exceed the mean cap. It never touches application source; build/dependency output stays gitignored and
Playwright's output uses a temporary directory, leaving existing failure
evidence untouched. It does not update references during ordinary
`make web-e2e-full` runs. Review the images and commit them with the design change.
When adding primitives, put their variants/states into a `.group` (with a
`.group-title`) of the gallery's labelled panels; a new group is captured
automatically after regeneration. A reference left by a removed or renamed
group fails the comparison; regeneration deletes it.

A mismatch writes `actual.png` and a four-times-amplified `diff.png` under
`<group>/` in that test's directory in `_build/e2e-results/` (or `E2E_OUTPUT`). The assertion
prints both paths and error measurements. A missing reference fails too,
retaining the actual image rather than silently accepting it. The web CI
workflow runs the same comparison and uploads the evidence directory on
failure. CI never regenerates references.
The `snapshots` cases ignore `--tracing` (`trace_policy.py`): a trace snapshots
the whole gallery on every action, roughly tripling a capture, and under
`-n 4` the cases passed their timeout and pytest-timeout ended the workers
("node down: Not properly terminated").
