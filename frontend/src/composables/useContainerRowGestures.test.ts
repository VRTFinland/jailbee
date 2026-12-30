import {afterEach, expect, it, vi} from "vitest"
import {mount} from "@vue/test-utils"
import {defineComponent} from "vue"
import CardTarget from "../components/ui/CardTarget.vue"
import {useContainerRowGestures} from "./useContainerRowGestures"

afterEach(() => { vi.useRealTimers() })

it("a long press selects from the card's body but not from an inspect-only target", async () => {
    vi.useFakeTimers()
    const select = vi.fn()
    const wrapper = mount(defineComponent({components: {CardTarget},
        setup: () => useContainerRowGestures({row: {name: "x"}, selectionEnabled: true}, select),
        template: `<div @pointerdown="beginPress"><p>body</p><CardTarget label="Children"><b>2/5</b></CardTarget></div>`,
    }), {attachTo: document.body})
    const press = (selector: string) => wrapper.get(selector).trigger("pointerdown", {pointerType: "touch", button: 0})
    await press("b")
    await vi.advanceTimersByTimeAsync(1000)
    expect(select).not.toHaveBeenCalled()
    await press("p")
    await vi.advanceTimersByTimeAsync(1000)
    expect(select).toHaveBeenCalledTimes(1)
    wrapper.unmount()
})
