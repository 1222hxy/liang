package l1parquet

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"sort"

	"github.com/parquet-go/parquet-go"
	"github.com/parquet-go/parquet-go/compress/zstd"
)

const (
	ProtocolVersion = "liang-l1-parquet-v1"
	SchemaVersion   = "l1-v1"
)

// EventRow is the stable on-disk schema shared with liang.marketdata.l1.storage.
// Event-specific columns stay nullable so all observed market events can share
// one schema and remain straightforward to scan with standard Parquet tools.
type EventRow struct {
	SchemaVersion     string  `json:"schema_version" parquet:"schema_version"`
	Venue             string  `json:"venue" parquet:"venue"`
	Market            string  `json:"market" parquet:"market"`
	Symbol            string  `json:"symbol" parquet:"symbol"`
	EventType         string  `json:"event_type" parquet:"event_type"`
	EventID           string  `json:"event_id" parquet:"event_id"`
	SessionID         *string `json:"session_id" parquet:"session_id,optional"`
	SegmentID         *string `json:"segment_id" parquet:"segment_id,optional"`
	Source            *string `json:"source" parquet:"source,optional"`
	ExchangeTSNS      int64   `json:"exchange_ts_ns" parquet:"exchange_ts_ns"`
	LocalReceiveTSNS  int64   `json:"local_receive_ts_ns" parquet:"local_receive_ts_ns"`
	ReceiveSeq        int64   `json:"receive_seq" parquet:"receive_seq"`
	SequenceFirst     *int64  `json:"sequence_first" parquet:"sequence_first,optional"`
	SequenceLast      *int64  `json:"sequence_last" parquet:"sequence_last,optional"`
	SequencePrevious  *int64  `json:"sequence_previous" parquet:"sequence_previous,optional"`
	BidPriceTicks     *int64  `json:"bid_price_ticks" parquet:"bid_price_ticks,optional"`
	BidQuantityLots   *int64  `json:"bid_quantity_lots" parquet:"bid_quantity_lots,optional"`
	AskPriceTicks     *int64  `json:"ask_price_ticks" parquet:"ask_price_ticks,optional"`
	AskQuantityLots   *int64  `json:"ask_quantity_lots" parquet:"ask_quantity_lots,optional"`
	TradeID           *int64  `json:"trade_id" parquet:"trade_id,optional"`
	TradePriceTicks   *int64  `json:"trade_price_ticks" parquet:"trade_price_ticks,optional"`
	TradeQuantityLots *int64  `json:"trade_quantity_lots" parquet:"trade_quantity_lots,optional"`
	AggressorSide     *string `json:"aggressor_side" parquet:"aggressor_side,optional"`
	MarkPriceTicks    *int64  `json:"mark_price_ticks" parquet:"mark_price_ticks,optional"`
	Interval          *string `json:"interval" parquet:"interval,optional"`
	BarOpenTicks      *int64  `json:"bar_open_ticks" parquet:"bar_open_ticks,optional"`
	BarHighTicks      *int64  `json:"bar_high_ticks" parquet:"bar_high_ticks,optional"`
	BarLowTicks       *int64  `json:"bar_low_ticks" parquet:"bar_low_ticks,optional"`
	BarCloseTicks     *int64  `json:"bar_close_ticks" parquet:"bar_close_ticks,optional"`
	BarVolumeLots     *int64  `json:"bar_volume_lots" parquet:"bar_volume_lots,optional"`
	ClockOffsetNS     *int64  `json:"clock_offset_ns" parquet:"clock_offset_ns,optional"`
	ClockRTTNS        *int64  `json:"clock_rtt_ns" parquet:"clock_rtt_ns,optional"`
	Quality           *string `json:"quality" parquet:"quality,optional"`
	Message           *string `json:"message" parquet:"message,optional"`
	PayloadJSON       *string `json:"payload_json" parquet:"payload_json,optional"`
	RuleVersion       *string `json:"rule_version" parquet:"rule_version,optional"`
}

type Stats struct {
	Protocol       string `json:"protocol"`
	SchemaVersion  string `json:"schemaVersion"`
	Rows           int    `json:"rows"`
	FirstReceiveNS int64  `json:"firstReceiveNs,omitempty"`
	LastReceiveNS  int64  `json:"lastReceiveNs,omitempty"`
	FirstSequence  int64  `json:"firstSequence,omitempty"`
	LastSequence   int64  `json:"lastSequence,omitempty"`
}

