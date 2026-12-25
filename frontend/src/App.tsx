import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArchiveRestore, Banknote, Calculator, BriefcaseBusiness, CalendarClock, CalendarDays, Check, ChevronDown, FileSpreadsheet, FileStack, Files, FolderInput, FolderUp, LayoutList, ListChecks, LogOut, MapPin, MoreHorizontal, Plus, ReceiptText, RefreshCw, ShieldCheck, Trash2, UserRoundCheck, UsersRound, X } from 'lucide-react'
import { AuthGate, Brand, useAuth } from './auth'
import { ApiError, request, timestamp } from './lib'
import { agencyParams, OTHER_AGENCY_CODE } from './agency'
import type { DocumentType, WorkspaceOverview } from './types'
import { ErrorNotice } from './components/ui'
import Policies from './components/Policies'
import FileLibrary from './components/FileLibrary'
import UploadModal from './components/UploadModal'
import ReviewModal from './components/ReviewModal'
import Families from './components/Families'
import TransferFCCodeModal from './components/TransferFCCodeModal'
import ChooseFamilyHeadModal from './components/ChooseFamilyHeadModal'
import PolicyDepositModal from './components/PolicyDepositModal'
import LateFeeModal from './components/LateFeeModal'
import DueList from './components/DueList'
import NewBusiness from './components/NewBusiness'
import Lapsation from './components/Lapsation'
import RenewalLists from './components/RenewalLists'
import DeleteDataModal, { type DeleteDataKind } from './components/DeleteDataModal'
import RegisterBackupModal from './components/RegisterBackupModal'
import ActionMenu, { type ActionMenuItem } from './components/ActionMenu'
import { WorkspaceGate, useWorkspace } from './workspaces'
import { AccountGate, ProfileModal, useAccount } from './accounts'
import UserApprovalsModal from './components/UserApprovalsModal'

const pageDetails = {
  policies: { label: 'Policies', title: 'Your policy workspace', description: 'Every policy in place. Every detail within reach.' },
  due: { label: 'Due List', title: 'Your upcoming dues', description: 'See which policies have FUP dates in the period you choose.' },
  renewals: { label: 'Renewal Lists', title: 'Your renewal lists', description: 'Save and reopen named lists of policies from the Due List.' },
  business: { label: 'New Business', title: 'Your new business', description: 'See the policies that commenced in your selected financial year.' },
  lapsation: { label: 'Policy Lapsation', title: 'Your lapsed policies', description: 'Find policies by a past FUP month, or that month and earlier.' },
  families: { label: 'Family View', title: 'The whole family, together', description: 'One search brings every policy in the family into view.' },
  files: { label: 'Uploaded files', title: 'Your document library', description: 'Every upload, its original document, and what happened next.' },
}

