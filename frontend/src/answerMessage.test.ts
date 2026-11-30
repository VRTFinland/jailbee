import {expect, it} from 'vitest'
import fixture from '../../tests/fixtures/answer_message.json'
import {buildAnswerMessage, type QuestionSet} from './questions'

// A spaced en dash starts the note, so the builder writes one inside a value as a hyphen.
it('builds the shared transcript answer fixture', () => {
  const set: QuestionSet = {questions: ['1', '12.5', '13', '14', '15'].map(number => ({number, title: '', body: '', options: [], recommendation: null, start: 0, end: 0}))}
  expect(buildAnswerMessage(set, [{value: 'yes', note: ''}, {value: 'b', note: 'after review'}, {value: 'Platform', note: ''}, {value: 'A – B', note: ''}, {value: 'C – D', note: 'why – really'}])).toBe(fixture.message)
})