func DecodeRows(input io.Reader) ([]EventRow, error) {
	decoder := json.NewDecoder(bufio.NewReader(input))
	decoder.DisallowUnknownFields()
	rows := make([]EventRow, 0, 1024)
	for index := 0; ; index++ {
		var row EventRow
		err := decoder.Decode(&row)
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return nil, fmt.Errorf("decode row %d: %w", index, err)
		}
		if err := validateRow(row); err != nil {
			return nil, fmt.Errorf("row %d: %w", index, err)
		}
		rows = append(rows, row)
	}
	if len(rows) == 0 {
		return nil, errors.New("no event rows supplied")
	}
	return rows, nil
}

func WriteFile(path string, rows []EventRow, compression string) (Stats, error) {
	if len(rows) == 0 {
		return Stats{}, errors.New("cannot write an empty Parquet file")
	}
	for index, row := range rows {
		if err := validateRow(row); err != nil {
			return Stats{}, fmt.Errorf("row %d: %w", index, err)
		}
	}
	var codec parquet.WriterOption
	switch compression {
	case "", "zstd":
		codec = parquet.Compression(&zstd.Codec{Level: zstd.SpeedDefault})
	default:
		return Stats{}, fmt.Errorf("unsupported compression %q", compression)
	}
	err := parquet.WriteFile(
		path,
		rows,
		codec,
		parquet.KeyValueMetadata("liang.protocol", ProtocolVersion),
		parquet.KeyValueMetadata("liang.schema_version", SchemaVersion),
	)
	if err != nil {
		return Stats{}, fmt.Errorf("write parquet: %w", err)
	}
	return StatsFor(rows), nil
}

func ReadFiles(paths []string) ([]EventRow, error) {
	if len(paths) == 0 {
		return nil, errors.New("no Parquet files supplied")
	}
	rows := make([]EventRow, 0, len(paths)*1024)
	for _, path := range paths {
		part, err := parquet.ReadFile[EventRow](path)
		if err != nil {
			return nil, fmt.Errorf("read %s: %w", path, err)
		}
		for index, row := range part {
			if err := validateRow(row); err != nil {
				return nil, fmt.Errorf("read %s row %d: %w", path, index, err)
			}
		}
		rows = append(rows, part...)
	}
	return rows, nil
}

func CompactFiles(output string, paths []string, compression string) (Stats, error) {
	rows, err := ReadFiles(paths)
	if err != nil {
		return Stats{}, err
	}
	sort.SliceStable(rows, func(i, j int) bool {
		if rows[i].LocalReceiveTSNS != rows[j].LocalReceiveTSNS {
			return rows[i].LocalReceiveTSNS < rows[j].LocalReceiveTSNS
		}
		if rows[i].ReceiveSeq != rows[j].ReceiveSeq {
			return rows[i].ReceiveSeq < rows[j].ReceiveSeq
		}
		return rows[i].EventID < rows[j].EventID
	})
	return WriteFile(output, rows, compression)
}

func EncodeRows(output io.Writer, rows []EventRow) error {
	encoder := json.NewEncoder(output)
	encoder.SetEscapeHTML(false)
	for _, row := range rows {
		if err := encoder.Encode(row); err != nil {
			return fmt.Errorf("encode row: %w", err)
		}
	}
	return nil
}

func StatsFor(rows []EventRow) Stats {
	stats := Stats{
		Protocol:      ProtocolVersion,
		SchemaVersion: SchemaVersion,
		Rows:          len(rows),
	}
	if len(rows) == 0 {
		return stats
	}
	stats.FirstReceiveNS = rows[0].LocalReceiveTSNS
	stats.LastReceiveNS = rows[0].LocalReceiveTSNS
	stats.FirstSequence = rows[0].ReceiveSeq
	stats.LastSequence = rows[0].ReceiveSeq
	for _, row := range rows[1:] {
		stats.FirstReceiveNS = min(stats.FirstReceiveNS, row.LocalReceiveTSNS)
		stats.LastReceiveNS = max(stats.LastReceiveNS, row.LocalReceiveTSNS)
		stats.FirstSequence = min(stats.FirstSequence, row.ReceiveSeq)
		stats.LastSequence = max(stats.LastSequence, row.ReceiveSeq)
	}
	return stats
}

func validateRow(row EventRow) error {
	if row.SchemaVersion != SchemaVersion {
		return fmt.Errorf("schema_version is %q, expected %q", row.SchemaVersion, SchemaVersion)
	}
	if row.Venue == "" || row.Market == "" || row.Symbol == "" {
		return errors.New("venue, market, and symbol are required")
	}
	if row.EventType == "" || row.EventID == "" {
		return errors.New("event_type and event_id are required")
	}
	if row.LocalReceiveTSNS <= 0 {
		return errors.New("local_receive_ts_ns must be positive")
	}
	if row.ReceiveSeq < 0 {
		return errors.New("receive_seq cannot be negative")
	}
	return nil
}
