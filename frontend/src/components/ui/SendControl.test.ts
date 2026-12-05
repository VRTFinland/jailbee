import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import SendControl from './SendControl.vue'

it('makes a busy phase reachable by keyboard and touch without retrying', async () => {
    const w = mount(SendControl, {props: {label: 'Send message: Waiting for transcript', description: 'Waiting for transcript', busy: true, disabled: true, iconOnly: true}})
    expect(w.attributes('tabindex')).toBe('0')
    expect(w.attributes('aria-label')).toBe('Send message: Waiting for transcript')
    await w.trigger('focusin')
    expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
    await w.trigger('focusout')
    await w.trigger('pointerup', {pointerType: 'touch'})
    expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
    expect(w.emitted('click')).toBeUndefined()
    expect(w.emitted('retry')).toBeUndefined()
    await w.trigger('keydown', {key: 'Escape'})
    expect(w.get('[role="tooltip"]').classes()).not.toContain('is-open')
    await w.setProps({busy: false, disabled: false, description: '', label: 'Send message'})
    expect(w.attributes('tabindex')).toBeUndefined()
    expect(w.find('[role="tooltip"]').exists()).toBe(false)
    w.unmount()
})

it('lets the busy phase replace stale error and armed chrome', async () => {
    const w = mount(SendControl, {props: {label: 'Sending…', description: 'Sending…', busy: true, disabled: true, iconOnly: true, armed: true, error: 'Old failure'}})
    expect(w.get('button').attributes('data-variant')).toBe('tonal')
    expect(w.get('[role="tooltip"]').text()).toBe('Sending…')
    expect(w.find('.error-badge').exists()).toBe(false)
    expect(w.classes()).not.toContain('armed')
    expect(w.classes()).not.toContain('unavailable')
    expect(w.find('.spinner').exists()).toBe(true)
    w.unmount()
})
