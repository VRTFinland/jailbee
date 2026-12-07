import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {BrowserNotifications, defaultNotificationSettings, notificationTarget} from './browserNotifications'
import {containerName} from './containerNames'
import type {UserNotification} from './protocol'

const notice = (patch: Partial<UserNotification> = {}): UserNotification => ({key: 'waiting:s', type: 'waiting', container: 'box', session: 's', prefix: 'repo', agent: 'claude', source: null, repo_root: null, title: 'box needs attention', body: 'Permission needed', created_at: '2026-11-28T00:00:00Z', resolved: false, ...patch})
let shown: FakeNotification[]
class FakeNotification {
    static permission = 'granted'
    onclick: (() => void) | null = null
    close = vi.fn()
    constructor(readonly title: string, readonly options: NotificationOptions) { shown.push(this) }
}
beforeEach(() => { shown = []; vi.stubGlobal('Notification', FakeNotification); vi.stubGlobal('isSecureContext', true); vi.spyOn(document, 'hidden', 'get').mockReturnValue(true) })
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('routes canonical command question notices to their exact answer target', () => {
    expect(notificationTarget(notice({type: 'questions', session: null, key: '["command_question","9","2"]'}))).toEqual({name: 'front', query: {commandQuestion: '9:2'}})
    expect(notificationTarget(notice({type: 'questions', session: null, key: '["command_question","9007199254740992","2"]'}))).not.toHaveProperty('query.commandQuestion')
})

it('shortens presentation tokens once and preserves real paths and longer identities', () => {
    const delivery = new BrowserNotifications(vi.fn(), vi.fn(), () => 'alpha-two (one)')
    delivery.update([notice({container: 'alpha-one', title: 'alpha-one needs attention', body: 'alpha-one: /home/alpha-one/log; alpha-one-long; https://example/alpha-one'})], {...defaultNotificationSettings(), browser_enabled: true})
    expect(shown[0]?.title).toBe('alpha-two (one) needs attention')
    expect(shown[0]?.options.body).toBe('alpha-two (one): /home/alpha-one/log; alpha-one-long; https://example/alpha-one')
})

it('qualifies colliding short names in native notifications and keeps routing identities', () => {
    const view = {repos: ['alpha', 'beta'].map(prefix => ({prefix, containers: [{name: `${prefix}-main`, short_name: 'main'}]}))} as never
    const open = vi.fn()
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    const delivery = new BrowserNotifications(open, vi.fn(), name => containerName(view, name, true), () => view)
    delivery.update(['alpha', 'beta'].map(prefix => notice({key: prefix, container: `${prefix}-main`, session: null, title: `${prefix}-main needs attention`})), {...defaultNotificationSettings(), browser_enabled: true})
    expect(shown.map(item => item.title)).toEqual(['alpha/main needs attention', 'beta/main needs attention'])
    shown[0]!.onclick!()
    expect(open).toHaveBeenCalledWith({name: 'container', params: {name: 'alpha-main'}})
})

it('shows hidden-tab notices with stable tags, replaces updates and closes resolution', () => {
    const delivery = new BrowserNotifications(vi.fn(), vi.fn())
    const prefs = {...defaultNotificationSettings(), browser_enabled: true}
    delivery.update([notice()], prefs)
    expect(shown).toHaveLength(1)
    expect(shown[0].title).toBe('box needs attention')
    expect(shown[0].options).toMatchObject({
        tag: 'waiting:s', body: 'Permission needed',
        icon: new URL('icon-192.png', document.baseURI).href,
        badge: new URL('badge-96.png', document.baseURI).href,
    })
    delivery.update([notice()], prefs)
    expect(shown).toHaveLength(1)
    delivery.update([notice({body: 'Needs Bash'})], prefs)
    expect(shown).toHaveLength(2)
    expect(shown[0].close).toHaveBeenCalledOnce()
    expect(shown[1].options.tag).toBe('waiting:s')
    delivery.update([notice({resolved: true})], prefs)
    expect(shown[1].close).toHaveBeenCalledOnce()
})

