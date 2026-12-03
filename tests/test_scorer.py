"""Tests for W4 scorer: 5 audited protocols < MIN_SIGNAL_SCORE, 3 synthetic vulns >= 4."""

import json
import pathlib

from src.config import MIN_SIGNAL_SCORE
from src.diffing import score_upgrade, score_whole_source
from src.filters import custom_sources_only

AUDITED_DIR = pathlib.Path(__file__).resolve().parent / "fixtures" / "audited"


def test_five_audited_protocols_score_below_threshold():
    fixture_files = sorted(AUDITED_DIR.glob("*.json"))
    assert len(fixture_files) == 5, f"Expected 5 audited fixtures, found {len(fixture_files)}"
    for fp in fixture_files:
        data = json.loads(fp.read_text(encoding="utf-8"))
        sources = data["sources"]
        assert len(sources) > 0, f"Empty sources in {fp.name}"

        whole = score_whole_source(sources)
        assert whole.score < MIN_SIGNAL_SCORE, (
            f"{fp.name} scored {whole.score} >= {MIN_SIGNAL_SCORE}: {whole.signals}"
        )

        same_upg = score_upgrade(sources, sources)
        assert same_upg.score == 0, f"{fp.name} self-diff scored {same_upg.score}"


def test_three_synthetic_vulnerable_upgrades_fire():
    base_contract = {
        "src/Vault.sol": (
            "contract Vault {\n"
            "    uint256 public total;\n"
            "    bool private locked;\n"
            "    modifier nonReentrant() { require(!locked); locked = true; _; locked = false; }\n"
            "    function withdraw(address to) external nonReentrant {\n"
            "        (bool ok, ) = to.call{value: 1 ether}(\"\");\n"
            "        require(ok);\n"
            "    }\n"
            "}\n"
        )
    }

    # (a) Adds ERC-4626 style math without virtual offset
    vuln_a = {
        "src/Vault.sol": base_contract["src/Vault.sol"]
        + "contract ShareVault {\n"
        "    function convertToShares(uint256 assets) public pure returns (uint256) { return assets; }\n"
        "}\n"
    }
    assert score_upgrade(base_contract, vuln_a).score >= MIN_SIGNAL_SCORE

    # (b) Removes nonReentrant from external call function
    vuln_b = {
        "src/Vault.sol": (
            "contract Vault {\n"
            "    uint256 public total;\n"
            "    bool private locked;\n"
            "    function withdraw(address to) external {\n"
            "        (bool ok, ) = to.call{value: 1 ether}(\"\");\n"
            "        require(ok);\n"
            "    }\n"
            "}\n"
        )
    }
    assert score_upgrade(base_contract, vuln_b).score >= MIN_SIGNAL_SCORE

    # (c) Adds unguarded initialize/reinitializer
    vuln_c = {
        "src/Vault.sol": base_contract["src/Vault.sol"].replace(
            "    uint256 public total;\n",
            "    uint256 public total;\n    function reinitializeV2(address admin) external { total = uint160(admin); }\n",
        )
    }
    assert score_upgrade(base_contract, vuln_c).score >= MIN_SIGNAL_SCORE


def test_modified_oz_delegatecall_fires_and_library_only_scores_zero():
    old_lib = {
        "@openzeppelin/contracts/proxy/ERC1967/ERC1967Utils.sol": "library ERC1967Utils { function get() internal pure returns (uint256) { return 1; } }\n"
    }
    new_lib = {
        "@openzeppelin/contracts/proxy/ERC1967/ERC1967Utils.sol": "library ERC1967Utils { function get(address t, bytes memory d) internal { t.delegatecall(d); } }\n"
    }
    sr = score_upgrade(old_lib, new_lib)
    assert sr.score >= MIN_SIGNAL_SCORE
    assert any("modified_library" in s for s in sr.signals)

    assert custom_sources_only(old_lib) == {}
    assert score_whole_source(old_lib).score == 0
