package main

import (
	"context"
	"math/big"
	"strings"
)

// FixtureFetcher answers from a replay file. It never opens a socket.
type FixtureFetcher struct {
	Balances    map[string]string            `json:"balances"`
	Slots       map[string]map[string]string `json:"storage"`
	VerifiedSet map[string]bool              `json:"verified"`
	Codes       map[string]string            `json:"codes"`
	Sources     map[string]map[string]string `json:"sources"`
	Traces      []string                     `json:"traces"`
	Calls       []string                     `json:"-"`
}

func (f *FixtureFetcher) note(kind, addr string) {
	f.Calls = append(f.Calls, kind+":"+strings.ToLower(addr))
}

func (f *FixtureFetcher) Balance(_ context.Context, addr string) (*big.Int, error) {
	f.note("balance", addr)
	n := new(big.Int)
	if raw, ok := lookup(f.Balances, addr); ok {
		n.SetString(raw, 10)
	}
	return n, nil
}

func (f *FixtureFetcher) Storage(_ context.Context, addr, slot string) (string, error) {
	f.note("storage", addr)
	for addrKey, slots := range f.Slots {
		if !strings.EqualFold(addrKey, addr) {
			continue
		}
		for slotKey, word := range slots {
			if strings.EqualFold(slotKey, slot) {
				return word, nil
			}
		}
	}
	return "0x0", nil
}

func (f *FixtureFetcher) Verified(_ context.Context, addr string) (bool, error) {
	f.note("verified", addr)
	return lookupBool(f.VerifiedSet, addr), nil
}

func (f *FixtureFetcher) Code(_ context.Context, addr string) (string, error) {
	f.note("code", addr)
	if code, ok := lookup(f.Codes, addr); ok {
		return code, nil
	}
	return "0x", nil
}

func (f *FixtureFetcher) Source(_ context.Context, addr string) (map[string]string, error) {
	f.note("source", addr)
	if src, ok := f.Sources[strings.ToLower(addr)]; ok {
		return src, nil
	}
	return nil, nil
}

func (f *FixtureFetcher) TraceCreates(_ context.Context, _ uint64) ([]string, error) {
	f.note("trace", "")
	return append([]string{}, f.Traces...), nil
}

func lookup(m map[string]string, addr string) (string, bool) {
	if m == nil {
		return "", false
	}
	v, ok := m[strings.ToLower(addr)]
	return v, ok
}

func lookupBool(m map[string]bool, addr string) bool {
	if m == nil {
		return false
	}
	return m[strings.ToLower(addr)]
}
