package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"strings"
	"sync"
	"time"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	switch os.Args[1] {
	case "replay":
		os.Exit(cmdReplay(os.Args[2:]))
	case "once":
		os.Exit(cmdOnce(os.Args[2:]))
	case "run":
		os.Exit(cmdRun(os.Args[2:]))
	default:
		usage()
		os.Exit(2)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "radar-watch replay|once|run")
	fmt.Fprintln(os.Stderr, "  replay --fixture block.json [--filters bin]")
	fmt.Fprintln(os.Stderr, "  replay --block N [--http url1,url2] [--filters bin]")
	fmt.Fprintln(os.Stderr, "  once --seconds 30 [--until-alert]")
	fmt.Fprintln(os.Stderr, "  run")
}

type fixtureFile struct {
	Block Block `json:"block"`
	FixtureFetcher
}

func cmdReplay(args []string) int {
	fs := flag.NewFlagSet("replay", flag.ExitOnError)
	fixture := fs.String("fixture", "", "block json")
	blockN := fs.Uint64("block", 0, "historical block")
	txHash := fs.String("tx", "", "keep only this transaction's receipt from its block")
	httpURLs := fs.String("http", defaultHTTP(), "comma-separated http rpcs, second is fallback")
	filters := fs.String("filters", defaultFilters(), "radar-filters binary")
	chainID := fs.Uint64("chain-id", 56, "sourcify chain id")
	chainName := fs.String("chain", "bsc", "name written on alerts")
	notify := fs.Bool("notify", false, "send telegram when BOT_TOKEN and CHAT_ID are set")
	_ = fs.Parse(args)

	ctx := context.Background()
	var block Block
	var fetch Fetcher
	if *fixture != "" {
		raw, err := os.ReadFile(*fixture)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		var file fixtureFile
		if err := json.Unmarshal(raw, &file); err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		block = file.Block
		fetch = &file.FixtureFetcher
	} else if *blockN > 0 || *txHash != "" {
		live := &LiveFetcher{Pool: NewPool(splitCSV(*httpURLs), nil), ChainID: *chainID}
		var err error
		n := *blockN
		if *txHash != "" && n == 0 {
			n, err = txBlock(ctx, live.Pool, *txHash)
			if err != nil {
				fmt.Fprintln(os.Stderr, err)
				return 1
			}
		}
		block, err = live.BlockFiltered(ctx, n, *txHash)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		block.Chain = *chainName
		fetch = live
	} else {
		usage()
		return 2
	}
	rep, err := runBlock(ctx, block, fetch, *filters, time.Now(), false, *notify)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(rep)
	if rep.DeploymentWithin30s != nil && !*rep.DeploymentWithin30s {
		return 1
	}
	if rep.BytecodeWithin2m != nil && !*rep.BytecodeWithin2m {
		return 1
	}
	if rep.SourceWithin5m != nil && !*rep.SourceWithin5m {
		return 1
	}
	return 0
}

func cmdOnce(args []string) int {
	fs := flag.NewFlagSet("once", flag.ExitOnError)
	seconds := fs.Int("seconds", 40, "how long to wait")
	until := fs.Bool("until-alert", false, "keep reading heads until a filtered deployment or upgrade")
	wss := fs.String("wss", defaultWSS(), "comma-separated websocket urls, second is fallback")
	httpURLs := fs.String("http", defaultHTTP(), "comma-separated http rpcs")
	filters := fs.String("filters", defaultFilters(), "radar-filters binary")
	_ = fs.Parse(args)
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(*seconds)*time.Second)
	defer cancel()
	pool := NewPool(splitCSV(*httpURLs), splitCSV(*wss))
	live := &LiveFetcher{Pool: pool}
	var heads, alerts int
	var sawBytecode, sawSource bool
	var mu sync.Mutex
	err := pool.SubscribeHeads(ctx, func(number uint64, ts int64, arrived time.Time) error {
		block, err := live.Block(context.Background(), number)
		if err != nil {
			return err
		}
		if block.Timestamp == 0 {
			block.Timestamp = ts
		}
		rep, err := runBlock(context.Background(), block, live, *filters, arrived, true, false)
		if err != nil {
			return err
		}
		mu.Lock()
		defer mu.Unlock()
		heads++
		if len(rep.Alerts) == 0 {
			if heads == 1 || heads%20 == 0 {
				fmt.Fprintf(os.Stderr, "head block=%d lag_ms=%d alerts=0 latency=%s\n", rep.Block, rep.HeadLagMs, rep.Latency)
			}
			if !*until {
				enc := json.NewEncoder(os.Stdout)
				enc.SetIndent("", "  ")
				_ = enc.Encode(rep)
				return ErrStop
			}
			return nil
		}
		alerts += len(rep.Alerts)
		if rep.BytecodeWithin2m != nil {
			sawBytecode = true
		}
		if rep.SourceWithin5m != nil {
			sawSource = true
		}
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		_ = enc.Encode(rep)
		if !*until || sawSource {
			return ErrStop
		}
		fmt.Fprintf(os.Stderr, "bytecode alert recorded; still waiting for a verified-source alert\n")
		return nil
	})
	if heads == 0 {
		if err != nil && !errors.Is(err, context.DeadlineExceeded) {
			fmt.Fprintln(os.Stderr, err)
		} else {
			fmt.Fprintln(os.Stderr, "no head received")
		}
		return 1
	}
	if *until && !sawBytecode {
		fmt.Fprintf(os.Stderr, "no filtered deployment or upgrade in %d heads; latency not measured\n", heads)
		return 1
	}
	if *until && !sawSource {
		fmt.Fprintf(os.Stderr, "bytecode alert seen, verified-source latency not measured, heads=%d alerts=%d\n", heads, alerts)
	}
	return 0
}

