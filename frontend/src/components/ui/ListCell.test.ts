import {flushPromises, mount} from '@vue/test-utils'
import {createMemoryHistory, createRouter} from 'vue-router'
import {describe, expect, it} from 'vitest'
import type {ContainerRow} from '../../protocol'
import ListCell from './ListCell.vue'

const row: ContainerRow = {
    name: 'work-main', short_name: 'main', state: 'Running', phase: null, agent: 'busy',
    depth: 0, orchestrator: true, child_count: 4, active_child_count: 2, child: null, cells: [],
    child_states: {working: 2, done: 2},
    card: {
        cpu: {percent: 142, limit_cores: 2, load_level: 'mid'},
        memory: {used_bytes: 512, limit_bytes: 1024, load_level: 'ok'},
        sessions: [{agent: 'claude', state: 'waiting', activity_age_seconds: 30, state_age_seconds: 720}],
        git: {ahead: 3, behind: 0, target: 'host', diff: '+9 -2', ref_label: 'vs host main'},
        pr: {number: 42, state: 'open', slug: 'example/widgets'},
    },
}
const cell = (column: string, text: string, info = row) => mount(ListCell, {props: {column, text, row: info}})

describe('ListCell', () => {
    it('tells agents that could not be read from none', () => {
        const info = (sessions: NonNullable<ContainerRow['card']>['sessions'], known: boolean) => ({...row, card: {...row.card!, sessions, sessions_known: known}})
        const stubs = {global: {stubs: {RouterLink: {template: '<a><slot /></a>'}}}}
        const shown = (item: ContainerRow, text = '—') => mount(ListCell, {props: {column: 'agent', text, row: item}, ...stubs})
        expect(shown(info([], true)).text()).toBe('—')
        const unknown = shown(info([], false))
        expect(unknown.text()).toBe('?')
        expect(unknown.get('a').attributes('aria-label')).toBe('Sessions unknown')
        const some = (known: boolean) => shown(info(row.card!.sessions, known)).get('.session-dot-target').attributes('aria-label')
        expect(some(true)).not.toContain('may be more')
        expect(some(false)).toContain('there may be more sessions')
    })

    it('opens the exceptions section from the list network egress link', async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/')
        const info = {...row, card: {...row.card!, exceptions: {loose: true, loose_seconds_left: null, mounts: [], egress: ['pypi.org']}}}
        const wrapper = mount(ListCell, {props: {column: 'network', text: 'loose', row: info, sectionLinks: true}, global: {plugins: [router]}})
        await wrapper.get('[data-exception="egress"]').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe('/containers/work-main?section=exceptions')
        expect(wrapper.emitted('section')?.[0]?.[0]).toBe('exceptions')
        wrapper.unmount()
    })

    it.each(['cpu', 'mem_pct'])('keeps the %s metric keyboard focus visible', (column) => {
        const wrapper = cell(column, '50%')
        const trigger = wrapper.get('[data-metric-trigger]')
        expect(trigger.attributes('tabindex')).toBe('0')
        expect(trigger.classes()).toContain('ui-focus-ring')
        wrapper.unmount()
    })

    it.each([['cpu', '142%·2', '71%', 'warn'], ['mem_pct', '50%', '50%', 'ok']])('shows %s capacity and load with its reading', (column, text, fill, level) => {
        const wrapper = cell(column, text)
        expect(wrapper.text()).toContain(text)
        expect(wrapper.get('[data-resource-bar]').attributes('data-level')).toBe(level)
        expect(wrapper.get('[data-resource-bar] > span').attributes('style')).toContain(`width: ${fill}`)
        wrapper.unmount()
    })

    it('marks a CPU reading over capacity as critical and caps the fill', () => {
        const wrapper = cell('cpu', '250%·2', {...row, card: {...row.card!, cpu: {percent: 250, limit_cores: 2, load_level: 'hi'}}})
        expect(wrapper.get('[data-resource-bar]').attributes('data-level')).toBe('crit')
        expect(wrapper.get('[data-resource-bar] > span').attributes('style')).toContain('width: 100%')
        wrapper.unmount()
    })

    it('does not present an unknown CPU reading as zero', () => {
        const wrapper = cell('cpu', '—', {...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: null}}})
        expect(wrapper.text()).toBe('—')
        expect(wrapper.find('[data-resource-bar]').exists()).toBe(false)
        wrapper.unmount()
    })

    it('shows session state and activity age in the dot tooltip', () => {
        const wrapper = cell('agent_compact', '◆30s')
        expect(wrapper.get('[role="img"]').attributes('title')).toContain('claude: waiting for you, 30s')
        wrapper.unmount()
    })

    it('keeps the complete process summary available when it is truncated', () => {
        const text = 'pytest x2, node, +3'
        const wrapper = cell('doing', text)
        expect(wrapper.get('[title]').attributes('title')).toBe(text)
        expect(wrapper.text()).toBe(text)
        wrapper.unmount()
    })

    it('shows a running icon with an accessible state name', () => {
        const wrapper = cell('state', '▶')
        expect(wrapper.get('[data-status="running"]').attributes('aria-label')).toBe('running')
        expect(wrapper.text()).toBe('')
        wrapper.unmount()
    })

    it('leaves a clean merge quiet and labels a conflict', () => {
        const wrapper = cell('conflict', 'ok')
        expect(wrapper.text()).toBe('')
        return wrapper.setProps({text: 'conflict'}).then(() => {
            expect(wrapper.get('[role="img"][aria-label="conflict"]').attributes('title')).toBe('conflict')
            expect(wrapper.text()).toBe('')
            wrapper.unmount()
        })
    })

    it('shows an unread merge prediction as unknown, not as a warning', () => {
        const wrapper = cell('conflict', '?')
        expect(wrapper.text()).toBe('?')
        expect(wrapper.get('[role="img"]').attributes('aria-label')).toBe('Merge conflicts unknown')
        expect(wrapper.find('[data-merge-warning]').exists()).toBe(false)
        wrapper.unmount()
    })

    it('tells the context of unread agents from none', () => {
        const none = (known: boolean) => cell('context', '—', {...row, card: {...row.card!, sessions: [], sessions_known: known, context: null}})
        const [read, unread] = [none(true), none(false)]
        expect(read.text()).toBe('—')
        expect(unread.text()).toBe('?')
        expect(unread.get('[role="img"]').attributes('aria-label')).toBe('Context unknown')
        read.unmount()
        unread.unmount()
    })

    it('links PRs without forgetting staged PR actions in the plain cell', () => {
        const wrapper = cell('pr', '#42 ✉2')
        expect(wrapper.get('a').attributes('href')).toBe('https://github.com/example/widgets/pull/42')
        expect(wrapper.get('a').attributes('aria-label')).toBe('Pull request 42: open')
        wrapper.unmount()
    })

    it('labels the number of pending outbox actions', () => {
        const wrapper = cell('outbox', '✉3')
        expect(wrapper.get('[aria-label="3 pending outbox actions"]').text()).toBe('3')
        wrapper.unmount()
    })

    it('keeps both signed worktree counts', () => {
        const wrapper = cell('wt', '+41 -9')
        expect(wrapper.get('[data-additions]').text()).toBe('+41')
        expect(wrapper.get('[data-deletions]').text()).toBe('-9')
        wrapper.unmount()
    })

    it('shows sync counts including zero in the card look', () => {
        const wrapper = cell('sync', 'host ↑3 ↓0 +9 -2')
        expect(wrapper.get('[aria-label]').attributes('aria-label')).toBe('Git vs host main: ahead 3, behind 0, diff +9 -2')
        expect(wrapper.text()).toContain('↑3')
        expect(wrapper.text()).toContain('↓0')
        expect(wrapper.text()).toContain('+9 -2')
        wrapper.unmount()
    })

    it('distinguishes no ahead commits from nonzero behind commits', () => {
        const ahead = cell('ahead_count', '0')
        const behind = cell('behind_count', '2')
        expect(ahead.text()).toBe('↑0')
        expect(behind.text()).toBe('↓2')
        ahead.unmount()
        behind.unmount()
    })

    it('shows the active share with a breakdown by orchestration state', () => {
        const wrapper = cell('children', '4')
        expect(wrapper.get('[title]').attributes('title')).toBe('2 active · 2 working · 2 done')
        expect(wrapper.text()).toBe('⎈ 2/4')
        wrapper.unmount()
    })

    it('shows unknown sync counts and the fallback mark', () => {
        const wrapper = cell('sync', '', {...row, card: {...row.card!, git: {ahead: null, behind: 0, target: 'host', fallback: true}}})
        expect(wrapper.text()).toContain('?↑?')
        expect(wrapper.text()).toContain('↓0')
        expect(wrapper.get('[data-fallback]').attributes('data-sync')).toBe('host')
        wrapper.unmount()
    })

    it('shows the PR state and unread inbox badge', () => {
        const pr = cell('pr', '#42')
        expect(pr.get('a').attributes('data-pr-state')).toBe('open')
        const inbox = cell('inbox', '3', {...row, card: {...row.card!, inbox_unread: 3}})
        expect(inbox.get('[aria-label="3 unread inbox messages"]').text()).toBe('3')
        expect(inbox.find('svg').exists()).toBe(true)
        pr.unmount()
        inbox.unmount()
    })

    it('preserves fallback text without interpreting it as HTML', () => {
        const wrapper = cell('future', '<b>value</b>')
        expect(wrapper.text()).toBe('<b>value</b>')
        expect(wrapper.find('b').exists()).toBe(false)
        wrapper.unmount()
    })
})
