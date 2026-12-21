import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import Disclosure from './Disclosure.vue'

it('joins the optional body when open without changing a summary-only disclosure', async () => {
    const joined = mount(Disclosure, {props: {label: 'Failed edit', error: true}, slots: {body: '<a href="#file">Edited file</a>'}})
    const button = joined.get('button')
    expect(button.text()).toContain('Failed edit')
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(joined.find('a').exists()).toBe(false)
    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(button.attributes('data-error')).toBe('true')
    expect(button.attributes('data-joined')).toBe('true')
    expect(joined.get('a').attributes('href')).toBe('#file')
    await button.trigger('click')
    expect(joined.find('a').exists()).toBe(false)
    expect(button.attributes('data-joined')).toBeUndefined()

    const standalone = mount(Disclosure, {props: {label: 'Details', open: true}})
    expect(standalone.get('button').attributes('aria-expanded')).toBe('true')
    expect(standalone.get('button').attributes('data-joined')).toBeUndefined()
})
