export interface HealthResponse {
  status: string
  app: string
  environment: string
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch('/api/v1/health')
  if (!response.ok) {
    throw new Error(`后端请求失败（${response.status}）`)
  }
  return (await response.json()) as HealthResponse
}
