"""Known-safe upgrades and initializers stay quiet."""

from src.diffing import score_upgrade, score_whole_source
from src.telegram import send_protocol_alert


PAIR = """
contract UniswapV2Pair {
    address public factory;
    address public token0;
    function initialize(address _token0, address _token1) external {
        require(msg.sender == factory, 'UniswapV2: FORBIDDEN');
        token0 = _token0;
    }
}
"""

CADC = """
contract Cadc {
    address public author;
    mapping(bytes32 => bool) public authorizations;
    function cancelAuthorization(bytes32 authId, bytes calldata signature) external {
        require(_recover(authId, signature) == author, "CADC: not author");
        delete authorizations[authId];
    }
    function _recover(bytes32 authId, bytes calldata signature) internal pure returns (address) {
        return address(0);
    }
}
"""


def test_uniswap_v2_initialize_factory_guard_is_quiet():
    res = score_whole_source({"UniswapV2Pair.sol": PAIR}, contract_name="UniswapV2Pair")
    assert res.score == 0, res.signals
    upgraded = score_upgrade(
        {"Old.sol": "contract Old { function ping() external {} }"},
        {"UniswapV2Pair.sol": PAIR},
    )
    assert not any("initialize" in s for s in upgraded.signals), upgraded.signals


def test_cadc_rename_does_not_flag_existing_cancel():
    new = CADC.replace("contract Cadc", "contract CadcDeprecated")
    new += "\n// @deprecated beacon implementation renamed\n"
    res = score_upgrade(
        {"contracts/Cadc.sol": CADC},
        {"contracts/CadcDeprecated.sol": new},
    )
    assert not any("cancelAuthorization" in s for s in res.signals), res.signals
    assert res.score < 4


def test_project_x_is_not_labeled_founder(monkeypatch):
    captured = []
    monkeypatch.setattr("src.telegram.send_message", lambda text: captured.append(text) or True)
    send_protocol_alert(
        {
            "alert_type": "TVL_SURGE",
            "name": "Example",
            "category": "Lending",
            "chains": ["Ethereum"],
            "tvl": 1_000_000,
            "change_1h": 20,
            "change_1d": 40,
            "twitter": "justlend",
            "llama_url": "https://defillama.com/protocol/example",
        }
    )
    assert captured
    assert "Founder" not in captured[0]
    assert ">@justlend</a>" in captured[0] or "@justlend" in captured[0]
