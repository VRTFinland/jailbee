import {describe, expect, it} from 'vitest'
import {quotaForContext, quotaWarning} from './quota'
import type {QuotaRow} from './protocol'

const row = (agent: string, account: string, containers: string[], percent: number): QuotaRow => ({agent, account, group: null, repos: ['repo'], containers, observed_at: '2026-01-01T00:00:00Z', windows: [{name: 'five_hour', used_percentage: percent, resets_at: '2099-01-01T00:00:00Z'}]})
const rows = [row('claude', 'a', ['box'], 89.9), row('codex', 'b', ['box'], 90), row('claude', 'c', ['other'], 100), row('claude', 'unused', [], 100), row('claude', 'd', ['other'], 1)]

describe('quota context', () => {
    it('limits overview to three accounts in use', () => expect(quotaForContext(rows, null, null).map(r => r.account)).toEqual(['a', 'b', 'c']))
    it('filters repository accounts by its containers before limiting to three', () => {
        expect(quotaForContext(rows, null, null, ['other']).map(r => r.account)).toEqual(['c', 'd'])
        expect(quotaForContext(rows, null, null, []).map(r => r.account)).toEqual([])
    })
    it('matches container and session agent, including claude-jb', () => {
        expect(quotaForContext(rows, 'box', 'claude-jb').map(r => r.account)).toEqual(['b'])
        expect(quotaForContext(rows, 'box', 'claude').map(r => r.account)).toEqual(['a'])
        expect(quotaForContext(rows, 'missing', null)).toEqual([])
    })
    it('warns at 90 only for the current context', () => {
        expect(quotaWarning(rows, 'box', 'claude')).toBe(false)
        expect(quotaWarning(rows, 'box', 'claude-jb')).toBe(true)
        expect(quotaWarning(rows, null, null)).toBe(false)
    })
})
