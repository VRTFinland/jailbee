# Seeded web dashboard clips

`make webshots` runs the real web dashboard against a fictional world loaded
from the same YAML fixtures as [`../shots/README.md`](../shots/README.md). It
uses an isolated database, session and browser; it does not connect to Incus or
real agent sessions. The harness is **in progress**: its fixture and recording
contracts are being integrated, and production story fixtures and final
smoke-test coverage are not complete yet.

```bash
make webshots                                                        # all web fixtures
uv run --group e2e python -m website.webshots website/shots/fixtures/demo.yaml
uv run --group e2e python -m website.webshots --serve website/shots/fixtures/demo.yaml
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
      container: studio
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
- `history` maps a full or short container name to a CPU spike shape. Each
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
| `goto` | `goto: /containers/harbor-studio` | Navigate to a dashboard route. Use an app-relative path beginning with `/`, not a protocol-relative URL. |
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

Recording-only steps may set `cursor: false` to hide the synthetic cursor for
that step, for example `click: {target: {text: Save}, cursor: false}`. The cursor
otherwise glides toward interaction targets and shows a ring for clicks. The
cursor overlay is injected only for recordings; it does not modify the web app.

The full step table describes the planned integrated fixture syntax; support
is still being wired across parser and runner. In particular, `send`,
`append`, `replay`, `reply`, recording boundaries and per-step `cursor: false`
are not yet available as one complete fixture flow. Treat this reference as
in progress until production fixtures and smoke coverage land.

## Recording, output and episode clips

The default output root is `.local/webshots/`; a fixture named `demo` writes
under `.local/webshots/demo/`. Generated `clip.mp4`, `markers.json`, PNG stills
and cache metadata are local, regenerable output and must not be committed.
The cache key is based on fixture contents and built browser assets. A theme
override gets its own theme-suffixed directory instead of replacing the normal
render. The recording uses constant-frame-rate H.264; `--fps` selects the frame
rate (default `30`).

`--serve` runs the fixture steps without encoding and leaves the seeded server
open until interrupted. It prints an authenticated, fictional dashboard URL;
keep the process running while exploring that URL.

An episode references the cached clip from a scene's `params`:

```yaml
params:
  shot: webshot:demo
```

In the scene page, attach it to a video element and choose a marker and scene
time (often a spoken-word anchor):

```html
<video class="shot" muted playsinline></video>
<script>
  JB.scene(({ webclip, params, word }) => {
    webclip('.shot', params.shot, { marker: 'question', at: word('asks') });
  });
</script>
```

The renderer resolves the fixture, regenerating a missing or stale clip before
rendering the episode. `markers.json` maps marker names to times in seconds
relative to the start of the recorded clip. See
[`website/video/README.md`](../video/README.md) for the episode rendering flow.

Keep all seeded repositories, branches, accounts, transcript content and
container names fictional. Use invented names and `example.com` addresses; never
copy real session data into a fixture.
