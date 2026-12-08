package main

import (
	"context"
	"encoding/json"
	"fmt"
	"math/big"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// LiveFetcher is the BSC reader. Bytecode and source are separate methods so
// ProcessBlock can call them only after the value filter.
type LiveFetcher struct {
	Pool     *Pool
	Sourcify string
	ChainID  uint64
	hc       *http.Client
}

func (f *LiveFetcher) chainID() uint64 {
	if f.ChainID == 0 {
		return 56
	}
	return f.ChainID
}

func (f *LiveFetcher) client() *http.Client {
	if f.hc != nil {
		return f.hc
	}
	return &http.Client{Timeout: 45 * time.Second}
}

func (f *LiveFetcher) Balance(ctx context.Context, addr string) (*big.Int, error) {
	raw, err := f.Pool.Call(ctx, "eth_getBalance", []any{addr, "latest"})
	if err != nil {
		return nil, err
	}
	var hexBal string
	if err := json.Unmarshal(raw, &hexBal); err != nil {
		return nil, err
	}
	n := new(big.Int)
	n.SetString(strings.TrimPrefix(hexBal, "0x"), 16)
	return n, nil
}

func (f *LiveFetcher) Call(ctx context.Context, to, data string, block uint64) (string, error) {
	tag := "latest"
	if block > 0 {
		tag = fmt.Sprintf("0x%x", block)
	}
	raw, err := f.Pool.Call(ctx, "eth_call", []any{map[string]string{"to": to, "data": data}, tag})
	if err != nil {
		return "", err
	}
	var word string
	if err := json.Unmarshal(raw, &word); err != nil {
		return "", err
	}
	return word, nil
}

func (f *LiveFetcher) Storage(ctx context.Context, addr, slot string) (string, error) {
	return f.StorageAt(ctx, addr, slot, 0)
}

func (f *LiveFetcher) StorageAt(ctx context.Context, addr, slot string, block uint64) (string, error) {
	tag := "latest"
	if block > 0 {
		tag = fmt.Sprintf("0x%x", block)
	}
	raw, err := f.Pool.Call(ctx, "eth_getStorageAt", []any{addr, slot, tag})
	if err != nil {
		return "", err
	}
	var word string
	if err := json.Unmarshal(raw, &word); err != nil {
		return "", err
	}
	return word, nil
}

func (f *LiveFetcher) Verified(ctx context.Context, addr string) (bool, error) {
	// Status only. Full source is Source().
	endpoint := f.Sourcify
	if endpoint == "" {
		endpoint = "https://sourcify.dev/server/check-all-by-addresses"
	}
	q := endpoint + "?addresses=" + url.QueryEscape(addr) + "&chainIds=" + fmt.Sprint(f.chainID())
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, q, nil)
	if err != nil {
		return false, err
	}
	resp, err := f.client().Do(req)
	if err != nil {
		return false, nil
	}
	defer resp.Body.Close()
	var rows []struct {
		Status   string `json:"status"`
		ChainIDs any    `json:"chainIds"`
	}
	if json.NewDecoder(resp.Body).Decode(&rows) != nil {
		return false, nil
	}
	for _, row := range rows {
		if row.Status == "perfect" || row.Status == "partial" {
			return true, nil
		}
	}
	return false, nil
}

func (f *LiveFetcher) Code(ctx context.Context, addr string) (string, error) {
	if strings.TrimSpace(addr) == "" {
		return "0x", nil
	}
	raw, err := f.Pool.Call(ctx, "eth_getCode", []any{addr, "latest"})
	if err != nil {
		return "", err
	}
	var code string
	if err := json.Unmarshal(raw, &code); err != nil {
		return "", err
	}
	return code, nil
}

