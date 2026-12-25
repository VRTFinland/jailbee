import path from "node:path"
import {createHash} from "node:crypto"
import {readFileSync, writeFileSync} from "node:fs"
import {defineConfig} from "vitest/config"
import vue from "@vitejs/plugin-vue"

declare module "vitest" {
    export interface ProvidedContext {
        galleryTimeout: number
    }
}

// `make web` builds straight into the Python package, which serves it.
// That directory is gitignored: built assets are never committed.
const outDir = path.resolve(import.meta.dirname, "../src/jailbee/web/static")
function testTimeScale(): number {
    const raw = process.env.JAILBEE_TEST_TIME_SCALE
    if (!process.env.VITEST || raw === undefined) return 1
    // Keep decimal syntax in sync with tests/load_env.py.
    const decimal = /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/
    const scale = Number(raw)
    if (decimal.test(raw.trim()) && scale >= 1 && scale <= 8) return scale
    console.warn("JAILBEE_TEST_TIME_SCALE must be a number from 1 to 8; using 1")
    return 1
}

const timeScale = testTimeScale()

export default defineConfig({
    // Not the caller's directory: Vitest derives test discovery and its caches from it.
    root: import.meta.dirname,
    plugins: [vue(), {
        name: "jailbee-build-id",
        apply: "build",
        transformIndexHtml(html) {
            return html.replace("</head>", `<meta name="jailbee-build" content="${"0".repeat(64)}"></head>`)
        },
        closeBundle() {
            const file = path.join(outDir, "index.html")
            const html = readFileSync(file, "utf8")
            const id = createHash("sha256").update(html).digest("hex")
            writeFileSync(file, html.replace(`content="${"0".repeat(64)}"`, `content="${id}"`))
        },
    }],
    base: "./",
    build: {
        outDir,
        emptyOutDir: true,
        rollupOptions: {input: {
            app: path.resolve(import.meta.dirname, 'index.html'),
            mermaid: path.resolve(import.meta.dirname, 'mermaid-renderer.html'),
        }},
    },
    test: {
        testTimeout: 5000 * timeScale,
        hookTimeout: 10000 * timeScale,
        provide: {galleryTimeout: 30000 * timeScale},
        environment: "jsdom",
        include: ["src/**/*.test.ts"],
        setupFiles: ["src/test-setup.ts"],
    },
    server: {
        // `npm run dev` next to `jailbee remote web serve` (default port 8910).
        proxy: {
            "/api": {target: "http://127.0.0.1:8910", ws: true},
        },
    },
})
