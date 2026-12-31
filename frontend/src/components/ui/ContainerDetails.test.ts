import {mount} from '@vue/test-utils'
import {createMemoryHistory} from 'vue-router'
import {describe, expect, it} from 'vitest'
import {createAppRouter} from '../../router'
import type {ContainerDetailsView} from '../../protocol'
import ContainerDetails from './ContainerDetails.vue'
import {CONTEXT_SAMPLES} from './context-samples'

const details: ContainerDetailsView = {
    name: 'one', mode: 'clone', uptime_seconds: null, base_image: null, history: [],
    card: {sessions: [
        {agent: 'claude', state: 'busy', activity_age_seconds: 1, context: CONTEXT_SAMPLES.warning},
        {agent: 'other', state: 'idle', activity_age_seconds: null},
    ], cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}},
}

describe('container token details', () => {
    it('renders an inspectable rate in tokens per second', async () => {
        const value = {...details, history: [
            {at: '2026-01-01T00:00:00Z', cpu_percent: null, memory_bytes: null, fresh_tokens: 100},
            {at: '2026-01-01T00:00:10Z', cpu_percent: null, memory_bytes: null, fresh_tokens: 200, fresh_token_delta: 100},
        ], card: {...details.card, fresh_tokens: 200}}
        const view = mount(ContainerDetails, {props: {details: value, fields: ['tokens']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(view.find('[aria-label="Token rate history, 2 samples. Use arrow keys to inspect."]').exists()).toBe(true)
        expect(view.text()).toContain('10 tok/s')
        expect(view.text()).not.toContain('limit host')
        await view.get('summary').trigger('click')
        expect(view.text()).toContain('10 tok/s')
    })
    it('shows independent fresh and cache totals when enabled', () => {
        const value = {...details, card: {...details.card, fresh_tokens: 1200000, cache_read_tokens: 150000}}
        const view = mount(ContainerDetails, {props: {details: value, fields: ['tokens']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(view.text()).toContain('1.2M fresh · 150k cache read')
        expect(view.find('[aria-label="Fresh tokens 1200000, cache-read tokens 150000"]').exists()).toBe(true)
    })
})

describe('container sessions', () => {
    const text = (sessions: ContainerDetailsView['card']['sessions'], known: boolean) => mount(ContainerDetails, {props: {
        details: {...details, card: {...details.card, sessions, sessions_known: known}}, fields: ['agent']}, global: {plugins: [createAppRouter(createMemoryHistory())]}}).get('[data-section="sessions"]').text()
    it('tells agents that could not be read from none', () => {
        expect(text([], true)).toContain('No live sessions')
        expect(text([], false)).not.toContain('No live sessions')
        expect(text([], false)).toContain('Sessions unknown')
        expect(text(details.card.sessions, true)).not.toContain('may be more')
        expect(text(details.card.sessions, false)).toContain('there may be more sessions')
    })
})

describe('container context details', () => {
    it('shows known usage and names unknown usage even when agent activity is disabled', () => {
        const view = mount(ContainerDetails, {props: {details, fields: ['context']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(view.findAll('[role="img"]')).toHaveLength(1)
        expect(view.get('[role="img"]').attributes('aria-label')).toBe('Context 143k, 71 percent, Warn: reached the 70% warning limit')
        expect(view.text()).toContain('143k / 200k')
        expect(view.text()).toContain('reached the 70% warning limit')
        const [measured, unmeasured] = view.findAll('[data-section="sessions"] li')
        expect(measured!.text()).not.toContain('Context usage unknown')
        expect(unmeasured!.text()).toContain('Context usage unknown')
    })
    it('hides context independently of agent activity', () => {
        const view = mount(ContainerDetails, {props: {details, fields: ['agent']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(view.find('[role="img"]').exists()).toBe(false)
    })
})

describe('container attention', () => {
    it('names conflicts that were not read among the details, not as something that needs attention', () => {
        const shown = (part: 'attention' | 'details', extra: object) => mount(ContainerDetails, {props: {details: {...details, card: {...details.card, ...extra}}, part}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(shown('attention', {conflicts_known: false}).find('[data-section="attention"]').exists()).toBe(false)
        expect(shown('details', {conflicts_known: false}).get('[data-section="git"]').text()).toContain('Merge conflicts unknown')
        expect(shown('details', {conflicts_known: true}).text()).not.toContain('Merge conflicts unknown')
        const open = {conflicts_known: false, warnings: [{kind: 'unresolved', label: 'Unresolved conflicts'}]}
        expect(shown('details', open).text()).not.toContain('Merge conflicts unknown')
        expect(shown('details', open).get('[data-section="git"]').text()).toContain('Whether a merge would conflict could not be read')
    })
    it('does not flag the baseline strict network as attention', () => {
        const value = {...details, card: {...details.card, network: 'strict' as const, inbox_unread: 0, warnings: []}}
        const view = mount(ContainerDetails, {props: {details: value, part: 'attention'}})
        expect(view.find('[data-section="attention"]').exists()).toBe(false)
        expect(view.find('[aria-label="Needs attention"]').exists()).toBe(false)
    })
    it('omits empty attention and shows network only in attention', () => {
        const empty = mount(ContainerDetails, {props: {details, part: 'attention'}})
        expect(empty.find('[data-section="attention"]').exists()).toBe(false)
        const value = {...details, card: {...details.card, network: 'loose' as const, inbox_unread: 2,
            exceptions: {loose: true, loose_seconds_left: null, mounts: [], egress: ['example.com']}}}
        const attention = mount(ContainerDetails, {props: {details: value, part: 'attention'}})
        const body = mount(ContainerDetails, {props: {details: value, part: 'details'}})
        expect(attention.text()).toContain('Network: loose, no expiry')
        expect(attention.text()).toContain('Inbox: 2 unread')
        expect(body.text()).not.toContain('Network:')
        expect(body.text()).toContain('example.com')
    })
})

describe('container details sections', () => {
    it('gives each shown section an address to navigate to', () => {
        const value = {...details, card: {...details.card, fresh_tokens: 10, network: 'loose' as const}}
        const view = mount(ContainerDetails, {props: {details: value}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const sections = view.findAll('[data-section]').map(section => [section.attributes('data-section'), section.attributes('id')])
        expect(sections).toEqual([
            ['sessions', 'container-one-sessions'], ['activity', 'container-one-activity'], ['tokens', 'container-one-tokens'],
            ['git', 'container-one-git'], ['metadata', 'container-one-metadata'], ['attention', 'container-one-attention'],
        ])
        expect(view.get('#container-one-attention').text()).toContain('Network: loose')
        view.unmount()
        const narrow = mount(ContainerDetails, {props: {details: value, fields: ['git']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(narrow.findAll('[data-section]').map(section => section.attributes('data-section'))).toEqual(['git'])
    })
})

describe('container prompt-cache details', () => {
    it('gives each session its cache state, exact age and model; nothing without a known event', () => {
        const value = {...details, card: {...details.card, sessions: [
            {agent: 'claude', state: 'waiting', activity_age_seconds: 250, cache_state: 'cooling' as const, cache_age_seconds: 252, model: 'claude-opus-4-1'},
            {agent: 'claude', state: 'idle', activity_age_seconds: 4000, cache_state: 'warm' as const, cache_age_seconds: 61, model: null},
            {agent: 'other', state: 'idle', activity_age_seconds: null},
        ]}}
        const view = mount(ContainerDetails, {props: {details: value, fields: ['agent']}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const items = view.findAll('[data-section="sessions"] li')
        expect(items[0]!.get('[data-cache]').attributes('data-cache')).toBe('cooling')
        expect(items[0]!.get('[data-cache]').text()).toBe('⧗ prompt cache cooling, last model call 4m 12s ago · claude-opus-4-1')
        expect(items[1]!.get('[data-cache]').text()).toBe('prompt cache warm, last model call 1m 1s ago')
        expect(items[2]!.find('[data-cache]').exists()).toBe(false)
    })
})

describe('container details pull request', () => {
    const withPr = (pr: {number: number; state: 'open'; slug?: string}) => mount(ContainerDetails, {props: {details: {...details, card: {...details.card, pr}}}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
    it('links the pull request to GitHub when the slug is known', () => {
        const link = withPr({number: 42, state: 'open', slug: 'acme/widgets'}).get('a.pr')
        expect(link.attributes('href')).toBe('https://github.com/acme/widgets/pull/42')
        expect(link.attributes('target')).toBe('_blank')
    })
    it('shows a plain number when the slug is unknown', () => {
        const view = withPr({number: 42, state: 'open'})
        expect(view.find('a.pr').exists()).toBe(false)
        expect(view.get('.pr').text()).toContain('#42')
    })
})
