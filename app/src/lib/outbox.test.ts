import { describe, expect, it, vi } from 'vitest'
import type { ConversationItem } from './api/types'
import {
  BACKGROUND_BYTES,
  CONFIRM_MS,
  GRACE_MS,
  MAX_DRAFTS,
  canSendAgain,
  confirmed,
  hasAttachments,
  isUnechoed,
  newestSeq,
  ranCommands,
  stateOf,
  useOutbox,
  type Outgoing,
} from './outbox'

const prompt = (seq: number, text: string): ConversationItem => ({ seq, kind: 'prompt', text })
const reply = (seq: number): ConversationItem => ({ seq, kind: 'reply', text: 'ok' })
const message = (id: string, text: string, afterSeq: number, sending = false): Outgoing => ({ id, text, afterSeq, sentAt: 0, sending })

describe('confirmed', () => {
  it('is confirmed by a later prompt with its text, not by the same words said before', () => {
    const items = [prompt(1, 'continue'), reply(2)]
    expect(confirmed([message('a', 'continue', 2)], items)).toEqual(new Map())
    expect(confirmed([message('a', 'continue', 2)], [...items, prompt(3, 'continue')])).toEqual(new Map([['a', 3]]))
  })

  it('reads text spaced otherwise as the same, and lets each prompt confirm one message', () => {
    const sent = [message('a', 'go on', 0), message('b', 'go on', 0)]
    expect(confirmed(sent, [prompt(1, '  go\non ')])).toEqual(new Map([['a', 1]]))
    expect(confirmed(sent, [prompt(1, 'go on'), prompt(2, 'go on')])).toEqual(
      new Map([
        ['a', 1],
        ['b', 2],
      ]),
    )
  })

  it('reads pasted text as typed: wrapped in tags, or kept only as a placeholder', () => {
    const text = 'Please look at this:\n\nfirst line\n\n  second line'
    const wrapped = 'Please look at this:\n\n<pasted_content id="ab12">\nfirst line\n\nsecond line\n</pasted_content id="ab12">'
    expect(confirmed([message('a', text, 0)], [prompt(1, wrapped)])).toEqual(new Map([['a', 1]]))
    expect(confirmed([message('a', text, 0)], [prompt(1, 'Please look at this: [Pasted text #1 +3 lines]')])).toEqual(new Map([['a', 1]]))
    expect(confirmed([message('a', 'first', 0)], [prompt(1, '[Pasted text #1]')])).toEqual(new Map([['a', 1]]))
  })

  it('takes queued messages in order, and leaves them for a prompt typed some other way', () => {
    const sent = [message('a', 'run the tests', 0), message('b', 'then deploy', 0)]
    expect(confirmed(sent, [prompt(1, 'what is the weather')])).toEqual(new Map()) // typed in the terminal
    expect(confirmed(sent, [prompt(1, 'what is the weather'), prompt(2, 'run the tests')])).toEqual(new Map([['a', 2]]))
    expect(confirmed(sent, [prompt(2, 'run the tests'), prompt(3, 'then deploy')])).toEqual(
      new Map([
        ['a', 2],
        ['b', 3],
      ]),
    )
  })

  it('after /clear, finds a message in the new conversation, whose seqs start again', () => {
    const before = [prompt(16, 'Plan the launch'), reply(32), prompt(9000, 'and the budget?'), reply(9016)]
    const sent = [message('a', '/clear', newestSeq(before))]
    expect(confirmed(sent, before)).toEqual(new Map())
    expect(confirmed(sent, [prompt(32, '/clear')])).toEqual(new Map([['a', 32]])) // no "not sent" left from before
    expect(confirmed([message('a', 'hi', 0)], [prompt(32, '/clear')])).toEqual(new Map()) // a later message waits
  })

  it('does not take a prompt that confirmed one message for another', () => {
    const sent = [{ ...message('a', 'hi', 1), seq: 2 }, message('b', 'again', 1)]
    expect(confirmed(sent, [prompt(1, 'hi'), prompt(2, 'hi')])).toEqual(new Map())
  })

  it('accepts stripped math struts only on otherwise blank quote lines', () => {
    const quoted = '> 𝑧\n> 𝑡\n> \u200b\n> next\n\nquestion?'
    const clean = quoted.replace('\u200b', '')
    const sent = [message('a', quoted, 1)]
    expect(confirmed(sent, [prompt(2, clean)])).toEqual(new Map([['a', 2]]))
    expect(confirmed(sent, [prompt(1, clean)])).toEqual(new Map())
    expect(confirmed(sent, [prompt(2, clean + '[Image #1]')])).toEqual(new Map())
    expect(confirmed([message('b', '\u200b', 0)], [prompt(1, '')])).toEqual(new Map())
  })

  it('preserves meaningful Unicode and control characters', () => {
    for (const char of ['\u200b', '\u200c', '\u200d', '\u2060', '\u2067', '\u202e', '\u0001', '\u00ad']) {
      expect(confirmed([message('a', '> a' + char + 'b', 0)], [prompt(1, '> ab')])).toEqual(new Map())
      expect(confirmed([message('a', '> ' + char, 0)], [prompt(1, '>')])).toEqual(new Map())
    }
    expect(confirmed([message('a', 'cafe\u0301', 0)], [prompt(1, 'café')])).toEqual(new Map())
  })

  it('reserves later exact echoes before considering earlier relaxed ones', () => {
    const text = '> x\n> \u200b\n> y'
    for (const earlier of [text.replace('\u200b', ''), text + ' ', '[Pasted text #1]']) {
      expect(confirmed([message('a', text, 0)], [prompt(1, earlier), prompt(2, text)])).toEqual(new Map([['a', 2]]))
    }
  })

  it('leaves ambiguous struts and placeholders pending and takes identical sends in order', () => {
    const one = message('a', '> x\n> \u200b\n> y', 0)
    const two = message('b', '> x\n> \u200b\u200b\n> y', 0)
    const clean = prompt(1, '> x\n>\n> y')
    expect(confirmed([one, two], [clean])).toEqual(new Map())
    expect(confirmed([one, two], [prompt(1, '[Pasted text #1]')])).toEqual(new Map())
    expect(confirmed([one, { ...one, id: 'b' }], [clean])).toEqual(new Map([['a', 1]]))
  })
})

