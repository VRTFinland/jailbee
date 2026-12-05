import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {createMemoryHistory} from 'vue-router'
import {createAppRouter} from '../router'
import {setToken} from '../api'
import {withDashboardMode} from '../test-http'
import SessionView from './SessionView.vue'

let wrapper: ReturnType<typeof mount> | undefined
afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals() })

it('shows recognized answers as a card instead of pasted content', async () => {
  setToken('tok')
  const transcript = {offset: 0, session_id: 's-1', agent: 'claude', title: 'Session', last_activity: null, models: [], entries: [
    {kind: 'user', id: 'u1', timestamp: null, html: '', meta: false, label: null, expandable: false, answers: [{number: '12.5', source: null, value: 'b', note: 'after review'}]},
  ]}
  vi.stubGlobal('fetch', withDashboardMode(vi.fn(async () => new Response(JSON.stringify(transcript), {status: 200, headers: {'Content-Type': 'application/json'}}))))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/repos/alpha/sessions/claude/s-1')
  await router.isReady()
  wrapper = mount(SessionView, {global: {plugins: [router]}})
  await flushPromises()
  expect(wrapper.text()).toContain('Q12.5')
  expect(wrapper.text()).toContain('after review')
  expect(wrapper.find('.pasted-text').exists()).toBe(false)
  expect(wrapper.findAll('.answer-card')).toHaveLength(1)
})
