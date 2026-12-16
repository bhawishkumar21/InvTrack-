import { useQuery } from '@tanstack/react-query'

import { api } from './client'

export interface Health {
  status: 'ok'
  service: string
  version: string
  environment: string
  server_time_utc: string
  business_date: string
  business_timezone: string
}

export interface Readiness {
  status: 'ready' | 'degraded'
  database: 'ok' | 'unavailable' | 'not_configured' | 'misconfigured'
}

const POLL_MS = 30_000

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => api.get<Health>('/health', undefined, signal),
    refetchInterval: POLL_MS,
    retry: 1,
  })
}

export function useReadiness() {
  return useQuery({
    queryKey: ['health', 'ready'],
    queryFn: ({ signal }) => api.get<Readiness>('/health/ready', undefined, signal),
    refetchInterval: POLL_MS,
    retry: 1,
  })
}
