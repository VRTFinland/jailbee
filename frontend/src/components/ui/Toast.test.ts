import {mount} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import Toast from './Toast.vue'

describe('Toast', () => {
    it('shows a message without inventing detail and opens it', async () => {
        const wrapper = mount(Toast, {props: {kind: 'message', label: 'Review ready'}})
        expect(wrapper.text()).not.toContain('Failed')
        expect(wrapper.text()).not.toContain('Done')
        expect(wrapper.get('.toast').attributes('data-kind')).toBe('message')
        await wrapper.get('button:not([aria-label])').trigger('click')
        expect(wrapper.emitted('open')).toHaveLength(1)
        expect(wrapper.text()).toContain('Open')
    })
    it('explains unavailable menu actions without offering a nonexistent action', async () => {
        const wrapper = mount(Toast, {props: {kind: 'info', label: 'Unavailable action', detail: 'Open global config from a local terminal'}})
        expect(wrapper.text()).toContain('Open global config from a local terminal')
        expect(wrapper.text()).not.toContain('Done')
        expect(wrapper.findAll('button')).toHaveLength(1)
        await wrapper.get('button[aria-label="Close notification"]').trigger('click')
        expect(wrapper.emitted('close')).toHaveLength(1)
        expect(wrapper.emitted('open')).toBeUndefined()
    })

    describe('auto-close', () => {
        beforeEach(() => { vi.useFakeTimers() })
        afterEach(() => { vi.useRealTimers() })
        const toast = (duration?: number) => mount(Toast, {props: {kind: 'info', label: 'L', detail: 'D', expire: true, ...(duration === undefined ? {} : {duration})}})

        it('closes at 10 s by default and not before', () => {
            const wrapper = toast()
            vi.advanceTimersByTime(9999)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it.each([5000, 20000])('closes after its duration of %s ms', ms => {
            const wrapper = toast(ms)
            vi.advanceTimersByTime(ms - 1)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it('gives an in-place result a full display interval', async () => {
            const wrapper = mount(Toast, {props: {kind: 'running', label: 'Start container', expire: true}})
            vi.advanceTimersByTime(9000)
            await wrapper.setProps({kind: 'failed'})
            vi.advanceTimersByTime(9999)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it('stays open with an infinite duration', () => {
            const wrapper = toast(Infinity)
            vi.advanceTimersByTime(24 * 3600 * 1000)
            expect(wrapper.emitted('close')).toBeUndefined()
        })

        it('pauses on hover and focus and resumes with the remaining time', async () => {
            const wrapper = toast()
            vi.advanceTimersByTime(4000)
            await wrapper.get('.toast').trigger('pointerenter', {pointerType: 'mouse'})
            vi.advanceTimersByTime(60000)
            expect(wrapper.emitted('close')).toBeUndefined()
            await wrapper.get('.toast').trigger('pointerleave', {pointerType: 'mouse'})
            vi.advanceTimersByTime(5999)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it('pauses while focused', async () => {
            const wrapper = toast()
            await wrapper.get('.toast').trigger('focusin')
            vi.advanceTimersByTime(60000)
            expect(wrapper.emitted('close')).toBeUndefined()
            await wrapper.get('.toast').trigger('focusout')
            vi.advanceTimersByTime(10000)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })
    })
})
