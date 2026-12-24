import {readdirSync, readFileSync} from "node:fs"
import {describe, expect, it} from "vitest"

// jsdom does not evaluate custom properties, so the token file is read as
// text and each theme's values are resolved the way the browser would for an
// element carrying that theme: `:root` and `[data-theme]` rules always apply,
// `[data-theme="<theme>"]` rules only for that theme, in source order.
const source = readFileSync("src/styles/tokens.css", "utf8")

it("keeps dialog centering geometry out of the design-scale tokens", () => {
    expect(source).not.toContain("--md-dialog-center")
})

type Theme = "light" | "dark" | "eink"
const THEMES: Theme[] = ["light", "dark", "eink"]

interface Rule {
    selectors: string[]
    decls: [string, string][]
}

/** Top-level rules only: at-rule blocks (@media, @font-face) are dropped. */
function topLevelRules(css: string): Rule[] {
    const text = css.replace(/\/\*[\s\S]*?\*\//g, "")
    const rules: Rule[] = []
    let depth = 0
    let start = 0
    let head = ""
    let skip = false
    for (let i = 0; i < text.length; i++) {
        const ch = text[i]
        if (ch === "{") {
            if (depth === 0) {
                head = text.slice(start, i).trim()
                skip = head.startsWith("@")
                start = i + 1
            }
            depth++
        } else if (ch === "}") {
            depth--
            if (depth === 0) {
                if (!skip) {
                    const decls: [string, string][] = []
                    for (const d of text.slice(start, i).split(";")) {
                        const at = d.indexOf(":")
                        if (at > 0) decls.push([d.slice(0, at).trim(), d.slice(at + 1).trim()])
                    }
                    rules.push({selectors: head.split(",").map((s) => s.trim().replace(/\s+/g, " ")), decls})
                }
                start = i + 1
            }
        }
    }
    return rules
}

const RULES = topLevelRules(source)

it("styles scrollbars globally with theme tokens", () => {
    const base = readFileSync("src/styles/base.css", "utf8")
    const rules = topLevelRules(base)
    const rule = (selector: string) => new Map(rules.filter((r) => r.selectors.includes(selector)).flatMap((r) => r.decls))
    expect(rule("*").get("scrollbar-width")).toBe("thin")
    expect(rule("*").get("scrollbar-color")).toBe("var(--md-scrollbar-thumb) var(--md-scrollbar-track)")
    expect(rule("*::-webkit-scrollbar-thumb").get("background")).toBe("var(--md-scrollbar-thumb)")
    expect(rule("*::-webkit-scrollbar-thumb:hover").get("background")).toBe("var(--md-scrollbar-thumb-hover)")
    expect(rule("*::-webkit-scrollbar-track").get("background")).toBe("var(--md-scrollbar-track)")
    for (const theme of THEMES) {
        for (const role of ["thumb", "thumb-hover", "track"]) expect(resolve(theme, `--md-scrollbar-${role}`)).toMatch(/^#[0-9a-f]{6}$/i)
    }
    expect(resolve("eink", "--md-scrollbar-thumb")).toBe("#000000")
    expect(resolve("eink", "--md-scrollbar-track")).toBe("#ffffff")
})

function appliesTo(selector: string, theme: Theme): boolean {
    if (selector === ":root" || selector === "[data-theme]") return true
    return selector === `[data-theme="${theme}"]`
}

/** Every custom property as declared (unresolved) for an element in `theme`. */
function declared(theme: Theme): Map<string, string> {
    const out = new Map<string, string>()
    for (const rule of RULES) {
        if (!rule.selectors.some((s) => appliesTo(s, theme))) continue
        for (const [name, value] of rule.decls) if (name.startsWith("--")) out.set(name, value)
    }
    return out
}

function resolve(theme: Theme, name: string, seen: string[] = []): string {
    const value = declared(theme).get(name)
    if (value === undefined) throw new Error(`${name} is not defined in ${theme}`)
    if (seen.includes(name)) throw new Error(`cycle: ${[...seen, name].join(" -> ")}`)
    return value.replace(/var\((--[\w-]+)\)/g, (_m, ref: string) => resolve(theme, ref, [...seen, name]))
}

function luminance(hex: string): number {
    expect(hex, "a 6-digit hex colour").toMatch(/^#[0-9a-f]{6}$/i)
    const n = Number.parseInt(hex.slice(1), 16)
    return [n >> 16, (n >> 8) & 255, n & 255]
        .map((v) => v / 255)
        .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
        .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0)
}

function contrast(a: string, b: string): number {
    const [x, y] = [luminance(a), luminance(b)]
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
}

it.each(THEMES)("keeps %s scrollbar thumbs distinguishable from the track", (theme) => {
    for (const role of ["thumb", "thumb-hover"]) {
        expect(contrast(resolve(theme, `--md-scrollbar-${role}`), resolve(theme, "--md-scrollbar-track")), `${theme} ${role}`).toBeGreaterThanOrEqual(3)
    }
})

function mix(foreground: string, background: string, percent: number): string {
    const amount = percent / 100
    return '#' + [1, 3, 5].map(start => {
        const fg = Number.parseInt(foreground.slice(start, start + 2), 16)
        const bg = Number.parseInt(background.slice(start, start + 2), 16)
        return Math.round(fg * amount + bg * (1 - amount)).toString(16).padStart(2, '0')
    }).join('')
}

it.each([
    ['light', '#a44400', '#c8102e', '38%'],
    ['dark', '#ed8230', '#ff5d5d', '48%'],
] as const)('uses the %s load palette with AA text contrast on each fill', (theme, orange, red, warnMix) => {
    expect(resolve(theme, '--md-indicator-load-ok')).toBe(resolve(theme, '--md-primary'))
    expect(resolve(theme, '--md-indicator-load-mid')).toBe(orange)
    expect(resolve(theme, '--md-indicator-load-hi')).toBe(red)
    expect(resolve(theme, '--md-load-warn-mix')).toBe(warnMix)
    for (const [level, strength] of [['ok', 'ok'], ['mid', 'warn'], ['hi', 'crit']]) {
        const ink = resolve(theme, '--md-on-surface')
        const track = resolve(theme, '--md-surface-container-highest')
        const fill = mix(resolve(theme, `--md-indicator-load-${level}`), track,
            Number.parseFloat(resolve(theme, `--md-load-${strength}-mix`)))
        expect(contrast(ink, fill), `${theme} ${level}`).toBeGreaterThanOrEqual(4.5)
    }
})

it.each(['light', 'dark'] as const)('keeps the %s context readings apart and their figures readable', (theme) => {
    const track = resolve(theme, '--md-surface-container-highest')
    const readings = [['on-surface-variant', 'ok'], ['indicator-caution', 'ok'], ['indicator-load-mid', 'warn'], ['indicator-load-hi', 'crit']]
    for (const [role, strength] of readings) {
        const fill = mix(resolve(theme, `--md-${role}`), track, Number.parseFloat(resolve(theme, `--md-load-${strength}-mix`)))
        expect(contrast(resolve(theme, '--md-on-surface'), fill), `${theme} ${role}`).toBeGreaterThanOrEqual(4.5)
    }
    expect(new Set(readings.map(([role]) => resolve(theme, `--md-${role}`))).size).toBe(readings.length)
})

const SURFACES = [
    "--md-surface",
    "--md-surface-container-lowest",
    "--md-surface-container-low",
    "--md-surface-container",
    "--md-surface-container-high",
    "--md-surface-container-highest",
]
const PHASES = ["booting", "autostart", "job", "failed"]
const INDICATORS = ["load-ok", "load-mid", "load-hi", "caution", "git-ahead", "git-behind", "pr", "network", "info"]

/** [foreground, background] pairs that must reach WCAG AA (4.5:1) for text. */
const PAIRS: [string, string][] = [
    ...SURFACES.flatMap((bg): [string, string][] => [
        ["--md-on-surface", bg],
        ["--md-on-surface-variant", bg],
    ]),
    ["--md-primary", "--md-surface"],
    ["--md-primary", "--md-surface-container-lowest"],
    ["--md-primary", "--md-surface-container-low"],
    ["--md-on-primary", "--md-primary"],
    ["--md-on-primary-container", "--md-primary-container"],
    // Notices sit on the primary container and carry body, muted and link text.
    ["--md-on-surface", "--md-primary-container"],
    ["--md-on-surface-variant", "--md-primary-container"],
    ["--md-primary", "--md-primary-container"],
    ["--md-error", "--md-surface"],
    ["--md-on-error", "--md-error"],
    ["--md-on-error-container", "--md-error-container"],
    ...PHASES.flatMap((p): [string, string][] => [
        [`--md-phase-${p}`, "--md-surface"],
        [`--md-phase-${p}`, "--md-surface-container-lowest"],
        [`--md-phase-${p}`, "--md-surface-container-low"],
        [`--md-phase-${p}`, "--md-surface-container"],
        [`--md-phase-${p}`, "--md-surface-container-high"],
        // Phase text is never drawn on the highest surface (the warm palette reaches 4.1:1 there).
        [`--md-phase-${p}`, `--md-phase-${p}-container`],
        [`--md-on-phase-${p}-container`, `--md-phase-${p}-container`],
    ]),
]

describe("design tokens", () => {
    it("keeps the palette readable (phase text excluded)", () => {
        for (const theme of ["light", "dark"] as const) {
            for (const [fg, bg] of PAIRS.filter(([fg]) => !fg.includes("phase-"))) {
                const ratio = contrast(resolve(theme, fg), resolve(theme, bg))
                expect(ratio, `${theme}: ${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5)
            }
        }
    })
    it("draws the answer panel's outline apart from its surface, in every theme", () => {
        for (const theme of THEMES) {
            const ratio = contrast(resolve(theme, "--md-outline-variant"), resolve(theme, "--md-surface-container-high"))
            expect(ratio, theme).toBeGreaterThanOrEqual(1.1)
        }
    })
    it.each(["light", "dark"] as const)("separates %s cards from the page with an outline", (theme) => {
        expect(resolve(theme, "--md-surface")).not.toBe(resolve(theme, "--md-surface-container-lowest"))
        expect(resolve(theme, "--md-hairline")).toBe(resolve(theme, "--md-outline-variant"))
    })
    it.each(INDICATORS)("indicator %s is readable and black in e-ink", (name) => {
        const token = `--md-indicator-${name}`
        for (const theme of ["light", "dark"] as const) {
            expect(contrast(resolve(theme, token), resolve(theme, "--md-surface-container"))).toBeGreaterThanOrEqual(4.5)
        }
        expect(resolve("eink", token)).toBe("#000000")
    })
    describe.each(THEMES)("the %s theme", (theme) => {
        it.each(PAIRS)("%s on %s reaches WCAG AA", (fg, bg) => {
            const ratio = contrast(resolve(theme, fg), resolve(theme, bg))
            expect(ratio, `${fg} on ${bg}: ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(4.5)
        })
    })

    it("defines every colour role in every theme, so a scoped theme overrides them all", () => {
        const colourRoles = (theme: Theme) =>
            RULES.filter((r) => r.selectors.includes(`[data-theme="${theme}"]`))
                .flatMap((r) => r.decls.map(([n]) => n))
                .filter((n) => n.startsWith("--md-"))
                .sort()
        expect(colourRoles("light").length).toBeGreaterThan(20)
        expect(colourRoles("dark")).toEqual(colourRoles("light"))
        expect(colourRoles("eink")).toEqual(colourRoles("light"))
    })

    it("tunes the light theme to the warm-paper palette from the mockup", () => {
        const expected: Record<string, string> = {
            "--md-surface": "#f7f3ea",
            "--md-surface-container-lowest": "#fffdf8",
            "--md-surface-container-low": "#f2ede2",
            "--md-surface-container": "#ebe5d8",
            "--md-surface-container-high": "#e4ddcf",
            "--md-surface-container-highest": "#d8cfbd",
            "--md-on-surface": "#23201a",
            "--md-on-surface-variant": "#5a5345",
            "--md-outline": "#7a7466",
            "--md-outline-variant": "#d8cfbd",
        }
        for (const [name, value] of Object.entries(expected)) expect(resolve("light", name), name).toBe(value)
    })

    it("leaves the dark and e-ink surfaces as they were", () => {
        expect(resolve("dark", "--md-surface")).toBe("#0b0c0e")
        expect(resolve("dark", "--md-surface-container-high")).toBe("#262a32")
        expect(resolve("eink", "--md-surface")).toBe("#ffffff")
    })

    it("has a panel background in every theme, a stone apart from the page that is not amber", () => {
        expect(resolve("light", "--md-panel-bg")).toBe("#ebe5d9")
        expect(resolve("dark", "--md-panel-bg")).toBe("#1d2128")
        expect(resolve("eink", "--md-panel-bg")).toBe("#ffffff")
        for (const theme of ["light", "dark"] as const) {
            expect(resolve(theme, "--md-panel-bg"), theme).not.toBe(resolve(theme, "--md-surface"))
            expect(contrast(resolve(theme, "--md-on-surface"), resolve(theme, "--md-panel-bg")), theme).toBeGreaterThanOrEqual(4.5)
            expect(contrast(resolve(theme, "--md-on-surface-variant"), resolve(theme, "--md-panel-bg")), theme).toBeGreaterThanOrEqual(4.5)
        }
        // Not amber: the light panel's blue channel stays close to its red, unlike the primary container.
        const n = Number.parseInt(resolve("light", "--md-panel-bg").slice(1), 16)
        expect((n >> 16) - (n & 255)).toBeLessThan(0x20)
    })

    it("styles kbd as a keycap, plain in e-ink", () => {
        const base = readFileSync("src/styles/base.css", "utf8")
        const rules = topLevelRules(base)
        const kbd = rules.find((r) => r.selectors.includes("kbd"))
        expect(kbd, "a global kbd rule").toBeDefined()
        const names = kbd!.decls.map(([n]) => n)
        expect(names).toEqual(expect.arrayContaining(["font-family", "border", "box-shadow"]))
        expect(kbd!.decls.find(([n]) => n === "font-family")![1]).toContain("--md-font-mono")
        const eink = rules.find((r) => r.selectors.includes('[data-theme="eink"] kbd'))
        expect(eink, "an e-ink kbd rule").toBeDefined()
        expect(kbd!.decls.find(([n]) => n === "box-shadow")![1]).toBe("var(--md-keycap-shadow)")
        expect(eink!.decls.find(([n]) => n === "border")![1]).toBe("0")
        expect(resolve("eink", "--md-keycap-shadow")).toBe("none")
        expect(resolve("light", "--md-keycap-shadow")).not.toBe("none")
    })

    it("keeps e-ink black on white", () => {
        const eink = RULES.filter((r) => r.selectors.includes('[data-theme="eink"]')).flatMap((r) => r.decls)
        const OPACITIES = /^--md-(state|disabled|context)-|^--md-load-warn-mix$/
        for (const [name] of eink) {
            if (!name.startsWith("--md-") || OPACITIES.test(name) || ["--md-scrim", "--md-elevation-level-2", "--md-keycap-shadow"].includes(name)) continue
            expect(["#000000", "#ffffff"], name).toContain(resolve("eink", name).toLowerCase())
        }
        expect(resolve("eink", "--md-scrim")).toBe("transparent")
        expect(resolve("eink", "--md-elevation-level-2")).toBe("none")
        // No tinted state layers and no greyed-out disabled controls.
        expect(resolve("eink", "--md-state-hover-opacity")).toBe("0")
        expect(resolve("eink", "--md-state-pressed-opacity")).toBe("0")
        expect(resolve("eink", "--md-disabled-content-opacity")).toBe("1")
        expect(resolve("eink", "--md-disabled-container-opacity")).toBe("0")
        expect(resolve("eink", "--md-context-opacity")).toBe("1")
    })

    it.each(["light", "dark"] as const)("gives %s the Material 3 state layers", (theme) => {
        expect(resolve(theme, "--md-state-hover-opacity")).toBe("0.08")
        expect(resolve(theme, "--md-state-pressed-opacity")).toBe("0.1")
        expect(resolve(theme, "--md-disabled-content-opacity")).toBe("0.38")
        expect(resolve(theme, "--md-disabled-container-opacity")).toBe("0.12")
    })

    it("uses JailBee amber as the primary in light and dark", () => {
        expect(resolve("light", "--md-primary")).toBe("#805000")
        expect(resolve("dark", "--md-primary")).toBe("#f0a92b")
    })

    it("rejects legacy token declarations and references anywhere in the app", () => {
        const files = (readdirSync("src", {recursive: true}) as string[])
            .filter((f) => /\.(vue|css|ts)$/.test(f) && !f.endsWith(".test.ts"))
        const legacy = /--(?:bg|surface|text|muted|border(?:-strong)?|accent(?:-text)?|danger|notice-bg|phase-(?:booting|autostart|job|failed)|font-(?:body|mono)|space-[1-4]|radius)(?![\w-])/g
        const found = files.flatMap((file) =>
            [...readFileSync(`src/${file}`, "utf8").matchAll(legacy)].map(([name]) => `${file}: ${name}`),
        )
        expect(found).toEqual([])
    })

    it("has the Material 3 shape scale", () => {
        expect(resolve("light", "--md-shape-extra-small")).toBe("4px")
        expect(resolve("light", "--md-shape-small")).toBe("8px")
        expect(resolve("light", "--md-shape-medium")).toBe("12px")
        expect(resolve("light", "--md-shape-large")).toBe("16px")
        expect(resolve("light", "--md-shape-extra-large")).toBe("28px")
        expect(resolve("light", "--md-shape-full")).toBe("9999px")
    })

    it.each(["title", "body", "label"].flatMap((role) => ["large", "medium", "small"].map((size) => `${role}-${size}`)))(
        "has the %s type role in rem",
        (role) => {
            expect(resolve("light", `--md-type-${role}-size`)).toMatch(/^[\d.]+rem$/)
            expect(resolve("light", `--md-type-${role}-line-height`)).toMatch(/^[\d.]+rem$/)
            expect(resolve("light", `--md-type-${role}-weight`)).toMatch(/^\d{3}$/)
        },
    )

    it("sizes rows for the pointer and never goes under 44px for a control", () => {
        expect(resolve("light", "--md-target-min")).toBe("44px")
        expect(resolve("light", "--md-target-row")).toBe("48px")
        expect(source).toMatch(/@media \(pointer: coarse\)\s*\{\s*:root\s*\{\s*--md-target-row:\s*56px;/)
    })

    it("has one hit-target token per use, none duplicating another", () => {
        const targets = [...declared("light").keys()].filter((n) => n.startsWith("--md-target-")).sort()
        expect(targets).toEqual(["--md-target-inline-header", "--md-target-min", "--md-target-row"])
    })

    // Spacing tokens are named by their size in px at the default 16px root,
    // so `--md-space-16` is 1rem: a name never hides its value, and a
    // mechanical rename to an index (`--space-3` -> `--md-space-3`) lands on
    // an undefined token, which the test below rejects.
    it("names each spacing token by its px size", () => {
        const spaces = [...declared("light").keys()].filter((n) => n.startsWith("--md-space-"))
        expect(spaces.length).toBeGreaterThanOrEqual(6)
        for (const name of spaces) {
            const px = Number(name.slice("--md-space-".length))
            expect(resolve("light", name), name).toBe(`${px / 16}rem`)
        }
    })

    it("defines every --md token the app's sources use", () => {
        const files = (readdirSync("src", {recursive: true}) as string[])
            .filter((f) => /\.(vue|css|ts)$/.test(f) && !f.endsWith(".test.ts"))
        const defined = new Set(declared("light").keys())
        const missing: string[] = []
        for (const file of files) {
            for (const [, name] of readFileSync(`src/${file}`, "utf8").matchAll(/var\((--md-[\w-]+)[,)]/g)) {
                if (!defined.has(name)) missing.push(`${file}: ${name}`)
            }
        }
        expect(missing).toEqual([])
    })

    it("stacks layers so a dialog sits above its own scrim and a menu above both", () => {
        const layer = (n: string) => Number(resolve("light", `--md-layer-${n}`))
        const order = ["raised", "sticky", "scrim", "dialog", "popover"].map(layer)
        expect(order).toEqual([...order].sort((a, b) => a - b))
        expect(new Set(order).size).toBe(order.length)
    })

    it("uses the bundled Inter as the body font", () => {
        expect(resolve("light", "--md-font-body")).toMatch(/^"Inter"/)
        expect(source).toMatch(/@font-face\s*\{[^}]*font-family:\s*"Inter"/)
    })

    it("keeps the page and app-manifest colours in step with the surfaces", () => {
        const html = readFileSync("index.html", "utf8")
        const manifest = JSON.parse(readFileSync("public/manifest.webmanifest", "utf8")) as Record<string, string>
        expect(html).toContain(`<meta name="theme-color" content="${resolve("light", "--md-surface")}" />`)
        expect(manifest.theme_color).toBe(resolve("dark", "--md-surface"))
        expect(manifest.background_color).toBe(resolve("dark", "--md-surface"))
    })

    it("caps motion at 150ms", () => {
        expect(resolve("light", "--md-motion-duration")).toBe("150ms")
    })
})
