import type { Policy } from '../types'

export default function CommissionFlags({ metadata }: { metadata: Policy['metadata'] }) {
  return <span className="commission-flags">
    {metadata.created_from_commission_bill === 'yes' && <span className="badge badge-commission">Commission: created</span>}
    {metadata.updated_from_commission_bill === 'yes' && <span className="badge badge-commission">Commission: updated</span>}
  </span>
}
