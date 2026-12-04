# Frontend wallet connection requirements

Decision: user-approved on 1 December 2026 for Prompt 9. Prompt 10 implements the connection requirements below.

- Use RainbowKit for wallet selection and connection UI, Wagmi for connection/connector state, and Viem for Ethereum interaction. Reuse the existing Viem layer where compatible.
- Select compatible versions after inspecting the current React/Viem dependencies; pin resolved dependencies in the lockfile. Do not blindly copy Poincare's version ranges or configuration.
- Detect installed providers using supported discovery (including EIP-6963). Preserve correct selection with multiple extensions and the controlled-provider test harness.
- Support account/network changes, rejection, reconnect and disconnect. Connecting alone must never request a transaction, message signature or token approval.
- Enable WalletConnect/mobile connections only with a valid project configuration and verified behavior. Never ship a placeholder project ID as a functioning integration or show unsupported connectors as available. A project ID is public configuration, not a signing secret; configure allowed origins as applicable.
- Theme RainbowKit's dialog with Unison's pink light/dark design. Persist the shared theme across landing/application navigation and reload; verify contrast, focus management, keyboard operation and mobile layout.
- Load connector/UI dependencies with the application where practical so the landing page stays lightweight.
- Keep connected owner, treasury Safe, manager and executor identities distinct. RainbowKit connection does not replace Safe threshold signing, transaction preparation or execution verification.
- Preserve exact allowances, deployment/run identity, terms revision and Safe nonce checks, simulation, pending/replacement reconciliation, duplicate prevention, inner Safe outcome verification and independent principal recovery.
- Keep existing local operator boundaries. WalletConnect does not make a loopback operator publicly deployable.
- Verify adapter parity and affected EOA/Safe browser journeys after integration. Document extension and mobile compatibility only when actually exercised.

## Prompt 10 implementation evidence

The wallet route loads RainbowKit 2.2.9, Wagmi 2.19.5, Viem 2.47.6 and TanStack React Query 5.90.5 with React 19.1.1. The previous Viem 2.37.13 pin lacked the exported action that Wagmi Core 2.22.1 imports. The app uses EIP-6963 discovery and an injected fallback for older providers. Reconnection looks up only the previously selected connector. The MetaMask SDK 0.33.1 deprecation warning comes from the Wagmi connectors dependency tree. The app does not configure that SDK connector or WalletConnect.

The controlled Chromium picker check selected one of two announced extensions, used the keyboard in a narrow viewport, reloaded the same selection and disconnected. It recorded the RPC methods and saw no signing or transaction request on connection. The review-only browser checks exercised rejected connection, account and network changes and stale bindings. The lifecycle checks used separate browser profiles for participating roles. Actual extensions and mobile wallet compatibility still need participant evidence. [Browser entry points and HTTPS session configuration](LOCAL-VIEWER.md#separate-computers-on-unichain-sepolia)
