package main

import (
	"sync"
	"testing"
	"time"
)

func TestHeadQueueRetainsHeadsWhileHandlerBlocks(t *testing.T) {
	q := newHeadQueue()
	started := make(chan struct{})
	release := make(chan struct{})
	var got []uint64
	done := make(chan error, 1)
	go func() {
		done <- q.serve(1, func(h headNote) error {
			got = append(got, h.number)
			if h.number == 1 {
				close(started)
				<-release
			}
			return nil
		})
	}()
	if n := q.push(headNote{number: 1, arrived: time.Now()}); n != 1 {
		t.Fatalf("first push len=%d", n)
	}
	<-started
	if n := q.push(headNote{number: 2, arrived: time.Now()}); n != 1 {
		t.Fatalf("second push len=%d", n)
	}
	if n := q.push(headNote{number: 3, arrived: time.Now()}); n != 2 {
		t.Fatalf("third push len=%d", n)
	}
	if q.len() != 2 {
		t.Fatalf("queued heads were dropped: len=%d", q.len())
	}
	if oldest := q.oldest(); oldest != 2 {
		t.Fatalf("oldest=%d", oldest)
	}
	close(release)
	q.close()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if len(got) != 3 || got[0] != 1 || got[1] != 2 || got[2] != 3 {
		t.Fatalf("processed %v", got)
	}
}

func TestHeadQueueStopLogsInsteadOfSilentDrop(t *testing.T) {
	q := newHeadQueue()
	q.push(headNote{number: 10})
	q.push(headNote{number: 11})
	err := q.serve(1, func(h headNote) error {
		if h.number == 10 {
			return ErrStop
		}
		t.Fatalf("processed %d after stop", h.number)
		return nil
	})
	if err != ErrStop {
		t.Fatalf("err=%v", err)
	}
	if q.len() != 0 {
		t.Fatalf("stop left heads queued: %d", q.len())
	}
}

func TestHeadQueueWorkersKeepEachArrivalStamp(t *testing.T) {
	q := newHeadQueue()
	stamps := map[uint64]time.Time{}
	for i := uint64(1); i <= 8; i++ {
		stamps[i] = time.Unix(0, int64(i)*1000)
		q.push(headNote{number: i, arrived: stamps[i]})
	}
	release := make(chan struct{})
	var mu sync.Mutex
	got := map[uint64]time.Time{}
	done := make(chan error, 1)
	go func() {
		done <- q.serve(4, func(h headNote) error {
			<-release
			mu.Lock()
			got[h.number] = h.arrived
			mu.Unlock()
			return nil
		})
	}()
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) && q.len() != 4 {
		time.Sleep(5 * time.Millisecond)
	}
	if q.len() != 4 {
		t.Fatalf("in-flight workers dropped queued heads: len=%d", q.len())
	}
	close(release)
	q.close()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if len(got) != 8 {
		t.Fatalf("processed %d", len(got))
	}
	for n, stamp := range stamps {
		if !got[n].Equal(stamp) {
			t.Fatalf("block %d lost its arrival stamp", n)
		}
	}
}
