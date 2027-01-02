import { useCallback, useEffect, useRef, useState } from 'react'

export type ReportState<T> = { data: T | null; error: string | null; loading: boolean; retry: () => void }

// Loads one report and keeps its result, error and loading flag together.
// `key` is a primitive that identifies the query (dates, weeks, an id); a change of `key` reloads.
// `fetcher` always reads the values of the current render. A late response for an older query is ignored.
export function useReport<T>(fetcher: () => Promise<T>, key: string | number, errorText: string): ReportState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [attempt, setAttempt] = useState(0)
  const fetcherRef = useRef(fetcher)
  useEffect(() => { fetcherRef.current = fetcher })
  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true); setError(null)
      fetcherRef.current()
        .then((result) => { if (active) setData(result) })
        .catch((reason: unknown) => { if (active) { setData(null); setError(reason instanceof Error ? reason.message : errorText) } })
        .finally(() => { if (active) setLoading(false) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [key, attempt, errorText])
  const retry = useCallback(() => setAttempt((value) => value + 1), [])
  return { data, error, loading, retry }
}
