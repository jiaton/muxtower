import { shortenHome, expandHome } from '@/lib/folder-paths'
import { useState } from 'react'
import { Label } from '@/components/ui/label'
import { SuggestInput } from '@/components/ui/suggest-input'
import { useFolders } from '../api/use-folders'
import { useSessionEntries } from '../hooks/use-session-entries'
import { folderSuggestions } from '../model/counts'
import type { NewSessionPlace } from '../model/new-here'
import { NewSessionPlaces } from './new-session-places'

export function useNewSessionDirectory(initial: string, home: string | null) {
  const [value, setValue] = useState<string | null>(null)
  const cwd = value ?? shortenHome(initial, home)
  return { cwd, setCwd: setValue }
}

export function NewSessionDirectory({
  directory,
  daemonId,
  node,
  home,
  fallback,
  places,
}: {
  directory: ReturnType<typeof useNewSessionDirectory>
  daemonId: string
  node: string | null
  home: string | null
  fallback: string | null | undefined
  places?: NewSessionPlace[]
}) {
  const { entries } = useSessionEntries()
  const [typing, setTyping] = useState(false)
  const there = useFolders(daemonId, node, directory.cwd.trim(), typing)
  const shownFallback = shortenHome(fallback ?? '', home)
  const absoluteCwd = expandHome(directory.cwd.trim(), home)
  const known = folderSuggestions(entries, daemonId, node, home).flatMap(({ label, count }) => {
    const absolute = expandHome(label, home)
    return absolute === absoluteCwd ? [] : [{ value: label, keywords: absolute, hint: `${count} session${count === 1 ? '' : 's'}` }]
  })
  // The sessions' folders first, then the others there.
  const listed = new Set(known.map((s) => s.keywords))
  const others = there.filter((path) => path !== absoluteCwd && !listed.has(path))
  const suggestions = [...known, ...others.map((path) => ({ value: shortenHome(path, home), keywords: path }))]
  return (
    <>
      {places && places.length > 1 ? (
        <NewSessionPlaces places={places} cwd={absoluteCwd} onPick={(path) => directory.setCwd(shortenHome(path, home))} />
      ) : null}
      <Label>
        Directory
        <SuggestInput
          required={!shownFallback}
          placeholder={shownFallback ? `Default: ${shownFallback}` : '~/code/project'}
          value={directory.cwd}
          onValueChange={(value) => {
            setTyping(true)
            directory.setCwd(value)
          }}
          onPick={() => setTyping(false)}
          onBlur={() => setTyping(false)}
          suggestions={suggestions}
          maxShown={30}
          code
        />
      </Label>
    </>
  )
}
