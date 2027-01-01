import { RouterProvider, createMemoryHistory, createRootRoute, createRouter, useSearch } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Activity, useState } from 'react'
import { expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import type { ListSearch } from '../model/search'
import { SearchField } from './list-controls'

it('a word typed as the list is put away (a foldable folded) is still there, and searched for, once it is shown again', async () => {
  let put: (away: boolean) => void = () => {}
  const root = createRootRoute({
    component: function Page() {
      const [away, setAway] = useState(false)
      put = setAway
      const search = useSearch({ strict: false }) as ListSearch
      return (
        <Activity mode={away ? 'hidden' : 'visible'}>
          <SearchField search={search} />
        </Activity>
      )
    },
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  const field = await screen.findByLabelText<HTMLInputElement>('Search sessions')
  fireEvent.change(field, { target: { value: 'docs' } })
  act(() => put(true)) // before the field has told the address
  act(() => put(false))
  expect(field).toHaveValue('docs')
  await waitFor(() => expect(router.state.location.search).toEqual({ q: 'docs' }))

  // The address changed elsewhere (a scope's ×, Back) is what the field says.
  await act(() => router.navigate({ to: '.', search: {} } as never))
  await waitFor(() => expect(field).toHaveValue(''))
})
