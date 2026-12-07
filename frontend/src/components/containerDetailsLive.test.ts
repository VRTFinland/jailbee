import {describe, expect, it} from 'vitest'
import type {ContainerCardData, ContainerDetailsView, HistorySample} from '../protocol'
import {mergeLiveDetails} from './containerDetailsLive'

const sample = (at: string): HistorySample => ({at, cpu_percent: 1, memory_bytes: null})

describe('live container details', () => {
    it('updates the card and appends newer samples within the fetched window', () => {
        const oldCard = {history: []} as unknown as ContainerCardData
        const fetched = {card: oldCard, history: [sample('1'), sample('2')]} as ContainerDetailsView
        const live = {history: [sample('2'), sample('3')]} as unknown as ContainerCardData
        const result = mergeLiveDetails(fetched, live)!
        expect(result.card).toBe(live)
        expect(result.history.map(item => item.at)).toEqual(['2', '3'])
        expect(fetched.history.map(item => item.at)).toEqual(['1', '2'])
    })
})
