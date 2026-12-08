package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math/big"
	"os/exec"
	"strings"
	"time"
)

const (
	topicUpgraded       = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
	topicBeaconUpgraded = "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e"
	topicAdminChanged   = "0x7e644d79422f17c01e4894b5f4f588d331ebfa28653d42ae832dc59e38c9798f"
	slotImpl            = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
	slotAdmin           = "0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103"
	slotBeacon          = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"

	targetDeploy   = 30 * time.Second
	targetBytecode = 2 * time.Minute
	targetSource   = 5 * time.Minute
)

// Fetcher reads chain state. Code and Source are called only after the value
// filter. TraceCreates is called only for a block that already has a deployment
// or upgrade worth looking at.
type Fetcher interface {
	Balance(ctx context.Context, addr string) (*big.Int, error)
	Storage(ctx context.Context, addr, slot string) (string, error)
	Verified(ctx context.Context, addr string) (bool, error)
	Code(ctx context.Context, addr string) (string, error)
	Source(ctx context.Context, addr string) (map[string]string, error)
	TraceCreates(ctx context.Context, block uint64) ([]string, error)
}

type Log struct {
	Address string   `json:"address"`
	Topics  []string `json:"topics"`
	Data    string   `json:"data"`
	OldImpl string   `json:"oldImpl,omitempty"`
	NewImpl string   `json:"newImpl,omitempty"`
}

type Receipt struct {
	TxHash          string `json:"transactionHash"`
	ContractAddress string `json:"contractAddress"`
	ValueWei        string `json:"valueWei"`
	Logs            []Log  `json:"logs"`
}

type Block struct {
	Number    uint64    `json:"number"`
	Timestamp int64     `json:"timestamp"`
	Chain     string    `json:"chain,omitempty"`
	Receipts  []Receipt `json:"receipts"`
}

type Hit struct {
	Pattern     string `json:"pattern"`
	Detail      string `json:"detail"`
	ReviewHint  bool   `json:"review_hint"`
	ForcesAlert bool   `json:"forces_alert"`
	AccessCheck string `json:"access_check"`
	Function    string `json:"function"`
}

type FilterOut struct {
	Hits            []Hit `json:"hits"`
	SuppressUpgrade bool  `json:"suppress_upgrade"`
	ReviewHint      bool  `json:"review_hint"`
}

type FilterRunner func(payload map[string]any) (FilterOut, error)

type Alert struct {
	Kind           string   `json:"kind"`
	Chain          string   `json:"chain"`
	Block          uint64   `json:"block"`
	TxHash         string   `json:"tx_hash,omitempty"`
	WhatChanged    string   `json:"what_changed"`
	Patterns       []Hit    `json:"patterns"`
	Addresses      []string `json:"addresses"`
	OldImpl        string   `json:"old_impl,omitempty"`
	NewImpl        string   `json:"new_impl,omitempty"`
	ValueNote      string   `json:"value_note"`
	ReviewHint     bool     `json:"review_hint"`
	AccessCheck    string   `json:"access_check,omitempty"`
	Suppressed     bool     `json:"suppressed"`
	Reason         string   `json:"suppress_reason,omitempty"`
	DeploymentMs   int64    `json:"deployment_lag_ms"`
	BytecodeMs     int64    `json:"bytecode_lag_ms"`
	SourceMs       int64    `json:"source_lag_ms"`
	SourceMeasured bool     `json:"source_measured,omitempty"`
}

type Report struct {
	Block               uint64  `json:"block"`
	Alerts              []Alert `json:"alerts"`
	Suppressed          []Alert `json:"suppressed"`
	Traced              bool    `json:"traced"`
	CodeReads           int     `json:"code_reads"`
	HeadLagMs           int64   `json:"head_lag_ms"`
	BlockAgeSec         int64   `json:"block_age_sec"`
	Latency             string  `json:"latency"`
	DeploymentWithin30s *bool   `json:"deployment_within_30s"`
	BytecodeWithin2m    *bool   `json:"bytecode_within_2m"`
	SourceWithin5m      *bool   `json:"source_within_5m"`
	LiveSLO             *bool   `json:"live_slo"`
}

type countingFetcher struct {
	Fetcher
	codeReads int
	traced    bool
}

func (c *countingFetcher) Code(ctx context.Context, addr string) (string, error) {
	c.codeReads++
	return c.Fetcher.Code(ctx, addr)
}

func (c *countingFetcher) TraceCreates(ctx context.Context, block uint64) ([]string, error) {
	c.traced = true
	return c.Fetcher.TraceCreates(ctx, block)
}

