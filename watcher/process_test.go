package main

import (
	"context"
	"strings"
	"testing"
	"time"
)

func TestValueFilterSkipsCodeAndTrace(t *testing.T) {
	fix := &FixtureFetcher{
		Balances: map[string]string{"0x1111111111111111111111111111111111111111": "0"},
		Codes:    map[string]string{"0x1111111111111111111111111111111111111111": "0x6000"},
	}
	block := Block{
		Number:    10,
		Timestamp: time.Now().Unix(),
		Receipts: []Receipt{{
			TxHash:          "0xaa",
			ContractAddress: "0x1111111111111111111111111111111111111111",
			ValueWei:        "0",
		}},
	}
	rep, err := ProcessBlock(context.Background(), block, fix, nil, time.Now(), false)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Alerts) != 0 {
		t.Fatalf("dust deploy alerted: %+v", rep.Alerts)
	}
	if rep.Traced {
		t.Fatal("traced a block that failed the value filter")
	}
	if rep.Latency != "not measured" || rep.DeploymentWithin30s != nil || rep.BytecodeWithin2m != nil || rep.SourceWithin5m != nil {
		t.Fatalf("empty block counted as a latency pass: %+v", rep)
	}
	if rep.LiveSLO != nil {
		t.Fatal("live_slo set without a live head")
	}
	for _, call := range fix.Calls {
		if strings.HasPrefix(call, "code:") || strings.HasPrefix(call, "source:") || strings.HasPrefix(call, "trace:") {
			t.Fatalf("pulled code or trace before the filter: %s", call)
		}
	}
}

func TestLateHeadMisses30sEvenIfHandlingIsFast(t *testing.T) {
	addr := "0x2222222222222222222222222222222222222222"
	fix := &FixtureFetcher{
		Balances: map[string]string{addr: "0"},
		Codes:    map[string]string{addr: "0x63abcdef1256"},
	}
	block := Block{
		Number:    11,
		Timestamp: time.Now().Add(-40 * time.Second).Unix(),
		Receipts: []Receipt{{
			TxHash:          "0xbb",
			ContractAddress: addr,
			ValueWei:        "1000000000000000000",
		}},
	}
	rep, err := ProcessBlock(context.Background(), block, fix, nil, time.Now(), true)
	if err != nil {
		t.Fatal(err)
	}
	if rep.HeadLagMs < 30000 {
		t.Fatalf("head lag=%d", rep.HeadLagMs)
	}
	if rep.DeploymentWithin30s == nil || *rep.DeploymentWithin30s {
		t.Fatalf("40s-old block counted as within 30s: %+v", rep)
	}
	if rep.LiveSLO == nil || *rep.LiveSLO {
		t.Fatalf("live_slo should be false when head lag exceeds 30s: %+v", rep)
	}
}

func TestQueuedDelayMisses30sAndClearsLiveSLO(t *testing.T) {
	addr := "0x2222222222222222222222222222222222222222"
	fix := &FixtureFetcher{
		Balances: map[string]string{addr: "0"},
		Codes:    map[string]string{addr: "0x63abcdef1256"},
	}
	ago := time.Now().Add(-35 * time.Second)
	block := Block{
		Number:    11,
		Timestamp: ago.Unix(),
		Receipts: []Receipt{{
			TxHash:          "0xbb",
			ContractAddress: addr,
			ValueWei:        "1000000000000000000",
		}},
	}
	rep, err := ProcessBlock(context.Background(), block, fix, nil, ago, true)
	if err != nil {
		t.Fatal(err)
	}
	if rep.HeadLagMs > 2000 {
		t.Fatalf("head lag=%d", rep.HeadLagMs)
	}
	if rep.DeploymentWithin30s == nil || *rep.DeploymentWithin30s {
		t.Fatalf("35s queue delay counted as within 30s: %+v", rep)
	}
	if rep.LiveSLO == nil || *rep.LiveSLO {
		t.Fatalf("live_slo true after notice missed 30s: %+v", rep)
	}
	if rep.BytecodeWithin2m == nil || !*rep.BytecodeWithin2m {
		t.Fatalf("35s should still be inside 2m: %+v", rep)
	}
}

func TestBytecodeAndSourceUseBlockTimestamp(t *testing.T) {
	addr := "0x2222222222222222222222222222222222222222"
	fix := &FixtureFetcher{
		Balances:    map[string]string{addr: "0"},
		Codes:       map[string]string{addr: "0x63abcdef1256"},
		VerifiedSet: map[string]bool{addr: true},
		Sources:     map[string]map[string]string{addr: {"A.sol": "contract A {}"}},
	}
	ago := time.Now().Add(-6 * time.Minute)
	block := Block{
		Number:    11,
		Timestamp: ago.Unix(),
		Receipts: []Receipt{{
			TxHash:          "0xbb",
			ContractAddress: addr,
			ValueWei:        "1000000000000000000",
		}},
	}
	rep, err := ProcessBlock(context.Background(), block, fix, nil, ago, true)
	if err != nil {
		t.Fatal(err)
	}
	if rep.BytecodeWithin2m == nil || *rep.BytecodeWithin2m {
		t.Fatalf("bytecode flag ignored block age: %+v", rep)
	}
	if rep.SourceWithin5m == nil || *rep.SourceWithin5m {
		t.Fatalf("source flag ignored block age: %+v", rep)
	}
	if rep.LiveSLO == nil || *rep.LiveSLO {
		t.Fatalf("live_slo true: %+v", rep)
	}
}

