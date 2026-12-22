import {flushPromises, mount, type VueWrapper} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import ArtifactPreview from './ArtifactPreview.vue'
import {apiFetch, ApiError} from '../api'
import {settings} from '../settings'
import {reactive} from 'vue'
import {DASHBOARD} from '../dashboard'

const container = reactive({name: 'c', state: 'Stopped'})

vi.mock('../api', async importOriginal => ({...await importOriginal<typeof import('../api')>(), apiFetch: vi.fn()}))

const request = vi.mocked(apiFetch)
const revision = {revision: 'first', dependencies: ['asset.js'], proof: 'proof'}
const first = {url: '/api/artifact-frame/scripts/first', watch: revision}
let wrapper: VueWrapper | undefined
let visible: boolean

function open() {
    wrapper = mount(ArtifactPreview, {
        props: {container: 'c', path: '/first.html', refresh: 0},
        global: {stubs: {RouterLink: true}, provide: {[DASHBOARD]: {state: {view: {repos: [{containers: [container]}]}}}}},
    })
    return wrapper
}

async function load(view: VueWrapper, url: string) {
    await flushPromises()
    await view.get(`iframe[src="${url}"]`).trigger('load')
    await flushPromises()
}

function checkCount() {
    return request.mock.calls.filter(([url]) => url.endsWith('/revision')).length
}

function dependencyMissing() {
    return new ApiError(404, '{"detail":{"code":"dependency_not_found"}}')
}

beforeEach(() => {
    vi.useFakeTimers()
    visible = true
    container.state = 'Stopped'
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visible ? 'visible' : 'hidden')
    vi.stubGlobal('isSecureContext', false)
    vi.stubGlobal('PerformanceObserver', class {
        observe() {}
        disconnect() {}
        takeRecords() { return [] }
    })
    vi.spyOn(performance, 'getEntriesByName').mockReturnValue([])
    settings.runArtifactScripts = true
    request.mockReset()
    request.mockImplementation(async url => {
        if (url.includes('/api/artifact-receipt/')) return {delivered: true}
        if (url.endsWith('/frame')) return first
        if (url.endsWith('/revision')) return {revision: 'first'}
        throw new Error(`Unexpected request: ${url}`)
    })
})

afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
})

