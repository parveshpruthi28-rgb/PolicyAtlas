import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuth } from './auth'
import { request, setActiveWorkspaceId } from './lib'
import { ErrorNotice, Loading } from './components/ui'

type Role = 'owner' | 'editor' | 'viewer'
export type WorkspaceInfo = { id: string; name: string; role: Role }
const WorkspaceContext = createContext({ workspace: null as WorkspaceInfo | null, canWrite: true })
export const useWorkspace = () => useContext(WorkspaceContext)

export function WorkspaceGate({ children }: { children: ReactNode }) {
  const { token, userId, signOut } = useAuth()
  const outerCache = useQueryClient()
  const [signoutError, setSignoutError] = useState<unknown>(null)
  const workspaces = useQuery({ queryKey: ['workspaces', userId], queryFn: ({ signal }) => request<{ items: WorkspaceInfo[] }>('/api/v1/workspaces', token, { signal }) })
  const workspace = workspaces.data?.items[0]
  const [ready, setReady] = useState('')
  // Each account opens its one register with a separate cache and fresh UI state.
  const cache = useMemo(() => new QueryClient({ defaultOptions: outerCache.getDefaultOptions() }), [outerCache, userId, workspace?.id])
  useEffect(() => {
    setActiveWorkspaceId(workspace?.id ?? null)
    setReady(workspace?.id ?? '')
    return () => { void cache.cancelQueries(); cache.clear(); setActiveWorkspaceId(null) }
  }, [workspace?.id, cache])
  if (workspaces.isPending) return <main className="auth-loading"><Loading label="Loading your register…" /></main>
  if (workspaces.error || !workspace) return <main className="auth-loading"><ErrorNotice error={workspaces.error ?? new Error('Your register could not be opened. Please try again.')} retry={() => void workspaces.refetch()} />{!!signoutError && <ErrorNotice error={signoutError} />}<button className="button" onClick={() => void signOut().catch(setSignoutError)}>Return to sign in</button></main>
  if (ready !== workspace.id) return <main className="auth-loading"><Loading label="Opening your register…" /></main>
  return <QueryClientProvider client={cache}><WorkspaceContext.Provider key={workspace.id} value={{ workspace, canWrite: workspace.role !== 'viewer' }}>{children}</WorkspaceContext.Provider></QueryClientProvider>
}