export default function App() { return <AuthGate><AccountGate><WorkspaceGate><Workspace /></WorkspaceGate></AccountGate></AuthGate> }
function Workspace() {
  const { token, email, signOut } = useAuth()
  const { account } = useAccount()
  const { canWrite, workspace } = useWorkspace()
  const cache = useQueryClient()
  const [page, setPage] = useState<keyof typeof pageDetails>('policies')
  const [dueVisit, setDueVisit] = useState(0)
  const [uploading, setUploading] = useState<DocumentType | null>(null)
  const [review, setReview] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [transferring, setTransferring] = useState(false)
  const [choosingHead, setChoosingHead] = useState(false)
  const [depositing, setDepositing] = useState(false)
  const [lateFeesOpen, setLateFeesOpen] = useState(false)
  const [backingUp, setBackingUp] = useState(false)
  const [approvalsOpen, setApprovalsOpen] = useState(false)
  const [profileOpen, setProfileOpen] = useState(false)
  const [deleting, setDeleting] = useState<DeleteDataKind | null>(null)
  const [agency, setAgency] = useState('all')
  const agents = useQuery({ queryKey: ['agent-codes'], queryFn: ({ signal }) => request<{ items: string[]; has_unassigned: boolean }>('/api/v1/agent-codes', token, { signal }) })
  const [toast, setToast] = useState('')
  const [signoutError, setSignoutError] = useState<unknown>(null)
  const notify = (message: string) => setToast(message)
  useEffect(() => { if (!toast) return; const timer = setTimeout(() => setToast(''), 6500); return () => clearTimeout(timer) }, [toast])
  const agencyQuery = agencyParams(agency).toString()
  const overview = useQuery({ queryKey: ['overview', agency], queryFn: ({ signal }) =>
    request<WorkspaceOverview>(`/api/v1/overview?${agencyQuery}`, token, { signal }),
  })
  const accessError = overview.error instanceof ApiError && [401, 403].includes(overview.error.status)
  const workspaceName = workspace?.name.trim() || 'My workspace'
  const name = account?.full_name || (email.includes('@') ? email.split('@')[0] : email)
  function chooseAction(action: string) {
    switch (action) {
      case 'upload-nb': setUploading('nb_statement'); break
      case 'upload-xlsx': setUploading('xlsx'); break
      case 'register-backups': setBackingUp(true); break
      case 'delete-policies': setDeleting('policies'); break
      case 'delete-files': setDeleting('files'); break
      case 'choose-family-head': setChoosingHead(true); break
      case 'policy-deposit': setDepositing(true); break
      case 'late-fees': setLateFeesOpen(true); break
      case 'transfer-fcode': setTransferring(true); break
      case 'upload-fpr': setUploading('fpr'); break
      case 'update-addresses': setUploading('policy_list'); break
    }
  }
  const actionItems: ActionMenuItem[] = [
    { action: 'policy-deposit', label: 'FUP update', icon: Banknote },
    { action: 'late-fees', label: 'Late fee calculator', icon: Calculator },
    { action: 'transfer-fcode', label: 'Transfer FC Code', icon: UsersRound },
    { action: 'choose-family-head', label: 'Choose Family Head', icon: UserRoundCheck },
    { action: 'update-addresses', label: 'Update addresses', icon: MapPin },
    { action: 'upload-fpr', label: 'Update from FPR', icon: ReceiptText },
    { action: 'delete-files', label: 'Delete all uploaded files…', icon: Trash2, danger: true, separator: true },
    { action: 'delete-policies', label: 'Delete Policies', icon: Trash2, danger: true },
  ]
  const importItems: ActionMenuItem[] = [
    { action: 'upload-xlsx', label: 'Excel Policy Import', icon: FileSpreadsheet },
    ...(workspace?.role === 'owner' ? [{ action: 'register-backups', label: 'Policy Register Backup', icon: ArchiveRestore }] : []),
  ]
  return <div className="app-shell">
    <aside className="sidebar"><Brand /><div className="workspace-label"><span className="workspace-avatar" aria-hidden="true">{workspaceName.slice(0, 1).toUpperCase()}</span><strong title={workspaceName}>{workspaceName}</strong></div>
      <div className="nav-caption">WORKSPACE</div><nav aria-label="Main navigation"><button className={`nav-item ${page === 'policies' ? 'selected' : ''}`} onClick={() => setPage('policies')}><LayoutList size={19} />Policies<span className="nav-count">{overview.data?.records ?? '—'}</span></button>
        <button className={`nav-item ${page === 'due' ? 'selected' : ''}`} onClick={() => setPage('due')}><CalendarDays size={19} />Due List</button>
        <button className={`nav-item ${page === 'renewals' ? 'selected' : ''}`} onClick={() => setPage('renewals')}><ListChecks size={19} />Renewal Lists</button>
        <button className={`nav-item ${page === 'business' ? 'selected' : ''}`} onClick={() => setPage('business')}><BriefcaseBusiness size={19} />New Business</button>
        <button className={`nav-item ${page === 'lapsation' ? 'selected' : ''}`} onClick={() => setPage('lapsation')}><CalendarClock size={19} />Policy Lapsation</button>
        <button className={`nav-item ${page === 'families' ? 'selected' : ''}`} onClick={() => setPage('families')}><UsersRound size={19} />Family View</button>
        <button className={`nav-item ${page === 'files' ? 'selected' : ''}`} onClick={() => setPage('files')}><Files size={19} />Uploaded files<span className="nav-count">{overview.data?.files ?? '—'}</span></button>
        {account?.is_admin && <button className="nav-item nav-admin" onClick={() => setApprovalsOpen(true)}><UserRoundCheck size={19} />User approvals</button>}
        <button className="nav-item" onClick={() => setProfileOpen(true)}><UserRoundCheck size={19} />My profile</button></nav>
      <div className="sidebar-bottom"><div className="private-label"><span />Private workspace</div><div className="user-block"><span className="user-avatar">{(name || 'P').slice(0, 2).toUpperCase()}</span><span><strong title={email}>{name || 'Your account'}</strong><small>Your account</small></span><button className="icon-button" aria-label="Sign out" onClick={() => void signOut().catch(setSignoutError)}><LogOut size={17} /></button></div></div>
    </aside>
    <div className="workspace-main"><header className="topbar"><div><span className="breadcrumb">Workspace</span><span className="breadcrumb-slash">/</span><strong>{pageDetails[page].label}</strong></div><div className="topbar-right"><label className="agency-select topbar-agency"><span>Agency</span><strong className="agency-value" aria-hidden="true">{agents.isPending ? 'Loading…' : agency === 'all' ? 'All' : agency === 'unassigned' ? 'No agent code' : agency.slice(5)}</strong><select aria-label="Agency / Agent code" value={agency} onChange={e => setAgency(e.target.value)} disabled={agents.isPending}><option value="all">All</option><option value={`code:${OTHER_AGENCY_CODE}`}>{OTHER_AGENCY_CODE}</option>{agents.data?.has_unassigned || agency === 'unassigned' ? <option value="unassigned">No agent code</option> : null}{agents.data?.items.filter(code => code !== OTHER_AGENCY_CODE).map(code => <option key={code} value={`code:${code}`}>{code}</option>)}{agency.startsWith('code:') && agency.slice(5) !== OTHER_AGENCY_CODE && !agents.data?.items.includes(agency.slice(5)) && <option value={agency}>{agency.slice(5)} (no records)</option>}</select><ChevronDown size={14} aria-hidden="true" /></label><button className="icon-button" aria-label="Refresh workspace" onClick={() => void cache.invalidateQueries()}><RefreshCw size={17} className={overview.isFetching ? 'spin' : ''} /></button><button className="icon-button mobile-signout" aria-label="Sign out of workspace" onClick={() => void signOut().catch(setSignoutError)}><LogOut size={17} /></button><span className="topbar-avatar">{(name || 'P').slice(0, 1).toUpperCase()}</span></div></header>
      <main className={`page-content${page === 'policies' ? ' policy-workspace-content' : ''}`}>{page === 'policies' && <div className="page-heading workspace-heading">
        <div><h1>{pageDetails[page].title}<span className="title-dot">.</span></h1><p>{pageDetails[page].description}</p></div>
        <div className="page-actions workspace-toolbar">{canWrite && <>
          <div className="workspace-toolbar-menus" role="group" aria-label="Policy menus">
            <ActionMenu label="Actions" ariaLabel="Workspace actions" icon={MoreHorizontal} items={actionItems} onSelect={chooseAction} />
            <ActionMenu label="Import" ariaLabel="Import options" icon={FolderInput} items={importItems} onSelect={chooseAction} />
          </div>
          <button className="button workspace-commission" aria-label="Upload Commission Bill" onClick={() => setUploading('commission_bill')}><FolderUp size={16} />Commission bill</button>
          <button className="button button-primary" onClick={() => setCreating(true)}><Plus size={17} />Add policy</button>
        </>}</div>
      </div>}

        {agents.error && <ErrorNotice error={agents.error} retry={() => void agents.refetch()} />}
        {page === 'policies' && <section className="metrics" aria-label="Workspace overview">{[
          { label: 'Total policies', value: overview.data?.all, icon: FileStack, note: agency === 'all' ? 'All your policy records' : 'Within the selected agency', tone: 'sage' },
          { label: 'Active records', value: overview.data?.active, icon: ShieldCheck, note: 'Policies with Active status', tone: 'mint' },
          { label: 'Uploaded files', value: overview.data?.files, icon: Files, note: 'Uploads across all agencies', tone: 'sand' },
          { label: 'Due this month', value: overview.data?.due, icon: CalendarDays, note: 'Open this month’s Due List', tone: 'lavender', onClick: () => { setDueVisit(value => value + 1); setPage('due') } },
        ].map(({ label, value, icon: Icon, note, tone, onClick }) => {
          const content = <><div className="metric-top"><span>{label}</span><span className={`metric-icon ${tone}`}><Icon size={19} strokeWidth={1.7} /></span></div><strong>{value === undefined ? '—' : value.toLocaleString('en-IN')}</strong><small>{note}</small></>
          return onClick ? <button type="button" className="metric metric-link" key={label} aria-label="Due this month — open Due List" onClick={onClick}>{content}</button> : <article className="metric" key={label}>{content}</article>
        })}</section>}
        {!!signoutError && <ErrorNotice error={signoutError} />}
        {accessError ? <div className="panel access-panel"><ErrorNotice error={overview.error} /><p>Sign in with an approved account. A local development token works only with a local development backend.</p><button className="button" onClick={() => void signOut().catch(setSignoutError)}>Return to sign in</button></div> : <>
          {overview.error && <ErrorNotice error={overview.error} retry={() => void overview.refetch()} />}
          {page === 'policies' ? <Policies key="register" agency={agency} creating={creating} onCreatingChange={setCreating} onUpload={() => setUploading('commission_bill')} notify={notify} /> : page === 'due' ? <DueList key={dueVisit} agency={agency} canWrite={canWrite} notify={notify} /> : page === 'renewals' ? <RenewalLists canWrite={canWrite} /> : page === 'business' ? <NewBusiness agency={agency} notify={notify} /> : page === 'lapsation' ? <Lapsation agency={agency} notify={notify} /> : page === 'families' ? <Families agency={agency} notify={notify} /> : <FileLibrary onReview={setReview} onUpload={() => setUploading('commission_bill')} notify={notify} />}
        </>}
        <footer className="page-footer"><span><ShieldCheck size={14} />Your original policy values are preserved.</span><span>{overview.dataUpdatedAt ? `Updated ${timestamp(new Date(overview.dataUpdatedAt).toISOString())}` : 'PolicyAtlas · Your policy workspace'}</span></footer>
      </main>
    </div>
    {uploading && <UploadModal documentType={uploading} onClose={() => setUploading(null)} onReview={id => { setUploading(null); setReview(id) }} notify={notify} />}
    {review && <ReviewModal id={review} onClose={() => setReview(null)} notify={notify} />}
    {choosingHead && <ChooseFamilyHeadModal onClose={() => setChoosingHead(false)} notify={notify} />}
    {transferring && <TransferFCCodeModal onClose={() => setTransferring(false)} notify={notify} />}
    {lateFeesOpen && <LateFeeModal agency={agency} onClose={() => setLateFeesOpen(false)} />}
    {depositing && <PolicyDepositModal onClose={() => setDepositing(false)} notify={notify} />}
    {backingUp && <RegisterBackupModal onClose={() => setBackingUp(false)} notify={notify} />}
    {approvalsOpen && <UserApprovalsModal onClose={() => setApprovalsOpen(false)} />}
    {profileOpen && <ProfileModal onClose={() => setProfileOpen(false)} />}
    {deleting && <DeleteDataModal kind={deleting} onClose={() => setDeleting(null)} onDeleted={message => { if (deleting === 'policies') setAgency('all'); setDeleting(null); notify(message) }} />}
    {toast && <div className="toast" role="status"><Check size={18} /><span>{toast}</span><button className="icon-button" aria-label="Dismiss notification" onClick={() => setToast('')}><X size={16} /></button></div>}
  </div>
}