// ProcessBlock reads receipts, applies the value filter, and only then pulls
// bytecode or source. Traces run only after the block is flagged.
func ProcessBlock(ctx context.Context, block Block, fetch Fetcher, filters FilterRunner, handoff time.Time, live bool) (Report, error) {
	counted := &countingFetcher{Fetcher: fetch}
	var deploys []Receipt
	type upgrade struct {
		kind string
		rc   Receipt
		log  Log
	}
	var upgrades []upgrade
	for _, rc := range block.Receipts {
		if strings.TrimSpace(rc.ContractAddress) != "" && !isZero(rc.ContractAddress) {
			deploys = append(deploys, rc)
		}
		for _, lg := range rc.Logs {
			topic := strings.ToLower(first(lg.Topics))
			switch topic {
			case topicUpgraded:
				upgrades = append(upgrades, upgrade{"implementation_upgrade", rc, lg})
			case topicBeaconUpgraded:
				upgrades = append(upgrades, upgrade{"beacon_upgrade", rc, lg})
			case topicAdminChanged:
				upgrades = append(upgrades, upgrade{"proxy_admin_change", rc, lg})
			}
		}
	}

	var interesting []candidate
	for _, rc := range deploys {
		reason, err := interest(ctx, counted, rc.ContractAddress, rc.ValueWei)
		if err != nil {
			return Report{}, err
		}
		if reason != "" {
			interesting = append(interesting, candidate{rc.ContractAddress, rc.TxHash, reason, rc.ValueWei})
		}
	}
	flagged := len(interesting) > 0 || len(upgrades) > 0
	var internal []string
	if flagged {
		var err error
		internal, err = counted.TraceCreates(ctx, block.Number)
		if err != nil {
			internal = nil
		}
		for _, addr := range internal {
			if containsAddr(interesting, addr) || containsReceipt(deploys, addr) {
				continue
			}
			reason, err := interest(ctx, counted, addr, "0")
			if err != nil {
				return Report{}, err
			}
			if reason != "" {
				interesting = append(interesting, candidate{addr, "", reason + "+internal_create", "0"})
			}
		}
	}

	seen := time.Now()
	rep := Report{Block: block.Number, Traced: counted.traced}
	// Live latency is measured from head arrival. Replay uses processing start.
	origin := time.Now()
	if live && !handoff.IsZero() {
		origin = handoff
	}
	if live && block.Timestamp > 0 {
		rep.HeadLagMs = origin.UnixMilli() - block.Timestamp*1000
		if rep.HeadLagMs < 0 {
			rep.HeadLagMs = 0
		}
		ok := rep.HeadLagMs <= targetDeploy.Milliseconds()
		rep.LiveSLO = &ok
	}
	if block.Timestamp > 0 {
		rep.BlockAgeSec = origin.Unix() - block.Timestamp
		if rep.BlockAgeSec < 0 {
			rep.BlockAgeSec = 0
		}
	}

	for _, c := range interesting {
		alert, err := deploymentAlert(ctx, counted, filters, block, c.addr, c.tx, c.reason, origin, seen)
		if err != nil {
			return Report{}, err
		}
		rep.Alerts = append(rep.Alerts, alert)
	}

	for _, up := range upgrades {
		alert, err := upgradeAlert(ctx, counted, filters, block, up.kind, up.rc, up.log, origin, seen)
		if err != nil {
			return Report{}, err
		}
		if alert.Suppressed {
			rep.Suppressed = append(rep.Suppressed, alert)
			continue
		}
		rep.Alerts = append(rep.Alerts, alert)
	}

	rep.CodeReads = counted.codeReads
	if len(rep.Alerts) == 0 {
		rep.Latency = "not measured"
		return rep, nil
	}
	depOK, byteOK := true, true
	sourceSeen, sourceOK := false, true
	for _, a := range rep.Alerts {
		// Notice time is the block timestamp to the moment the deployment or
		// upgrade passed the value filter: socket lag plus post-arrival work.
		noticeMs := a.DeploymentMs
		if live {
			noticeMs += rep.HeadLagMs
		}
		if noticeMs > targetDeploy.Milliseconds() {
			depOK = false
		}
		byteMs := a.BytecodeMs
		if live {
			byteMs += rep.HeadLagMs
		}
		if byteMs > targetBytecode.Milliseconds() {
			byteOK = false
		}
		if a.SourceMeasured {
			sourceSeen = true
			sourceMs := a.SourceMs
			if live {
				sourceMs += rep.HeadLagMs
			}
			if sourceMs > targetSource.Milliseconds() {
				sourceOK = false
			}
		}
	}
	if live && !depOK {
		slo := false
		rep.LiveSLO = &slo
	}
	rep.DeploymentWithin30s = &depOK
	rep.BytecodeWithin2m = &byteOK
	if sourceSeen {
		rep.SourceWithin5m = &sourceOK
		rep.Latency = "measured"
	} else {
		rep.Latency = "bytecode measured; verified-source latency not measured"
	}
	return rep, nil
}

