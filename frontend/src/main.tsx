import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from './app/App'
import ShopkeeperView from './features/shopkeeper/ShopkeeperView'
import './styles.css'

// Two views, one bundle, chosen by the URL: `/` is the telecaller console and
// `/?shop=<session id>` is the shopkeeper's handset for the same call. A query
// parameter rather than a router, because two views do not justify the dependency and
// the shopkeeper link has to be something an operator can copy and paste.
const isShopkeeper = new URLSearchParams(window.location.search).has('shop')

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Master data (retailers, products, inventory snapshots) does not change under
      // us: the workbook is imported by hand. Call state does, and those queries set
      // their own staleness.
      staleTime: 5 * 60 * 1000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      {isShopkeeper ? <ShopkeeperView /> : <App />}
    </QueryClientProvider>
  </StrictMode>,
)
