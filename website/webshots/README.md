# Seeded web dashboard clips

`make webshots` runs the real web dashboard against a fictional world loaded
from the same YAML fixtures as [`../shots/README.md`](../shots/README.md). It
uses an isolated database, session and browser; it does not connect to Incus or
real agent sessions.

```bash
make webshots                                                        # all web fixtures
uv run --group e2e python -m website.webshots website/shots/fixtures/web-desktop-story.yaml
uv run --group e2e python -m website.webshots --serve website/shots/fixtures/web-phone-story.yaml
```

The default command selects YAML files under `website/shots/fixtures/` that
contain a top-level `web:` section; the terminal shots command ignores that
section and continues to run only its own fixtures. A file may contain both
terminal and web data. Web fixture parsing is strict: unknown keys and invalid
step shapes fail rather than being ignored.

## Fixture reference

A web fixture builds on the shared world keys (`now`, `repos`, `outbox`,
`accounts`, and the other keys documented by the terminal shots harness) and
adds a `web:` mapping. All keys below are optional except `steps`.

```yaml
now: '2026-11-22T12:00:00Z'
repos:
  - prefix: harbor
    containers:
      - name: studio
        state: Running
        cpu_percent: 24
        memory_usage: 536870912
web:
  viewport: {width: 1920, height: 1080}
  scale: 2
  touch: false
  theme: dark
  ambient:
    enabled: true
    interval: 2
    seed: 17
    cpu_band: 5
    memory_band: 104857600
  history:
    harbor-studio: {seconds_ago: 600, width: 120, cpu_increase: 35}
  homes:
    - repo: harbor
      container: harbor-studio
      session: 12345678-1234-1234-1234-123456789abc
      state: busy
      messages:
        - {role: assistant, text: 'Working on the example.'}
  steps:
    - goto: /
    - mark: opened
    - wait: 1.5
```

- `viewport` has positive integer `width` and `height`; default `1920×1080`.
- `scale` is a positive device scale factor; default `2`.
- `touch` enables touch emulation; default `false`.
- `theme` is `light`, `dark` or `eink`; default `light`. The CLI `--theme`
  overrides this choice and writes to a theme-suffixed output directory.
- `ambient` configures deterministic activity between steps. `enabled` defaults
  to `true`; `interval` is the positive update period in seconds (default `2`),
  `seed` selects the repeatable sequence (default `0`), `cpu_band` sets the
  maximum CPU jitter (default `5` percentage points), and `memory_band` sets
  the maximum memory jitter in bytes (default `104857600`).
- `history` maps a full container name to a CPU spike shape. Each
  value has `seconds_ago` (age of the peak), positive `width` (half-width in
  seconds), and `cpu_increase` (peak percentage points). The harness backfills
  resource history before the fixture's `now`.
- `homes` seeds agent transcript homes via `transcripts.parse_homes`. Each row
  has `repo`, `container`, a unique UUID `session`, optional `messages`, and
  optional `state` (`idle` or `busy`, default `idle`). Each message has `role`
  (`user` or `assistant`) and nonempty `text`.
- `steps` is an ordered list. Each item contains exactly one step kind.

## Step reference

Targets use exactly one locator form: `{role: button, name: Open}` for an
accessible role and exact accessible name, `{text: Open}` for exact visible
text, or `{css: 'input[type="search"]'}` as a selector fallback.

| Step | Form | Effect |
|---|---|---|
| `goto` | `goto: /` | Navigate to a dashboard route. Use an app-relative path beginning with `/`, not a protocol-relative URL. |
| `click` | `click: {role: button, name: Open}` | Click the matching target. |
| `type` | `type: {target: {css: 'input'}, text: hello, seed: 7}` | Click the target and enter text character by character. `seed` is optional (default `0`) and makes the typing pauses reproducible. |
| `send` | `send: {}` | Submit the agent transcript composer through the fake terminal boundary. |
| `scroll` | `scroll: {target: {text: Details}, duration: 0.8}` | Smoothly scroll the containing page or panel to the target over positive `duration` seconds. |
| `wait` | `wait: 1.5` | Wait for seconds; the fixture clock advances and ambient updates occur when enabled. |
| `set` | `set: {container: studio, patch: {state: Running}}` | Patch a container and publish a snapshot. Add `agent: claude` to patch that agent's status instead, e.g. `{state: busy, waiting_for: question, count: 1}`. Container patch fields include `state`, `network`, `ip`, `memory_limit`, `cpu_percent`, `memory_usage` and `alias`; agent fields include `state`, `waiting_for` and `count`. |
| `append` | `append: {session: <uuid>, messages: [{role: assistant, text: Hello}]}` | Append hand-written user/assistant transcript messages. Agent question text can be written in the same format the dashboard recognizes to open its answer panel. |
| `replay` | `replay: {session: <uuid>, corpus: <name>, speed: 1}` | Replay a named session from the test transcript corpus, pacing messages by `speed` (positive; default `1`). |
| `reply` | `reply: {session: <uuid>, delay: 1, messages: [{role: assistant, text: Done.}], state: idle}` | Wait `delay` seconds (default `0`), append messages, then set the session state (`idle` or `busy`, default `idle`). |
| `mark` | `mark: question` | Name the current clip moment. Names use letters, digits, `_` or `-`; duplicate names are not allowed. |
| `record_start` | `record_start: {}` | Start recording; preceding setup steps are excluded from the clip. |
| `record_stop` | `record_stop: {}` | Stop recording; following steps are excluded from the clip. |
| `shot` | `shot: answer` | Save a PNG still named `answer.png` in this fixture's output directory. |

Recording-only steps may set `cursor: false` as a sibling key to the step,
for example:

```yaml
- click: {text: Save}
  cursor: false
```

The cursor otherwise glides toward interaction targets and shows a ring for
clicks. The cursor overlay is injected only for recordings and hidden for PNG
stills; it does not modify the web app. In runs with a recording span, returned
marks include only that span and use clip-relative time. Without a span, marks
use fixture-relative time.

## Recording, output and episode clips

The default output root is `.local/webshots/`; the fixture
`web-phone-story.yaml` writes under `.local/webshots/web-phone-story/`. Generated
`clip.mp4`, `markers.json`, PNG stills and `cache-key` are local, regenerable
output and must not be committed. The cache key includes fixture contents,
built browser assets, harness Python and JavaScript, the shared fixture loader,
web server Python sources and the output frame rate. A theme
override gets its own theme-suffixed directory instead of replacing the normal
render. The recording uses constant-frame-rate H.264; `--fps` selects the frame
rate (default `30`). Every output frame is a new CDP screenshot at CSS size
multiplied by device scale. There is no wall-clock resampling or duplicated-frame
fallback. Capture and encoding may take longer than playback without slowing the
scripted story.

### Logical frame clock

Recording installs a harness-only clock before navigation. Date, performance,
timers, rAF, cursor movement, typing, scroll and CSS/Web Animations are sampled
on logical frame time. The same clock advances the fixture's server clock and
seeded ambient snapshots. Fetch/WebSocket readiness and transcript delivery are
awaited in real time without advancing the scene. The application styles and CSP
are unchanged. Recording disables the server's wall-time front-page refresh and
chat polling; tagged seeded snapshots and transcript watches are the update
sources. Each frame sets page time first, publishes seeded state, waits for I/O,
then runs due timers and rAF. Subscribe acknowledgements, card settings, container
details, action-menu replies and each replay row's transcript byte offset are readiness barriers.
Animation readiness and native compositor waits have real-time deadlines.

`Math.random`, input event `timeStamp` and `requestIdleCallback` are not virtualized.
Fixtures must not use them to drive visible scene changes. The dashboard's random
request IDs do not affect rendering; fixture jitter, typing and cursor timing use
explicit seeded generators. `Date()` and `new Date()` both use logical time;
throwing timer/rAF callbacks are logged without cancelling the remaining callbacks.
Application-initiated reloads restore logical time before application bootstrap.

Chrome 157 does not expose `HeadlessExperimental.beginFrame`; CDP virtual-time
pause also leaves native rAF/CSS animation running and can stall later compositor
screenshots. The harness consequently owns the page clock explicitly and freezes
animation playback through CDP's Animation domain before sampling animation
currentTime. Native I/O and rasterization stay live.

A marker names the next output frame showing the preceding event. Events between
frame boundaries round forward to that frame (at most one frame of quantization).
Setup and teardown are excluded. An endpoint marker gets a real final frame;
otherwise the recorded interval is half-open, with at least one captured frame.
Use `markers.json` for narration alignment. Each H.264 frame is independently
encoded so later frames cannot perturb a marker frame through inter-frame
prediction. Capture hides the native blinking text caret for that screenshot
only; the synthetic cursor and click ring remain recorded. Before sampling,
real compositor frames settle hover/pseudo-element transitions, while all scene
callbacks and animation positions stay on logical time.

`recording.json` separates `logical_duration` and `playback_duration` from real
`wall_duration` (capture/interaction) and `render_duration` (including encoding).
`capture_count` equals encoded frame count; `capture_rate` and `render_rate` are
measured throughput, not playback fps (`target_fps`). `spool_bytes` measures the
JPEG spool before encoding; the default limit is 512 MiB and exceeding it fails
with cleanup rather than silently dropping frames. H.264 uses `-g 1 -crf 16` for
independent, high-quality marker frames, trading larger clips for reproducibility.
The 30 fps scale-2 production stories use 28.6 MiB (phone) / 46.0 MiB (desktop)
of spool and produce 11.0 MiB / 16.7 MiB clips with those encoder settings.
The desktop spool is about 9% of the limit; longer stories may need an explicitly
larger `FrameRecorder(max_spool_bytes=...)` budget.

Before frame stepping, the 30 fps production stories captured 186 frames in
24.91 s (phone, 7.47 captured fps) and 129 in 43.79 s (desktop, 2.95 captured fps),
but held frames to fill wall-clock playback. Frame stepping instead preserves
scripted durations of 9.248 s / 8.888 s, irrespective of load.

`--serve` runs the fixture steps without encoding and leaves the seeded server
open until interrupted. It prints an authenticated, fictional dashboard URL;
keep the process running while exploring that URL. Each external page load starts
its clock at the end of the scripted steps, then advances in real time. Reloading
resets to that same scripted time; it does not follow the live server clock.

An episode references the cached clip from a scene's `params`:

```yaml
params:
  shot: webshot:web-phone-story
```

In the scene page, attach it to a video element and choose a marker and scene
time (often a spoken-word anchor):

```html
<video class="shot" muted playsinline></video>
<script>
  JB.scene(({ webclip, params, word }) => {
    webclip('.shot', params.shot, { marker: 'asks', at: word('asks') });
  });
</script>
```

The renderer resolves the fixture, regenerating a missing or stale clip before
rendering the episode. `markers.json` maps marker names to times in seconds
relative to the start of the recorded clip. `JB.seek(t)` returns a promise;
await it before taking each frame so video playback is deterministic. See
[`website/video/README.md`](../video/README.md) for the episode rendering flow.

Keep all seeded repositories, branches, accounts, transcript content and
container names fictional. Use invented names and `example.com` addresses; never
copy real session data into a fixture.