func cmdRun(args []string) int {
	fs := flag.NewFlagSet("run", flag.ExitOnError)
	wss := fs.String("wss", defaultWSS(), "websocket urls")
	httpURLs := fs.String("http", defaultHTTP(), "http rpcs")
	filters := fs.String("filters", defaultFilters(), "radar-filters binary")
	_ = fs.Parse(args)
	pool := NewPool(splitCSV(*httpURLs), splitCSV(*wss))
	live := &LiveFetcher{Pool: pool}
	err := pool.SubscribeHeads(context.Background(), func(number uint64, ts int64, arrived time.Time) error {
		block, err := live.Block(context.Background(), number)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return nil
		}
		if block.Timestamp == 0 {
			block.Timestamp = ts
		}
		if _, err := runBlock(context.Background(), block, live, *filters, arrived, true, true); err != nil {
			fmt.Fprintln(os.Stderr, err)
		}
		return nil
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	return 0
}

func runBlock(ctx context.Context, block Block, fetch Fetcher, filtersBin string, arrived time.Time, live, notify bool) (Report, error) {
	var runner FilterRunner
	if filtersBin != "" {
		if st, err := os.Stat(filtersBin); err == nil && !st.IsDir() {
			runner = RustFilters(filtersBin)
		}
	}
	rep, err := ProcessBlock(ctx, block, fetch, runner, arrived, live)
	if err != nil {
		return rep, err
	}
	if notify {
		for _, alert := range rep.Alerts {
			text := FormatAlert(alert)
			sent, err := SendTelegram(ctx, text)
			if err != nil {
				fmt.Fprintln(os.Stderr, "telegram:", err.Error())
			}
			if !sent {
				fmt.Println(text)
			}
		}
	}
	return rep, nil
}

func defaultHTTP() string {
	if v := strings.TrimSpace(os.Getenv("RPC_URLS_56")); v != "" {
		return v
	}
	return "https://bsc-dataseed.binance.org,https://bsc-rpc.publicnode.com"
}

func defaultWSS() string {
	if v := strings.TrimSpace(os.Getenv("BSC_WSS_URLS")); v != "" {
		return v
	}
	return "wss://bsc-rpc.publicnode.com,wss://bsc.publicnode.com"
}

func defaultFilters() string {
	if v := strings.TrimSpace(os.Getenv("RADAR_FILTERS_BIN")); v != "" {
		return v
	}
	return "../filters/target/release/radar-filters"
}

func txBlock(ctx context.Context, pool *Pool, hash string) (uint64, error) {
	raw, err := pool.Call(ctx, "eth_getTransactionByHash", []any{hash})
	if err != nil {
		return 0, err
	}
	var tx struct {
		BlockNumber string `json:"blockNumber"`
	}
	if err := json.Unmarshal(raw, &tx); err != nil {
		return 0, err
	}
	if tx.BlockNumber == "" {
		return 0, fmt.Errorf("transaction has no block")
	}
	return hexUint(tx.BlockNumber), nil
}

func splitCSV(raw string) []string {
	var out []string
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part != "" {
			out = append(out, part)
		}
	}
	return out
}
