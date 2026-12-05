import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import CompactionDivider from './CompactionDivider.vue'

describe('CompactionDivider', () => {
    it.each([
        [{}, 'Context compacted'],
        [{trigger: 'manual'}, 'Context compacted · manual'],
        [{trigger: 'auto', preTokens: 218000, postTokens: 20000}, 'Context compacted · auto · 218k → 20k tokens'],
        [{preTokens: 0}, 'Context compacted · 0 tokens before'],
        [{postTokens: 12345}, 'Context compacted · 12.3k tokens after'],
    ])('names the known boundary facts without inventing missing counts', (props, label) => {
        const wrapper = mount(CompactionDivider, {props})
        expect(wrapper.get('[role="separator"]').attributes('aria-label')).toBe(label)
        expect(wrapper.text()).toBe(label)
    })
})