describe('ArtifactPreview', () => {
    it('retries a stopped preview once when its container starts', async () => {
        request.mockRejectedValueOnce(new ApiError(409, '{"detail":{"code":"container_stopped"}}'))
            .mockResolvedValueOnce({url: first.url})
        const view = open()
        await flushPromises()
        expect(view.get('[role="alert"]').text()).toBe('Container stopped.')
        await vi.advanceTimersByTimeAsync(32_000)
        expect(request).toHaveBeenCalledTimes(1)

        container.state = 'Running'
        await load(view, first.url)
        expect(view.get('iframe').classes()).not.toContain('pending-frame')
        expect(view.find('[role="alert"]').exists()).toBe(false)
        await vi.advanceTimersByTimeAsync(32_000)
        expect(request.mock.calls.filter(([url]) => url.endsWith('/frame'))).toHaveLength(2)
        expect(JSON.parse(String(request.mock.calls[1]?.[1]?.body))).toMatchObject({background: true})
    })

    it.each([true, false])('uses a server receipt after load without Server Timing (%s)', async delivered => {
        request.mockResolvedValueOnce(first).mockResolvedValueOnce({delivered})
        const view = open()
        await flushPromises()
        expect(view.get('iframe').attributes()).toHaveProperty('inert')
        expect(request).toHaveBeenCalledTimes(1)
        await load(view, first.url)
        expect(request).toHaveBeenNthCalledWith(2, '/api/artifact-receipt/scripts/first', expect.objectContaining({method: 'POST'}))
        if (delivered) expect(view.get('iframe').classes()).not.toContain('pending-frame')
        else expect(view.get('[role="alert"]').text()).toContain('Unable to load')
    })

    it.each(['close', 'navigate'])('cancels the obsolete follower on %s', async action => {
        const view = open()
        await load(view, first.url)
        if (action === 'close') {
            view.unmount()
            wrapper = undefined
        } else {
            request.mockResolvedValueOnce({url: '/api/artifact-frame/scripts/other'})
            await view.setProps({path: '/second.html'})
            await load(view, '/api/artifact-frame/scripts/other')
        }
        await vi.advanceTimersByTimeAsync(32_000)
        expect(checkCount()).toBe(0)
    })

    it('drops the running frame when scripts are turned off', async () => {
        const view = open()
        await load(view, first.url)
        expect(view.get('iframe').attributes('sandbox')).toBe('allow-scripts')
        request.mockResolvedValueOnce({url: '/api/artifact-frame/static/no_scripts'})
        settings.runArtifactScripts = false
        await flushPromises()
        expect(view.find(`iframe[src="${first.url}"]`).exists()).toBe(false)
        await load(view, '/api/artifact-frame/static/no_scripts')
        expect(view.get('iframe').attributes('sandbox')).toBe('')
    })

    it('pauses hidden viewers and backs off when a visible revision does not change', async () => {
        const view = open()
        await load(view, first.url)
        await vi.advanceTimersByTimeAsync(4_000)
        expect(checkCount()).toBe(1)
        await vi.advanceTimersByTimeAsync(4_000)
        expect(checkCount()).toBe(1)
        visible = false
        document.dispatchEvent(new Event('visibilitychange'))
        await vi.advanceTimersByTimeAsync(40_000)
        expect(checkCount()).toBe(1)
        visible = true
        document.dispatchEvent(new Event('visibilitychange'))
        await vi.advanceTimersByTimeAsync(4_000)
        expect(checkCount()).toBe(2)
    })

    it('clears a frame after repeated dependency loss without ending its watch', async () => {
        const view = open()
        await load(view, first.url)
        request.mockRejectedValueOnce(dependencyMissing()).mockRejectedValueOnce(dependencyMissing())
            .mockRejectedValueOnce(dependencyMissing())
        await vi.advanceTimersByTimeAsync(12_000)
        expect(view.get('iframe').attributes('src')).toBe(first.url)
        await vi.advanceTimersByTimeAsync(16_000)
        expect(view.find('iframe').exists()).toBe(false)
        expect(view.get('[role="alert"]').text()).not.toContain('previous preview')
        request.mockResolvedValueOnce({revision: 'first'}).mockResolvedValueOnce(first)
        await vi.advanceTimersByTimeAsync(16_000)
        await load(view, first.url)
        expect(view.get('iframe').classes()).not.toContain('pending-frame')
    })

    it('recovers after a transient dependency loss and stops when the entry is gone', async () => {
        const view = open()
        await load(view, first.url)
        request.mockRejectedValueOnce(dependencyMissing())
        await vi.advanceTimersByTimeAsync(4_000)
        expect(view.get('iframe').attributes('src')).toBe(first.url)
        expect(view.get('[role="alert"]').text()).toContain('The previous preview is still open.')
        const second = {url: '/api/artifact-frame/scripts/second', watch: {...revision, revision: 'second'}}
        request.mockResolvedValueOnce({revision: 'second'}).mockResolvedValueOnce(second)
        await vi.advanceTimersByTimeAsync(8_000)
        await load(view, second.url)
        expect(view.get('iframe').attributes('src')).toBe(second.url)
        expect(view.find('[role="alert"]').exists()).toBe(false)
        request.mockRejectedValueOnce(new ApiError(404, '{"detail":{"code":"not_found"}}'))
        await vi.advanceTimersByTimeAsync(4_000)
        expect(view.find('iframe').exists()).toBe(false)
        const count = checkCount()
        await vi.advanceTimersByTimeAsync(32_000)
        expect(checkCount()).toBe(count)
    })
})
