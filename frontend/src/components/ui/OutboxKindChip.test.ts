import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import OutboxKindChip from './OutboxKindChip.vue'

describe('OutboxKindChip', () => {
    it.each([['pr', 'PR'], ['issue', 'ISS'], ['otherKind', 'OTHERKIND']])('renders %s as %s', (kind, label) => {
        expect(mount(OutboxKindChip, {props: {kind}}).text()).toBe(label)
    })
})
