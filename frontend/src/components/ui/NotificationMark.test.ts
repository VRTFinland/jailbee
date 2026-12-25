import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import NotificationMark from "./NotificationMark.vue"
import {ICON_PATHS} from "./material-symbols/paths"

describe("NotificationMark", () => {
    it.each([
        ["question", "help", "primary"],
        ["message", "campaign", "primary"],
        ["waiting", "waiting", "primary"],
        ["failed", "error", "error"],
        ["done", "success", "neutral"],
    ] as const)("draws %s as the %s symbol in the %s tone", (kind, icon, tone) => {
        const mark = mount(NotificationMark, {props: {kind}})
        expect(mark.get("path").attributes("d")).toBe(ICON_PATHS[icon])
        expect(mark.get("svg").attributes("data-tone")).toBe(tone)
        expect(mark.get("svg").attributes("aria-hidden")).toBe("true")
    })

    it("draws a running entry as the spinner and names it only when labelled", () => {
        const mark = mount(NotificationMark, {props: {kind: "running", label: "running"}})
        expect(mark.find("svg").exists()).toBe(false)
        expect(mark.get('[role="img"]').attributes("aria-label")).toBe("running")
        expect(mount(NotificationMark, {props: {kind: "failed", label: "failed"}}).get('[role="img"]').attributes("aria-label")).toBe("failed")
    })
})
