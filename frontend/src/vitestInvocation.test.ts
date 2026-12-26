import {execFile} from "node:child_process"
import {cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync} from "node:fs"
import {tmpdir} from "node:os"
import path from "node:path"
import {afterEach, beforeEach, expect, inject, it} from "vitest"

const frontend = path.resolve(import.meta.dirname, "..")
const rootConfig = "vitest.config.mts"
let repo: string

// A throwaway checkout, so a regression never writes into the real one. The
// packages are linked one by one: caches then land in the copy's node_modules.
beforeEach(() => {
    repo = mkdtempSync(path.join(tmpdir(), "jailbee-vitest-"))
    const copy = path.join(repo, "frontend")
    mkdirSync(path.join(copy, "src"), {recursive: true})
    mkdirSync(path.join(copy, "node_modules"))
    for (const name of readdirSync(path.join(frontend, "node_modules"))) {
        if (name.startsWith(".vite")) continue
        symlinkSync(path.join(frontend, "node_modules", name), path.join(copy, "node_modules", name))
    }
    for (const name of ["package.json", "vite.config.ts", "src/test-setup.ts"]) {
        cpSync(path.join(frontend, name), path.join(copy, name))
    }
    const shared = path.join(frontend, "..", rootConfig)
    if (existsSync(shared)) cpSync(shared, path.join(repo, rootConfig))
    writeFileSync(path.join(copy, "src/probe.test.ts"),
        'import {expect, it} from "vitest"\nit("has a DOM", () => expect(document.body).toBeTruthy())\n')
    // Discoverable but never targeted: it fails, so no other target can pass for the probe.
    writeFileSync(path.join(copy, "src/bystander.test.ts"),
        'import {expect, it} from "vitest"\nit("is not targeted", () => expect.fail("ran the bystander"))\n')
})

afterEach(() => rmSync(repo, {recursive: true, force: true}))

function vitest(cwd: string, args: string[]): Promise<{code: number | string | null | undefined, stdout: string, stderr: string}> {
    // The child is an independent run, not a worker of this one.
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("VITEST")))
    const bin = path.join(frontend, "node_modules/vitest/vitest.mjs")
    return new Promise(resolve => {
        // execFile takes whole milliseconds, and a load-scaled budget can be fractional.
        const timeout = Math.ceil(inject("galleryTimeout"))
        execFile(process.execPath, [bin, "run", ...args], {cwd, env: {...env, NO_COLOR: "1"}, timeout},
            (error, stdout, stderr) => resolve({code: error ? error.code : 0, stdout, stderr}))
    })
}

it.each([
    ["the frontend directory", "frontend", ["src/probe.test.ts"]],
    ["the repository root", ".", ["frontend/src/probe.test.ts"]],
    ["the repository root with --config", ".", ["--config", "frontend/vite.config.ts", "frontend/src/probe.test.ts"]],
])("runs a targeted test from %s and caches only under frontend", {timeout: 2 * inject("galleryTimeout")}, async (_from, cwd, args) => {
    const {code, stdout, stderr} = await vitest(path.join(repo, cwd), args)
    expect.soft(readdirSync(repo).filter(name => name !== rootConfig)).toEqual(["frontend"])
    expect(code, stderr).toBe(0)
    expect(stdout).toMatch(/Tests +1 passed \(1\)/)
    expect(existsSync(path.join(repo, "frontend/node_modules/.vitest-cache"))).toBe(true)
})
