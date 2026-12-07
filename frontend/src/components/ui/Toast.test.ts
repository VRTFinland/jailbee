import {mount} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import {reloadSettings, updateSettings} from '../../settings'
import Toast from './Toast.vue'

describe('Toast', () => {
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
        beforeEach(() => { vi.useFakeTimers(); reloadSettings() })
        afterEach(() => { vi.useRealTimers(); updateSettings({toastDuration: 10}) })
        const toast = () => mount(Toast, {props: {kind: 'info', label: 'L', detail: 'D', expire: true}})

        it('closes at 10 s by default and not before', () => {
            const wrapper = toast()
            vi.advanceTimersByTime(9999)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it.each([[5, 5000], [10, 10000], [20, 20000]] as const)('honours the %s s setting', (seconds, ms) => {
            updateSettings({toastDuration: seconds})
            const wrapper = toast()
            vi.advanceTimersByTime(ms - 1)
            expect(wrapper.emitted('close')).toBeUndefined()
            vi.advanceTimersByTime(1)
            expect(wrapper.emitted('close')).toHaveLength(1)
        })

        it('stays open with "Until dismissed"', () => {
            updateSettings({toastDuration: 'until-dismissed'})
            const wrapper = toast()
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
