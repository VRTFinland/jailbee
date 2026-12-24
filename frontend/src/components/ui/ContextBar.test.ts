import {flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it, vi} from 'vitest'
import {nextTick} from 'vue'
import {createMemoryHistory, createRouter} from 'vue-router'
import type {FollowShell, QuotaRow} from '../../protocol'
import ContextBar from './ContextBar.vue'
import contextBarSource from './ContextBar.vue?raw'
import {CONTEXT_SAMPLES} from './context-samples'

const inline = {stubs: {Teleport: true}}
const context = CONTEXT_SAMPLES.normal

const quota: QuotaRow = {agent: 'claude', account: 'work', display_label: 'work', group: null, repos: [], containers: ['box'], observed_at: new Date().toISOString(), windows: [{name: 'five_hour', used_percentage: 42, resets_at: '2099-01-01T00:00:00Z'}]}

describe('ContextBar quota tooltip', () => {
    it('opens cached quota on hover, refreshes once, then shows fresh values without a spinner', async () => {
        let complete!: (error: string | null) => void
        const cancel = vi.fn()
        const refreshQuota = vi.fn((done: typeof complete) => { complete = done; return cancel })
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, profile: 'claude', model: 'opus', quota: [quota], refreshQuota}})
        try {
            const runner = wrapper.get('button.quota-limits')
            await runner.trigger('mouseenter')
            const tip = () => document.querySelector('[role="tooltip"][data-quota-tooltip]')!
            expect(tip().textContent).toContain('42%')
            expect(tip().querySelector('[aria-label="Updating quota"]')).not.toBeNull()
            expect(runner.attributes('aria-describedby')).toBe(tip().id)
            await runner.trigger('focus')
            expect(refreshQuota).toHaveBeenCalledTimes(1)
            await wrapper.setProps({quota: [{...quota, windows: [{...quota.windows[0]!, used_percentage: 61}]}]})
            complete(null)
            await nextTick()
            expect(tip().textContent).toContain('61%')
            expect(tip().querySelector('[aria-label="Updating quota"]')).toBeNull()
            await runner.trigger('keydown', {key: 'Escape'})
            expect(tip()).toBeNull()
            expect(cancel).toHaveBeenCalled()
        } finally { wrapper.unmount() }
    })
    it('keeps cached values on failure and cancels callbacks on scope change, outside press and unmount', async () => {
        let complete!: (error: string | null) => void
        const cancel = vi.fn()
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, model: 'opus', quota: [quota], quotaKey: 'box/s1', refreshQuota: (done: typeof complete) => { complete = done; return cancel }}})
        try {
            await wrapper.get('button.quota-limits').trigger('click')
            complete('Quota unavailable')
            await nextTick()
            expect(document.querySelector('[data-quota-tooltip]')!.textContent).toContain('Quota unavailable')
            expect(document.querySelector('[data-quota-tooltip]')!.textContent).toContain('42%')
            expect(document.querySelector('[aria-label="Updating quota"]')).toBeNull()
            await wrapper.setProps({quotaKey: 'box/s2'})
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
            expect(cancel).toHaveBeenCalledTimes(1)
            const staleComplete = complete
            await wrapper.get('button.quota-limits').trigger('click')
            staleComplete('stale')
            await nextTick()
            expect(document.querySelector('[data-quota-tooltip]')!.textContent).not.toContain('stale')
            expect(document.querySelector('[aria-label="Updating quota"]')).not.toBeNull()
            document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
            await nextTick()
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
            await wrapper.get('button.quota-limits').trigger('click')
        } finally { wrapper.unmount() }
        expect(cancel).toHaveBeenCalledTimes(3)
        complete('late')
        await nextTick()
        expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
    })
    it('opens by keyboard focus and toggles by touch tap without a synthetic hover reopening it', async () => {
        const refreshQuota = vi.fn(() => () => {})
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, model: 'opus', quota: [quota], refreshQuota}})
        try {
            const runner = wrapper.get('button.quota-limits')
            await runner.trigger('focus')
            expect(document.querySelector('[data-quota-tooltip]')).not.toBeNull()
            await runner.trigger('blur')
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
            await runner.trigger('pointerdown', {pointerType: 'touch'})
            await runner.trigger('focus')
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
            await runner.trigger('mouseenter')
            await runner.trigger('click')
            expect(document.querySelector('[data-quota-tooltip]')).not.toBeNull()
            await runner.trigger('pointerdown', {pointerType: 'touch'})
            await runner.trigger('click')
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
            expect(refreshQuota).toHaveBeenCalledTimes(2)
        } finally { wrapper.unmount() }
    })
    it('keeps a hovered tooltip after runner blur and restores keyboard opening after an abandoned press', async () => {
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, model: 'opus', quota: [quota]}})
        try {
            const runner = wrapper.get('button.quota-limits')
            await runner.trigger('focus')
            document.querySelector('[data-quota-tooltip]')!.dispatchEvent(new Event('mouseenter'))
            await runner.trigger('blur')
            expect(document.querySelector('[data-quota-tooltip]')).not.toBeNull()
            const tooltip = document.querySelector<HTMLElement>('[data-quota-tooltip]')!
            await runner.trigger('blur', {relatedTarget: tooltip})
            tooltip.focus()
            expect(document.activeElement).toBe(tooltip)
            document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
            await nextTick()
            await runner.trigger('pointerdown', {pointerType: 'mouse'})
            document.body.dispatchEvent(new Event('pointerup', {bubbles: true}))
            await runner.trigger('focus')
            expect(document.querySelector('[data-quota-tooltip]')).not.toBeNull()
        } finally { wrapper.unmount() }
    })
    it('lets the pointer move into the tooltip and inherits its nearest theme and profile', async () => {
        vi.useFakeTimers()
        const host = document.createElement('div')
        host.dataset.theme = 'dark'; host.dataset.profile = 'eink'; document.body.append(host)
        const wrapper = mount(ContextBar, {attachTo: host, props: {context, model: 'opus', quota: [quota]}})
        try {
            await wrapper.get('button.quota-limits').trigger('mouseenter')
            await wrapper.get('button.quota-limits').trigger('mouseleave')
            const tip = document.querySelector<HTMLElement>('[data-quota-tooltip]')!
            tip.dispatchEvent(new Event('mouseenter'))
            await vi.advanceTimersByTimeAsync(300)
            expect(document.body.contains(tip)).toBe(true)
            expect(tip.dataset.theme).toBe('dark')
            expect(tip.dataset.profile).toBe('eink')
            document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
            await nextTick()
            expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
        } finally { wrapper.unmount(); host.remove(); vi.useRealTimers() }
    })
})

