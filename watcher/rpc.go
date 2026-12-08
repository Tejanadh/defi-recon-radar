package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/coder/websocket"
)

// ErrStop tells SubscribeHeads to return after one head instead of failing over.
var ErrStop = errors.New("stop")

// Pool calls JSON-RPC. The second URL is the fallback when the first fails.
type Pool struct {
	HTTP []string
	WSS  []string
	hc   *http.Client
}

func NewPool(httpURLs, wssURLs []string) *Pool {
	return &Pool{HTTP: httpURLs, WSS: wssURLs, hc: &http.Client{Timeout: 60 * time.Second}}
}

type rpcReq struct {
	JSONRPC string `json:"jsonrpc"`
	ID      int    `json:"id"`
	Method  string `json:"method"`
	Params  any    `json:"params"`
}

type rpcResp struct {
	Result json.RawMessage `json:"result"`
	Error  *struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
	} `json:"error"`
}

func (p *Pool) Call(ctx context.Context, method string, params any) (json.RawMessage, error) {
	if len(p.HTTP) == 0 {
		return nil, fmt.Errorf("no http rpc urls")
	}
	body, err := json.Marshal(rpcReq{JSONRPC: "2.0", ID: 1, Method: method, Params: params})
	if err != nil {
		return nil, err
	}
	var last error
	for _, url := range p.HTTP {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(body))
		if err != nil {
			last = err
			continue
		}
		req.Header.Set("Content-Type", "application/json")
		resp, err := p.hc.Do(req)
		if err != nil {
			last = err
			continue
		}
		raw, err := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
		resp.Body.Close()
		if err != nil {
			last = err
			continue
		}
		if resp.StatusCode >= 400 {
			last = fmt.Errorf("%s: http %d", url, resp.StatusCode)
			continue
		}
		var out rpcResp
		if err := json.Unmarshal(raw, &out); err != nil {
			last = err
			continue
		}
		if out.Error != nil {
			last = fmt.Errorf("%s: %s", url, out.Error.Message)
			continue
		}
		return out.Result, nil
	}
	return nil, last
}

// SubscribeHeads reads newHeads from the first websocket that connects.
// The second URL is used only after the first fails.
// fn is not called from the read loop. Each head is stamped when its
// websocket message is read, then queued. The queue is not dropped silently.
func (p *Pool) SubscribeHeads(ctx context.Context, fn func(number uint64, ts int64, arrived time.Time) error) error {
	if len(p.WSS) == 0 {
		return fmt.Errorf("no websocket urls")
	}
	var last error
	for _, url := range p.WSS {
		err := p.subscribeOne(ctx, url, fn)
		if err == nil || ctx.Err() != nil || errors.Is(err, ErrStop) {
			return err
		}
		last = err
	}
	return last
}

type headNote struct {
	number  uint64
	ts      int64
	arrived time.Time
}

// headQueue is an unbounded queue. Push never waits on the handler.
type headQueue struct {
	mu     sync.Mutex
	q      []headNote
	closed bool
	cond   *sync.Cond
}

func newHeadQueue() *headQueue {
	q := &headQueue{}
	q.cond = sync.NewCond(&q.mu)
	return q
}

func (q *headQueue) push(n headNote) int {
	q.mu.Lock()
	defer q.mu.Unlock()
	if q.closed {
		fmt.Fprintf(os.Stderr, "head queue stop len=1 oldest=%d\n", n.number)
		return 0
	}
	q.q = append(q.q, n)
	q.cond.Signal()
	return len(q.q)
}

func (q *headQueue) oldest() uint64 {
	q.mu.Lock()
	defer q.mu.Unlock()
	if len(q.q) == 0 {
		return 0
	}
	return q.q[0].number
}

func (q *headQueue) len() int {
	q.mu.Lock()
	defer q.mu.Unlock()
	return len(q.q)
}

func (q *headQueue) close() {
	q.mu.Lock()
	q.closed = true
	q.cond.Broadcast()
	q.mu.Unlock()
}

