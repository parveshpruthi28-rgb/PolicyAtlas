import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ApiError } from './lib'
import App from './App'
import './styles.css'

export const queryClient = new QueryClient({ defaultOptions: {
  queries: { staleTime: 30_000, refetchOnWindowFocus: true, retry: (count, error) => count < 1 && (!(error instanceof ApiError) || error.status >= 500) },
  mutations: { retry: false },
} })
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><QueryClientProvider client={queryClient}><App /></QueryClientProvider></React.StrictMode>,
)
