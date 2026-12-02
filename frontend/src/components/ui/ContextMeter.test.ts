import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ContextMeter from './ContextMeter.vue'
import {compactNumber} from './context'

describe('Context meter', () => {
    it('renders an accessible warning and a bounded meter', () => {
        const meter = mount(ContextMeter, {props: {context: {context_tokens: 143000, context_window: 200000, context_level: 'warn'}}})
        expect(meter.text()).toContain('143k / 200k')
        expect(meter.get('[role="img"]').attributes('aria-label')).toBe('Context 143k, 72 percent, warn')
        expect(meter.get('.fill').attributes('style')).toContain('72%')
    })
    it('provides matching labels on both sides of the e-ink fill edge', () => {
        const meter = mount(ContextMeter, {props: {context: {context_tokens: 143000, context_window: 200000, context_level: 'warn'}}})
        expect(meter.findAll('.track-label').map(label => label.text())).toEqual(['143k / 200k', '143k / 200k'])
        expect(meter.get('.fill').attributes('style')).toContain('72%')
    })
    it('shows an unknown window without a fabricated bar', () => {
        const meter = mount(ContextMeter, {props: {context: {context_tokens: 300000, context_window: null, context_level: 'high'}}})
        expect(meter.text()).toBe('300kHigh')
        expect(meter.find('.track').exists()).toBe(false)
        expect(meter.attributes('aria-label')).toContain('high')
    })
    it('formats compact values for usage totals', () => {
        expect([compactNumber(999), compactNumber(143000), compactNumber(1200000)]).toEqual(['999', '143k', '1.2M'])
    })
})
