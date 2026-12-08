import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import SessionPill from "./SessionPill.vue"
import SessionPillPlaceholder from "./SessionPillPlaceholder.vue"

// The stand-in for a session without a state: an empty outlined pill in the same
// box as a SessionPill, so a menu row without a state lines up with its siblings.
describe("SessionPillPlaceholder", () => {
    it('is named "No status" for assistive technology and in its tooltip', () => {
        const placeholder = mount(SessionPillPlaceholder)
        expect(placeholder.attributes("role")).toBe("img")
        expect(placeholder.attributes("aria-label")).toBe("No status")
        expect(placeholder.attributes("title")).toBe("No status")
    })

    it("takes a status pill's box: its pill classes, an empty glyph box and a hidden two-character age", () => {
        const placeholder = mount(SessionPillPlaceholder)
        const pill = mount(SessionPill, {props: {state: "idle", age: 600}})
        expect(placeholder.classes()).toEqual(expect.arrayContaining(pill.classes()))
        expect(placeholder.get(".session-pill-glyph").text()).toBe("")
        expect(placeholder.get(".session-pill-glyph").attributes("aria-hidden")).toBe("true")
        const age = placeholder.get(".session-pill-age")
        expect(age.attributes("aria-hidden")).toBe("true")
        expect(age.text()).toHaveLength(pill.get(".session-pill-age").text().length)
        expect(placeholder.find(".session-pill-glyph + .session-pill-age").exists()).toBe(true)
    })
})