func deploymentAlert(ctx context.Context, fetch *countingFetcher, filters FilterRunner, block Block, addr, tx, reason string, start, seen time.Time) (Alert, error) {
	code, err := fetch.Code(ctx, addr)
	if err != nil {
		return Alert{}, err
	}
	bytecodeAt := time.Now()
	verified, _ := fetch.Verified(ctx, addr)
	var source map[string]string
	var sourceAt time.Time
	if verified {
		source, _ = fetch.Source(ctx, addr)
		if len(source) > 0 {
			sourceAt = time.Now()
		}
	}
	payload := map[string]any{
		"new_source":    source,
		"new_bytecode":  code,
		"contract_name": "",
	}
	out := runFilters(filters, payload)
	patterns := forcingOrNotes(out.Hits, verified)
	access := accessLabel(out.Hits, verified)
	alert := Alert{
		Kind:         "deployment",
		Chain:        chainName(block),
		Block:        block.Number,
		TxHash:       tx,
		WhatChanged:  "new contract deployment",
		Patterns:     patterns,
		Addresses:    []string{addr},
		ValueNote:    reason,
		ReviewHint:   true,
		AccessCheck:  access,
		DeploymentMs: seen.Sub(start).Milliseconds(),
		BytecodeMs:   bytecodeAt.Sub(start).Milliseconds(),
	}
	if !sourceAt.IsZero() {
		alert.SourceMs = sourceAt.Sub(start).Milliseconds()
		alert.SourceMeasured = true
	}
	return alert, nil
}

func upgradeAlert(ctx context.Context, fetch *countingFetcher, filters FilterRunner, block Block, kind string, rc Receipt, lg Log, start, seen time.Time) (Alert, error) {
	newImpl := lg.NewImpl
	if newImpl == "" {
		newImpl = topicAddress(lg)
	}
	oldImpl := lg.OldImpl
	if oldImpl == "" && block.Number > 0 {
		if hist, ok := fetch.Fetcher.(interface {
			StorageAt(context.Context, string, string, uint64) (string, error)
		}); ok {
			if word, err := hist.StorageAt(ctx, lg.Address, slotImpl, block.Number-1); err == nil {
				oldImpl = addrFromWord(word)
			}
		}
	}
	if oldImpl == "" && block.Number > 0 {
		// Proxies that predate the EIP-1967 slot still expose implementation().
		if caller, ok := fetch.Fetcher.(interface {
			Call(context.Context, string, string, uint64) (string, error)
		}); ok {
			if word, err := caller.Call(ctx, lg.Address, "0x5c60da1b", block.Number-1); err == nil {
				oldImpl = addrFromWord(word)
			}
		}
	}
	// Proxy upgrade is itself the value filter: pull code only now.
	var newCode, oldCode string
	if newImpl != "" {
		newCode, _ = fetch.Code(ctx, newImpl)
	}
	if oldImpl != "" {
		oldCode, _ = fetch.Code(ctx, oldImpl)
	}
	bytecodeAt := time.Now()
	newSrc, _ := fetch.Source(ctx, newImpl)
	oldSrc, _ := fetch.Source(ctx, oldImpl)
	var sourceAt time.Time
	if len(newSrc) > 0 {
		sourceAt = time.Now()
	}
	out := runFilters(filters, map[string]any{
		"old_source":   oldSrc,
		"new_source":   newSrc,
		"old_bytecode": oldCode,
		"new_bytecode": newCode,
		"old_impl":     oldImpl,
		"new_impl":     newImpl,
	})
	what := kind
	if oldImpl != "" || newImpl != "" {
		what = kind + " " + oldImpl + " -> " + newImpl
	}
	alert := Alert{
		Kind:         kind,
		Chain:        chainName(block),
		Block:        block.Number,
		TxHash:       rc.TxHash,
		WhatChanged:  what,
		Patterns:     out.Hits,
		Addresses:    []string{lg.Address},
		OldImpl:      oldImpl,
		NewImpl:      newImpl,
		ValueNote:    "proxy",
		ReviewHint:   true,
		AccessCheck:  accessLabel(out.Hits, len(newSrc) > 0),
		DeploymentMs: seen.Sub(start).Milliseconds(),
		BytecodeMs:   bytecodeAt.Sub(start).Milliseconds(),
	}
	if !sourceAt.IsZero() {
		alert.SourceMs = sourceAt.Sub(start).Milliseconds()
		alert.SourceMeasured = true
	}
	if out.SuppressUpgrade {
		alert.Suppressed = true
		alert.Reason = "rename or deprecation; flagged function already existed"
	}
	return alert, nil
}