// dropRest removes every still-queued head and reports how many were removed.
func (q *headQueue) dropRest() (int, uint64) {
	q.mu.Lock()
	defer q.mu.Unlock()
	if len(q.q) == 0 {
		return 0, 0
	}
	oldest := q.q[0].number
	n := len(q.q)
	q.q = nil
	return n, oldest
}

func (q *headQueue) pop() (headNote, bool) {
	q.mu.Lock()
	defer q.mu.Unlock()
	for len(q.q) == 0 && !q.closed {
		q.cond.Wait()
	}
	if len(q.q) == 0 {
		return headNote{}, false
	}
	n := q.q[0]
	q.q = q.q[1:]
	return n, true
}

// headWorkers is enough to overlap block fetches without a silent drop.
// Each worker keeps the head's own arrival stamp, which is already on the note.
const headWorkers = 4

func (q *headQueue) serve(workers int, fn func(headNote) error) error {
	if workers < 1 {
		workers = 1
	}
	var wg sync.WaitGroup
	var once sync.Once
	var ferr error
	stop := func(err error) {
		once.Do(func() {
			ferr = err
			if left, oldest := q.dropRest(); left > 0 {
				fmt.Fprintf(os.Stderr, "head queue stop len=%d oldest=%d\n", left, oldest)
			}
			q.close()
		})
	}
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				item, ok := q.pop()
				if !ok {
					return
				}
				if err := fn(item); err != nil {
					stop(err)
					return
				}
			}
		}()
	}
	wg.Wait()
	return ferr
}

func (p *Pool) subscribeOne(ctx context.Context, url string, fn func(number uint64, ts int64, arrived time.Time) error) error {
	conn, _, err := websocket.Dial(ctx, url, nil)
	if err != nil {
		return err
	}
	defer conn.Close(websocket.StatusNormalClosure, "")
	sub := rpcReq{JSONRPC: "2.0", ID: 1, Method: "eth_subscribe", Params: []any{"newHeads"}}
	raw, _ := json.Marshal(sub)
	if err := conn.Write(ctx, websocket.MessageText, raw); err != nil {
		return err
	}
	q := newHeadQueue()
	errc := make(chan error, 1)
	go func() {
		errc <- q.serve(headWorkers, func(h headNote) error {
			return fn(h.number, h.ts, h.arrived)
		})
		conn.Close(websocket.StatusNormalClosure, "")
	}()
	for {
		select {
		case procErr := <-errc:
			if left, oldest := q.dropRest(); left > 0 {
				fmt.Fprintf(os.Stderr, "head queue stop len=%d oldest=%d\n", left, oldest)
			}
			return procErr
		default:
		}
		_, msg, err := conn.Read(ctx)
		if err != nil {
			q.close()
			procErr := <-errc
			if procErr != nil {
				return procErr
			}
			if ctx.Err() != nil {
				return ctx.Err()
			}
			return err
		}
		var frame struct {
			Method string `json:"method"`
			Params struct {
				Result struct {
					Number    string `json:"number"`
					Timestamp string `json:"timestamp"`
				} `json:"result"`
			} `json:"params"`
		}
		if json.Unmarshal(msg, &frame) != nil || frame.Method != "eth_subscription" {
			continue
		}
		note := headNote{
			number:  hexUint(frame.Params.Result.Number),
			ts:      int64(hexUint(frame.Params.Result.Timestamp)),
			arrived: time.Now(),
		}
		nlen := q.push(note)
		if nlen > 1 {
			fmt.Fprintf(os.Stderr, "head queue len=%d oldest=%d\n", nlen, q.oldest())
		}
	}
}

func hexUint(h string) uint64 {
	h = strings.TrimPrefix(strings.ToLower(strings.TrimSpace(h)), "0x")
	if h == "" {
		return 0
	}
	n := new(big.Int)
	if _, ok := n.SetString(h, 16); !ok {
		return 0
	}
	return n.Uint64()
}
