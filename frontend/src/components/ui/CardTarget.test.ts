import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import {defineComponent, nextTick, ref} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import CardTarget from "./CardTarget.vue"
import Menu from "./Menu.vue"

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => {
    vi.runOnlyPendingTimers()
    vi.useRealTimers()
    document.body.innerHTML = ""
})
// Hooks run last first: unmount before the body is cleared.
enableAutoUnmount(afterEach)

type Point = {pointerType?: string; clientX?: number; clientY?: number; button?: number; buttons?: number; pointerId?: number}
function pointer(target: EventTarget, type: string, options: Point = {}) {
    const event = new PointerEvent(type, {pointerType: "mouse", pointerId: 1, cancelable: true,
        bubbles: !["pointerenter", "pointerleave"].includes(type), ...options})
    target.dispatchEvent(event)
    return event
}
const touch = {pointerType: "touch"}
function click(target: EventTarget, options: MouseEventInit = {}) {
    const event = new MouseEvent("click", {bubbles: true, cancelable: true, detail: 1, ...options})
    target.dispatchEvent(event)
    return event
}
function key(name: string, target: EventTarget = document.activeElement!) {
    const event = new KeyboardEvent("keydown", {key: name, bubbles: true, cancelable: true})
    target.dispatchEvent(event)
    return event
}
async function wait(ms: number) { await vi.advanceTimersByTimeAsync(ms) }
const tip = () => document.querySelector<HTMLElement>('[role="tooltip"]')

function render(template: string, setup: Record<string, unknown> = {}, plugins: never[] = []) {
    const wrapper = mount(defineComponent({components: {CardTarget, Menu}, setup: () => setup, template}),
        {attachTo: document.body, global: {plugins}})
    const target = () => document.querySelector<HTMLElement>("[data-card-target]")!
    // Vue ignores an event from the very millisecond its listener was attached.
    vi.advanceTimersByTime(1)
    return {wrapper, target}
}
const MOUNTS = `<CardTarget action label="Mounts" hint="docker, 14 min left" @activate="run"><i>D</i><b>14m</b></CardTarget>`

