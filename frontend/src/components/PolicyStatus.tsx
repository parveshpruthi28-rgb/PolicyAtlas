import { Badge } from './ui'
import { type Policy } from '../types'

export default function PolicyStatus({ policy }: { policy: Policy }) {
  return <span className="policy-status" title={policy.status_reason}>
    <Badge value={policy.status ?? 'active'} />
    {policy.metadata.deleted_at && <span className="policy-archive-label">Archived</span>}
  </span>
}