describe('ContextBar subagent popover', () => {
    it('links ordered live and finished rows, ticks, and closes on escape or outside', async () => {
        vi.useFakeTimers()
        vi.setSystemTime(new Date('2026-12-11T12:01:00Z'))
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/repos/:prefix/sessions/:agent/:sessionId/subagents/:agentId', name: 'subagent', component: {template: '<div />'}}]})
        const agents = [
            {agent_id: 'done', agent_type: 'Plan', description: 'Finished task', started_at: '2026-12-11T12:00:00Z', ended_at: '2026-12-11T12:00:20Z', status: 'finished' as const},
            {agent_id: 'live', agent_type: 'Explore', description: 'Live task', started_at: '2026-12-11T12:00:00Z', status: 'running' as const},
        ]
        const wrapper = mount(ContextBar, {attachTo: document.body, global: {plugins: [router]}, props: {context, agentState: 'busy', subagents: agents, subagentRoute: {prefix: 'repo', agent: 'claude', sessionId: 'session'}}})
        try {
            await wrapper.get('button[aria-label*="working"]').trigger('click')
            await nextTick()
            const links = [...document.querySelectorAll<HTMLAnchorElement>('.subagent-row')]
            expect(links.map(link => link.textContent)).toEqual([expect.stringContaining('Live task')])
            expect(links[0]!.getAttribute('href')).toBe('/repos/repo/sessions/claude/session/subagents/live')
            expect(links[0]!.textContent).toContain('1m')
            await vi.advanceTimersByTimeAsync(2000)
            expect(links[0]!.textContent).toContain('1m 2s')
            document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
            await nextTick()
            expect(document.querySelector('.subagent-row')).toBeNull()
        } finally { wrapper.unmount(); vi.useRealTimers() }
    })
    it('places the subagent popover above the activity indicator', async () => {
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, agentState: 'busy', subagents: [{agent_id: 'a', agent_type: 'Explore', description: 'Find files', started_at: '2026-12-11T12:00:00Z', status: 'running'}]}})
        try {
            await wrapper.get('button[aria-label*="working"]').trigger('click')
            await nextTick()
            expect(document.querySelector('[role="menu"]')?.getAttribute('data-side')).toBe('top')
            expect(document.querySelector('[role="menu"]')?.getAttribute('aria-label')).toBe('Subagents')
        } finally { wrapper.unmount() }
    })
    it('keeps finished-only entries accessible and closes after a link', async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/repos/:prefix/sessions/:agent/:sessionId/subagents/:agentId', name: 'subagent', component: {template: '<div />'}}]})
        const wrapper = mount(ContextBar, {attachTo: document.body, global: {plugins: [router]}, props: {context, agentState: 'idle', subagents: [{agent_id: 'done', agent_type: 'Plan', description: 'Finished task', started_at: '2026-12-11T12:00:00Z', ended_at: '2026-12-11T12:00:20Z', status: 'finished'}], subagentRoute: {prefix: 'repo', agent: 'claude', sessionId: 'session'}}})
        try {
            await wrapper.get('button[aria-label="idle"]').trigger('click')
            await nextTick()
            expect(document.querySelector('.subagent-row')).toBeNull()
            const completed = document.querySelector<HTMLElement>('[role="menuitem"][aria-expanded="false"]')!
            expect(completed.textContent).toBe('Completed (1)')
            completed.click()
            await nextTick()
            expect(document.querySelector('.subagent-row')?.textContent).toContain('Finished task')
            ;(document.querySelector('.subagent-row') as HTMLElement).click()
            await vi.waitFor(() => expect(document.querySelector('.subagent-row')).toBeNull())
        } finally { wrapper.unmount() }
    })
    it('resets the popover when a live update clears the list', async () => {
        const subagents = [{agent_id: 'a', agent_type: 'Explore', description: 'Find files', started_at: '2026-12-11T12:00:00Z', status: 'running' as const}]
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, agentState: 'busy', subagents}})
        try {
            await wrapper.get('button[aria-label*="working"]').trigger('click')
            expect(document.body.textContent).toContain('Find files')
            await wrapper.setProps({subagents: []})
            expect(document.querySelector('[role="menu"]')).toBeNull()
            await wrapper.setProps({subagents})
            const trigger = wrapper.get('button[aria-label*="working"]')
            expect(trigger.attributes('aria-expanded')).toBe('false')
            expect(document.querySelector('[role="menu"]')).toBeNull()
            await trigger.trigger('click')
            expect(document.body.textContent).toContain('Find files')
        } finally { wrapper.unmount() }
    })
})

