import {flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it, vi} from 'vitest'
import QueueEntry from './QueueEntry.vue'

const entry = {entry_id: 1, argv: ['restart', 'alpha-one'], target: 'alpha-one', origin: 'Terminal dashboard', state: 'running', finished: false, output: 'first\nsecond\nthird\nfourth\n'}

describe('QueueEntry', () => {
    it('shows waiting for answer and reopens the pending question', async () => {
        const wrapper = mount(QueueEntry, {props: {entry: {...entry, state: 'awaiting'}, originLabel: 'Phone', question: 'Proceed?'}})
        expect(wrapper.text()).toContain('Waiting for answer')
        await wrapper.get('button[aria-label="Answer pending question: Proceed?"]').trigger('click')
        expect(wrapper.emitted('answer')).toHaveLength(1)
        await wrapper.setProps({entry, question: undefined})
        expect(wrapper.text()).not.toContain('Waiting for answer')
        expect(wrapper.find('button[aria-label^="Answer pending question"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('follows initially expanded output and layout resizes, stopping when collapsed or unmounted', async () => {
        const resized: ResizeObserverCallback[] = []
        const disconnect = vi.fn()
        vi.stubGlobal('ResizeObserver', class {
            constructor(callback: ResizeObserverCallback) { resized.push(callback) }
            observe() {}
            disconnect = disconnect
        })
        const wrapper = mount(QueueEntry, {props: {entry, originLabel: 'Phone', expanded: true}})
        try {
            const output = wrapper.get('pre').element
            Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 800})
            Object.defineProperty(output, 'clientHeight', {configurable: true, value: 200})
            await flushPromises()
            expect(output.scrollTop).toBe(800)
            expect(resized).toHaveLength(1)
            output.scrollTop = 0
            Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 1200})
            resized[0]!([], {} as ResizeObserver)
            expect(output.scrollTop).toBe(1200)
            await wrapper.setProps({expanded: false})
            output.scrollTop = 0
            resized[0]!([], {} as ResizeObserver)
            expect(output.scrollTop).toBe(0)
        } finally {
            wrapper.unmount()
            vi.unstubAllGlobals()
        }
        expect(disconnect).toHaveBeenCalled()
    })

    it('stops following output while the user has scrolled up and resumes at the bottom', async () => {
        const wrapper = mount(QueueEntry, {props: {entry, originLabel: 'Phone', expanded: true}})
        const output = wrapper.get('pre').element
        const geometry = (scrollHeight: number) => Object.defineProperty(output, 'scrollHeight', {configurable: true, value: scrollHeight})
        Object.defineProperty(output, 'clientHeight', {configurable: true, value: 200})
        geometry(800)
        await flushPromises()
        expect(output.scrollTop).toBe(800)
        output.scrollTop = 300
        await wrapper.get('pre').trigger('scroll')
        geometry(1000)
        await wrapper.setProps({entry: {...entry, output: entry.output + 'fifth\n'}})
        await flushPromises()
        expect(output.scrollTop).toBe(300)
        output.scrollTop = 800
        await wrapper.get('pre').trigger('scroll')
        geometry(1200)
        await wrapper.setProps({entry: {...entry, output: entry.output + 'fifth\nsixth\n'}})
        await flushPromises()
        expect(output.scrollTop).toBe(1200)
        wrapper.unmount()
    })

    it('shows command, target, origin and tail, and follows expanded output', async () => {
        const wrapper = mount(QueueEntry, {props: {entry, originLabel: 'Terminal dashboard'}})
        expect(wrapper.text()).toContain('restart alpha-one')
        expect(wrapper.text()).toContain('From Terminal dashboard')
        expect(wrapper.get('pre').text()).not.toContain('first')
        const output = wrapper.get('pre').element
        // jsdom has no layout; supply overflow geometry and observe the scroll write.
        Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 800})
        Object.defineProperty(output, 'clientHeight', {configurable: true, value: 200})
        await wrapper.get('button[aria-label="Show output for restart alpha-one"]').trigger('click')
        await flushPromises()
        expect(wrapper.get('pre').text()).toContain('first')
        expect(output.scrollTop).toBe(800)
        output.scrollTop = 0
        Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 1000})
        await wrapper.setProps({entry: {...entry, output: entry.output + 'fifth\n'}})
        await flushPromises()
        expect(wrapper.get('pre').text()).toContain('fifth')
        expect(output.scrollTop).toBe(1000)
        expect(wrapper.find('button[aria-label^="Dismiss"]').exists()).toBe(false)
        await wrapper.setProps({entry: {...entry, finished: true, state: 'failed', error: 'Failed to start'}})
        expect(wrapper.text()).toContain('Failed to start')
        await wrapper.get('button[aria-label="Dismiss restart alpha-one"]').trigger('click')
        expect(wrapper.emitted('dismiss')).toHaveLength(1)
        wrapper.unmount()
    })
})