func (f *LiveFetcher) Source(ctx context.Context, addr string) (map[string]string, error) {
	if strings.TrimSpace(addr) == "" {
		return nil, nil
	}
	u := fmt.Sprintf("https://sourcify.dev/server/v2/contract/%d/%s?fields=sources", f.chainID(), addr)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return nil, err
	}
	resp, err := f.client().Do(req)
	if err != nil {
		return nil, nil
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, nil
	}
	var body struct {
		Sources map[string]struct {
			Content string `json:"content"`
		} `json:"sources"`
		Files []struct {
			Name    string `json:"name"`
			Content string `json:"content"`
		} `json:"files"`
	}
	if json.NewDecoder(resp.Body).Decode(&body) != nil {
		return nil, nil
	}
	out := map[string]string{}
	for name, file := range body.Sources {
		if strings.HasSuffix(strings.ToLower(name), ".sol") && file.Content != "" {
			out[name] = file.Content
		}
	}
	for _, file := range body.Files {
		if strings.HasSuffix(strings.ToLower(file.Name), ".sol") && file.Content != "" {
			out[file.Name] = file.Content
		}
	}
	return out, nil
}

func (f *LiveFetcher) TraceCreates(ctx context.Context, block uint64) ([]string, error) {
	raw, err := f.Pool.Call(ctx, "debug_traceBlockByNumber", []any{
		fmt.Sprintf("0x%x", block),
		map[string]any{"tracer": "callTracer"},
	})
	if err != nil {
		return nil, err
	}
	var traces []struct {
		Result traceNode `json:"result"`
	}
	if json.Unmarshal(raw, &traces) != nil {
		var one []traceNode
		if json.Unmarshal(raw, &one) != nil {
			return nil, fmt.Errorf("unrecognized trace payload")
		}
		return collectCreates(one), nil
	}
	var nodes []traceNode
	for _, t := range traces {
		nodes = append(nodes, t.Result)
	}
	return collectCreates(nodes), nil
}

type traceNode struct {
	Type  string      `json:"type"`
	To    string      `json:"to"`
	Calls []traceNode `json:"calls"`
}

func collectCreates(nodes []traceNode) []string {
	var out []string
	var walk func(n traceNode)
	walk = func(n traceNode) {
		kind := strings.ToUpper(n.Type)
		if (kind == "CREATE" || kind == "CREATE2") && n.To != "" {
			out = append(out, n.To)
		}
		for _, c := range n.Calls {
			walk(c)
		}
	}
	for _, n := range nodes {
		walk(n)
	}
	return out
}

func (f *LiveFetcher) Block(ctx context.Context, number uint64) (Block, error) {
	return f.BlockFiltered(ctx, number, "")
}

func (f *LiveFetcher) BlockFiltered(ctx context.Context, number uint64, onlyTx string) (Block, error) {
	tag := fmt.Sprintf("0x%x", number)
	// Full transactions carry value, so a contract creation does not need its own
	// eth_getTransactionByHash. One lookup per create was slower than BSC.
	raw, err := f.Pool.Call(ctx, "eth_getBlockByNumber", []any{tag, true})
	if err != nil {
		return Block{}, err
	}
	var head struct {
		Timestamp    string `json:"timestamp"`
		Transactions []struct {
			Hash  string `json:"hash"`
			Value string `json:"value"`
		} `json:"transactions"`
	}
	if err := json.Unmarshal(raw, &head); err != nil {
		return Block{}, err
	}
	valueByTx := make(map[string]string, len(head.Transactions))
	for _, tx := range head.Transactions {
		valueByTx[strings.ToLower(tx.Hash)] = hexToDec(tx.Value)
	}
	receiptsRaw, err := f.Pool.Call(ctx, "eth_getBlockReceipts", []any{tag})
	if err != nil {
		return Block{}, err
	}
	var rows []struct {
		TxHash          string `json:"transactionHash"`
		ContractAddress string `json:"contractAddress"`
		Logs            []Log  `json:"logs"`
	}
	if err := json.Unmarshal(receiptsRaw, &rows); err != nil {
		return Block{}, err
	}
	block := Block{Number: number, Timestamp: int64(hexUint(head.Timestamp))}
	for _, row := range rows {
		if onlyTx != "" && !strings.EqualFold(row.TxHash, onlyTx) {
			continue
		}
		rc := Receipt{TxHash: row.TxHash, ContractAddress: row.ContractAddress, Logs: row.Logs}
		if row.ContractAddress != "" {
			rc.ValueWei = valueByTx[strings.ToLower(row.TxHash)]
		}
		block.Receipts = append(block.Receipts, rc)
	}
	return block, nil
}

func hexToDec(h string) string {
	n := new(big.Int)
	n.SetString(strings.TrimPrefix(strings.ToLower(h), "0x"), 16)
	return n.String()
}
