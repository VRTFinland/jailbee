import {describe, expect, it} from 'vitest'
import {quotaForContext, quotaForSession, quotaWarning} from './quota'
import type {ContainerCardData, ContainerRow, FrontPageView, QuotaRow} from './protocol'

const row = (agent: string, account: string, containers: string[], percent: number): QuotaRow => ({agent, account, display_label: account, group: null, repos: ['repo'], containers, observed_at: '2026-01-01T00:00:00Z', windows: [{name: 'five_hour', used_percentage: percent, resets_at: '2099-01-01T00:00:00Z'}]})
const rows = [row('claude', 'a', ['box'], 89.9), row('codex', 'b', ['box'], 90), row('claude', 'c', ['other'], 100), row('claude', 'unused', [], 100), row('claude', 'd', ['other'], 1)]

const session: ContainerCardData['sessions'][number] = {
    agent: 'claude', state: 'idle', activity_age_seconds: 1, session_id: 's', quota_account: ['codex', 'b', null],
}
const card = (name: string) => ({name, card: {sessions: [session]}} as ContainerRow)
const sessionView = (...containers: ContainerRow[]): FrontPageView => ({
    seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'repo', containers}], quota: rows.slice(0, 2),
})
const currentAccounts = (view: FrontPageView, now: number) => quotaForSession(view, 'repo', 'claude', 's', now)
    .filter(quota => quota.current).map(quota => quota.account)

describe('session quota', () => {
    it('does not select an account when two cards claim the same session', () => {
        const now = Date.parse('2026-01-01T01:00:00Z')
        expect(currentAccounts(sessionView(card('box')), now)).toEqual(['b'])
        expect(currentAccounts(sessionView(card('box'), card('other')), now)).toEqual([])
    })

    it('stops selecting the account when its last window resets', () => {
        const view = sessionView(card('box'))
        const reset = Date.parse('2099-01-01T00:00:00Z')
        expect(currentAccounts(view, reset - 1)).toEqual(['b'])
        expect(currentAccounts(view, reset)).toEqual([])
    })
})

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
