import { useEffect, useRef, useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RainbowKitProvider, darkTheme, lightTheme, useConnectModal } from '@rainbow-me/rainbowkit'
import '@rainbow-me/rainbowkit/styles.css'
import { WagmiProvider, createConfig, http, injected, useAccount, useConnect, useConnectors, useDisconnect, useReconnect } from 'wagmi'
import { foundry, unichainSepolia } from 'viem/chains'
import type { EIP1193Provider } from 'viem'
import type { ReactNode } from 'react'

const legacy = (window as Window & { ethereum?: EIP1193Provider }).ethereum
export const sepoliaOnly = document.querySelector('meta[name="unison-environment"]')?.getAttribute('content') === 'sepolia'
const config = createConfig({
  chains: sepoliaOnly ? [unichainSepolia] : [foundry, unichainSepolia],
  multiInjectedProviderDiscovery: true,
  connectors: legacy ? [injected({shimDisconnect: true})] : [],
  transports: { [foundry.id]: http('http://127.0.0.1:8545'), [unichainSepolia.id]: http('https://sepolia.unichain.org') },
})
const queries = new QueryClient()
const palette = { accentColor: '#a6165a', accentColorForeground: '#ffffff' }

/** Keep the installed-wallet picker and its saved theme scoped to the wallet route. */
export function WalletProviders({ children }: { children: ReactNode }) {
  const [dark, setDark] = useState(() => {
    const saved = localStorage.getItem('unison-wallet-theme')
    return saved ? saved === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches
  })
  return <WagmiProvider config={config} reconnectOnMount={false}><QueryClientProvider client={queries}>
    <RainbowKitProvider modalSize="compact" theme={dark ? darkTheme(palette) : lightTheme(palette)}>
      {children}<footer><button onClick={() => {
        localStorage.setItem('unison-wallet-theme', dark ? 'light' : 'dark'); setDark(!dark)
      }}>Use {dark ? 'light' : 'dark'} wallet dialog</button></footer>
    </RainbowKitProvider></QueryClientProvider></WagmiProvider>
}

/** Bind all wallet reads and signing calls to the connector Wagmi actually selected. */
export function useWalletConnection() {
  const session = useAccount()
  const connectors = useConnectors()
  const { openConnectModal } = useConnectModal()
  const { connectAsync, isPending } = useConnect()
  const { disconnect } = useDisconnect()
  const [declined, setDeclined] = useState(false)
  const [binding, setBinding] = useState<{ uid: string; provider: EIP1193Provider }>()
  const connector = session.status === 'connected' ? session.connector : undefined
  const { reconnect } = useReconnect()
  const saved = useRef(localStorage.getItem('unison-last-connector'))
  useEffect(() => {
    const previous = connectors.find(candidate => candidate.id === saved.current)
    if (previous && session.status === 'disconnected') {
      saved.current = null
      reconnect({connectors: [previous]})
    }
  }, [connectors, session.status, reconnect])
  useEffect(() => {
    if (connector) localStorage.setItem('unison-last-connector', connector.id)
  }, [connector])
  useEffect(() => {
    let active = true
    setBinding(undefined); setDeclined(false)
    connector?.getProvider().then(provider => {
      if (active && provider) setBinding({uid: connector.uid, provider: provider as EIP1193Provider})
    }).catch(() => { if (active) setBinding(undefined) })
    return () => { active = false }
  }, [connector])
  const announced = connectors.filter(c => c.id !== 'injected')
  /** Use the discovery dialog for advertised providers and support one legacy injected transport. */
  async function connect() {
    setDeclined(false)
    if (announced.length) openConnectModal?.()
    else if (legacy && connectors[0]) {
      try { await connectAsync({connector: connectors[0]}) } catch { setDeclined(true) }
    }
  }
  return {account: session.address, chain: session.chainId, provider: connector && binding?.uid === connector.uid ? binding.provider : undefined,
    available: Boolean(legacy || announced.length), connect, disconnect: () => {
      saved.current = null; localStorage.removeItem('unison-last-connector'); disconnect()
    }, declined, isPending}
}