describe('ContextBar (bottom-panel strip)', () => {
    it('shows only the running subagent count on the activity LED', async () => {
        const agents = [
            {agent_id: 'a', agent_type: 'Explore', description: 'Find files', started_at: '2026-12-11T12:00:00Z', status: 'running' as const},
            {agent_id: 'b', agent_type: 'Explore', description: 'Read files', started_at: '2026-12-11T12:00:00Z', status: 'running' as const},
            {agent_id: 'c', agent_type: 'Review', description: 'Review', started_at: '2026-12-11T12:00:00Z', status: 'finished' as const, ended_at: '2026-12-11T12:01:00Z'},
        ]
        const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: 'busy', subagents: agents}})
        const led = wrapper.get('.activity-led')
        expect(led.attributes('aria-label')).toContain('2 subagents running')
        expect(led.attributes('title')).toContain('2 subagents running')
        expect(wrapper.find('.subagent-count').exists()).toBe(false)
        expect(led.find('.subagent-ring').exists()).toBe(true)
        await wrapper.setProps({agentState: 'error:rate limit'})
        expect(led.attributes('data-shape')).toBe('square')
        expect(led.find('.subagent-ring').exists()).toBe(true)
        await wrapper.setProps({agentState: 'busy'})
        await wrapper.setProps({subagents: [agents[2]!]})
        expect(led.find('.subagent-ring').exists()).toBe(false)
        expect(led.attributes('aria-label')).toBe('working')
        wrapper.unmount()
    })
    it('shows profile and model, or only model when profile is unknown', async () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context, profile: 'codex', model: 'opus'}})
        expect(wrapper.get('.runner-label').text()).toBe('codex · opus')
        expect(wrapper.get('.runner-profile').text()).toContain('codex')
        await wrapper.setProps({profile: null})
        expect(wrapper.get('.runner-label').text()).toBe('opus')
        expect(wrapper.find('.runner-profile').exists()).toBe(false)
    })
    it('lays the context figure and runner over the same track while the cache is warm', () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context, cache: 'warm', cacheAge: 30, profile: 'codex', model: 'opus'}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('62')
        expect(bar.attributes('data-cache')).toBe('warm')
        expect(wrapper.get('.context-fill').attributes('style')).toContain('width: 62%')
        expect(wrapper.find('.cache-icon').exists()).toBe(false)
        expect(bar.text()).toBe('124k / 200k')
        expect(bar.element.closest('.ui-load-track')?.contains(wrapper.get('button[aria-label="Runner codex · opus"]').element)).toBe(true)
        expect(bar.element.closest('.ui-load-track')?.contains(wrapper.get('.context-fill').element)).toBe(true)
    })
    it('marks a cooling cache with the hourglass and a cold one with the snowflake', () => {
        const cooling = mount(ContextBar, {global: inline, props: {context, cache: 'cooling', cacheAge: 250}})
        expect(cooling.get('[role="progressbar"]').attributes('data-cache')).toBe('cooling')
        expect(cooling.get('.cache-icon').text()).toContain('⧗')
        const cold = mount(ContextBar, {global: inline, props: {context, cache: 'cold', cacheAge: 3900}})
        expect(cold.get('[role="progressbar"]').attributes('data-cache')).toBe('cold')
        expect(cold.get('.cache-icon').text()).toContain('❆')
        expect(cold.get('.cache-icon').attributes('aria-hidden')).toBe('true')
    })
    it('words tokens, percentage, cache state and idle time in the tooltip', async () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context, cache: 'cooling', cacheAge: 250}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        await bar.trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Context 124k / 200k · 62 % · Normal Cache cooling · idle 4m 10s')
        expect(bar.attributes('aria-valuetext')).toBe('Context 124k / 200k · 62 % · Normal. Cache cooling, idle 4m 10s')
        await bar.trigger('mouseleave')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    })
    it('names a cold cache and its consequence, and a warm one plainly', async () => {
        const cold = mount(ContextBar, {global: inline, props: {context, cache: 'cold', cacheAge: 3900}})
        const warm = mount(ContextBar, {global: inline, props: {context, cache: 'warm', cacheAge: 30}})
        try {
            await cold.get('[role="progressbar"]').trigger('focus')
            expect(cold.get('[role="tooltip"]').text()).toContain('Cache cold · idle 1h 5m')
            await warm.get('[role="progressbar"]').trigger('click')
            expect(warm.get('[role="tooltip"]').text()).toContain('Cache warm')
            expect(warm.get('[role="tooltip"]').text()).not.toContain('idle')
        } finally { cold.unmount(); warm.unmount() }
    })
    it('still shows the context when the cache state is unknown', () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context}})
        expect(wrapper.get('[role="progressbar"]').attributes('data-cache')).toBeUndefined()
        expect(wrapper.find('.cache-icon').exists()).toBe(false)
    })
    it('shows a 1M session against its 1M window, not 200k', () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context: {...CONTEXT_SAMPLES.optimize, context_tokens: 397412, context_percent: 39}}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('39')
        expect(bar.attributes('aria-valuetext')).toBe('Context 397k / 1M · 39 % · Optimize: reached 300k tokens; a smaller context would be faster and cheaper')
        expect(bar.attributes('data-level')).toBe('optimize')
    })
    it.each([['normal', '124k / 200k', '62%'], ['warning', '143k / 200k Warn', '71%'], ['optimize', '300k / 1M Optimize', '30%'], ['pressure', '900k / 1M Pressure', '90%']] as const)('tells %s apart by a visible word as well as the fill', (sample, text, width) => {
        const wrapper = mount(ContextBar, {global: inline, props: {context: CONTEXT_SAMPLES[sample]}})
        expect(wrapper.get('.context-bar').text()).toBe(text)
        expect(wrapper.get('.context-strip').attributes('data-level')).toBe(sample)
        expect(wrapper.get('.context-fill').attributes('style')).toContain(`width: ${width}`)
    })
    it('shows unknown usage without inventing a percentage', async () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context: null}})
        expect(wrapper.text()).toContain('—')
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        expect(wrapper.get('[role="img"]').attributes('aria-label')).toBe('Context usage unknown')
        await wrapper.setProps({context: CONTEXT_SAMPLES.optimizeNoWindow})
        // The window is unknown, not the usage: the size and its urgency still show, without a fill.
        expect(wrapper.get('.context-bar').text()).toBe('320k / ? Optimize')
        expect(wrapper.find('.context-fill').exists()).toBe(false)
        expect(wrapper.get('[role="img"]').attributes('aria-label')).toContain('unknown window · Optimize')
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        await wrapper.setProps({context})
        expect(wrapper.find('button.runner-label').exists()).toBe(false)
    })
})


