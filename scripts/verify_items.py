"""Verify Item 7: Optimism CallScheduled (160337420) + USD filter pass/drop examples."""

from src.config import MIN_TARGET_USD
from src.radar import fetch_protocols_list
from src.rpc import RpcPool
from src.timelock import scan_timelock_range
from src.value import estimate_usd_value


def main() -> None:
    # 1. Optimism CallScheduled at block 160337420
    op_pool = RpcPool(10)
    state: dict = {"timelock_ops": {}}
    tl_upgrades, tl_count = scan_timelock_range(op_pool, 160337420, 160337420, state)
    print(f"=== Optimism Timelock block 160337420 (CallScheduled={tl_count}, upgrades={len(tl_upgrades)}) ===")
    for u in tl_upgrades:
        print(
            f"  timelock={u.timelock_address} proxy={u.proxy_address} "
            f"new_impl={u.new_impl} selector={u.selector} delay={u.delay_sec}s"
        )

    # 2. USD filter pass vs drop (real proxies: Across SpokePool / USDC vs low-value proxy)
    eth_pool = RpcPool(1)
    protos = fetch_protocols_list()
    high_val = estimate_usd_value(eth_pool, 1, "0x5c7BCd6E7De5423a257D81B442095A1a6ced35C5", protocols=protos)
    low_val = estimate_usd_value(eth_pool, 1, "0xf30961bd6db121029e62aecf6888317a1d19035a", protocols=protos)
    print(f"\n=== USD Filter (MIN_TARGET_USD=${MIN_TARGET_USD:,.0f}) ===")
    print(f"  PASS example (Across SpokePool): usd=${high_val.usd_value:,.2f} source={high_val.value_source} holdings={high_val.top_holdings} -> passes={high_val.usd_value >= MIN_TARGET_USD}")
    print(f"  DROP example (0xf30961bd...): usd=${low_val.usd_value:,.2f} source={low_val.value_source} -> passes={low_val.usd_value >= MIN_TARGET_USD}")


if __name__ == "__main__":
    main()
