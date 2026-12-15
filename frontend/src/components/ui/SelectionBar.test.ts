import {flushPromises, mount} from '@vue/test-utils'
import {getAllByRole, getByRole} from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import {afterEach, expect, it} from 'vitest'
import SelectionBar from './SelectionBar.vue'
import {menuLabel} from '../../test-data/contextMenus'

const mounted: ReturnType<typeof mount>[] = []
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); document.body.innerHTML = '' })
function render(actions: {verb: string; label: string; danger?: boolean; hotkey?: string}[]) {
    const wrapper = mount(SelectionBar, {props: {count: 2, actions}, attachTo: document.body})
    mounted.push(wrapper)
    return wrapper
}

it('shows up to two primary verbs by Start, Restart, Stop priority and keeps the whole bulk menu in More', async () => {
    const wrapper = render([
        {verb: 'destroy', label: 'Destroy…', danger: true},
        {verb: 'stop', label: 'Stop', hotkey: 'H'},
        {verb: 'git pull', label: 'Send commits to host'},
        {verb: 'restart', label: 'Restart'},
        {verb: 'start', label: 'Start'},
        {verb: 'snapshot', label: 'Snapshot'},
    ])
    const toolbar = getByRole(document.body, 'toolbar', {name: 'Selected containers'})
    expect(toolbar.textContent).toContain('2 selected')
    expect(getAllByRole(toolbar, 'button').map(button => button.textContent?.trim())).toEqual(['Start', 'Restart', 'More', ''])
    await wrapper.get('button[aria-label="Close selection"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
    const user = userEvent.setup()
    getByRole(toolbar, 'button', {name: 'More'}).focus()
    await user.keyboard('{Enter}')
    await flushPromises()
    const menu = getByRole(document.body, 'menu', {name: 'More selected container actions'})
    // Primary verbs too, as in the terminal's "N selected" list; each row carries its letter.
    expect(getAllByRole(menu, 'menuitem').map(menuLabel)).toEqual(['Stop', 'Send commits to host', 'Restart', 'Start', 'Snapshot', 'Destroy…'])
    expect(getByRole(menu, 'menuitem', {name: 'Stop'}).getAttribute('data-hotkey')).toBe('H')
    const destroy = getByRole(menu, 'menuitem', {name: 'Destroy…'})
    expect(destroy.getAttribute('data-variant')).toBe('danger')
    await user.click(destroy)
    expect(wrapper.emitted('select')).toEqual([['destroy']])
})

it('emits primary selections and keeps Destroy in More even without common verbs', async () => {
    const wrapper = render([{verb: 'stop', label: 'Stop'}, {verb: 'destroy', label: 'Destroy…', danger: true}])
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('select')).toEqual([['stop']])
    await wrapper.setProps({actions: [{verb: 'destroy', label: 'Destroy…', danger: true}, {verb: 'snapshot', label: 'Snapshot'}]})
    expect(getAllByRole(wrapper.element, 'button').map(button => button.textContent?.trim())).toEqual(['More', ''])
})

it('shows an explicit settled empty intersection without a More control', () => {
    const wrapper = render([])
    expect(wrapper.text()).toContain('No shared actions')
    expect(wrapper.find('[aria-haspopup="menu"]').exists()).toBe(false)
})
