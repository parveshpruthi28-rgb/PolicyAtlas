import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, FileText, FolderUp, LoaderCircle, Plus, X } from 'lucide-react'
import { useAuth } from '../auth'
import { fileSize, request, timestamp } from '../lib'
import { documentLabel, type DocumentType, type UploadedFile } from '../types'
import { Badge, ErrorNotice, Modal } from './ui'

const MB = 1024 * 1024
export function validateFiles(files: File[], format: 'pdf' | 'xlsx' = 'pdf'): string | null {
  const kind = format === 'xlsx' ? 'XLSX files' : 'PDFs'
  if (format === 'xlsx' && files.length > 1) return 'Choose one XLSX file at a time (maximum 2500 policies per file).'
  if (files.length > 10) return `Choose at most 10 ${kind} per upload.`
  if (files.some(file => !file.name.toLowerCase().endsWith(`.${format}`))) return `Please choose ${format.toUpperCase()} files only.`
  if (format === 'xlsx' && files.some(file => file.size > 2 * MB)) return 'Each XLSX must be 2 MB or smaller. Split the workbook into files of at most 2500 policies.'
  if (files.some(file => file.size > 10 * MB)) return `Each ${format.toUpperCase()} must be 10 MB or smaller.`
  if (files.reduce((sum, file) => sum + file.size, 0) > 30 * MB) return 'The combined upload must be 30 MB or smaller.'
  return null
}
export default function UploadModal({ onClose, onReview, notify, documentType = 'nb_statement' }: { onClose: () => void; onReview: (id: string) => void; notify: (value: string) => void; documentType?: DocumentType }) {
  const excel = documentType === 'xlsx'
  const format = excel ? 'xlsx' : 'pdf'
  const kind = excel ? 'XLSX files' : 'PDFs'
  const { token } = useAuth()
  const cache = useQueryClient()
  const latest = useQuery({ queryKey: ['latest-commission-import'], enabled: documentType === 'commission_bill', staleTime: 0,
    queryFn: ({ signal }) => request<{ file: UploadedFile | null; committed_at: string | null; row_count: number }>('/api/v1/commission-imports/latest', token, { signal }) })
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const upload = useMutation({ mutationFn: async () => {
    const data = new FormData(); files.forEach(file => data.append('files', file))
    return request<{ files: UploadedFile[] }>(excel ? '/api/v1/xlsx-imports' : documentType === 'fpr' ? '/api/v1/fpr-imports' : documentType === 'policy_list' ? '/api/v1/address-imports' : documentType === 'commission_bill' ? '/api/v1/commission-imports' : '/api/v1/imports', token, { method: 'POST', body: data })
  }, onSuccess: result => { void cache.invalidateQueries(); const failed = result.files.filter(file => file.status === 'failed').length; notify(failed ? `${failed} file(s) could not be processed. Check the results.` : 'Files processed. Review the extracted policies before saving.') } })
  function addFiles(incoming: File[]) {
    const next = [...files, ...incoming]; const message = validateFiles(next, format)
    if (message) { setError(new Error(message)); return }
    setError(null); setFiles(next)
  }
  return <Modal fixedActions title={excel ? 'Upload Excel policy list' : documentType === 'fpr' ? 'Upload FPR for existing policies' : documentType === 'policy_list' ? 'Update addresses from Policy List' : documentType === 'commission_bill' ? 'Upload commission bills' : 'Upload NB statements'} description={`${documentLabel(documentType)} ${excel ? 'XLSX files' : 'PDFs'} · Review the extracted details before saving.`} onClose={() => { if (!upload.isPending) onClose() }}>
    <div className="modal-body">
      {documentType === 'commission_bill' && <section className="latest-commission" aria-label="Last imported commission bill">
        <FileText size={22} aria-hidden="true" /><div><h3>Last imported commission bill</h3>
          {latest.isPending ? <p role="status">Checking your last import…</p> : latest.error ? <ErrorNotice error={latest.error} retry={() => void latest.refetch()} /> : latest.data?.file ? <><strong>{latest.data.file.original_filename}</strong><p>Imported {timestamp(latest.data.committed_at)} · {latest.data.row_count.toLocaleString('en-IN')} policies</p></> : <p>No commission bill imported yet.</p>}
        </div>{latest.data?.file?.import_id && <button className="button button-small" disabled={upload.isPending} onClick={() => onReview(latest.data!.file!.import_id!)}>View import<ArrowRight size={15} /></button>}
      </section>}
      {!upload.data && <><input ref={input} className="sr-only" aria-label={excel ? 'Choose XLSX files' : 'Choose PDF files'} type="file" multiple={!excel} accept={excel ? '.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' : 'application/pdf,.pdf'} disabled={upload.isPending} onChange={e => { addFiles(Array.from(e.target.files ?? [])); e.target.value = '' }} />
        <button type="button" className={`dropzone ${dragging ? 'dragging' : ''}`} disabled={upload.isPending} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (!upload.isPending) addFiles(Array.from(e.dataTransfer.files)) }}><span className="drop-icon"><FolderUp size={30} strokeWidth={1.6} /></span><strong>Drop your {excel ? 'Excel policy lists' : 'PDF statements'} here</strong><span>or <b>browse files</b> on your device</span></button>
        {files.length > 0 && <div className="selected-files"><div className="selection-heading"><strong>{files.length} {files.length === 1 ? 'file' : 'files'} selected</strong><span>{fileSize(files.reduce((sum, file) => sum + file.size, 0))} total</span></div>{files.map((file, index) => <div className="selected-file" key={`${file.name}-${index}`}><FileText size={21} /><span><strong>{file.name}</strong><small>{fileSize(file.size)}</small></span><button className="icon-button" disabled={upload.isPending} aria-label={`Remove ${file.name}`} onClick={() => setFiles(files.filter((_, i) => i !== index))}><X size={16} /></button></div>)}<button className="text-button" disabled={upload.isPending} onClick={() => input.current?.click()}><Plus size={15} />Add more files</button></div>}
      </>}
      {upload.isPending && <div className="upload-progress" role="status"><LoaderCircle className="spin" size={21} /><div><strong>Uploading and reading your {kind}…</strong><p>This may take a little while. Please keep this window open.</p></div></div>}
      {upload.data && <div className="upload-results">{upload.data.files.map(file => <article key={file.id}><div className="result-heading"><FileText size={22} /><strong>{file.original_filename}</strong><Badge value={file.status} /></div>{file.error_message && <p className="result-error">{file.error_message}</p>}{file.duplicate_of_id && <p>{file.status === 'processed' ? 'This file was uploaded before. A fresh review has been created using the current import rules and policy register. Nothing is saved until you confirm.' : 'This file was uploaded before. Its existing import is linked below; policies will not be added twice.'}</p>}{file.import_id && <button className="button button-primary" onClick={() => onReview(file.import_id!)}>{documentType === 'policy_list' ? 'Review address updates' : 'Review extracted policies'}<ArrowRight size={16} /></button>}</article>)}</div>}
      {(error || upload.error) && <ErrorNotice error={error || upload.error} />}
      {!upload.data && <p className="subtle upload-note">{excel ? 'Maximum 2,500 policies · 2 MB per file.' : documentType === 'fpr' ? 'Choose First Premium Receipt PDFs. Match by policy number and fill only blank DOB, term, sum assured, payment mode, nominee, maturity, address, mobile, commencement date, premium-paying term, agency code and installment premium. FUP uses the commencement day when Next Premium Due has only month/year. FUP fills a blank date or advances to a later receipt date; equal, older, or invalid dates are ignored. Other saved values stay unchanged. To create a policy, use Upload FPR inside Add Policy.' : documentType === 'policy_list' ? 'Choose BLISS Policy List / Policy Statement PDFs in the supported format. Only addresses of matching active policies can update, across all agencies. No policies are added and no other fields change. Unmatched, masked, archived, and blank-address rows are skipped.' : documentType === 'commission_bill' ? 'Only Agency Commission - Details is used. Repeated policy numbers use the latest DueDt and that row’s premium, without summing. Existing FUP advances by the saved payment interval only when Adj.Date is present. Without a saved payment mode, new policies keep FUP blank and existing FUP stays unchanged.' : 'Choose N. B. Statement PDFs here. Use Upload Commission Bill for monthly commission bills.'}{!excel && ' Your original files are retained. Policy records are saved only after review and confirmation.'}</p>}
      {upload.error && <p className="subtle">If the request was interrupted, check Uploaded files before trying again. A file may already have been received.</p>}
    </div><div className="modal-footer"><button className="button" disabled={upload.isPending} onClick={onClose}>{upload.data ? 'Done' : 'Cancel'}</button>{!upload.data && <button className="button button-primary" disabled={!files.length || upload.isPending} onClick={() => { setError(null); upload.mutate() }}><FolderUp size={17} />{upload.isPending ? 'Processing…' : `Upload ${files.length || ''} ${excel ? (files.length === 1 ? 'XLSX file' : 'XLSX files') : files.length === 1 ? 'PDF' : 'PDFs'}`}</button>}</div>
  </Modal>
}
