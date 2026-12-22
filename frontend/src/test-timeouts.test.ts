// @vitest-environment node
import {afterEach, expect, it, vi} from "vitest"

vi.stubGlobal("localStorage", {clear() {}})
afterEach(() => {
    vi.unstubAllEnvs()
    vi.stubGlobal("localStorage", {clear() {}})
})

it.each(["", "NaN", "0", "9", "0x2", "0b1", "2_0e-1"])("warns and uses defaults for invalid test scale %j", async scale => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {})
    try {
        vi.stubEnv("VITEST", "true")
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout: 5000, hookTimeout: 10000})
        expect(warn).toHaveBeenCalledOnce()
        expect(warn).toHaveBeenCalledWith(expect.stringContaining("JAILBEE_TEST_TIME_SCALE"))
    } finally {
        warn.mockRestore()
    }
})

it.each(["invalid", "2.5"])("ignores scale %j outside Vitest", async scale => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {})
    try {
        vi.stubEnv("VITEST", undefined)
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout: 5000, hookTimeout: 10000})
        expect(warn).not.toHaveBeenCalled()
    } finally {
        warn.mockRestore()
    }
})

it.each([[undefined, 5000, 10000, 30000], [" +2.5e0 ", 12500, 25000, 75000], ["8", 40000, 80000, 240000]] as const)(
    "uses the run scale %s for test, hook and gallery budgets",
    async (scale, testTimeout, hookTimeout, galleryTimeout) => {
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout, hookTimeout, provide: {galleryTimeout}})
    },
)
