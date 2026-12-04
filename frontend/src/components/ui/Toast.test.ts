import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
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
})
