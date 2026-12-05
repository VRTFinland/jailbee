import {describe, expect, it} from 'vitest'
import {quotaForContext, quotaWarning} from './quota'
import type {QuotaRow} from './protocol'

const row = (agent: string, account: string, containers: string[], percent: number): QuotaRow => ({agent, account, display_label: account, group: null, repos: ['repo'], containers, observed_at: '2026-01-01T00:00:00Z', windows: [{name: 'five_hour', used_percentage: percent, resets_at: '2099-01-01T00:00:00Z'}]})
const rows = [row('claude', 'a', ['box'], 89.9), row('codex', 'b', ['box'], 90), row('claude', 'c', ['other'], 100), row('claude', 'unused', [], 100), row('claude', 'd', ['other'], 1)]

describe('quota context', () => {
    it('lists every account with the current account first and marked', () => {
        const selected = quotaForContext(rows, 'box', 'claude-jb')
        expect(selected.map(r => r.account)).toEqual(['b', 'a', 'c', 'unused', 'd'])
        expect(selected.map(r => r.current)).toEqual([true, false, false, false, false])
        expect(quotaForContext(rows, null, null).map(r => r.account)).toEqual(['a', 'b', 'c', 'unused', 'd'])
    })
    it('warns at 90 only for the current context', () => {
        expect(quotaWarning(rows, 'box', 'claude')).toBe(false)
        expect(quotaWarning(rows, 'box', 'claude-jb')).toBe(true)
        expect(quotaWarning(rows, null, null)).toBe(false)
    })
})
