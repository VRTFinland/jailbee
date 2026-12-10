// @vitest-environment node
import {afterEach, expect, it, vi} from "vitest"

vi.stubGlobal("localStorage", {clear() {}})
afterEach(() => {
    vi.unstubAllEnvs()
    vi.stubGlobal("localStorage", {clear() {}})
})

it.each(["", "NaN", "0", "9"])("rejects an invalid run scale %j", async scale => {
    vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
    vi.resetModules()
    await expect(import("../vite.config")).rejects.toThrow("JAILBEE_TEST_TIME_SCALE")
})

it.each([[undefined, 5000, 10000], ["2.5", 12500, 25000]] as const)(
    "uses the run scale %s for test and hook budgets",
    async (scale, testTimeout, hookTimeout) => {
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout, hookTimeout})
    },
)
