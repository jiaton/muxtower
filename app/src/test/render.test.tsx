import { useQuery } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { answered, testClient, wrapper } from './render'

const later = (v: string) => new Promise<string>((r) => setTimeout(() => r(v), 30))

function Two() {
  const a = useQuery({ queryKey: ['a'], queryFn: () => later('A') })
  const b = useQuery({ queryKey: ['b'], queryFn: () => later('B'), enabled: !!a.data })
  return (
    <p>
      {a.data ?? '-'}
      {b.data ?? '-'}
    </p>
  )
}

it('`answered` waits for a query that starts from another’s answer too', async () => {
  const client = testClient()
  render(<Two />, { wrapper: wrapper(client) })
  await answered(client)
  expect(screen.getByText(/A/).textContent).toBe('AB')
})