it('closes an archived notice and does not show it again when it is refined (#239)', () => {
    const delivery = new BrowserNotifications(vi.fn(), vi.fn())
    const prefs = {...defaultNotificationSettings(), browser_enabled: true}
    delivery.update([notice()], prefs)
    delivery.update([notice({archived: true})], prefs)
    expect(shown[0]!.close).toHaveBeenCalledOnce()
    delivery.update([notice({archived: true, body: 'Needs Bash'})], prefs)
    expect(shown).toHaveLength(1)
})

it('never alerts for a visible tab or disabled types and never replays on a later state update', () => {
    const delivery = new BrowserNotifications(vi.fn(), vi.fn())
    const prefs = {...defaultNotificationSettings(), browser_enabled: true}
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    delivery.update([notice()], prefs)
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    delivery.update([notice(), notice({key: 'done', type: 'action_succeeded'})], prefs)
    expect(shown).toHaveLength(0)
    delivery.update([notice({body: 'Now needs input'})], prefs)
    expect(shown).toHaveLength(1)
    delivery.dispose()
    expect(shown[0].close).toHaveBeenCalledOnce()
})

it.each([
    ['questions', 'session', true], ['waiting', 'session', false], ['agent', 'session', false],
    ['child', 'container', false], ['action_failed', 'container', false],
] as const)('clicking %s focuses and opens the right view; only one-shot sources acknowledge', (type, name, answers) => {
    const open = vi.fn(), resolve = vi.fn(), focus = vi.spyOn(window, 'focus').mockImplementation(() => {})
    const delivery = new BrowserNotifications(open, resolve)
    delivery.update([notice({type, session: name === 'container' ? null : 's'})], {...defaultNotificationSettings(), browser_enabled: true})
    shown[0].onclick!()
    expect(focus).toHaveBeenCalledOnce()
    expect(open).toHaveBeenCalledWith(name === 'container'
        ? {name: 'container', params: {name: 'box'}}
        : {name: 'session', params: {prefix: 'repo', agent: 'claude', sessionId: 's'}, query: answers ? {answers: '1'} : {}})
    expect(resolve).toHaveBeenCalledTimes(['agent', 'child', 'action_failed'].includes(type) ? 1 : 0)
})

it('does not throw for unsupported, denied, or failing browser notification implementations', () => {
    const prefs = {...defaultNotificationSettings(), browser_enabled: true}
    FakeNotification.permission = 'denied'
    new BrowserNotifications(vi.fn(), vi.fn()).update([notice()], prefs)
    expect(shown).toHaveLength(0)
    FakeNotification.permission = 'granted'
    vi.stubGlobal('Notification', class { static permission = 'granted'; constructor() { throw new Error('Unsupported platform') } })
    expect(() => new BrowserNotifications(vi.fn(), vi.fn()).update([notice()], prefs)).not.toThrow()
})

it('routes repository and host action notices by scope without splitting container names', () => {
    const view = {repos: [{prefix: 'repo', containers: [{name: 'arbitrary-box'}]}]} as never
    expect(notificationTarget(notice({type: 'action_failed', container: 'repo', session: null}), view)).toEqual({name: 'repo', params: {prefix: 'repo'}})
    expect(notificationTarget(notice({type: 'action_failed', container: 'Host', prefix: '', repo_root: null, session: null}), view)).toEqual({name: 'front'})
    expect(notificationTarget(notice({type: 'action_failed', container: 'arbitrary-box', session: null}), view)).toEqual({name: 'container', params: {name: 'arbitrary-box'}})
    expect(notificationTarget(notice(), view)).toMatchObject({name: 'session'})
})

it('a repo-free action notice (no container) opens the dashboard root', () => {
    const open = vi.fn()
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    const delivery = new BrowserNotifications(open, vi.fn())
    delivery.update([notice({type: 'action_failed', container: '', session: null, prefix: '', agent: null})], {...defaultNotificationSettings(), browser_enabled: true, enabled_types: ['action_failed']})
    shown[0].onclick!()
    expect(open).toHaveBeenCalledWith({name: 'front'})
})
