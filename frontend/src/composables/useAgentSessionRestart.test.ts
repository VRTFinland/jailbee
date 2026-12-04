import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {defineComponent} from 'vue'
import {createMemoryHistory} from 'vue-router'
import {createAppRouter} from '../router'
import {setToken} from '../api'
import {withDashboardMode} from '../test-http'
import {DASHBOARD, Dashboard} from '../dashboard'
import {useAgentSessionStart} from './useAgentSessionStart'

const sessionId = '11111111-1111-4111-8111-111111111111'
beforeEach(() => { setToken('tok'); vi.stubGlobal('fetch', withDashboardMode(vi.fn())) })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('reports a second start while the session list is loading', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise(() => {})))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="start({})">Start</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    await wrapper.get('button').trigger('click')
    expect(dashboard.state.actionNotice).toMatch(/already/i)
    wrapper.unmount()
})

it('reports a failed session list read without sending a start', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const start = vi.spyOn(dashboard, 'openAgentSession')
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="start({})">Start</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(dashboard.state.actionNotice).toMatch(/could not read/i)
    expect(start).not.toHaveBeenCalled()
    wrapper.unmount()
})

it('reports a restart without a session or menu', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({})">Restart</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    expect(dashboard.state.actionNotice).toMatch(/session is unavailable/i)
    wrapper.unmount()
})

it('reports a repeated restart and a refusal through shared feedback', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    let resolve!: (value: {reason: string}) => void
    const restart = vi.spyOn(dashboard, 'restartAgentSession').mockImplementation(() => new Promise(r => { resolve = r }))
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    await wrapper.get('button').trigger('click')
    expect(restart).toHaveBeenCalledTimes(1)
    expect(dashboard.state.actionNotice).toMatch(/already/i)
    resolve({reason: 'Not allowed'})
    await flushPromises()
    expect(dashboard.state.actionNotice).toBe('Not allowed')
    wrapper.unmount()
})

it('waits for successful restart and opens only the exact reported id, not another new session', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const restart = vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 7})
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    expect(restart).toHaveBeenCalledWith('alpha-1', 'old')
    // Even output alone is not consent/success; a deferred action may stay open.
    const output = JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'alpha-1', origin: '', state: 'running', finished: false, output}]
    await vi.advanceTimersByTimeAsync(1500)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: 'unrelated', live: true}]}), {status: 200})))
    dashboard.state.actionEntries[0]!.finished = true
    dashboard.state.actionEntries[0]!.status = 0
    await vi.advanceTimersByTimeAsync(1500)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    // The popup may disappear while its shared action completes.
    wrapper.unmount()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: sessionId, live: true}]}), {status: 200})))
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(`/repos/alpha/sessions/claude/${sessionId}`)
    wrapper.unmount()
})

it.each(['disappeared', 'disconnected'])('stops following when the action %s', async (cause) => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 9})
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button><p>{{starting}} {{notice}}</p>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    dashboard.state.actionEntries = [{entry_id: 9, argv: [], target: 'alpha-1', origin: '', state: 'running', finished: false}]
    await vi.advanceTimersByTimeAsync(120_000)
    expect(wrapper.text()).toContain('true')
    if (cause === 'disappeared') dashboard.state.actionEntries = []
    else dashboard.state.connected = false
    await vi.advanceTimersByTimeAsync(15_000)
    expect(wrapper.text()).toContain('false')
    expect(wrapper.text()).toMatch(/check|connection/i)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    wrapper.unmount()
})

it.each(['confirmation', 'registration'])('does not navigate after leaving the source view during %s, even if it is revisited', async (phase) => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 7})
    const router = createAppRouter(createMemoryHistory())
    const source = '/repos/alpha/sessions/claude/old'
    await router.push(source)
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button><p>{{notice}}</p>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'alpha-1', origin: '', state: 'running', finished: false}]
    const output = JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})
    if (phase === 'registration') {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: []}), {status: 200})))
        Object.assign(dashboard.state.actionEntries[0]!, {finished: true, status: 0, output})
        await vi.advanceTimersByTimeAsync(1500)
    }
    await router.push('/repos/alpha')
    await router.push(source)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: sessionId, live: true}]}), {status: 200})))
    Object.assign(dashboard.state.actionEntries[0]!, {finished: true, status: 0, output})
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(source)
    expect(wrapper.text()).toContain('Session restarted')
    expect(wrapper.vm.starting).toBe(false)
    wrapper.unmount()
})

it('does not navigate on a declined or failed action even if it has result-like output', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 8})
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button><p>{{notice}}</p>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    dashboard.state.actionEntries = [{entry_id: 8, argv: [], target: 'alpha-1', origin: '', state: 'done', finished: true, status: 1, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})}]
    await vi.advanceTimersByTimeAsync(1500)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    expect(wrapper.text()).toContain('not restarted')
    wrapper.unmount()
})
