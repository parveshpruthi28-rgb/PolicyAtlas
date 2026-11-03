export const OTHER_AGENCY_CODE = 'Others'

// Prefixing code values keeps real codes such as "all" distinct from UI options.
export function agencyParams(agency: string) {
  const params = new URLSearchParams()
  if (agency === 'unassigned') params.set('without_agent_code', 'true')
  else if (agency.startsWith('code:')) params.set('agent_code', agency.slice(5))
  return params
}
