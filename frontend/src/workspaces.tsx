import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider, useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuth } from './auth'
import { json, request, setActiveWorkspaceId } from './lib'
import { ErrorNotice, Loading, Modal } from './components/ui'

type Role = 'owner' | 'editor' | 'viewer'
export type WorkspaceInfo = { id: string; name: string; role: Role }
const WorkspaceContext = createContext({ workspace: null as WorkspaceInfo | null, items: [] as WorkspaceInfo[], select: (_id: string) => {}, manage: () => {}, create: () => {}, canWrite: true })
export const useWorkspace = () => useContext(WorkspaceContext)

export function WorkspaceGate({ children }: { children: ReactNode }) {
  const { token, userId, signOut } = useAuth()
  const outerCache = useQueryClient()
  const workspacesKey = ['workspaces', userId]
  const workspaces = useQuery({ queryKey: workspacesKey, queryFn: ({ signal }) => request<{ items: WorkspaceInfo[] }>('/api/v1/workspaces', token, { signal }) })
  const [selected, setSelected] = useState('')
  const [ready, setReady] = useState('')
  const [creating, setCreating] = useState(false)
  const [managing, setManaging] = useState(false)
  const [name, setName] = useState('')
  const workspace = workspaces.data?.items.find(item => item.id === selected) ?? workspaces.data?.items[0]
  // Each workspace has a separate cache and fresh component state.
  const cache = useMemo(() => new QueryClient({ defaultOptions: outerCache.getDefaultOptions() }), [outerCache, workspace?.id])
  useEffect(() => {
    setActiveWorkspaceId(workspace?.id ?? null)
    setReady(workspace?.id ?? '')
    return () => { void cache.cancelQueries(); cache.clear(); setActiveWorkspaceId(null) }
  }, [workspace?.id, cache])
  const create = useMutation({ mutationFn: () => request<WorkspaceInfo>('/api/v1/workspaces', token, { method: 'POST', body: json({ name: name.trim() }) }), onSuccess: async item => {
    outerCache.setQueryData<{ items: WorkspaceInfo[] }>(workspacesKey, previous => ({ items: [...(previous?.items ?? []), item] }))
    setSelected(item.id); setCreating(false); setName('')
  } })
  function select(id: string) {
    if (cache.isMutating()) return
    setManaging(false); setSelected(id)
  }
  if (workspaces.isPending) return <main className="auth-loading"><Loading label="Loading your workspaces…" /></main>
  if (workspaces.error) return <main className="auth-loading"><ErrorNotice error={workspaces.error} retry={() => void workspaces.refetch()} /><button className="button" onClick={() => void signOut()}>Return to sign in</button></main>
  return <>
    {workspace && ready === workspace.id ? <QueryClientProvider client={cache}><WorkspaceContext.Provider key={workspace.id} value={{ workspace, items: workspaces.data?.items ?? [], select, manage: () => setManaging(true), create: () => setCreating(true), canWrite: workspace.role !== 'viewer' }}>{children}{managing && <Members onClose={() => setManaging(false)} />}</WorkspaceContext.Provider></QueryClientProvider> : !workspace ? <main className="auth-loading"><p>You do not belong to a workspace yet. Create your own or ask an owner to add you.</p><button className="button button-primary" onClick={() => setCreating(true)}>Create workspace</button><button className="button" onClick={() => void signOut()}>Sign out</button></main> : <Loading label="Opening workspace…" />}
    {creating && <Modal title="Create workspace" description="Start a separate policy register. Existing records stay in their current workspace." onClose={() => { if (!create.isPending) setCreating(false) }}><form onSubmit={event => { event.preventDefault(); create.mutate() }}><div className="modal-body"><label className="field">Workspace name<input required maxLength={100} value={name} onChange={event => setName(event.target.value)} autoFocus /></label>{create.error && <ErrorNotice error={create.error} />}</div><div className="modal-footer"><button type="button" className="button" disabled={create.isPending} onClick={() => setCreating(false)}>Cancel</button><button className="button button-primary" disabled={create.isPending || !name.trim()}>{create.isPending ? 'Creating…' : 'Create workspace'}</button></div></form></Modal>}
  </>
}

export function WorkspaceSelector() {
  const { workspace, items, select, manage, create } = useWorkspace()
  const busy = useIsMutating() > 0
  return <div className="workspace-selector"><label>Workspace<select aria-label="Workspace" value={workspace?.id ?? ''} disabled={busy} onChange={event => select(event.target.value)}>{items.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><small>{workspace?.role === 'viewer' ? 'Read-only access' : workspace?.role === 'owner' ? 'Workspace owner' : 'Workspace editor'}</small><div><button className="text-button" disabled={busy} onClick={create}>New workspace</button>{workspace?.role === 'owner' && <button className="text-button" disabled={busy} onClick={manage}>Members</button>}</div></div>
}

function Members({ onClose }: { onClose: () => void }) {
  const { token } = useAuth()
  const { workspace } = useWorkspace()
  const [userId, setUserId] = useState('')
  const [role, setRole] = useState<Role>('editor')
  const members = useQuery({ queryKey: ['members', workspace?.id], queryFn: ({ signal }) => request<{ items: { user_id: string; role: Role }[] }>('/api/v1/workspace-members', token, { signal }) })
  const save = useMutation({ mutationFn: () => request('/api/v1/workspace-members', token, { method: 'POST', body: json({ user_id: userId.trim(), role }) }), onSuccess: () => { setUserId(''); void members.refetch() } })
  const remove = useMutation({ mutationFn: (id: string) => request(`/api/v1/workspace-members/${encodeURIComponent(id)}`, token, { method: 'DELETE' }), onSuccess: () => void members.refetch() })
  const busy = save.isPending || remove.isPending
  return <Modal title="Workspace members" description={`Manage access to ${workspace?.name}. Owners manage members; editors change records; viewers can read and download.`} onClose={() => { if (!busy) onClose() }}><div className="modal-body">{members.isPending ? <Loading label="Loading members…" /> : members.error ? <ErrorNotice error={members.error} retry={() => void members.refetch()} /> : <ul className="workspace-members">{members.data?.items.map(member => <li key={member.user_id}><span>{member.user_id}<small>{member.role}</small></span><button className="button button-small" disabled={busy} onClick={() => { setUserId(member.user_id); setRole(member.role) }}>Change role</button><button className="button button-small" disabled={busy} onClick={() => { if (window.confirm(`Remove ${member.user_id} from this workspace?`)) remove.mutate(member.user_id) }}>Remove</button></li>)}</ul>}
    <form onSubmit={event => { event.preventDefault(); save.mutate() }}><label className="field">User ID<input required maxLength={200} value={userId} onChange={event => setUserId(event.target.value)} /></label><p className="subtle">Use the ID of an approved application account. Adding a member gives them access to this workspace’s records.</p><label className="field">Role<select value={role} onChange={event => setRole(event.target.value as Role)}><option value="editor">Editor</option><option value="viewer">Viewer</option><option value="owner">Owner</option></select></label><button className="button button-primary" disabled={busy || !userId.trim()}>Save member access</button></form>{(save.error || remove.error) && <ErrorNotice error={save.error || remove.error} />}</div><div className="modal-footer"><button className="button" disabled={busy} onClick={onClose}>Done</button></div></Modal>
}
