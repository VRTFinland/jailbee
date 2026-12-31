// The Git column: commits against the sync target, then committed and uncommitted changes, each with its own diff.
import {flushPromises} from "@vue/test-utils"
import {getAllByRole} from "@testing-library/dom"
import {afterEach, describe, expect, it} from "vitest"
import type {CardGit} from "../../../protocol"
import {cardRow, mountCard, quickAction} from "./test-card"

const row = (git: Partial<CardGit> = {}) => cardRow({card: {git: {ahead: 3, behind: 1, target: "host", ref_label: "vs host branch dev", diff: "+120 -4", wt: "+9 -2", ...git}}})
const shortcuts = [quickAction("diff-target", {label: "Diff with target", output: true}), quickAction("diff-wt", {label: "Uncommitted diff", output: true}),
    quickAction("git-pull", {label: "Pull"}), quickAction("git-push", {label: "Push", disabled: true, reason: "The target has moved on"})]
const change = (card: Awaited<ReturnType<typeof mountCard>>["card"], key: string) => {
    const cell = card.get(`[data-diff="${key}"]`)
    return {label: cell.attributes("aria-label"), text: cell.get(".change").findAll("span").map(part => part.text())}
}

afterEach(() => { document.body.innerHTML = "" })

describe("Sync counts", () => {
    it.each([["host", "call-split"], ["orchestrator", "hub"], ["pr", "merge"]] as const)("names a %s target with its icon and counts", async (target, icon) => {
        const {card} = await mountCard(row({target, ref_label: `vs ${target} x`}))
        const cell = card.get("[data-git]")
        expect(cell.attributes("data-sync")).toBe(target)
        expect(cell.attributes("aria-label")).toBe(`Git vs ${target} x: ahead 3, behind 1, diff +120 -4`)
        expect(cell.findComponent({name: "Icon"}).props("name")).toBe(icon)
        expect([cell.get(".git-ahead").text(), cell.get(".git-behind").text()]).toEqual(["↑3", "↓1"])
    })
    it("marks a fallback target and explains it", async () => {
        const {card} = await mountCard(row({target: "orchestrator", fallback: true}))
        const cell = card.get("[data-git]")
        expect(cell.attributes("data-fallback")).toBe("true")
        expect(cell.get(".sync-fallback").text()).toBe("?")
        expect(cell.attributes("aria-description")).toContain("compared with the host branch instead")
    })
    it("keeps unknown, not applicable and zero apart", async () => {
        const text = async (git: Partial<CardGit>) => (await mountCard(row(git))).card.get("[data-git]").findAll(".git-ahead, .git-behind").map(part => [part.text(), part.attributes("data-zero")])
        expect(await text({ahead: 0, behind: 0})).toEqual([["↑0", "true"], ["↓0", "true"]])
        expect(await text({ahead: null, behind: null})).toEqual([["↑?", undefined], ["↓?", undefined]])
        expect(await text({applicable: false, ahead: null, behind: null})).toEqual([["↑—", undefined], ["↓—", undefined]])
    })
    it("explains a target commit the container does not have", async () => {
        const {card} = await mountCard(row({behind: null, target_missing: true}))
        expect(card.get(".git-behind").text()).toBe("↓?")
        expect(card.get("[data-git]").attributes("aria-description")).toContain("does not have the target's commit yet")
    })
    it("opens the server's shortcuts, running none, with a refusal's reason", async () => {
        const {card, requests, router} = await mountCard(row(), {quick: shortcuts})
        await card.get("[data-git]").trigger("click")
        await flushPromises()
        const items = getAllByRole(document.body, "menuitem")
        expect(items.map(item => item.textContent)).toEqual(["Diff with target", "Uncommitted diff", "Pull", "PushThe target has moved on"])
        expect(items[3]!.getAttribute("aria-disabled")).toBe("true")
        expect(requests()).toEqual([])
        items[2]!.click()
        await flushPromises()
        expect(requests()).toEqual(["id-git-pull"])
        expect(router.currentRoute.value.path).toBe("/")
    })
    it("leaves the click to the card without shortcuts", async () => {
        const {card, router} = await mountCard(row())
        await card.get("[data-git]").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/containers/alpha-one")
    })
})

describe("Changes", () => {
    it("shows committed and uncommitted changes side by side, each with its own words", async () => {
        const {card} = await mountCard(row())
        expect(change(card, "diff-target")).toEqual({label: "Committed changes vs host branch dev: 120 lines added, 4 removed", text: ["Δ", "+120", "−4"]})
        expect(change(card, "diff-wt")).toEqual({label: "Uncommitted changes to tracked files: 9 lines added, 2 removed", text: ["WT", "+9", "−2"]})
    })
    it("does not let a clean committed comparison speak for the working tree", async () => {
        const {card} = await mountCard(row({diff: "clean", wt: null}))
        expect(change(card, "diff-target")).toEqual({label: "Committed changes vs host branch dev: none", text: ["Δ", "+0", "−0"]})
        expect(change(card, "diff-wt")).toEqual({label: "Uncommitted changes to tracked files: unknown", text: ["WT", "?"]})
        expect(card.get('[data-diff="diff-target"]').findAll("[data-zero]")).toHaveLength(2)
    })
    it("substitutes nothing for an unknown comparison", async () => {
        const {card} = await mountCard(row({diff: null, wt: "+9 -2"}))
        expect(change(card, "diff-target").text).toEqual(["Δ", "?"])
    })
    it("marks what does not apply", async () => {
        const {card} = await mountCard(row({applicable: false, diff: null, wt: null}))
        expect(change(card, "diff-target")).toEqual({label: "Committed changes: not applicable", text: ["Δ", "—"]})
        expect(change(card, "diff-wt").text).toEqual(["WT", "—"])
    })
    it.each([["+124780 -8427", "+125k", "−8.4k"], ["+999 -1000", "+999", "−1k"], ["+999999 -9999999", "+1M", "−10M"], ["+1234567890 -0", "+1.2G", "−0"]])("shortens %s and keeps the signs and the exact name", async (diff, added, removed) => {
        const {card} = await mountCard(row({diff}))
        expect(change(card, "diff-target").text).toEqual(["Δ", added, removed])
        const [plus, minus] = diff.slice(1).split(" -")
        expect(change(card, "diff-target").label).toContain(`${plus} lines added, ${minus} removed`)
    })
    it("opens each comparison's own diff", async () => {
        const {card, requests, router} = await mountCard(row(), {quick: shortcuts})
        await card.get('[data-diff="diff-wt"]').trigger("click")
        expect(requests()).toEqual(["id-diff-wt"])
        await card.get('[data-diff="diff-target"]').trigger("click")
        expect(requests()).toEqual(["id-diff-wt", "id-diff-target"])
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/")
    })
    it("refuses a disabled diff and says why, without dimming the figures", async () => {
        const {card, requests} = await mountCard(row(), {quick: [quickAction("diff-target", {disabled: true, reason: "Diffs are not allowed remotely"})]})
        const cell = card.get('[data-diff="diff-target"]')
        expect(cell.attributes("aria-disabled")).toBe("true")
        expect(cell.attributes("data-reading")).toBe("true")
        expect(cell.attributes("aria-description")).toContain("Diffs are not allowed remotely")
        await cell.trigger("click")
        expect(requests()).toEqual([])
    })
})