it.each([[63, 42, false], [42, 63, true], [80, 70, true], [63, 63, false]] as const)('shows weekly quota %i and five-hour quota %i only when relevant', (weekly, fiveHour, visible) => {
    const row = {...quota, current: true, windows: [{...quota.windows[0]!, name: 'seven_day', used_percentage: weekly}, {...quota.windows[0]!, used_percentage: fiveHour}]}
    const wrapper = mount(ContextBar, {global: inline, props: {context, quota: [{...row, current: false}, row]}})
    expect(wrapper.get('[data-window="seven_day"].ui-load-figure').text()).toBe(`7d ${weekly} %`)
    expect(wrapper.get('[data-window="seven_day"] b').text()).toBe(String(weekly))
    const short = wrapper.find('[data-window="five_hour"].ui-load-figure')
    expect(short.exists()).toBe(visible)
    if (visible) expect(short.text()).toBe(`5h ${fiveHour} %`)
    wrapper.unmount()
})

it('keeps unknown quota separate from an unrelated or expired account', () => {
    const window = {...quota.windows[0]!, name: 'seven_day', used_percentage: 99}
    const wrapper = mount(ContextBar, {global: inline, props: {context, quota: [{...quota, windows: [window]}, {...quota, current: true, windows: [{...window, resets_at: '2000-01-01T00:00:00Z'}]}]}})
    expect(wrapper.get('[data-window="seven_day"]').text()).toBe('7d —')
    wrapper.unmount()
})

