import {describe, expect, it} from 'vitest'
import {attentionToasts} from './toastPolicy'
import type {UserNotification} from './protocol'

const notice = (key: string, type: UserNotification['type'] = 'agent'): UserNotification => ({key, type, container: 'box', session: 's', prefix: 'repo', agent: 'claude', source: null, repo_root: null, title: 'Attention', body: 'Message', created_at: '2026-11-28T00:00:00Z', resolved: false})
const elsewhere = {name: 'front', params: {}}

describe('attention toast policy', () => {
    it('leaves command question feedback to the action queue', () => {
        const command = {...notice('["command_question","9","2"]', 'questions'), session: null}
        expect(attentionToasts([], [command], false, {name: 'container', params: {name: 'other'}})).toEqual([])
    })
    it('selects only new unresolved attention notices', () => {
        const entries = [notice('q', 'questions'), notice('w', 'waiting'), notice('f', 'action_failed'), notice('a'), notice('d', 'action_succeeded'), notice('c', 'child'), {...notice('r'), resolved: true}]
        expect(attentionToasts([entries[0]!], entries, false, elsewhere).map(n => n.key)).toEqual(['w', 'f', 'a', 'd', 'c'])
    })
    it('never toasts an archived notice (#239)', () => {
        expect(attentionToasts([], [{...notice('q', 'questions'), archived: true}], false, elsewhere)).toEqual([])
    })
    it('suppresses repository and host action notices in their actual view', () => {
        expect(attentionToasts([], [{...notice('repo', 'action_failed'), container: 'repo', session: null}], false, {name: 'repo', params: {prefix: 'repo'}})).toEqual([])
        expect(attentionToasts([], [{...notice('host', 'action_failed'), container: 'Host', prefix: '', session: null}], false, elsewhere)).toEqual([])
    })
    it('suppresses while the drawer or target view is open', () => {
        const n = notice('a')
        expect(attentionToasts([], [n], true, elsewhere)).toEqual([])
        expect(attentionToasts([], [n], false, {name: 'session', params: {prefix: 'repo', agent: 'claude', sessionId: 's'}})).toEqual([])
        expect(attentionToasts([], [notice('f', 'action_failed')], false, {name: 'container', params: {name: 'box'}})).toEqual([])
    })
})