it('is queued while the agent works, and not delivered a moment after it stopped without it', () => {
  const queued = { ...message('a', 'x', 0), sentAt: 1000, queued: true }
  expect(stateOf(queued, CONFIRM_MS * 5, null)).toBe('queued') // still working: still in its queue
  expect(stateOf(queued, 5000, 4000)).toBe('waiting') // stopped a moment ago: no longer queued, it may yet be recorded
  expect(stateOf(queued, CONFIRM_MS + 2000, CONFIRM_MS + 1500)).toBe('unconfirmed') // never said queued while idle
  expect(stateOf(queued, 4000 + GRACE_MS, 4000)).toBe('undelivered')
  expect(stateOf(message('a', 'x', 0), GRACE_MS, 0)).toBe('undelivered') // sent to an idle session that never took it
  expect(stateOf(message('a', 'x', 0, true), GRACE_MS * 9, 0)).toBe('sending')
})

it('is sending, then waiting, then unconfirmed after a minute', () => {
  expect(stateOf(message('a', 'x', 0, true), CONFIRM_MS * 2)).toBe('sending')
  expect(stateOf(message('a', 'x', 0), CONFIRM_MS - 1)).toBe('waiting')
  expect(stateOf(message('a', 'x', 0), CONFIRM_MS)).toBe('unconfirmed')
  expect(newestSeq(undefined)).toBe(-1)
  expect(newestSeq([prompt(4, 'a'), reply(9)])).toBe(9)
})

it('held for a dialog: waiting while it shows, however long; once gone, waited for from then (release)', () => {
  const held: Outgoing = { ...message('a', 'x', 0), held: true }
  expect(stateOf(held, GRACE_MS * 50, 0, true)).toBe('held') // never "not delivered" while the dialog shows
  const released: Outgoing = { ...held, held: false, sentAt: 100_000 } // the dialog gone (`release`)
  expect(stateOf(released, 100_000 + 1000, 100_000, false)).toBe('waiting') // typed in now
  expect(stateOf(released, 100_000 + GRACE_MS, 100_000, false)).toBe('undelivered') // and not taken in
  expect(stateOf(message('b', 'y', 0), GRACE_MS, 0, true)).toBe('undelivered') // not held: as before
})

