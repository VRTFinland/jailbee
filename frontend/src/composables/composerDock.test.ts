import {enableAutoUnmount, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {defineComponent, h, ref} from "vue"
import {useComposerDock} from "./composerDock"

enableAutoUnmount(afterEach)

function composerAt(top: number) {
    const composer = document.createElement("div")
    composer.className = "agent-composer"
    vi.spyOn(composer, "getBoundingClientRect").mockReturnValue({top} as DOMRect)
    return composer
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0))

function harness() {
    const view = document.createElement("main")
    document.body.append(view)
    const dock = ref(-1)
    const Host = defineComponent({
        setup() {
            const px = useComposerDock(() => view)
            return () => h("span", (dock.value = px.value))
        },
    })
    mount(Host)
    return {view, dock}
}

afterEach(() => {
    document.body.innerHTML = ""
    vi.restoreAllMocks()
})

describe("useComposerDock", () => {
    it("is 0 with no composer and follows one that renders later in the view", async () => {
        const {view, dock} = harness()
        expect(dock.value).toBe(0)
        view.append(composerAt(window.innerHeight - 90))
        await settle()
        expect(dock.value).toBe(90)
    })

    it("returns to 0 when the composer is removed", async () => {
        const {view, dock} = harness()
        const composer = composerAt(window.innerHeight - 90)
        view.append(composer)
        await settle()
        expect(dock.value).toBe(90)
        composer.remove()
        await settle()
        expect(dock.value).toBe(0)
    })

    it("releases the inset while the composer is collapsed and restores it when expanded", async () => {
        const {view, dock} = harness()
        const composer = composerAt(window.innerHeight - 90)
        view.append(composer)
        await settle()
        expect(dock.value).toBe(90)
        composer.classList.add('collapsed')
        await settle()
        expect(dock.value).toBe(0)
        composer.classList.remove('collapsed')
        await settle()
        expect(dock.value).toBe(90)
    })

    it("does not watch the rest of the document", async () => {
        const {dock} = harness()
        document.body.append(composerAt(window.innerHeight - 90))
        await settle()
        expect(dock.value).toBe(0)
    })
})
