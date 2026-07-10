package l1parquet

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestWriteReadRoundTrip(t *testing.T) {
	t.Parallel()
	quality := "accepted"
	tradeID := int64(42)
	rows := []EventRow{{
		SchemaVersion:    SchemaVersion,
		Venue:            "binance",
		Market:           "usdm_futures",
		Symbol:           "BTCUSDT",
		EventType:        "trade",
		EventID:          "event-1",
		ExchangeTSNS:     1_699_999_999_999_999_000,
		LocalReceiveTSNS: 1_700_000_000_000_000_000,
		ReceiveSeq:       7,
		TradeID:          &tradeID,
		Quality:          &quality,
	}}
	path := filepath.Join(t.TempDir(), "events.parquet")
	stats, err := WriteFile(path, rows, "zstd")
	if err != nil {
		t.Fatal(err)
	}
	if stats.Rows != 1 || stats.FirstSequence != 7 {
		t.Fatalf("unexpected stats: %+v", stats)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(data[:4], []byte("PAR1")) {
		t.Fatalf("missing Parquet magic: %q", data[:4])
	}
	decoded, err := ReadFiles([]string{path})
	if err != nil {
		t.Fatal(err)
	}
	if len(decoded) != 1 || decoded[0].TradeID == nil || *decoded[0].TradeID != 42 {
		t.Fatalf("unexpected decoded rows: %+v", decoded)
	}
}
