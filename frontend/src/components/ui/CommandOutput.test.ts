import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import CommandOutput from './CommandOutput.vue'

describe('command output', () => {
    it('links only HTTPS URLs while preserving mixed text as inert content', () => {
        const wrapper = mount(CommandOutput, {props: {progress: true, text: 'See https://example.com/pr/7, not http://example.com <script>'}})
        expect(wrapper.text()).toBe('See https://example.com/pr/7, not http://example.com <script>')
        expect(wrapper.findAll('a')).toHaveLength(1)
        expect(wrapper.get('a').attributes('href')).toBe('https://example.com/pr/7')
        expect(wrapper.find('script').exists()).toBe(false)
    })
})
