import {mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import Field from "./Field.vue"

afterEach(() => vi.unstubAllGlobals())

describe("auto-growing field", () => {
    it("uses one row and keeps emitting intact multiline edits", async () => {
        const wrapper = mount(Field, {props: {label: "Message", multiline: true, autoGrow: true}})
        expect((wrapper.get('textarea').element as HTMLTextAreaElement).rows).toBe(1)
        await wrapper.get('textarea').setValue('first\nsecond')
        expect(wrapper.emitted('update:modelValue')).toEqual([['first\nsecond']])
        wrapper.unmount()
    })

    it("observes wrapping when enabled after mount and releases observation when disabled", async () => {
        const observe = vi.fn()
        const disconnect = vi.fn()
        vi.stubGlobal('ResizeObserver', class {
            observe = observe
            disconnect = disconnect
        })
        const wrapper = mount(Field, {props: {label: "Message", multiline: true}})
        expect(observe).not.toHaveBeenCalled()
        await wrapper.setProps({autoGrow: true})
        expect(observe).toHaveBeenCalledWith(wrapper.get('textarea').element)
        expect((wrapper.get('textarea').element as HTMLTextAreaElement).rows).toBe(1)
        await wrapper.setProps({autoGrow: false})
        expect(disconnect).toHaveBeenCalledOnce()
        expect((wrapper.get('textarea').element as HTMLTextAreaElement).style.height).toBe('')
        wrapper.unmount()
    })
})
