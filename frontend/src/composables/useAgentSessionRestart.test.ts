import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {defineComponent} from 'vue'
import {createMemoryHistory} from 'vue-router'
import {createAppRouter} from '../router'
import {setToken} from '../api'
import {withDashboardMode} from '../test-http'
import {DASHBOARD, Dashboard} from '../dashboard'
import {PROTOCOL_VERSION} from '../protocol'
import {useAgentSessionStart} from './useAgentSessionStart'

const sessionId = '11111111-1111-4111-8111-111111111111'
beforeEach(() => { setToken('tok'); vi.stubGlobal('fetch', withDashboardMode(vi.fn())) })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('reports a second start while the session list is loading', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise(() => {})))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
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
    dashboard.state.connected = true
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

it('reopens the existing restart question from another surface without dispatching twice', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const restart = vi.spyOn(dashboard, 'restartAgentSession').mockImplementation(() => new Promise(() => {}))
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button>'})
    const options = {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}}
    const first = mount(component, options), second = mount(component, options)
    await first.get('button').trigger('click')
    dashboard.state.actionEntries = [{entry_id: 7, argv: ['agent', 'restart', 'alpha-1', 'old'], target: 'alpha-1', origin: '', state: 'awaiting', finished: false}]
    const question = {entry_id: 7, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm' as const, question: 'Restart session?', options: []}}
    dashboard.state.commandQuestions = [question]
    await second.get('button').trigger('click')
    expect(restart).toHaveBeenCalledTimes(1)
    expect(dashboard.state.activeQuestion).toMatchObject({entry_id: 7})
    expect(dashboard.state.actionNotice).toBeNull()
    first.unmount(); second.unmount()
})

it('tracks distinct sessions in one container and reopens only the matching restart', async () => {
    const sent: import('../protocol').ClientMessage[] = []
    let handlers!: import('../socket').SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m); return true }} })
    dashboard.start(); handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'hello', v: 55, device_name: 'browser', view_timeout_seconds: 70})
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({props: {sessionId: String}, setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId})">Restart</button>'})
    const global = {plugins: [router], provide: {[DASHBOARD]: dashboard}}
    const first = mount(component, {props: {sessionId: 'old-a'}, global})
    const second = mount(component, {props: {sessionId: 'old-b'}, global})
    await first.get('button').trigger('click')
    await second.get('button').trigger('click')
    const requests = sent.filter(m => m.type === 'restart_agent_session')
    expect(requests.map(m => m.session_id)).toEqual(['old-a', 'old-b'])
    handlers.onMessage({type: 'action_started', v: 55, request_id: requests[0]!.request_id, entry_id: 7})
    handlers.onMessage({type: 'action_started', v: 55, request_id: requests[1]!.request_id, entry_id: 8})
    handlers.onMessage({type: 'action_state', v: 55, entries: requests.map((m, i) => ({entry_id: 7 + i, argv: ['agent', 'restart', 'alpha-1', m.session_id], target: 'alpha-1', origin: 'browser', state: 'awaiting', finished: false}))})
    const questions = [7, 8].map(entry_id => ({entry_id, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm' as const, question: 'Restart session?', options: []}}))
    handlers.onMessage({type: 'action_questions', v: 55, questions})
    dashboard.state.activeQuestion = null
    await first.get('button').trigger('click')
    expect(dashboard.state.activeQuestion).toMatchObject({entry_id: 7})
    dashboard.state.activeQuestion = null
    await second.get('button').trigger('click')
    expect(dashboard.state.activeQuestion).toMatchObject({entry_id: 8})
    expect(sent.filter(m => m.type === 'restart_agent_session')).toHaveLength(2)
    expect(dashboard.state.actionNotice).toBeNull()
    first.unmount(); second.unmount(); dashboard.stop()
})

it('keeps a container-menu restart in the background when its action is not in the cached menus', async () => {
    vi.useFakeTimers()
    const sent: import('../protocol').ClientMessage[] = []
    let socket!: import('../socket').SocketHandlers
    const dashboard = new Dashboard(handlers => {
        socket = handlers
        return {start() {}, stop() {}, send(message) { sent.push(message); return true }}
    })
    dashboard.start(); socket.onConnectionChange?.(true)
    socket.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'browser'})
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({menuId: \'restart-menu\'})">Restart</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        await wrapper.get('button').trigger('click')
        const request = sent.find(message => message.type === 'run_menu_item')!
        expect(request).toMatchObject({item_id: 'restart-menu'})
        socket.onMessage({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: request.request_id})
        await vi.advanceTimersByTimeAsync(7_000)
        expect(dashboard.state.actionNotice).toBeNull()
        expect(dashboard.state.pendingProgress).toBeNull()
        socket.onMessage({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7})
        socket.onMessage({type: 'action_state', v: PROTOCOL_VERSION, entries: [{
            entry_id: 7, argv: ['agent', 'restart', 'alpha-1'], target: 'alpha-1', origin: 'web', state: 'running', finished: false,
        }]})
        vi.advanceTimersByTime(1000)
        expect(dashboard.state.activeAction).toBeNull()
        expect(dashboard.state.toasts).toEqual([{entryId: 7, label: 'Restart session', kind: 'running', showOutput: true}])
    } finally {
        wrapper.unmount(); dashboard.stop()
    }
})