describe("CardTarget", () => {
    describe("hover", () => {
        it("shows a hint after 350 ms, not earlier", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter")
            await wait(349)
            expect(tip()).toBeNull()
            await wait(1)
            expect(tip()!.textContent).toContain("Mounts")
            expect(tip()!.textContent).toContain("docker, 14 min left")
        })
        it("shows a rich preview after 650 ms, in place of the hint", async () => {
            const {target} = render(`<CardTarget action label="CPU" hint="1.35 of 2 cores">1.35<template #preview><figure>history</figure></template></CardTarget>`)
            pointer(target(), "pointerenter")
            await wait(649)
            expect(tip()).toBeNull()
            await wait(1)
            expect(tip()!.querySelector("figure")!.textContent).toBe("history")
        })
        it("ends with its target, before it opens and after", async () => {
            const shown = ref(true)
            const {target} = render(`<div><CardTarget v-if="shown" label="First" hint="one" /><CardTarget action label="Second" hint="two" /></div>`, {shown})
            const second = document.querySelectorAll<HTMLElement>("[data-card-target]")[1]!
            // Waiting to open: a target that left must not close the hint of another one.
            second.focus()
            await wait(0)
            expect(tip()!.textContent).toContain("two")
            pointer(target(), "pointerenter")
            await wait(200)
            shown.value = false
            await wait(400)
            expect(tip()?.textContent).toContain("two")
            // Open: a target that left must not answer the next Escape.
            shown.value = true
            await wait(1)
            pointer(target(), "pointerenter")
            await wait(350)
            expect(tip()!.textContent).toContain("one")
            shown.value = false
            await wait(1)
            expect(tip()).toBeNull()
            expect(key("Escape", document.body).defaultPrevented).toBe(false)
        })
        it("does not restart the delay between the parts of one target", async () => {
            const {target} = render(MOUNTS)
            const [first, second] = [...target().children]
            pointer(target(), "pointerenter")
            await wait(200)
            pointer(first!, "pointerout", {})
            pointer(second!, "pointerover", {})
            pointer(second!, "pointermove", {clientX: 40})
            await wait(150)
            expect(tip()).not.toBeNull()
        })
        it("starts over on the next target and shows one hint at a time", async () => {
            render(`<CardTarget action label="One" /><CardTarget action label="Two" />`)
            const [one, two] = document.querySelectorAll("[data-card-target]")
            pointer(one!, "pointerenter")
            await wait(200)
            pointer(one!, "pointerleave")
            pointer(two!, "pointerenter")
            await wait(200)
            expect(tip()).toBeNull()
            await wait(150)
            expect(tip()!.textContent).toBe("Two")
            ;(one as HTMLElement).focus()
            await nextTick()
            expect([...document.querySelectorAll('[role="tooltip"]')].map(t => t.textContent)).toEqual(["One"])
        })
        it("ignores touch hover and a pointer that enters while dragging", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter", touch)
            await wait(1000)
            expect(tip()).toBeNull()
            pointer(target(), "pointerenter", {buttons: 1})
            await wait(1000)
            expect(tip()).toBeNull()
        })
    })

    describe("cancellation", () => {
        function overlay(role: string) {
            const element = document.createElement("div")
            element.innerHTML = `<div role="${role}"></div>`
            document.body.append(element)
        }
        let top = 0
        const cancels: Record<string, (target: HTMLElement) => void> = {
            leave: target => pointer(target, "pointerleave"),
            "window blur": () => window.dispatchEvent(new Event("blur")),
            Escape: () => key("Escape", document.body),
            "a scroll that moves it": () => { top = 50; document.dispatchEvent(new Event("scroll")) },
            "a press": target => pointer(target, "pointerdown"),
            "an opened menu": () => overlay("menu"),
            "an opened dialog": () => overlay("dialog"),
        }
        beforeEach(() => {
            top = 0
            vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(() => new DOMRect(0, top, 10, 10))
        })
        it.each(Object.keys(cancels))("%s cancels a pending hint and closes an open one", async name => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter")
            await wait(200)
            cancels[name]!(target())
            await wait(1000)
            expect(tip()).toBeNull()

            top = 0
            pointer(target(), "pointerup")
            pointer(target(), "pointerleave")
            pointer(target(), "pointerenter")
            await wait(350)
            expect(tip()).not.toBeNull()
            cancels[name]!(target())
            await wait(0)
            expect(tip()).toBeNull()
        })
        it("keeps the hint while something else scrolls", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter")
            await wait(350)
            document.dispatchEvent(new Event("scroll"))
            await wait(0)
            expect(tip()).not.toBeNull()
        })
        it("keeps a focus hint through the scroll that brings the target into view, not later ones", async () => {
            const {target} = render(MOUNTS)
            target().focus()
            top = 50
            document.dispatchEvent(new Event("scroll"))
            await wait(200)
            expect(tip()).not.toBeNull()
            top = 90
            document.dispatchEvent(new Event("scroll"))
            await wait(0)
            expect(tip()).toBeNull()
        })
        it("removal cancels a pending hint and closes an open one", async () => {
            for (const delay of [200, 350]) {
                const {wrapper, target} = render(MOUNTS)
                pointer(target(), "pointerenter")
                await wait(delay)
                expect(tip() !== null).toBe(delay === 350)
                wrapper.unmount()
                await wait(1000)
                expect(tip()).toBeNull()
            }
        })
        it("navigation closes it", async () => {
            const page = {template: "<i />"}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: page}, {path: "/b", component: page}]})
            await router.push("/")
            const {target} = render(MOUNTS, {}, [router as never])
            pointer(target(), "pointerenter")
            await wait(350)
            expect(tip()).not.toBeNull()
            await router.push("/b")
            await wait(0)
            expect(tip()).toBeNull()
        })
        it("Escape dismisses only a pointer hint, but lets the card handle it from a focused control", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter")
            await wait(350)
            expect(key("Escape", document.body).defaultPrevented).toBe(true)
            target().focus()
            await nextTick()
            expect(tip()).not.toBeNull()
            expect(key("Escape").defaultPrevented).toBe(false)
            await nextTick()
            expect(tip()).toBeNull()
            expect(document.activeElement).toBe(target())
        })
        it("Escape in an open overlay stays that overlay's own while a pointer hint shows", async () => {
            const menu = document.createElement("div")
            menu.innerHTML = '<div role="menu"><button>Row</button></div>'
            document.body.append(menu)
            const {target} = render(MOUNTS)
            pointer(target(), "pointerenter")
            await wait(350)
            expect(tip()).not.toBeNull()
            expect(key("Escape", menu.querySelector("button")!).defaultPrevented).toBe(false)
            await nextTick()
            expect(tip()).toBeNull()
        })
    })

    describe("keyboard", () => {
        it("inspects at once on focus and stops on blur", async () => {
            const {target} = render(MOUNTS)
            target().focus()
            await nextTick()
            expect(tip()!.textContent).toContain("docker, 14 min left")
            target().blur()
            await nextTick()
            expect(tip()).toBeNull()
        })
        it("does not inspect on the focus a press causes", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerdown")
            target().focus()
            await nextTick()
            expect(tip()).toBeNull()
        })
    })

    describe("touch", () => {
        it("a tap activates once without inspecting", async () => {
            const run = vi.fn()
            const {target} = render(MOUNTS, {run})
            pointer(target(), "pointerdown", touch)
            await wait(100)
            pointer(target(), "pointerup", touch)
            click(target())
            await wait(1000)
            expect(run).toHaveBeenCalledTimes(1)
            expect(tip()).toBeNull()
        })
        it("a long press inspects, however late the release, and never clicks the target or an ancestor", async () => {
            const run = vi.fn()
            const surface = vi.fn()
            const {target} = render(`<div @click.capture="surface">${MOUNTS}</div>`, {run, surface})
            pointer(target(), "pointerdown", touch)
            await wait(499)
            expect(tip()).toBeNull()
            await wait(1)
            expect(tip()).not.toBeNull()
            expect(pointer(target(), "contextmenu", touch).defaultPrevented).toBe(true)
            await wait(5000)
            pointer(target(), "pointerup", touch)
            click(target().firstElementChild!)
            expect(run).not.toHaveBeenCalled()
            expect(surface).not.toHaveBeenCalled()
            expect(tip()).not.toBeNull()

            pointer(target(), "pointerdown", touch)
            pointer(target(), "pointerup", touch)
            click(target())
            await nextTick()
            expect(run).toHaveBeenCalledTimes(1)
            expect(tip()).toBeNull()
        })
        it("a press elsewhere closes what a long press opened", async () => {
            const {target} = render(MOUNTS)
            pointer(target(), "pointerdown", touch)
            await wait(500)
            pointer(target(), "pointerup", touch)
            pointer(document.body, "pointerdown", touch)
            await nextTick()
            expect(tip()).toBeNull()
        })
        it.each(["pointermove", "pointercancel"])("%s (a pan) neither inspects nor activates", async type => {
            const run = vi.fn()
            const {target} = render(MOUNTS, {run})
            pointer(target(), "pointerdown", touch)
            await wait(100)
            pointer(target(), type, {...touch, clientY: 40})
            await wait(1000)
            expect(tip()).toBeNull()
            if (type === "pointermove") {
                pointer(target(), "pointerup", touch)
                click(target())
                expect(run).not.toHaveBeenCalled()
            }
        })
        it("a target removed during a press takes the pending click with it", async () => {
            const surface = vi.fn()
            const {wrapper, target} = render(MOUNTS)
            const below = document.createElement("button")
            below.addEventListener("click", surface)
            document.body.append(below)
            pointer(target(), "pointerdown", touch)
            wrapper.unmount()
            await wait(1000)
            expect(tip()).toBeNull()
            pointer(below, "pointerup", touch)
            click(below)
            expect(surface).not.toHaveBeenCalled()
            pointer(below, "pointerdown", touch)
            click(below)
            expect(surface).toHaveBeenCalledTimes(1)
        })
    })

    it("a mouse drag that ends on the target does not activate it, a still click does", async () => {
        const run = vi.fn()
        const {target} = render(MOUNTS, {run})
        pointer(target(), "pointerdown")
        pointer(document.body, "pointermove", {clientX: 60, buttons: 1})
        pointer(target(), "pointerup")
        click(target())
        expect(run).not.toHaveBeenCalled()
        pointer(target(), "pointerdown")
        pointer(target(), "pointermove", {clientX: 3, buttons: 1})
        pointer(target(), "pointerup")
        click(target())
        expect(run).toHaveBeenCalledTimes(1)
    })

    describe("semantics", () => {
        it("keeps the name and description exact, open or closed", async () => {
            const {target} = render(MOUNTS)
            expect(target().tagName).toBe("BUTTON")
            expect(target().getAttribute("type")).toBe("button")
            expect(getByRole(document.body, "button", {name: "Mounts"})).toBe(target())
            expect(target().getAttribute("aria-description")).toBe("docker, 14 min left")
            target().focus()
            await nextTick()
            expect(tip()).not.toBeNull()
            expect(getByRole(document.body, "button", {name: "Mounts", description: "docker, 14 min left"})).toBe(target())
        })
        it("does not describe a target by its own name when there is nothing to add", async () => {
            const {target} = render(`<CardTarget action label="Inbox" />`)
            target().focus()
            await nextTick()
            expect(tip()!.textContent).toBe("Inbox")
            expect(target().hasAttribute("aria-describedby")).toBe(false)
            expect(target().hasAttribute("aria-description")).toBe(false)
        })
        it("is a real link for a route or a URL, whose modified clicks stay native", async () => {
            const page = {template: "<i />"}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: page}, {path: "/b", component: page}]})
            await router.push("/")
            const push = vi.spyOn(router, "push")
            render(`<CardTarget to="/b" label="Diff" /><CardTarget href="https://github.com/x/y/pull/7" target="_blank" rel="noopener" label="PR 7" />`, {}, [router as never])
            const [route, external] = document.querySelectorAll<HTMLAnchorElement>("a[data-card-target]")
            expect(route!.getAttribute("href")).toBe("/b")
            expect(click(route!, {ctrlKey: true}).defaultPrevented).toBe(false)
            expect(push).not.toHaveBeenCalled()
            expect(click(route!).defaultPrevented).toBe(true)
            expect(push).toHaveBeenCalledTimes(1)
            expect(external!.getAttribute("href")).toBe("https://github.com/x/y/pull/7")
            expect(external!.getAttribute("rel")).toBe("noopener")
        })
        it("offers no action where there is none, but can still be inspected", async () => {
            const {target} = render(`<CardTarget label="Children" hint="2 active of 5">2/5</CardTarget>`)
            expect(target().matches("a, button")).toBe(false)
            expect(target().hasAttribute("data-interactive")).toBe(false)
            target().focus()
            await nextTick()
            expect(getByRole(document.body, "img", {name: "Children"})).toBe(target())
            expect(tip()!.textContent).toContain("2 active of 5")
        })
        it("a disabled target refuses every activation and still explains itself", async () => {
            const run = vi.fn()
            render(`<CardTarget action disabled label="Attach" hint="Disabled for remote use" @activate="run" @click="run" @keydown.enter="run" />
                <CardTarget href="https://example.test" disabled label="PR" />`, {run})
            const [button, link] = document.querySelectorAll<HTMLElement>("[data-card-target]")
            expect(button!.getAttribute("aria-disabled")).toBe("true")
            expect(link!.hasAttribute("href")).toBe(false)
            click(button!)
            button!.focus()
            expect(key("Enter").defaultPrevented).toBe(true)
            expect(run).not.toHaveBeenCalled()
            await nextTick()
            expect(tip()!.textContent).toContain("Disabled for remote use")
        })
    })

    it("carries the panel's theme and display profile into the teleported hint", async () => {
        const {target} = render(`<section data-theme="dark" data-profile="eink">${MOUNTS}</section>`)
        target().focus()
        await nextTick()
        expect(tip()!.closest("section")).toBeNull()
        expect(tip()!.dataset).toMatchObject({theme: "dark", profile: "eink"})
    })

    describe("as a menu trigger", () => {
        const TEMPLATE = `<Menu label="Mount actions" :items="[{value: 'attach', label: 'Attach'}]">
            <template #trigger><CardTarget action label="Mounts" hint="All off">D</CardTarget></template></Menu>`
        const menu = () => document.querySelector('[role="menu"]')
        it("opens on a click, closes the hint, and takes focus back without another hint", async () => {
            const {target} = render(TEMPLATE)
            pointer(target(), "pointerenter")
            await wait(350)
            expect(tip()).not.toBeNull()
            target().focus()
            click(target())
            await wait(50)
            expect(menu()).not.toBeNull()
            expect(tip()).toBeNull()
            pointer(target(), "pointerenter")
            await wait(1000)
            expect(tip()).toBeNull()
            key("Escape")
            await wait(50)
            expect(menu()).toBeNull()
            expect(document.activeElement).toBe(target())
            expect(tip()).toBeNull()
        })
        it("does not open on a long press", async () => {
            const {target} = render(TEMPLATE)
            pointer(target(), "pointerdown", touch)
            await wait(600)
            pointer(target(), "pointerup", touch)
            click(target())
            await wait(50)
            expect(tip()!.textContent).toContain("All off")
            expect(menu()).toBeNull()
        })
    })
})