func interest(ctx context.Context, fetch Fetcher, addr, valueWei string) (string, error) {
	var reasons []string
	bal, err := fetch.Balance(ctx, addr)
	if err != nil {
		return "", err
	}
	if bal != nil && bal.Sign() > 0 {
		reasons = append(reasons, "balance")
	}
	if v, ok := new(big.Int).SetString(strings.TrimSpace(valueWei), 10); ok && v.Sign() > 0 {
		reasons = append(reasons, "tx_value")
	}
	for _, slot := range []struct{ name, slot string }{
		{"proxy", slotImpl},
		{"admin", slotAdmin},
		{"beacon", slotBeacon},
	} {
		word, err := fetch.Storage(ctx, addr, slot.slot)
		if err != nil {
			return "", err
		}
		if addrFromWord(word) != "" {
			reasons = append(reasons, slot.name)
		}
	}
	ok, err := fetch.Verified(ctx, addr)
	if err != nil {
		return "", err
	}
	if ok {
		reasons = append(reasons, "verified_source")
	}
	return strings.Join(reasons, "+"), nil
}

func runFilters(filters FilterRunner, payload map[string]any) FilterOut {
	if filters == nil {
		return FilterOut{}
	}
	out, err := filters(payload)
	if err != nil {
		detail := err.Error()
		if len(detail) > 180 {
			detail = detail[:180]
		}
		return FilterOut{Hits: []Hit{{
			Pattern:    "filters_unavailable",
			Detail:     detail,
			ReviewHint: true,
		}}}
	}
	return out
}

func RustFilters(bin string) FilterRunner {
	return func(payload map[string]any) (FilterOut, error) {
		if strings.TrimSpace(bin) == "" {
			return FilterOut{}, nil
		}
		raw, err := json.Marshal(payload)
		if err != nil {
			return FilterOut{}, err
		}
		cmd := exec.Command(bin)
		cmd.Stdin = bytes.NewReader(raw)
		var stdout, stderr bytes.Buffer
		cmd.Stdout = &stdout
		cmd.Stderr = &stderr
		if err := cmd.Run(); err != nil {
			msg := strings.TrimSpace(stderr.String())
			if msg == "" {
				return FilterOut{}, err
			}
			return FilterOut{}, fmt.Errorf("%w: %s", err, msg)
		}
		var out FilterOut
		if err := json.Unmarshal(stdout.Bytes(), &out); err != nil {
			return FilterOut{}, err
		}
		return out, nil
	}
}

func forcingOrNotes(hits []Hit, verified bool) []Hit {
	if len(hits) == 0 && !verified {
		return []Hit{{
			Pattern:     "missing_access_control",
			Detail:      "unverified bytecode; caller checks cannot be read",
			ReviewHint:  true,
			AccessCheck: "unknown",
		}}
	}
	return hits
}

func accessLabel(hits []Hit, verified bool) string {
	if !verified {
		return "unknown"
	}
	for _, h := range hits {
		if h.AccessCheck == "absent" {
			return "absent"
		}
	}
	for _, h := range hits {
		if h.AccessCheck != "" {
			return h.AccessCheck
		}
	}
	return "not flagged"
}

func chainName(block Block) string {
	if block.Chain != "" {
		return block.Chain
	}
	return "bsc"
}

func topicAddress(lg Log) string {
	if len(lg.Topics) >= 2 {
		if addr := addrFromWord(lg.Topics[1]); addr != "" {
			return addr
		}
	}
	// Upgraded(address) is not always indexed. The address then sits in data.
	return addrFromWord(lg.Data)
}

func addrFromWord(word string) string {
	clean := strings.TrimPrefix(strings.ToLower(strings.TrimSpace(word)), "0x")
	if len(clean) < 40 {
		return ""
	}
	addr := "0x" + clean[len(clean)-40:]
	if isZero(addr) {
		return ""
	}
	return addr
}

func isZero(addr string) bool {
	clean := strings.TrimPrefix(strings.ToLower(addr), "0x")
	return strings.Trim(clean, "0") == ""
}

func first(xs []string) string {
	if len(xs) == 0 {
		return ""
	}
	return xs[0]
}

type candidate struct {
	addr   string
	tx     string
	reason string
	value  string
}

func containsAddr(cs []candidate, addr string) bool {
	for _, c := range cs {
		if strings.EqualFold(c.addr, addr) {
			return true
		}
	}
	return false
}

func containsReceipt(rs []Receipt, addr string) bool {
	for _, rc := range rs {
		if strings.EqualFold(rc.ContractAddress, addr) {
			return true
		}
	}
	return false
}
