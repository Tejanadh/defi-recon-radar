"""Tests for diff normalization, rename matching, library classification, and flattened splitting."""

from src.diffing import compute_normalized_diff, score_upgrade


def test_crlf_lf_whitespace_bom_comments_spdx_imports():
    base = (
        "// SPDX-License-Identifier: MIT\n"
        "pragma solidity ^0.8.20;\n"
        "import './A.sol';\n"
        "import './B.sol';\n"
        "contract Vault {\n"
        "    uint256 public total;\n"
        "}\n"
    )
    crlf = "\ufeff" + base.replace("\n", "\r\n")
    r1 = compute_normalized_diff({"src/Vault.sol": base}, {"src/Vault.sol": crlf})
    assert r1.added_lines_count == 0 and r1.removed_lines_count == 0

    comment_and_spdx = (
        "// SPDX-License-Identifier: Apache-2.0\n"
        "pragma solidity 0.8.24;\n"
        "import './B.sol';\n"
        "import './A.sol';\n"
        "// extra comment\n"
        "contract Vault {   \n"
        "    uint256 public total; /* inline */\n"
        "}   \n"
    )
    r2 = compute_normalized_diff({"src/Vault.sol": base}, {"src/Vault.sol": comment_and_spdx})
    assert r2.added_lines_count == 0 and r2.removed_lines_count == 0
    assert r2.pragma_changed is True


def test_rename_move_and_genuine_3_line_change():
    old_code = "contract Foo {\n    uint256 a;\n    function ping() external returns (uint256) { return a; }\n}\n"
    r_move = compute_normalized_diff({"old/Dir/FooBar.sol": old_code}, {"new/Place/Renamed.sol": old_code})
    assert r_move.added_lines_count == 0 and r_move.removed_lines_count == 0

    new_code = (
        "contract Foo {\n"
        "    uint256 a;\n"
        "    uint256 b;\n"
        "    function ping() external returns (uint256) { return a + b; }\n"
        "    function pong() external { b = 1; }\n"
        "}\n"
    )
    r_3 = compute_normalized_diff({"src/Foo.sol": old_code}, {"src/Foo.sol": new_code})
    assert r_3.added_lines_count == 3 and r_3.removed_lines_count == 1


def test_oz_library_bump_and_flattened_ownable_ignored():
    old_files = {
        "@openzeppelin/contracts/access/Ownable.sol": "abstract contract Ownable { address private _owner; }\n",
        "src/Vault.sol": "contract Vault { uint256 x; }\n",
    }
    new_files = {
        "@openzeppelin/contracts/access/Ownable.sol": "abstract contract Ownable { address private _owner; function owner() public view returns (address) { return _owner; } }\n",
        "src/Vault.sol": "contract Vault { uint256 x; }\n",
    }
    sr = score_upgrade(old_files, new_files)
    assert sr.score == 0

    flat_old = (
        "abstract contract Ownable {\n    address private _owner;\n}\n"
        "contract MyVault {\n    uint256 public assets;\n}\n"
    )
    flat_new = (
        "abstract contract Ownable {\n    address private _owner;\n    uint256 private _v2Pad;\n}\n"
        "contract MyVault {\n    uint256 public assets;\n}\n"
    )
    r_flat = compute_normalized_diff({"Flat.sol": flat_old}, {"Flat.sol": flat_new})
    assert r_flat.added_lines_count == 0 and r_flat.removed_lines_count == 0
