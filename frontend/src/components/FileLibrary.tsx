import { useEffect, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Download, FileText, FolderOpen, FolderUp, Search, X } from 'lucide-react'
import { useAuth } from '../auth'
import { fileSize, request, timestamp } from '../lib'
import { documentLabel, type Page, type UploadedFile } from '../types'
import { Badge, Empty, ErrorNotice, Loading, Pagination, UpdatingResults } from './ui'

export default function FileLibrary({ onReview, onUpload, notify }: { onReview: (id: string) => void; onUpload: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [documentType, setDocumentType] = useState('')
  const [offset, setOffset] = useState(0)
  const [downloading, setDownloading] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => { const timer = setTimeout(() => { setQuery(search); setOffset(0) }, 300); return () => clearTimeout(timer) }, [search])
  const params = new URLSearchParams({ offset: String(offset), limit: '20', search: query })
  if (status) params.set('status', status)
  if (documentType) params.set('document_type', documentType)
  const files = useQuery({ queryKey: ['files', params.toString()], queryFn: ({ signal }) => request<Page<UploadedFile>>(`/api/v1/uploaded-files?${params}`, token, { signal }), placeholderData: keepPreviousData })
  async function download(file: UploadedFile) {
    setDownloading(file.id); setError(null)
    try {
      const blob = await request<Blob>(`/api/v1/uploaded-files/${file.id}/download`, token)
      const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = file.original_filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
      notify('Original file downloaded.')
    } catch (e) { setError(e) } finally { setDownloading(null) }
  }
  return <section className="panel"><div className="panel-heading"><div><h2>Uploaded files <span className="count-pill">{files.data?.total ?? '—'}</span></h2><p>Original documents and a complete upload history.</p></div><span className="small-label">PDF / EXCEL</span></div>
    <div className="table-toolbar"><div className="search-input"><Search size={18} /><input aria-label="Search uploaded files" placeholder="Search by filename…" maxLength={200} value={search} onChange={e => setSearch(e.target.value)} />{search && <button className="icon-button" aria-label="Clear file search" onClick={() => setSearch('')}><X size={15} /></button>}</div><select className="status-select" aria-label="File status filter" value={status} onChange={e => { setStatus(e.target.value); setOffset(0) }}><option value="">All upload statuses</option><option value="processed">Ready to review</option><option value="committed">Saved</option><option value="duplicate">Duplicate</option><option value="discarded">Discarded</option><option value="failed">Failed</option><option value="pending">Pending</option></select><select className="status-select" aria-label="Document type filter" value={documentType} onChange={e => { setDocumentType(e.target.value); setOffset(0) }}><option value="">All document types</option><option value="nb_statement">NB statement</option><option value="commission_bill">Commission bill</option><option value="policy_list">Policy list · addresses</option><option value="fpr">First Premium Receipt</option><option value="xlsx">Excel policy list</option></select></div>
    {!!error && <ErrorNotice error={error} />}{files.error && <ErrorNotice error={files.error} retry={() => void files.refetch()} />}
    {files.isFetching && files.data && !files.error && <UpdatingResults previous={files.isPlaceholderData} />}
    {files.isPending ? <Loading label="Loading uploaded files…" /> : !files.error && !files.data?.items.length ? <Empty icon={<FolderOpen size={28} />} title={search || status || documentType ? 'No files match your search' : 'Your documents belong here'} description={search || status || documentType ? 'Try another filename or upload status.' : 'Upload a PDF statement to keep the original and extract its policies.'} action={search || status || documentType ? <button className="button" onClick={() => { setSearch(''); setQuery(''); setStatus(''); setDocumentType(''); setOffset(0) }}>Clear filters</button> : <button className="button button-primary" onClick={onUpload}><FolderUp size={17} />Upload PDFs</button>} /> : <div className={`table-scroll ${files.isPlaceholderData ? 'is-refreshing' : ''}`} aria-busy={files.isFetching}><table className="data-table file-table"><thead><tr><th>Document</th><th>Type</th><th>Uploaded</th><th>Size</th><th>Status</th><th>Actions</th></tr></thead><tbody>{files.data?.items.map(file => <tr key={file.id}><td><div className="file-cell"><span className="pdf-icon"><FileText size={22} /><small>{file.document_type === 'xlsx' ? 'XLSX' : 'PDF'}</small></span><span><strong>{file.original_filename}</strong><small>{file.error_message || (file.duplicate_of_id ? 'Same content as a previous upload' : 'Original statement retained')}</small></span></div></td><td><span className="document-kind">{documentLabel(file.document_type)}</span></td><td>{timestamp(file.uploaded_at)}</td><td className="numeric-text">{fileSize(file.byte_size)}</td><td><Badge value={file.status} />{file.import_status === 'discarded' && file.status !== 'discarded' && <Badge value="discarded" />}</td><td><div className="row-actions">{file.import_id && <button className="text-button" onClick={() => onReview(file.import_id!)}>{file.status === 'committed' || file.status === 'discarded' || file.import_status === 'discarded' ? 'View import' : 'Review import'}<ArrowUpRight size={15} /></button>}{file.has_original && <button className="icon-button" title="Download original" aria-label={`Download ${file.original_filename}`} disabled={downloading === file.id} onClick={() => void download(file)}><Download size={17} /></button>}</div></td></tr>)}</tbody></table></div>}
    <Pagination offset={offset} limit={20} total={files.data?.total ?? 0} onChange={setOffset} />
  </section>
}
