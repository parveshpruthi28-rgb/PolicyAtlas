import { useEffect, useState } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useAuth } from '../auth'
import { request } from '../lib'
import type { FamilyMember, Page } from '../types'
import { ErrorNotice } from './ui'

export default function FamilyMemberPicker({ code, selected, disabled, onSelect }: {
  code: string; selected: string; disabled: boolean; onSelect: (member: FamilyMember | null) => void
}) {
  const { token } = useAuth()
  const [queryCode, setQueryCode] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setQueryCode(code), 300)
    return () => clearTimeout(timer)
  }, [code])
  const matchesCode = code === queryCode
  const members = useInfiniteQuery({
    queryKey: ['family-members', queryCode], enabled: !!queryCode.trim() && matchesCode,
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => request<Page<FamilyMember> & { offset: number; limit: number }>(`/api/v1/family-members?${new URLSearchParams({ fc_code: queryCode, offset: String(pageParam), limit: '50' })}`, token, { signal }),
    getNextPageParam: page => page.offset + page.limit < page.total ? page.offset + page.limit : undefined,
    refetchOnWindowFocus: false,
  })
  if (!code.trim()) return null
  const items = matchesCode ? members.data?.pages.flatMap(page => page.items) ?? [] : []
  const loading = !matchesCode || members.isPending
  return <div className="family-member-picker field-full">
    <label className="field">Existing family member<select aria-label="Existing family member" value={items.some(member => member.policy_number === selected) ? selected : ''} disabled={disabled || loading || !items.length} onChange={e => onSelect(items.find(member => member.policy_number === e.target.value) ?? null)}>
      <option value="">{loading ? 'Finding family members…' : items.length ? 'Choose a member, or enter details manually' : 'No existing members for this FC Code'}</option>
      {items.map(member => <option key={member.policy_number} value={member.policy_number}>{member.policy_holder || 'Unnamed policyholder'}{member.date_of_birth ? ` · DOB ${member.date_of_birth}` : ''} · Policy {member.policy_number}</option>)}
    </select></label>
    {members.error && matchesCode ? <ErrorNotice error={members.error} retry={() => void members.refetch()} /> : <p className="subtle">{loading ? 'Looking up active policies with this exact FC Code.' : !items.length ? 'You can enter a new member’s details below.' : 'Copies name, date of birth, mobile, address, and email. Missing details are left blank. You can edit the copied values.'}</p>}
    {matchesCode && members.hasNextPage && <button type="button" className="button button-small" disabled={disabled || members.isFetching} onClick={() => void members.fetchNextPage()}>{members.isFetchingNextPage ? 'Loading members…' : 'Load more members'}</button>}
  </div>
}
