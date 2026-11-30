const API_BASE_URL = '/api'

export interface GetConfigResponse {
  app_id: string
  token: string
  uid: string
  channel_name: string
  agent_uid: string
}

export async function getConfig(options?: { channel?: string; uid?: string | number }): Promise<GetConfigResponse> {
  const params = new URLSearchParams()
  if (options?.channel !== undefined && options.channel !== '') {
    params.set('channel', options.channel)
  }
  if (options?.uid !== undefined && options.uid !== '') {
    params.set('uid', String(options.uid))
  }

  const query = params.toString()
  const response = await fetch(`${API_BASE_URL}/get_config${query ? `?${query}` : ''}`, {
    method: 'GET',
  })

  if (!response.ok) {
    const error = await response.json()
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  const result = await response.json()
  if (result.code !== 0 || !result.data) {
    throw new Error(result.msg || 'Failed to get configuration')
  }
  return result.data
}

export interface StartAgentSession {
  agentId: string
  panelKey?: string
}

export interface MemoryTurn {
  recall_ms: number | null
  knowledge_ms: number | null
  first_token_ms: number | null
  items: { source: string; text: string }[]
}

export interface MemorySnapshot {
  mode: string
  known: boolean | null
  last_call_at: string | null
  in_memory: boolean
  turns: MemoryTurn[]
}

async function requestStartAgent(
  channelName: string,
  rtcUid: number,
  userUid: number,
  userKey?: string,
): Promise<{ agent_id: string; panel_key?: string }> {
  const payload: Record<string, unknown> = { channelName, rtcUid, userUid }
  if (userKey && userKey.trim()) {
    payload.userKey = userKey.trim()
  }

  const response = await fetch(`${API_BASE_URL}/startAgent`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })

  if (!response.ok) {
    const error = await response.json()
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  const result = await response.json()
  if (result.code !== 0 || !result.data?.agent_id) {
    throw new Error(result.msg || 'Failed to start agent')
  }
  return result.data
}

export async function startAgent(channelName: string, rtcUid: number, userUid: number, userKey?: string): Promise<string> {
  const data = await requestStartAgent(channelName, rtcUid, userUid, userKey)
  return data.agent_id
}

export async function startAgentSession(
  channelName: string,
  rtcUid: number,
  userUid: number,
  userKey?: string,
): Promise<StartAgentSession> {
  const data = await requestStartAgent(channelName, rtcUid, userUid, userKey)
  return { agentId: data.agent_id, panelKey: data.panel_key }
}

export async function getMemory(agentId: string, panelKey: string): Promise<MemorySnapshot> {
  const response = await fetch(`${API_BASE_URL}/memory/${encodeURIComponent(agentId)}`, {
    cache: 'no-store',
    headers: { 'X-Panel-Key': panelKey },
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return (await response.json()).data
}

export async function stopAgent(agentId: string): Promise<void> {
  if (!agentId) return

  const response = await fetch(`${API_BASE_URL}/stopAgent`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ agentId }),
  })

  if (!response.ok) {
    const error = await response.json()
    throw new Error(error.detail || `HTTP ${response.status}`)
  }
}