it.each(['session', 'container'])('reveals the pending %s restart when an unresolved container restart overlaps it', async firstKind => {
    const sent: import('../protocol').ClientMessage[] = []
    let handlers!: import('../socket').SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m); return true }} })
    dashboard.start(); handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'hello', v: 55, device_name: 'browser', view_timeout_seconds: 70})
    dashboard.state.actionMenus = {'alpha-1': [{id: 'restart-menu', label: 'Restart session', section: 'Agent', danger: false, target: 'alpha-1', view: 'restart-session', context: 'container'}]}
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({props: {kind: String}, setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart(kind === \'session\' ? {sessionId: \'old\'} : {menuId: \'restart-menu\'})">Restart</button>'})
    const global = {plugins: [router], provide: {[DASHBOARD]: dashboard}}
    const first = mount(component, {props: {kind: firstKind}, global})
    const second = mount(component, {props: {kind: firstKind === 'session' ? 'container' : 'session'}, global})
    await first.get('button').trigger('click')
    const request = sent.find(m => m.type === 'restart_agent_session' || m.type === 'run_menu_item')!
    if (request.type !== 'restart_agent_session' && request.type !== 'run_menu_item') throw new Error('missing restart')
    dashboard.state.pendingProgress = null
    await second.get('button').trigger('click')
    expect(sent.filter(m => m.type === 'restart_agent_session' || m.type === 'run_menu_item')).toHaveLength(1)
    expect(dashboard.state.pendingProgress).toMatchObject({requestId: request.request_id})
    expect(dashboard.state.actionNotice).toBeNull()
    dashboard.backgroundAction()
    handlers.onMessage({type: 'action_rejected', v: 55, request_id: request.request_id, reason: 'Cancelled'})
    await flushPromises()
    first.unmount(); second.unmount(); dashboard.stop()
})

it.each(['awaiting', 'registration'])('keeps following the first restart when the same surface targets another container during %s', async phase => {
    vi.useFakeTimers()
    const sent: import('../protocol').ClientMessage[] = []
    let handlers!: import('../socket').SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m); return true }} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'hello', v: 55, device_name: 'browser', view_timeout_seconds: 70})
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    let target = 'alpha-1'
    const component = defineComponent({setup() { return useAgentSessionStart(() => target) }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    const request = sent.find(m => m.type === 'restart_agent_session')!
    if (request.type !== 'restart_agent_session') throw new Error('missing restart')
    const completed = {entry_id: 7, argv: ['agent', 'restart', 'alpha-1', 'old'], target: 'alpha-1', origin: 'browser', state: 'done', finished: true, status: 0, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})}
    if (phase === 'registration') {
        handlers.onMessage({type: 'action_started', v: 55, request_id: request.request_id, entry_id: 7})
        handlers.onMessage({type: 'action_state', v: 55, entries: [completed]})
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: []}), {status: 200})))
        await vi.advanceTimersByTimeAsync(1500)
    }
    target = 'beta-1'
    await wrapper.get('button').trigger('click')
    expect(sent.filter(m => m.type === 'restart_agent_session')).toHaveLength(1)
    expect(dashboard.state.actionNotice).toMatch(/already/i)
    if (request.type !== 'restart_agent_session') throw new Error('missing restart')
    handlers.onMessage({type: 'action_started', v: 55, request_id: request.request_id, entry_id: 7})
    handlers.onMessage({type: 'action_state', v: 55, entries: [{entry_id: 7, argv: ['agent', 'restart', 'alpha-1', 'old'], target: 'alpha-1', origin: 'browser', state: 'done', finished: true, status: 0, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})}]})
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: sessionId, live: true}]}), {status: 200})))
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.params.sessionId).toBe(sessionId)
    wrapper.unmount(); dashboard.stop()
})

