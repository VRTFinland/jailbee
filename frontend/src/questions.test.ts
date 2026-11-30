import { describe, expect, it } from 'vitest'
import { parseQuestionSet, initialAnswers, buildAnswerMessage, compareNumbers } from './questions'

describe('question sets', () => {
  it('parses choices and builds recommended answers', () => {
    const set = parseQuestionSet('❓ **Q12** - **Deploy**: Choose one\na) Now\nb) Later\n➡️ b: safer')!
    expect(set.questions[0]).toMatchObject({ number: '12', title: 'Deploy', body: 'Choose one', options: [{ letter: 'a', text: 'Now' }, { letter: 'b', text: 'Later' }], recommendation: 'b' })
    expect(buildAnswerMessage(set, initialAnswers(set))).toBe('Q12: b')
  })

  it('handles multiple blocks, open answers, notes, and no-letter recommendations', () => {
    const source = 'Intro\n❓ **Q1** - **Proceed**: Continue?\n➡️ Recommended: proceed\n❓ **Q2** - **Why**: Explain\nmore detail'
    const set = parseQuestionSet(source)!
    expect(set.questions).toHaveLength(2)
    expect(set.questions[1]).toMatchObject({ body: 'Explain\nmore detail', options: [], recommendation: null })
    expect(source.slice(set.questions[1]!.start, set.questions[1]!.end)).toContain('❓ **Q2**')
    const answers = initialAnswers(set)
    expect(answers[0]!.value).toBe('yes')
    answers[0]!.note = 'if safe'
    answers[1]!.value = 'Because it works'
    expect(buildAnswerMessage(set, answers)).toBe('Q1: yes – if safe\nQ2: Because it works')
  })

  it('parses the instruction format with CRLF and letter recommendations', () => {
    const source = '❓ **Q12** - **Title**: question text\r\na) option\r\nb) option\r\n➡️ a: rationale\r\n'
    const set = parseQuestionSet(source)!
    expect(set.questions[0]).toMatchObject({ number: '12', title: 'Title', body: 'question text', recommendation: 'a', options: [{ letter: 'a', text: 'option' }, { letter: 'b', text: 'option' }] })
    expect(source.slice(set.questions[0]!.start, set.questions[0]!.end)).toBe(source)
  })

  it('parses the Store build questions when the first title has no colon', () => {
    const set = parseQuestionSet('❓ **Q6** - **Mikä build lähtee ensimmäisenä Storeen?** Paketti pitää joka tapauksessa rakentaa uudelleen...\na) Nykyinen\nb) Uusi\n❓ **Q7** - **Entra ID Partner Centerissä**: Onko tili valmis?\na) Kyllä\nb) Ei\n➡️ b')!
    expect(set?.questions.map(q => ({ number: q.number, title: q.title, body: q.body }))).toEqual([
      { number: '6', title: 'Mikä build lähtee ensimmäisenä Storeen?', body: 'Paketti pitää joka tapauksessa rakentaa uudelleen...' },
      { number: '7', title: 'Entra ID Partner Centerissä', body: 'Onko tili valmis?' },
    ])
  })

  it.each(['–', '—'])('accepts %s as the header dash', dash => {
    const set = parseQuestionSet(`❓ **Q3** ${dash} **Deploy**: Choose\na) Now\n➡️ a: ready`)
    expect(set?.questions[0]).toMatchObject({ number: '3', title: 'Deploy', body: 'Choose', recommendation: 'a' })
  })

  it('accepts a title-only header but not body text glued to its title', () => {
    expect(parseQuestionSet('❓ **Q3** - **Deploy?**')?.questions[0]).toMatchObject({ title: 'Deploy?', body: '' })
    expect(parseQuestionSet('❓ **Q3** - **Deploy?**Choose')).toBeNull()
  })

  it.each([': rationale', '- rationale', '– rationale', '— rationale', ' rationale', '\t rationale', ''])('recommends an available option with suffix %j', suffix => {
    const set = parseQuestionSet(`❓ **Q1** - **Deploy**: Choose\na) Now\nb) Later\n➡️ b${suffix}`)!
    expect(initialAnswers(set)).toEqual([{ value: 'b', note: '' }])
    expect(buildAnswerMessage(set, initialAnswers(set))).toBe('Q1: b')
  })

  it.each(['a good idea', 'a: rationale', 'a-rationale', 'a–rationale', 'a—rationale', 'a'])('keeps an open recommendation as yes for %j', recommendation => {
    const set = parseQuestionSet(`❓ **Q1** - **Proceed**: Continue?\n➡️ ${recommendation}`)!
    expect(initialAnswers(set)).toEqual([{ value: 'yes', note: '' }])
  })

  it.each(['b: missing', 'b-rationale', 'b–rationale', 'b—rationale', 'b rationale', 'b', 'another idea'])('does not recommend an unavailable option for %j', recommendation => {
    const set = parseQuestionSet(`❓ **Q1** - **Proceed**: Continue?\na) Now\n➡️ ${recommendation}`)!
    expect(initialAnswers(set)).toEqual([{ value: 'yes', note: '' }])
  })

  it('recognises a recommendation letter without a rationale separator', () => {
    const set = parseQuestionSet('❓ **Q7** - **Account**: Ready?\na) Yes\nb) No\n➡️ b')!
    expect(initialAnswers(set)).toEqual([{ value: 'b', note: '' }])
  })

  it('keeps answers on one line per question', () => {
    const set = parseQuestionSet('❓ **Q1** - **Why**: Explain')!
    expect(buildAnswerMessage(set, [{ value: 'First\r\nQ2: fake', note: 'note\rQ3: fake\nnext' }])).toBe('Q1: First Q2: fake – note Q3: fake next')
  })

  it('rejects invalid headers and control characters', () => {
    expect(parseQuestionSet('❓ **Q1** - ** **: Text')).toBeNull()
    expect(parseQuestionSet('❓ **Q9007199254740992** - **Title**: Text')).toBeNull()
    expect(parseQuestionSet('❓ **Q1** - **Title**: Text\u0000bad')).toBeNull()
  })

  it('rejects malformed option lines but permits ordinary prose', () => {
    const prefix = '❓ **Q1** - **Pick**: Text\na) First\n'
    for (const option of ['b)', 'b)   ', 'b)Second', 'B) Second']) {
      expect(parseQuestionSet(`${prefix}${option}\n➡️ a: recommended`)).toBeNull()
    }
    expect(parseQuestionSet('❓ **Q2** - **Explain**: Text\nThis is ordinary prose.')).not.toBeNull()
  })

  it.each([
    '❓ Q2: broken\na) Leaked choice\n➡️ a: leaked recommendation',
    '❓ **Q1** - **Duplicate**: Leaked body\na) Leaked choice',
    '❓ **Q2** - **Bad option**: Text\na) One\na) Duplicate',
    '❓ **Q2** - **Missing option**: Text\nb)',
    '❓ **Q2** - **Repeated recommendation**: Text\n➡️ yes\n➡️ yes',
    '❓ **Q2** - **Empty recommendation**: Text\n➡️ ',
    '❓ **Q2** - **Option after recommendation**: Text\n➡️ yes\na) Late',
  ])('skips only the malformed block: %s', malformed => {
    const first = '❓ **Q1** - **First**: Original body\n'
    const last = '❓ **Q3** - **Last**: Final body\na) Safe\n➡️ a: ready'
    const source = `${first}${malformed}\nIgnored continuation\n${last}`
    const set = parseQuestionSet(source)
    expect(set?.questions.map(q => ({ number: q.number, body: q.body, options: q.options, recommendation: q.recommendation }))).toEqual([
      { number: '1', body: 'Original body', options: [], recommendation: null },
      { number: '3', body: 'Final body', options: [{ letter: 'a', text: 'Safe' }], recommendation: 'a' },
    ])
    expect(source.slice(set!.questions[0]!.start, set!.questions[0]!.end)).toBe(first)
    expect(source.slice(set!.questions[1]!.start, set!.questions[1]!.end)).toBe(last)
  })

  it('recovers after a malformed first question', () => {
    expect(parseQuestionSet('❓ Q1: broken\na) Ignore\n❓ **Q2** - **Valid**: Keep')?.questions).toMatchObject([{ number: '2', body: 'Keep', options: [] }])
  })

  it('ignores fenced examples and rejects malformed standalone blocks', () => {
    expect(parseQuestionSet('```md\n❓ **Q1** - **Example**: Sample\n```')).toBeNull()
    expect(parseQuestionSet('❓ **Q1** - **One**: Text\na) One\na) Duplicate')).toBeNull()
    expect(parseQuestionSet('❓ **Q1** - **One**: Text\n```\n❓ Q2: example\n```\nMore context')?.questions[0]?.body).toBe('Text\n```\n❓ Q2: example\n```\nMore context')
    expect(parseQuestionSet('❓ **Q1** - **One**: Text\n❓ Q2: broken\nBad\u0000control\n❓ **Q3** - **Three**: Text')).toBeNull()
  })
})

describe('sub-numbered questions', () => {
  it('follows the shared corpus shared with the Python parser', async () => {
    const corpus = (await import('../../tests/fixtures/question_headers.json')).default
    const set = parseQuestionSet(corpus.text)!
    expect(set.questions[0]).toMatchObject({ number: '2.1', title: corpus.first_title, body: 'Pick the base.', recommendation: 'b', options: [{ letter: 'a', text: 'main' }, { letter: 'b', text: 'dev' }] })
    for (const c of corpus.cases) expect(parseQuestionSet(c.line)?.questions[0]?.title ?? null, c.line).toBe(c.title)
  })

  it('orders 2 < 2.1 < 2.2 < 2.10 < 3 and answers as Q2.1', () => {
    expect(['3', '2.10', '2.2', '2', '2.1'].sort(compareNumbers)).toEqual(['2', '2.1', '2.2', '2.10', '3'])
    const set = parseQuestionSet('❓ **Q2.1** - **Sub**: Pick\na) one\n➡️ a')!
    expect(buildAnswerMessage(set, initialAnswers(set))).toBe('Q2.1: a')
  })
})