it('release: what was held is waited for from now, the rest as it was', () => {
  useOutbox.setState({ sent: { k: [{ ...message('a', 'x', 0), held: true }, message('b', 'y', 0)] } })
  useOutbox.getState().release('k')
  const [a, b] = useOutbox.getState().sent.k!
  expect(a!.held).toBe(false)
  expect(a!.sentAt).toBeGreaterThan(0)
  expect(b!.sentAt).toBe(0)
})

it('never takes a failed message for a prompt with its words: it was not sent', () => {
  const failed = { id: 'a', text: 'ok', sentAt: 0, afterSeq: 0, sending: false, failed: 'No answer from the daemon' }
  expect(confirmed([failed], [{ seq: 1, kind: 'prompt', text: 'ok' }]).size).toBe(0)
  expect(stateOf(failed, 0)).toBe('failed')
})

it('a conversation started again: the slash commands sent before it was first seen went in, nothing else', () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  try {
    const key = 'd/clear'
    const { add, settle } = useOutbox.getState()
    vi.setSystemTime(new Date('2026-12-10T12:00:01Z'))
    for (const text of ['/clear', 'and the budget?']) settle(key, add(key, text, 9000))
    vi.setSystemTime(new Date('2026-12-10T12:00:02Z')) // the stream's frame names the new conversation
    ranCommands(key, 'two', Date.now())
    expect(useOutbox.getState().sent[key]?.map((m) => m.text)).toEqual(['and the budget?'])
    vi.setSystemTime(new Date('2026-12-10T12:00:03Z'))
    settle(key, add(key, '/model opus', 9000)) // sent right after, before the conversation was read again
    vi.setSystemTime(new Date('2026-12-10T12:00:04Z')) // the read that follows names it too: first seen before
    ranCommands(key, 'two', Date.now())
    expect(useOutbox.getState().sent[key]?.map((m) => m.text)).toEqual(['and the budget?', '/model opus'])
  } finally {
    vi.useRealTimers()
  }
})

it('isUnechoed: a slash command or a line starting with a declared shell prefix, told by its own words', () => {
  expect(isUnechoed('/compact')).toBe(true)
  expect(isUnechoed(' /model opus')).toBe(true)
  expect(isUnechoed('!ls', ['!'])).toBe(true)
  expect(isUnechoed('!ls')).toBe(false) // no prefix declared: a prompt
  expect(isUnechoed('/tmp/a.md is the file', ['!'])).toBe(false) // a path is no command
  expect(isUnechoed('run it! now', ['!'])).toBe(false)
  expect(isUnechoed('x', [''])).toBe(false)
})