it('shows cache minutes only for cooling or cold and uses bold figures', async () => {
    const wrapper = mount(ContextBar, {global: inline, props: {context, cache: 'cooling', cacheAge: 750}})
    expect(wrapper.get('.cache-icon').text()).toContain('12 min')
    expect(wrapper.get('.cache-icon b').text()).toBe('12')
    expect(wrapper.get('.context-value b').text()).toBe('124k')
    await wrapper.setProps({cache: 'warm'})
    expect(wrapper.find('.cache-icon').exists()).toBe(false)
})

it.each([
    ['busy', 'busy', 'working'], ['waiting', 'waiting', 'waiting for you'],
    ['idle', 'idle', 'idle'], ['error:rate limit', 'error', 'API error: rate limit'],
])('shows %s activity with its state and age without a menu', (state, tone, label) => {
    const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: state, agentAge: 120}})
    const led = wrapper.get(`[role="img"][aria-label="${label} · 2m"]`)
    expect(led.attributes('title')).toBe(`${label} · 2m`)
    expect(led.attributes('data-activity')).toBe(tone)
    expect(led.classes()).toContain('ui-load-figure')
    expect(wrapper.find('[aria-haspopup]').exists()).toBe(false)
    wrapper.unmount()
})


it.each([true, false])('opens activity details by keyboard and tap (known context: %s)', async known => {
    const wrapper = mount(ContextBar, {global: inline, props: {context: known ? context : null, agentState: 'waiting', agentAge: 180}})
    try {
        const figure = wrapper.get('.context-bar[tabindex="0"]')
        const spoken = figure.attributes(known ? 'aria-valuetext' : 'aria-label')
        expect(spoken).toContain('Agent: waiting for you · 3m')
        await figure.trigger('focus')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Agent: waiting for you · 3m')
        await figure.trigger('keydown', {key: 'Escape'})
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        // Touch focus must not make the first tap close the tooltip.
        await figure.trigger('focus')
        figure.element.dispatchEvent(new PointerEvent('click', {pointerType: 'touch'}))
        await nextTick()
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Agent: waiting for you · 3m')
        figure.element.dispatchEvent(new PointerEvent('click', {pointerType: 'touch'}))
        await nextTick()
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
})

it.each([['theme', 'eink'], ['profile', 'eink'], ['motion', 'reduce']] as const)('only pulses while motion is allowed (%s)', async (mode, value) => {
    let update: ((event: {matches: boolean}) => void) | undefined
    vi.stubGlobal('matchMedia', (media: string) => ({media, matches: false, addEventListener: (_name: string, listener: typeof update) => { if (media.includes('reduced-motion')) update = listener }, removeEventListener() {}}))
    const host = document.createElement('div')
    document.body.append(host)
    const wrapper = mount(ContextBar, {attachTo: host, props: {context, agentState: 'busy'}})
    const led = () => wrapper.get('[role="img"][aria-label="working"]')
    try {
        expect(led().attributes('data-pulse')).toBe('true')
        if (mode === 'motion') update?.({matches: true})
        else host.dataset[mode] = value
        await nextTick()
        await nextTick()
        expect(led().attributes('data-pulse')).toBeUndefined()
    } finally { wrapper.unmount(); host.remove(); vi.unstubAllGlobals() }
})

it('uses a distinct shape for an error even without color or motion', () => {
    const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: 'error:rate limit'}})
    try {
        const led = wrapper.get('[role="img"][aria-label="API error: rate limit"]')
        expect(led.attributes('data-shape')).toBe('square')
        expect(led.attributes('data-pulse')).toBeUndefined()
    } finally { wrapper.unmount() }
})


