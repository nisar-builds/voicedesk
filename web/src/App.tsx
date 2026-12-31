import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { CallerPage } from './CallerPage'
import { StaffPage } from './StaffPage'

const client = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
    mutations: { retry: 0 },
  },
})

export default function App() {
  const staff = window.location.pathname.startsWith('/staff')
  return (
    <QueryClientProvider client={client}>
      {staff ? <StaffPage /> : <CallerPage />}
      <nav className="fixed bottom-2 right-2 text-xs text-slate-700">
        <a className="hover:text-slate-400" href="/">
          caller
        </a>
        <span className="px-1">·</span>
        <a className="hover:text-slate-400" href="/staff">
          front desk
        </a>
      </nav>
    </QueryClientProvider>
  )
}
