import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ContextMeter from './ContextMeter.vue'
import {compactNumber, contextSize} from './context'
import {CONTEXT_SAMPLES} from './context-samples'

describe('Context meter', () => {
    it('renders an accessible warning and a bounded meter', () => {
        const meter = mount(ContextMeter, {props: {context: CONTEXT_SAMPLES.warning}})
        expect(meter.text()).toContain('143k / 200k')
        expect(meter.get('[role="img"]').attributes('aria-label')).toBe('Context 143k, 71 percent, Warn: reached the 70% warning limit')
        expect(meter.get('.fill').attributes('style')).toContain('71%')
    })
    it('provides matching labels on both sides of the e-ink fill edge', () => {
        const meter = mount(ContextMeter, {props: {context: CONTEXT_SAMPLES.warning}})
        expect(meter.findAll('.track-label').map(label => label.text())).toEqual(['143k / 200k', '143k / 200k'])
        expect(meter.get('.fill').attributes('style')).toContain('71%')
    })
    it('shows an unknown window without a fabricated bar', () => {
        const meter = mount(ContextMeter, {props: {context: CONTEXT_SAMPLES.optimizeNoWindow}})
        expect(meter.text()).toBe('320kOptimizereached 300k tokens; a smaller context would be faster and cheaper')
        expect(meter.find('.track').exists()).toBe(false)
        expect(meter.attributes('aria-label')).toBe('Context 320k, Optimize: reached 300k tokens; a smaller context would be faster and cheaper')
    })
    it('shows the server percentage instead of recomputing one', () => {
        const meter = mount(ContextMeter, {props: {context: {...CONTEXT_SAMPLES.warning, context_percent: 12}}})
        expect(meter.get('.fill').attributes('style')).toContain('12%')
    })
    it('formats compact values for usage totals', () => {
        expect([compactNumber(999), compactNumber(143000), compactNumber(1200000)]).toEqual(['999', '143k', '1.2M'])
        expect([compactNumber(999e12), compactNumber(1e15), compactNumber(1.2345e119)]).toEqual(['999T', '1e15', '1e119'])
    })
    it('never rounds a context size up to a limit', () => {
        expect([999, 1000, 9990, 299999, 300000, 899999, 1000000, 1990000].map(contextSize)).toEqual(['999', '1k', '9.9k', '299k', '300k', '899k', '1M', '1.9M'])
    })
})