it('confirms image-only, image+text, and file-attached outgoing messages across agent prompt formats', () => {
  const img = { id: 'img-1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }
  const sent = [
    { id: 't1', text: 'check garage', sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-only-1', text: '', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-only-2', text: '', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-text', text: 'this one', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'file-only', text: '', files: ['spec.pdf'], attachments: ['a1'], sentAt: 0, afterSeq: 0, sending: false },
  ]
  const items = [
    { seq: 1, kind: 'prompt' as const, text: 'check garage' },
    { seq: 2, kind: 'prompt' as const, text: '[Image]', media: [{ source: 'file' as const, kind: 'image' as const, path: 'a.png' }] },
    { seq: 3, kind: 'prompt' as const, text: '', media: [{ source: 'inline' as const, kind: 'image' as const, index: 0 }] },
    { seq: 4, kind: 'prompt' as const, text: 'this one', media: [{ source: 'file' as const, kind: 'image' as const, path: 'b.png' }] },
    { seq: 5, kind: 'prompt' as const, text: '/tmp/attachments/a1-spec.pdf' },
  ]
  const done = confirmed(sent, items)
  expect(done).toEqual(
    new Map([
      ['t1', 1],
      ['img-only-1', 2],
      ['img-only-2', 3],
      ['img-text', 4],
      ['file-only', 5],
    ]),
  )
})

describe('messages with pictures or files', () => {
  const images = [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
  const pictured = (id: string, text: string): Outgoing => ({ ...message(id, text, 0), images })
  const filed = (id: string, text: string, upload: string): Outgoing => ({
    ...message(id, text, 0),
    files: ['my: plan.pdf'],
    attachments: [upload],
  })

  it('a picture sent alone never confirms the words waiting beside it', () => {
    const sent = [message('words', 'run the tests', 0), pictured('picture', '')]
    expect(confirmed(sent, [prompt(1, '[Image #1]')])).toEqual(new Map([['picture', 1]]))
    expect(confirmed([pictured('picture', '')], [prompt(1, 'run the tests')])).toEqual(new Map())
    expect(confirmed([pictured('picture', '')], [prompt(1, '[Pasted text #1 +9 lines]')])).toEqual(new Map())
  })

  it('needs the same words, not only an end alike', () => {
    expect(confirmed([pictured('a', 'ok')], [prompt(1, '[Image #1] this looks ok')])).toEqual(new Map())
    expect(confirmed([pictured('a', 'ok')], [prompt(1, '[Image #1] [Image #2] ok')])).toEqual(new Map([['a', 1]]))
    expect(confirmed([pictured('a', 'ok')], [prompt(1, '<image name=[Image #1]>\n</image>\nok')])).toEqual(new Map([['a', 1]]))
    expect(confirmed([pictured('a', 'ok')], [prompt(1, 'ok')])).toEqual(new Map([['a', 1]])) // no sign of the picture
  })

  it('reads a picture recorded as its path, and long words as their placeholder', () => {
    const path = '/state/images/0a1b.png'
    const shown = { ...prompt(1, `${path} what is this?`), media: [{ source: 'file' as const, kind: 'image' as const, path }] }
    expect(confirmed([pictured('a', 'what is this?')], [shown])).toEqual(new Map([['a', 1]]))
    expect(confirmed([pictured('a', 'line\n'.repeat(30))], [prompt(1, '[Image #1] [Pasted text #2 +30 lines]')])).toEqual(
      new Map([['a', 1]]),
    )
  })

  it('knows a file by its upload id: its name is changed on the way', () => {
    const sent = [filed('a', 'read it', '0a1b2c3d'), filed('b', 'read it', '4e5f6a7b')]
    expect(confirmed(sent, [prompt(1, "'/state/attachments/s1/4e5f6a7b-my plan.pdf' read it")])).toEqual(new Map([['b', 1]]))
    expect(confirmed(sent, [prompt(1, 'my: plan.pdf read it')])).toEqual(new Map())
  })

  it('lets go of the pictures once confirmed, and of those that wait when the session is forgotten, never of the words', () => {
    const { add, confirm, forget } = useOutbox.getState()
    const one = add('hub/s1', 'look', 0, false, false, { images })
    add('hub/s1', 'words', 0)
    add('hub/s1', 'again', 0, false, false, { images })
    confirm('hub/s1', new Map([[one, 1]]))
    expect(useOutbox.getState().sent['hub/s1']!.map((m) => !!m.images)).toEqual([false, false, true])
    forget((key) => key === 'hub/s2')
    expect(useOutbox.getState().sent['hub/s1']).toHaveLength(3)
    forget((key) => key === 'hub/s1')
    expect(useOutbox.getState().sent['hub/s1']!.map((m) => [m.text, m.failed, !!m.images])).toEqual([
      ['look', undefined, false],
      ['words', undefined, false],
      ['again', undefined, false], // on its way: it stays so
    ])
    useOutbox.setState({ sent: {} })
  })

  const forgetTwice = () => [1, 2].forEach(() => useOutbox.getState().forget(() => true)) // each list of sessions says it
  const at = (key: string) => useOutbox.getState().sent[key]

  it('delivered, then its pictures and files let go: still waited for, and known by its prompt', () => {
    const { add, confirm, settle } = useOutbox.getState()
    const send = (text: string, more = {}) => {
      const id = add('hub/s1', text, 0, false, false, { images, ...more })
      settle('hub/s1', id)
      return id
    }
    const look = send('look')
    const lone = send('')
    const filed = send('read it', { files: ['plan.pdf'], attachments: ['0a1b2c3d'] })
    forgetTwice()
    const now = Date.now()
    expect(at('hub/s1')!.map((m) => [m.id, stateOf(m, now), !!hasAttachments(m)])).toEqual([
      [look, 'waiting', false],
      [lone, 'waiting', false],
      [filed, 'waiting', false],
    ])
    expect(at('hub/s1')!.map((m) => [stateOf(m, now + CONFIRM_MS), stateOf(m, now + CONFIRM_MS, now)])).toEqual(
      Array(3).fill(['unconfirmed', 'undelivered']),
    )
    const said = confirmed(at('hub/s1')!, [
      prompt(1, 'some other words'),
      prompt(2, '[Image #1] look'),
      prompt(3, '[Image #2]'),
      prompt(4, "[Image #3] '/state/attachments/s1/0a1b2c3d-plan.pdf' read it"),
    ])
    expect(said).toEqual(
      new Map([
        [look, 2],
        [lone, 3],
        [filed, 4],
      ]),
    )
    confirm('hub/s1', said)
    expect(at('hub/s1')).toBeUndefined()
  })

  it('on its way as its pictures are let go: it goes on, and only a failure makes it not sent', () => {
    const { add, fail, settle } = useOutbox.getState()
    const went = add('hub/s1', 'look', 0, false, false, { images })
    const lost = add('hub/s1', 'and this', 0, false, false, { images, files: ['a.pdf', 'b.pdf'], attachments: ['1', '2'] })
    const lone = add('hub/s1', '', 0, false, false, { images })
    forgetTwice()
    expect(at('hub/s1')!.map((m) => stateOf(m, Date.now()))).toEqual(['sending', 'sending', 'sending'])
    settle('hub/s1', went)
    fail('hub/s1', lost, 'No answer from the daemon')
    fail('hub/s1', lone, 'No answer from the daemon')
    forgetTwice()
    expect(at('hub/s1')!.map((m) => [m.text, stateOf(m, Date.now()), m.failed, m.attachments])).toEqual([
      ['look', 'waiting', undefined, undefined],
      ['and this', 'failed', 'its picture and files are gone: Retry sends only the words', undefined],
      ['', 'failed', 'its picture is gone', undefined], // nothing to send again, but never gone unsaid
    ])
    expect(confirmed(at('hub/s1')!, [prompt(1, '[Image #1] look')])).toEqual(new Map([[went, 1]]))
    useOutbox.setState({ sent: {} })
  })

  it('past the limits the pictures of delivered messages go first, then the oldest failed; none on its way', () => {
    vi.useFakeTimers({ toFake: ['Date'], now: 0 })
    const { add, fail, settle } = useOutbox.getState()
    const send = (text: string) => {
      vi.setSystemTime(Date.now() + 1)
      return add('hub/s1', text, 0, false, false, { images })
    }
    const holding = () => at('hub/s1')!.flatMap((m) => (m.images ? [m.text] : []))
    const failed = (text: string) => fail('hub/s1', send(text), 'No answer from the daemon')
    failed('failed 1')
    failed('failed 2')
    for (let n = 1; n <= MAX_DRAFTS - 2; n++) settle('hub/s1', send(`delivered ${n}`))
    failed('failed 3') // the very one to send again
    expect(holding()).toEqual(['failed 1', 'failed 2', ...[2, 3, 4, 5, 6].map((n) => `delivered ${n}`), 'failed 3'])
    expect(
      stateOf(
        at('hub/s1')!.find((m) => m.text === 'delivered 1')!,
        Date.now(),
      ),
    ).toBe('waiting')
    for (let n = 1; n <= 7; n++) send(`on its way ${n}`)
    expect(holding()).toEqual(['failed 3', ...[1, 2, 3, 4, 5, 6, 7].map((n) => `on its way ${n}`)])
    send('on its way 8')
    send('on its way 9')
    expect(holding()).toHaveLength(MAX_DRAFTS + 1) // more than the limit, rather than one sent without its picture
    vi.useRealTimers()
    useOutbox.setState({ sent: {} })
  })

  it('past the limits the oldest failed ones lose their pictures, those on their way never', () => {
    const { add, fail } = useOutbox.getState()
    const failed = (n: number, with_ = images) => {
      const id = add(`hub/s${n}`, `words ${n}`, 0, false, false, {
        images: with_,
        ...(n === 2 ? { files: ['a'], attachments: ['1'] } : {}),
      })
      fail(`hub/s${n}`, id, 'No answer from the daemon')
    }
    add('hub/s0', 'on its way', 0, false, false, { images })
    for (let n = 1; n <= MAX_DRAFTS + 1; n++) failed(n)
    const at = (n: number) => useOutbox.getState().sent[`hub/s${n}`]![0]!
    expect([0, 1, 2, 3].map((n) => !!at(n).images)).toEqual([true, false, false, true])
    expect(at(1)).toMatchObject({ text: 'words 1', failed: 'its picture is gone: Retry sends only the words' })
    expect(at(2)).toMatchObject({ attachments: ['1'], failed: 'its picture is gone: Retry sends the rest' })

    const blob = new Blob(['x'], { type: 'image/png' })
    Object.defineProperty(blob, 'size', { value: BACKGROUND_BYTES })
    failed(20, [{ ...images[0]!, blob }])
    expect(Object.values(useOutbox.getState().sent).flatMap((l) => l.filter((m) => m.images).map((m) => m.text))).toEqual(['on its way'])
    useOutbox.setState({ sent: {} })
  })

  it('past the limits a failed picture sent alone stays, saying it is gone, until put away', () => {
    const { add, fail, forget, remove } = useOutbox.getState()
    const lone = add('hub/s1', '', 0, false, false, { images })
    fail('hub/s1', lone, 'No answer from the daemon')
    for (let n = 1; n <= MAX_DRAFTS; n++) add('hub/s2', `on its way ${n}`, 0, false, false, { images })
    const said = [{ id: lone, failed: 'its picture is gone', images: undefined }]
    expect(at('hub/s1')).toMatchObject(said)
    forget(() => true) // nothing of it is left to let go
    expect(at('hub/s1')).toMatchObject(said)
    remove('hub/s1', [lone])
    expect(at('hub/s1')).toBeUndefined()
    useOutbox.setState({ sent: {} })
  })

  it('a failed picture sent alone stays once its session or pairing ends, saying it is gone, until put away', () => {
    const { add, fail, remove } = useOutbox.getState()
    const lone = add('hub/s1', '', 0, false, false, { images })
    const file = add('hub/s1', '', 0, false, false, { files: ['plan.pdf'], attachments: ['0a1b2c3d'] })
    for (const id of [lone, file]) fail('hub/s1', id, 'No answer from the daemon')
    forgetTwice()
    expect(at('hub/s1')!.map((m) => [m.id, m.failed, canSendAgain(m)])).toEqual([
      [lone, 'its picture is gone', false],
      [file, 'its file is gone', false],
    ])
    remove('hub/s1', [lone, file])
    expect(at('hub/s1')).toBeUndefined()
  })

  it('a new conversation does not take a picture with a slash after it for a command that ran', () => {
    const { add } = useOutbox.getState()
    add('hub/s9', '/clear', 0)
    add('hub/s9', '/clear', 0, false, false, { images })
    ranCommands('hub/s9', 'fresh', Date.now() + 1)
    expect(useOutbox.getState().sent['hub/s9']!.map((m) => !!m.images)).toEqual([true])
    useOutbox.getState().forget(() => true) // nor once its picture is let go
    ranCommands('hub/s9', 'fresh', Date.now() + 1)
    expect(useOutbox.getState().sent['hub/s9']).toHaveLength(1)
    useOutbox.setState({ sent: {} })
  })
})
