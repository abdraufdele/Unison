"""Regression checks for operator signer routing and private upstream reads."""

import subprocess
import traceback
from unittest.mock import Mock, patch
from web3 import IPCProvider, Web3
from hexbytes import HexBytes
from web3.datastructures import AttributeDict

from deployment import sendOperation
from environment import OperatorRpc
from forkReads import forwardRead
from safeTransaction import localInstance


# Exercise the signed branch with a simulated receipt and inspect the subprocess environment before dispatch.
def checkSimulatedSigner():
    socket = "/tmp/unison-routing-regression.ipc"
    w = Mock()
    w.provider = IPCProvider(socket)
    w.eth.chain_id = 1301
    actor = Web3.to_checksum_address("0x" + "11" * 20)
    fn = Mock(spec=["data_in_transaction"])
    fn.data_in_transaction = "0x1234"
    w.eth.get_transaction_count.return_value = 7
    w.eth.wait_for_transaction_receipt.return_value = AttributeDict(
        {"status": 1, "transactionHash": HexBytes("0xaa")}
    )
    w.eth.get_transaction.return_value = AttributeDict(
        {"from": actor, "nonce": 7, "input": HexBytes("0x1234"), "to": None}
    )
    public = "https://sepolia.unichain.org"
    with patch("deployment.subprocess.check_output", return_value="0xaa") as cast:
        sendOperation(w, {"rpc": public, "chainId": 1301}, fn, actor, "example")
        assert cast.call_args.kwargs["env"]["ETH_RPC_URL"] == socket
        assert public not in cast.call_args.args[0]
    # Cast may put a private provider URL into its failure stream. Check the traceback an operator would see.
    marker = "redaction-test-marker"
    failure = subprocess.CalledProcessError(1, ["cast", "send"], stderr=f"https://rpc.invalid/{marker}")
    with patch("deployment.subprocess.check_output", side_effect=failure) as cast:
        try:
            sendOperation(w, {"rpc": public, "chainId": 1301}, fn, actor, "example")
        except RuntimeError as exc:
            assert "Cast submission failed (exit 1)" in str(exc)
            assert marker not in "".join(traceback.format_exception(exc))
            assert cast.call_args.kwargs["stderr"] == subprocess.PIPE
        else:
            raise AssertionError("failed keystore submission reported success")
    print("Keystore failure diagnostics omit private provider output.")
    print("Simulated keystore route uses only the owned IPC endpoint.")


# Confirm that even an HTTP transport failure containing the full URL yields only the method and error type.
def checkTransportError():
    url = "https://rpc.invalid/private-example"
    provider = OperatorRpc(url)
    with patch.object(Web3.HTTPProvider, "make_request", side_effect=ConnectionError(url)):
        try:
            provider.make_request("eth_chainId", [])
        except ConnectionError as exc:
            assert "eth_chainId" in str(exc) and url not in str(exc) and exc.__suppress_context__
        else:
            raise AssertionError("transport error was lost")
    print("RPC transport errors omit endpoint credentials.")


# Reject an HTTP signer before the first RPC and check that fork forwarding refuses wallet methods.
def checkSafeRouting():
    provider = OperatorRpc("https://rpc.invalid")
    with patch.object(provider, "make_request") as upstream:
        try:
            localInstance(Web3(provider))
        except ValueError as error:
            assert str(error) == "expected owned Anvil IPC"
        else:
            raise AssertionError("Safe signer accepted HTTP")
        for method in ("eth_signTypedData_v4", "eth_sendTransaction", "eth_sendRawTransaction"):
            assert forwardRead(provider, {"id": 1, "method": method})["error"]["code"] == -32601
        upstream.assert_not_called()
    print("Safe HTTP signer and three upstream wallet methods rejected before transport.")


if __name__ == "__main__":
    checkSimulatedSigner()
    checkTransportError()
    checkSafeRouting()