it.each([false, true])('opens only the exact session reported by a successful restart (late output: %s)', async (late) => {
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
    if (late) dashboard.state.actionEntries[0]!.output = ''
    dashboard.state.actionEntries[0]!.finished = true
    dashboard.state.actionEntries[0]!.status = 0
    await vi.advanceTimersByTimeAsync(1500)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    // The popup may disappear while its shared action completes.
    wrapper.unmount()
    if (late) dashboard.state.actionEntries[0]!.output = output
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
    await vi.advanceTimersByTimeAsync(cause === 'disconnected' ? 65_000 : 15_000)
    expect(wrapper.text()).toContain('false')
    expect(wrapper.text()).toMatch(/check|connection/i)
    expect(router.currentRoute.value.params.sessionId).toBe('old')
    wrapper.unmount()
})

it('keeps following an already started restart through a brief disconnect', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 7})
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button><p>{{starting}}</p>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    dashboard.state.connected = false
    await vi.advanceTimersByTimeAsync(4500)
    expect(wrapper.text()).toContain('true')
    dashboard.state.connected = true
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'alpha-1', origin: '', state: 'done', finished: true, status: 0, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})}]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: sessionId, live: true}]}), {status: 200})))
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.params.sessionId).toBe(sessionId)
    wrapper.unmount()
})

it('survives accepted-then-dropped restart and follows the exact replayed result', async () => {
    vi.useFakeTimers()
    const sent: import('../protocol').ClientMessage[] = []
    let handlers!: import('../socket').SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m); return true }} })
    dashboard.start()
    const hello = () => { handlers.onConnectionChange?.(true); handlers.onMessage({type: 'hello', v: 55, device_name: 'browser', view_timeout_seconds: 70}) }
    hello()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const component = defineComponent({setup() { return useAgentSessionStart(() => 'alpha-1') }, template: '<button @click="restart({sessionId: \'old\'})">Restart</button><p>{{starting}}</p>'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await wrapper.get('button').trigger('click')
    const request = sent.find(m => m.type === 'restart_agent_session')!
    if (request.type !== 'restart_agent_session') throw new Error('missing restart')
    handlers.onMessage({type: 'action_accepted', v: 55, request_id: request.request_id})
    handlers.onConnectionChange?.(false)
    await vi.advanceTimersByTimeAsync(4500)
    expect(wrapper.text()).toContain('true')
    hello()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: sessionId, live: true}]}), {status: 200})))
    const competing = {entry_id: 16, request_id: 'other-tab-request', argv: ['agent', 'restart', 'alpha-1', 'old'], target: 'alpha-1', origin: 'browser', state: 'done', finished: true, status: 0, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: '22222222-2222-4222-8222-222222222222'}})}
    handlers.onMessage({type: 'action_state', v: 55, entries: [competing, {...competing, entry_id: 17, request_id: request.request_id, output: JSON.stringify({jailbee_agent_restart: {container: 'alpha-1', session_id: sessionId}})}]})
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.params.sessionId).toBe(sessionId)
    expect(dashboard.state.actionNotice).toBeNull()
    wrapper.unmount(); dashboard.stop()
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
    expect(dashboard.state.actionNotice).toBeNull()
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
