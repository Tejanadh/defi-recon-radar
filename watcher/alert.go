package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"strings"
	"time"
)

// FormatAlert is the Telegram body. It states the change, the pattern, the
// addresses, the value, and that the hit is a review hint.
func FormatAlert(a Alert) string {
	var b strings.Builder
	fmt.Fprintf(&b, "BSC review hint (%s)\n", a.Kind)
	fmt.Fprintf(&b, "What changed: %s\n", a.WhatChanged)
	if a.OldImpl != "" || a.NewImpl != "" {
		fmt.Fprintf(&b, "Old implementation: %s\nNew implementation: %s\n", orUnknown(a.OldImpl), orUnknown(a.NewImpl))
	}
	if len(a.Patterns) == 0 {
		b.WriteString("Pattern: none matched\n")
	}
	for _, h := range a.Patterns {
		extra := ""
		if h.AccessCheck != "" {
			extra = " [access " + h.AccessCheck + "]"
		}
		fmt.Fprintf(&b, "Pattern: %s — %s%s\n", h.Pattern, h.Detail, extra)
	}
	fmt.Fprintf(&b, "Addresses: %s\n", strings.Join(a.Addresses, ", "))
	if a.TxHash != "" {
		fmt.Fprintf(&b, "Tx: %s\n", a.TxHash)
	}
	fmt.Fprintf(&b, "Value: %s\n", orUnknown(a.ValueNote))
	fmt.Fprintf(&b, "Block: %d\n", a.Block)
	b.WriteString("This hit is a review hint, not a finding.\n")
	return b.String()
}

func orUnknown(s string) string {
	if strings.TrimSpace(s) == "" {
		return "unknown"
	}
	return s
}

// SendTelegram posts text when BOT_TOKEN and CHAT_ID are set. It does not
// print either value. Missing credentials return false and leave the text
// for the caller to print.
func SendTelegram(ctx context.Context, text string) (bool, error) {
	token := strings.TrimSpace(os.Getenv("BOT_TOKEN"))
	chat := strings.TrimSpace(os.Getenv("CHAT_ID"))
	if token == "" || chat == "" {
		return false, nil
	}
	payload, _ := json.Marshal(map[string]any{
		"chat_id":                  chat,
		"text":                     text,
		"disable_web_page_preview": true,
	})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://api.telegram.org/bot"+token+"/sendMessage", bytes.NewReader(payload))
	if err != nil {
		return false, err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := (&http.Client{Timeout: 15 * time.Second}).Do(req)
	if err != nil {
		return false, err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return false, fmt.Errorf("telegram http %d", resp.StatusCode)
	}
	return true, nil
}
