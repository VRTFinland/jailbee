import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import {createMemoryHistory} from 'vue-router'
import {createAppRouter} from '../router'
import RepoList from './RepoList.vue'
import {CONTEXT_SAMPLES} from './ui/context-samples'

describe('RepoList session dots', () => {
    it('shows each session state, metadata and link in the AI column', () => {
        const sessions = [
            {agent: 'claude', session_id: 'one', state: 'busy', activity_age_seconds: 120, model: 'opus', context: CONTEXT_SAMPLES.optimize, cache_state: 'warm' as const},
            {agent: 'codex', session_id: 'two', state: 'waiting', activity_age_seconds: 5, cache_state: 'cold' as const},
            {agent: 'claude', session_id: 'three', state: 'idle', activity_age_seconds: 60, context: {...CONTEXT_SAMPLES.normal, context_tokens: 12000, context_window: null, context_percent: null}},
        ]
        const row = {name: 'alpha-1', short_name: '1', agent: 'waiting', state: 'Running', phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, cells: ['1', ''], card: {sessions, cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}}
        const view = {seq: 1, gathered_at: '2026-11-21T12:00:00Z', stale: false, stale_reason: null, columns: [{name: 'name', header: 'NAME'}, {name: 'agent_compact', header: 'AI'}], repos: [{prefix: 'alpha', containers: [row]}]}
        const wrapper = mount(RepoList, {props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const links = wrapper.get('tr[data-container="alpha-1"] td:nth-child(2)').findAll('a')
        expect(links).toHaveLength(3)
        const busy = links.find(link => link.attributes('href')?.includes('/claude/one'))!
        expect(busy.attributes('aria-label')).toContain('opus')
        expect(busy.attributes('title')).toContain('Context 30% Optimize')
        expect(busy.attributes('title')).toContain('warm')
        expect(busy.find('[data-activity="busy"]').exists()).toBe(true)
        expect(links.find(link => link.attributes('href')?.includes('/codex/two'))!.find('[data-activity="waiting"][data-cold]').exists()).toBe(true)
        expect(links.find(link => link.attributes('href')?.includes('/codex/two'))!.attributes('title')).toContain('Context unknown')
        const idle = links.find(link => link.attributes('href')?.includes('/claude/three'))!
        expect(idle.find('[data-activity="idle"]').exists()).toBe(true)
        expect(idle.attributes('title')).toContain('Context 12k tokens')
    })
})