it('offers a model dialog without treating last confirmation as current or mixing it with quota', async () => {
    const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, model: 'opus', modelLabelKind: 'last-confirmed', changeModel: true, quota: [quota]}})
    try {
        const model = wrapper.get('button[aria-label="Change model (last dashboard-confirmed model: opus)"]')
        expect(model.attributes('aria-haspopup')).toBe('dialog')
        expect(model.text()).toContain('Last: opus')
        await model.trigger('focus')
        expect(document.querySelector('[role="tooltip"]')?.textContent).toContain('Last dashboard-confirmed model opus')
        await model.trigger('click')
        expect(wrapper.emitted('changeModel')).toEqual([[model.element]])
        expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
        await wrapper.get('button[aria-label="Account quota"]').trigger('click')
        expect(document.querySelector('[data-quota-tooltip]')).not.toBeNull()
        expect(wrapper.emitted('changeModel')).toHaveLength(1)
        await wrapper.setProps({changeModel: false, model: 'haiku', modelLabelKind: 'transcript'})
        const history = wrapper.get('button[aria-label="Last transcript model: haiku"]')
        expect(history.attributes('aria-haspopup')).toBeUndefined()
        await history.trigger('click')
        expect(wrapper.emitted('changeModel')).toHaveLength(1)
    } finally { wrapper.unmount() }
})

it('shows runner details on the model, not account quota', async () => {
    const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, agent: 'claude', profile: 'codex', model: 'jb.codex.capable'}})
    try {
        const runner = wrapper.get('.runner-label')
        await runner.trigger('focus')
        const tip = document.querySelector('[role="tooltip"]')!
        expect(tip.textContent).toContain('Agent claude')
        expect(tip.textContent).toContain('profile codex')
        expect(tip.textContent).toContain('jb.codex.capable')
        expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
        await runner.trigger('keydown', {key: 'Escape'})
        expect(document.body.contains(tip)).toBe(false)
    } finally { wrapper.unmount() }
})

it('places the context tooltip at the pointer or focused figure and keeps it inside the viewport', async () => {
    vi.stubGlobal('innerWidth', 320)
    vi.stubGlobal('innerHeight', 240)
    let top = 120
    const bounds = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        return this.getAttribute('role') === 'tooltip'
            ? new DOMRect(0, 0, 110, 40)
            : new DOMRect(12, top, 100, 12)
    })
    const wrapper = mount(ContextBar, {attachTo: document.body, props: {context}})
    const figure = wrapper.get('[role="progressbar"]')
    const position = () => {
        const tip = document.querySelector<HTMLElement>('[role="tooltip"]')!
        expect(figure.attributes('aria-describedby')).toBe(tip.id)
        return [tip.style.left, tip.style.top]
    }
    try {
        await figure.trigger('mouseenter', {clientX: 75})
        await vi.waitFor(() => expect(position()).toEqual(['75px', '76px']))
        await figure.trigger('mouseleave')
        await figure.trigger('focus')
        await vi.waitFor(() => expect(position()).toEqual(['12px', '76px']))
        await figure.trigger('blur')
        top = 10
        await figure.trigger('mouseenter', {clientX: 280})
        await vi.waitFor(() => expect(position()).toEqual(['202px', '26px']))
        const composerEscape = vi.fn()
        document.body.addEventListener('keydown', composerEscape, {once: true})
        const escape = () => document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}))
        expect(escape()).toBe(false)
        expect(composerEscape).not.toHaveBeenCalled()
        await nextTick()
        expect(document.querySelector('[role="tooltip"]')).toBeNull()
        expect(escape()).toBe(true)
        expect(composerEscape).toHaveBeenCalledOnce()
    } finally { wrapper.unmount(); bounds.mockRestore(); vi.unstubAllGlobals() }
})

