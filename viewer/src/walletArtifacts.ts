// Generated from pinned product, fixture and Safe release artifacts.
export const vaultInit = { size: 39556, hash: "0xf0322d1130314f95fdc7421c78e2815227eb6bd0fef032e55de27f55e89a98d3" } as const
export const AgreementVault = [
  {"type":"function","name":"accept","inputs":[{"name":"expectedHash","type":"bytes32","internalType":"bytes32"}],"outputs":[],"stateMutability":"nonpayable"},
  {"type":"function","name":"fund","inputs":[{"name":"expectedHash","type":"bytes32","internalType":"bytes32"}],"outputs":[],"stateMutability":"nonpayable"},
  {"type":"function","name":"fundedPrincipal0","inputs":[],"outputs":[{"name":"","type":"uint256","internalType":"uint256"}],"stateMutability":"view"},
  {"type":"function","name":"fundedPrincipal1","inputs":[],"outputs":[{"name":"","type":"uint256","internalType":"uint256"}],"stateMutability":"view"},
  {"type":"function","name":"positionLiquidity","inputs":[],"outputs":[{"name":"","type":"uint128","internalType":"uint128"}],"stateMutability":"view"},
  {"type":"event","name":"TermsPublished","inputs":[{"name":"revision","type":"uint256","indexed":true,"internalType":"uint256"},{"name":"termsHash","type":"bytes32","indexed":true,"internalType":"bytes32"}],"anonymous":false},
  {"type":"error","name":"AdjustmentCooldown","inputs":[]},
  {"type":"error","name":"AlreadyActivated","inputs":[]},
  {"type":"error","name":"ConflictingIdentity","inputs":[{"name":"identity","type":"address","internalType":"address"}]},
  {"type":"error","name":"CutoffReached","inputs":[]},
  {"type":"error","name":"ExecutionTick","inputs":[]},
  {"type":"error","name":"IncompleteFunding","inputs":[]},
  {"type":"error","name":"InsufficientCustody","inputs":[{"name":"custodian","type":"address","internalType":"address"},{"name":"token","type":"address","internalType":"address"},{"name":"available","type":"uint256","internalType":"uint256"},{"name":"required","type":"uint256","internalType":"uint256"}]},
  {"type":"error","name":"InvalidDecimals","inputs":[{"name":"token","type":"address","internalType":"address"}]},
  {"type":"error","name":"InvalidEscrow","inputs":[]},
  {"type":"error","name":"InvalidObservation","inputs":[]},
  {"type":"error","name":"InvalidOperation","inputs":[]},
  {"type":"error","name":"InvalidPeriod","inputs":[]},
  {"type":"error","name":"InvalidRange","inputs":[]},
  {"type":"error","name":"InvalidSeedLiquidity","inputs":[]},
  {"type":"error","name":"InvalidServiceHook","inputs":[]},
  {"type":"error","name":"InvalidWindow","inputs":[]},
  {"type":"error","name":"LiquidityLimit","inputs":[]},
  {"type":"error","name":"MissingAddress","inputs":[]},
  {"type":"error","name":"MissingAgreementId","inputs":[]},
  {"type":"error","name":"NotAccepted","inputs":[]},
  {"type":"error","name":"NotCancelled","inputs":[]},
  {"type":"error","name":"NotFunded","inputs":[]},
  {"type":"error","name":"NotManager","inputs":[]},
  {"type":"error","name":"NotParty","inputs":[]},
  {"type":"error","name":"NotTreasury","inputs":[]},
  {"type":"error","name":"PositionMismatch","inputs":[]},
  {"type":"error","name":"PrincipalLimit","inputs":[]},
  {"type":"error","name":"ReentrantCall","inputs":[]},
  {"type":"error","name":"ReferenceMismatch","inputs":[]},
  {"type":"error","name":"SeedInputLimit","inputs":[]},
  {"type":"error","name":"SettlementMismatch","inputs":[]},
  {"type":"error","name":"TermsClosed","inputs":[]},
  {"type":"error","name":"TransferFailed","inputs":[{"name":"token","type":"address","internalType":"address"}]},
  {"type":"error","name":"UnexpectedBalance","inputs":[{"name":"token","type":"address","internalType":"address"},{"name":"account","type":"address","internalType":"address"}]},
  {"type":"error","name":"UnreadableReference","inputs":[]},
  {"type":"error","name":"UnsortedCurrencies","inputs":[]},
  {"type":"error","name":"UnsupportedParameters","inputs":[]},
  {"type":"error","name":"WrongChain","inputs":[]},
  {"type":"error","name":"WrongTermsHash","inputs":[{"name":"expected","type":"bytes32","internalType":"bytes32"},{"name":"current","type":"bytes32","internalType":"bytes32"}]},
] as const
export const ServiceHook = [
  {"type":"function","name":"poolManager","inputs":[],"outputs":[{"name":"","type":"address","internalType":"contract IPoolManager"}],"stateMutability":"view"},
] as const
export const CustodyToken = [
  {"type":"function","name":"allowance","inputs":[{"name":"","type":"address","internalType":"address"},{"name":"","type":"address","internalType":"address"}],"outputs":[{"name":"","type":"uint256","internalType":"uint256"}],"stateMutability":"view"},
  {"type":"function","name":"approve","inputs":[{"name":"spender","type":"address","internalType":"address"},{"name":"amount","type":"uint256","internalType":"uint256"}],"outputs":[{"name":"","type":"bool","internalType":"bool"}],"stateMutability":"nonpayable"},
] as const
export const SafeL2 = [
  {"anonymous":false,"inputs":[{"indexed":true,"internalType":"bytes32","name":"txHash","type":"bytes32"},{"indexed":false,"internalType":"uint256","name":"payment","type":"uint256"}],"name":"ExecutionSuccess","type":"event"},
  {"inputs":[{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"value","type":"uint256"},{"internalType":"bytes","name":"data","type":"bytes"},{"internalType":"enum Enum.Operation","name":"operation","type":"uint8"},{"internalType":"uint256","name":"safeTxGas","type":"uint256"},{"internalType":"uint256","name":"baseGas","type":"uint256"},{"internalType":"uint256","name":"gasPrice","type":"uint256"},{"internalType":"address","name":"gasToken","type":"address"},{"internalType":"address payable","name":"refundReceiver","type":"address"},{"internalType":"bytes","name":"signatures","type":"bytes"}],"name":"execTransaction","outputs":[{"internalType":"bool","name":"","type":"bool"}],"stateMutability":"payable","type":"function"},
  {"inputs":[{"internalType":"address","name":"start","type":"address"},{"internalType":"uint256","name":"pageSize","type":"uint256"}],"name":"getModulesPaginated","outputs":[{"internalType":"address[]","name":"array","type":"address[]"},{"internalType":"address","name":"next","type":"address"}],"stateMutability":"view","type":"function"},
  {"inputs":[],"name":"getOwners","outputs":[{"internalType":"address[]","name":"","type":"address[]"}],"stateMutability":"view","type":"function"},
  {"inputs":[],"name":"getThreshold","outputs":[{"internalType":"uint256","name":"","type":"uint256"}],"stateMutability":"view","type":"function"},
  {"inputs":[{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"value","type":"uint256"},{"internalType":"bytes","name":"data","type":"bytes"},{"internalType":"enum Enum.Operation","name":"operation","type":"uint8"},{"internalType":"uint256","name":"safeTxGas","type":"uint256"},{"internalType":"uint256","name":"baseGas","type":"uint256"},{"internalType":"uint256","name":"gasPrice","type":"uint256"},{"internalType":"address","name":"gasToken","type":"address"},{"internalType":"address","name":"refundReceiver","type":"address"},{"internalType":"uint256","name":"_nonce","type":"uint256"}],"name":"getTransactionHash","outputs":[{"internalType":"bytes32","name":"","type":"bytes32"}],"stateMutability":"view","type":"function"},
  {"inputs":[],"name":"nonce","outputs":[{"internalType":"uint256","name":"","type":"uint256"}],"stateMutability":"view","type":"function"},
] as const
export const CreateCall = [
  {"anonymous":false,"inputs":[{"indexed":true,"internalType":"address","name":"newContract","type":"address"}],"name":"ContractCreation","type":"event"},
  {"inputs":[{"internalType":"uint256","name":"value","type":"uint256"},{"internalType":"bytes","name":"deploymentData","type":"bytes"}],"name":"performCreate","outputs":[{"internalType":"address","name":"newContract","type":"address"}],"stateMutability":"nonpayable","type":"function"},
] as const
export const runtimes = {"AgreementVault":{"hash":"0xde5514cb017fcc998319924fb1ec4502bd7d6f3148b20be1a923971cfa3d6f0e","slots":[[812,32],[1668,32],[1727,32],[1908,32],[2008,32],[3482,32],[4144,32],[5579,32],[6940,32],[7029,32],[7101,32],[9472,32],[9746,32],[10390,32],[10818,32],[10890,32],[11662,32],[13536,32],[13598,32],[13693,32],[13964,32],[14783,32],[14935,32],[15964,32],[16005,32],[16048,32],[16086,32],[16131,32],[16178,32],[16392,32],[17669,32],[17844,32],[17901,32],[18032,32],[18802,32],[19683,32],[19755,32],[20290,32]]},"ServiceHook":{"hash":"0x73230509d0856053a47283e105808ee3fd67439168ff06d0bb48be0124483d8b","slots":[]},"CompensationEscrow":{"hash":"0x76082f23cc67c0474236056b14b5b8a558edb66f0159ac42bbfe607a064cc67c","slots":[]},"PoolManager":{"hash":"0xee10e39532af988ca93d2858c9dbc9b9420708e8727c8fc98330ec83c8f3e3c8","slots":[[9301,32]]},"CustodyToken":{"hash":"0x6f6d8efd8b60660498ae2d28ca0e5d4a245085a10275b9e4b639b6e1b4c71ac8","slots":[]},"DemoToken":{"hash":"0xbdb5ce47fe042672e5d7bf7fd179188438ec5a7e9d9d94d2c3bc3e2ead65a1cc","slots":[]},"MockOpeningReferenceAdapter":{"hash":"0xe81a9bf50e8618ef723695e5b60a43ee27e5e3d0dd334540a23d07c48b0d70a6","slots":[]},"DemoReference":{"hash":"0x130dfe12389b810ebd30abf0493459cfa8ec1a94b75e03a19335c3e250799715","slots":[[77,32],[239,32]]},"HookInstaller":{"hash":"0x59905ac4bea2926a91f0ab996f4beb37a510c882e42a01de204b80c66076e2dd","slots":[]},"OpeningQuote":{"hash":"0xa8485c14790516f1b6157700cd0ba3c75c14577d07dc1c3e08ab65ea30bdb186","slots":[]},"SafeProxy":{"hash":"0xd7d408ebcd99b2b70be43e20253d6d92a8ea8fab29bd3be7f55b10032331fb4c","slots":[]},"SafeL2":{"hash":"0xb1f926978a0f44a2c0ec8fe822418ae969bd8c3f18d61e5103100339894f81ff","slots":[]},"CreateCall":{"hash":"0x2b3060c55fcb8275653e99ad511a71f67ba76934ed66a7d74d6e68b52afff889","slots":[]}} as const
export const sepolia = {"chainId": 1301, "block": 68880930, "blockHash": "0x1d80409d961d8cea66acd471e44b039f94c82b959247b18bd1a9275e4ce409bc", "core": "0x00b036b58a818b1bc34d502d3fe730db729e62ac", "coreHash": "0x7c5e10e0bd8580e13b48751e4cd7db6315577488d0f76b20bc6c8bcbe2646dc0"} as const
