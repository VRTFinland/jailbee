import {describe, expect, it} from 'vitest'
import {fitListColumns} from './listColumns'

const columns = ['name', 'cpu', 'base', 'agent', 'pr'].map(name => ({name, header: name}))

describe('fitListColumns', () => {
    it('keeps the configured order when there is room', () => {
        expect(fitListColumns(columns, 1000)).toEqual(columns)
    })

    it('drops lower priority columns without rearranging the survivors', () => {
        expect(fitListColumns(columns, 400).map(column => column.name)).toEqual(['name', 'cpu', 'agent'])
    })

    it('keeps the name and the most important metric even when the table must scroll', () => {
        expect(fitListColumns(columns, 120).map(column => column.name)).toEqual(['name', 'agent'])
        expect(fitListColumns([columns[0]], 120)).toEqual([columns[0]])
    })
})