it('keeps the runner details open on the first touch tap after focus', async () => {
    const wrapper = mount(ContextBar, {global: inline, props: {context, model: 'jb.codex.capable'}})
    const runner = wrapper.get('button.runner-label')
    const tap = async () => {
        runner.element.dispatchEvent(Object.assign(new MouseEvent('click', {bubbles: true}), {pointerType: 'touch'}))
        await nextTick()
    }
    try {
        await runner.trigger('focus')
        await tap()
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Model jb.codex.capable')
        await tap()
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
})

describe('ContextBar shells', () => {
    const shell = (fields: Partial<FollowShell> & Pick<FollowShell, 'task_id'>): FollowShell => ({call_id: `call-${fields.task_id}`, kind: 'background', description: '', command: 'true', started_at: '2026-12-11T12:00:00Z', status: 'running', ...fields})
    const subagent = {agent_id: 'a', agent_type: 'Explore', description: 'Find files', started_at: '2026-12-11T12:00:00Z', status: 'running' as const}

    it('draws a dashed ring only while a shell runs, and outside the subagent ring', async () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: 'busy', shells: [shell({task_id: 'b1'})]}})
        try {
            const led = () => wrapper.get('.activity-led')
            expect(led().find('.shell-ring').exists()).toBe(true)
            expect(led().find('.subagent-ring').exists()).toBe(false)
            await wrapper.setProps({subagents: [subagent]})
            expect(led().findAll('span[aria-hidden="true"]').map(span => span.classes()[0])).toEqual(['subagent-ring', 'shell-ring', 'activity-dot'])
            await wrapper.setProps({subagents: [], shells: [shell({task_id: 'b1', status: 'finished', ended_at: '2026-12-11T12:00:20Z', outcome: 'completed', exit_code: 0})]})
            expect(led().find('.shell-ring').exists()).toBe(false)
        } finally { wrapper.unmount() }
    })

    it('gives the shell state its ring without parsed rows', async () => {
        const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: 'shell'}})
        try {
            const led = wrapper.get('.activity-led')
            expect(led.find('.shell-ring').exists()).toBe(true)
            expect(led.attributes('aria-label')).toBe('shell · shell running')
            expect(led.attributes('title')).toBe('shell · shell running')
            await wrapper.setProps({agentState: 'idle'})
            expect(wrapper.get('.activity-led').find('.shell-ring').exists()).toBe(false)
            expect(wrapper.get('.activity-led').attributes('aria-label')).toBe('idle')
        } finally { wrapper.unmount() }
    })

    it('counts running subagents and shells in the tooltip and accessible name', () => {
        const shells = [shell({task_id: 'b1'}), shell({task_id: 'm1', kind: 'monitor'}), shell({task_id: 'b2', status: 'finished', ended_at: '2026-12-11T12:00:20Z', outcome: 'failed', exit_code: 1})]
        const wrapper = mount(ContextBar, {global: inline, props: {context, agentState: 'busy', agentAge: 180, subagents: [subagent, {...subagent, agent_id: 'b'}], shells}})
        try {
            const led = wrapper.get('.activity-led')
            expect(led.attributes('aria-label')).toBe('working · 3m · 2 subagents running · 2 shells running')
            expect(led.attributes('title')).toBe('working · 3m · 2 subagents running · 2 shells running')
        } finally { wrapper.unmount() }
    })

    it('shows inline details for a shell when its exact tool call is unavailable', async () => {
        vi.useFakeTimers()
        vi.setSystemTime(new Date('2026-12-11T12:01:00Z'))
        const shells = [
            shell({task_id: 'b2', description: 'Run the Chrome suite', status: 'finished', ended_at: '2026-12-11T12:00:20Z', outcome: 'failed', exit_code: 2}),
            shell({task_id: 'm1', kind: 'monitor', description: 'wait for suite output', command: 'until grep -q passed out; do sleep 20; done'}),
            shell({task_id: 'toolu_x', kind: 'foreground', command: 'git status --short', started_at: '2026-12-11T12:00:30Z'}),
            shell({task_id: 'm0', kind: 'monitor', description: 'old watch', status: 'finished', ended_at: '2026-12-11T12:00:10Z', outcome: 'ended'}),
            shell({task_id: 'b3', description: 'Dev server', status: 'finished', ended_at: '2026-12-11T12:00:05Z', outcome: 'killed'}),
            shell({task_id: 'b4', description: 'Lint', status: 'finished', ended_at: '2026-12-11T12:00:05Z', outcome: 'completed', exit_code: 0}),
        ]
        const revealShell = vi.fn(async () => false)
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, agentState: 'idle', shells, revealShell}})
        try {
            await wrapper.get('button.activity-led').trigger('click')
            await nextTick()
            const menu = document.querySelector('[role="menu"][aria-label="Shells"]')!
            const items = () => [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]')]
            expect(items().map(row => row.textContent)).toEqual(['wait for suite output1m 0s', 'git status --short30s', 'Completed (4)'])
            items()[0]!.click()
            await flushPromises()
            expect(menu.querySelector('[role="status"]')?.textContent).toContain('until grep -q passed out')
            expect(menu.querySelector('[role="status"]')?.textContent).toContain('monitor · running · 1m')
            items()[2]!.click()
            await nextTick()
            items()[3]!.click()
            await flushPromises()
            expect(revealShell.mock.calls).toEqual([['call-m1'], ['call-b2']])
            const detail = menu.querySelector('[role="status"]')!
            expect(detail.textContent).toContain('true')
            expect(detail.textContent).toContain('background · failed (exit 2) · 20s')
            items()[2]!.click()
            await nextTick()
            expect(menu.querySelector('[role="status"]')).toBeNull()
            await vi.advanceTimersByTimeAsync(2000)
            expect(items()[0]!.textContent).toContain('1m 2s')
        } finally { wrapper.unmount(); vi.useRealTimers() }
    })

    it('puts all running work before folded history and reveals a shell by provider call ID', async () => {
        const revealShell = vi.fn(async () => true)
        const wrapper = mount(ContextBar, {attachTo: document.body, props: {context, agentState: 'busy', subagents: [{...subagent, status: 'finished'}], shells: [shell({task_id: 'b1', description: 'Suite'})], revealShell}})
        try {
            await wrapper.get('button.activity-led').trigger('click')
            const menu = document.querySelector('[role="menu"][aria-label="Agent activity"]')!
            const rows = [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]')]
            expect(rows.map(row => row.textContent)).toEqual([expect.stringContaining('Suite'), 'Completed (1)'])
            rows[1]!.click()
            await nextTick()
            expect(menu.textContent).toContain('Find files')
            rows[0]!.click()
            await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull())
            expect(revealShell).toHaveBeenCalledExactlyOnceWith('call-b1')
        } finally { wrapper.unmount() }
    })

    it('styles the shell ring for e-ink, forced colours and reduced motion', () => {
        const css = contextBarSource.slice(contextBarSource.indexOf('<style scoped>'))
        expect(css).toMatch(/\.shell-ring\s*\{[^}]*outline:\s*1px dashed/)
        expect(css).not.toMatch(/\.shell-ring[^{]*\{[^}]*animation/)
        for (const scope of ['@scope ([data-theme="eink"])', '@scope ([data-profile="eink"])']) {
            const block = css.slice(css.indexOf(scope), css.indexOf('}\n@', css.indexOf(scope)))
            expect(block).toMatch(/\.shell-ring\s*\{[^}]*outline-color:\s*var\(--md-indicator-surface\)/)
        }
        const forced = css.slice(css.indexOf('@media (forced-colors: active)'))
        expect(forced).toMatch(/\.shell-ring\s*\{[^}]*outline-color:\s*CanvasText/)
    })
})
