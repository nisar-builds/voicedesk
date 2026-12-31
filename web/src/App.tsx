import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { CallerPage } from './CallerPage'

// One client for the app. Retries are off by default here because a failed
// turn is better reported to the caller than silently retried — they are
// standing there waiting, and the backend already retries the model itself.
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
    mutations: { retry: 0 },
  },
})

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <CallerPage />
    </QueryClientProvider>
  )
}

export default App