func TestFundedDeployAlertsWithoutTracingEveryReceipt(t *testing.T) {
	addr := "0x2222222222222222222222222222222222222222"
	fix := &FixtureFetcher{
		Balances: map[string]string{addr: "0"},
		Codes:    map[string]string{addr: "0x63abcdef1256"},
	}
	block := Block{
		Number: 11,
		Receipts: []Receipt{{
			TxHash:          "0xbb",
			ContractAddress: addr,
			ValueWei:        "1000000000000000000",
		}},
	}
	start := time.Now()
	rep, err := ProcessBlock(context.Background(), block, fix, nil, start, false)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Alerts) != 1 {
		t.Fatalf("alerts: %+v", rep.Alerts)
	}
	if !rep.Traced {
		t.Fatal("flagged block should trace internal creates")
	}
	if rep.BytecodeWithin2m == nil || !*rep.BytecodeWithin2m || rep.DeploymentWithin30s == nil || !*rep.DeploymentWithin30s {
		t.Fatalf("latency: %+v", rep)
	}
	if rep.SourceWithin5m != nil {
		t.Fatal("unverified deploy counted a verified-source latency")
	}
	text := FormatAlert(rep.Alerts[0])
	for _, want := range []string{"review hint", "new contract deployment", addr, "tx_value"} {
		if !strings.Contains(text, want) {
			t.Fatalf("alert missing %q:\n%s", want, text)
		}
	}
}

func TestCADCRenameStaysQuiet(t *testing.T) {
	oldImpl := "0x3333333333333333333333333333333333333333"
	newImpl := "0x4444444444444444444444444444444444444444"
	oldSrc := `contract Cadc {
        address public author;
        function cancelAuthorization(bytes32 authId, bytes calldata signature) external {
            require(_recover(authId, signature) == author, "CADC: not author");
        }
        function _recover(bytes32 authId, bytes calldata signature) internal pure returns (address) { return address(0); }
    }`
	newSrc := strings.Replace(oldSrc, "contract Cadc", "contract CadcDeprecated", 1) + "\n// @deprecated\n"
	fix := &FixtureFetcher{
		Sources: map[string]map[string]string{
			oldImpl: {"Cadc.sol": oldSrc},
			newImpl: {"CadcDeprecated.sol": newSrc},
		},
		Codes: map[string]string{oldImpl: "0x6000", newImpl: "0x6000"},
	}
	block := Block{Number: 12, Receipts: []Receipt{{
		TxHash: "0xcc",
		Logs: []Log{{
			Address: "0x5555555555555555555555555555555555555555",
			Topics:  []string{topicBeaconUpgraded, "0x000000000000000000000000" + newImpl[2:]},
			OldImpl: oldImpl,
			NewImpl: newImpl,
		}},
	}}}
	rep, err := ProcessBlock(context.Background(), block, fix, RustFilters(filtersBin(t)), time.Now(), false)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Alerts) != 0 {
		t.Fatalf("CADC rename alerted: %+v", rep.Alerts)
	}
	if len(rep.Suppressed) != 1 {
		t.Fatalf("expected one suppressed upgrade, got %+v", rep.Suppressed)
	}
}

func TestHistoricalWithdrawUpgradeFlags(t *testing.T) {
	oldImpl := "0x6666666666666666666666666666666666666666"
	newImpl := "0x7777777777777777777777777777777777777777"
	oldSrc := `contract Pool { mapping(address => uint256) public balances; function deposit(uint256 amount) external { balances[msg.sender] = amount; } }`
	newSrc := `contract Pool {
        mapping(address => uint256) public balances;
        function deposit(uint256 amount) external { balances[msg.sender] = amount; }
        function withdraw(address to, uint256 amount) external { token.transfer(to, amount); balances[to] = 0; }
    }`
	fix := &FixtureFetcher{
		Sources: map[string]map[string]string{
			oldImpl: {"Pool.sol": oldSrc},
			newImpl: {"Pool.sol": newSrc},
		},
	}
	// Shape of the Radiant Capital BSC upgrade on 2024-10-16: a new
	// implementation behind a proxy. This is the review-hint shape, not a drain.
	block := Block{Number: 43123456, Timestamp: 1729102260, Receipts: []Receipt{{
		TxHash: "0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c",
		Logs: []Log{{
			Address: "0x8888888888888888888888888888888888888888",
			Topics:  []string{topicUpgraded, "0x000000000000000000000000" + newImpl[2:]},
			OldImpl: oldImpl,
			NewImpl: newImpl,
		}},
	}}}
	rep, err := ProcessBlock(context.Background(), block, fix, RustFilters(filtersBin(t)), time.Now(), false)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Alerts) != 1 {
		t.Fatalf("alerts=%d suppressed=%d", len(rep.Alerts), len(rep.Suppressed))
	}
	text := FormatAlert(rep.Alerts[0])
	for _, want := range []string{"withdraw", "review hint", oldImpl, newImpl, "not a finding"} {
		if !strings.Contains(text, want) {
			t.Fatalf("missing %q in\n%s", want, text)
		}
	}
	if rep.BytecodeWithin2m == nil || !*rep.BytecodeWithin2m || rep.SourceWithin5m == nil || !*rep.SourceWithin5m || rep.DeploymentWithin30s == nil || !*rep.DeploymentWithin30s {
		t.Fatalf("latency fail: %+v", rep)
	}
}

func filtersBin(t *testing.T) string {
	t.Helper()
	return defaultFilters()
}
