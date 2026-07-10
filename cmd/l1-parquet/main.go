package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"

	"liang/internal/l1parquet"
)

func main() {
	if err := run(os.Args[1:], os.Stdin, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(args []string, stdin io.Reader, stdout io.Writer) error {
	if len(args) == 0 {
		return errors.New("usage: l1-parquet <version|write|read|compact>")
	}
	switch args[0] {
	case "version":
		return json.NewEncoder(stdout).Encode(map[string]string{
			"protocol":      l1parquet.ProtocolVersion,
			"schemaVersion": l1parquet.SchemaVersion,
		})
	case "write":
		flags := flag.NewFlagSet("write", flag.ContinueOnError)
		flags.SetOutput(io.Discard)
		output := flags.String("output", "", "output Parquet path")
		compression := flags.String("compression", "zstd", "Parquet compression")
		if err := flags.Parse(args[1:]); err != nil {
			return err
		}
		if *output == "" {
			return errors.New("write requires --output")
		}
		rows, err := l1parquet.DecodeRows(stdin)
		if err != nil {
			return err
		}
		stats, err := l1parquet.WriteFile(*output, rows, *compression)
		if err != nil {
			return err
		}
		return json.NewEncoder(stdout).Encode(stats)
	case "read":
		paths, err := decodePaths(stdin)
		if err != nil {
			return err
		}
		rows, err := l1parquet.ReadFiles(paths)
		if err != nil {
			return err
		}
		return l1parquet.EncodeRows(stdout, rows)
	case "compact":
		flags := flag.NewFlagSet("compact", flag.ContinueOnError)
		flags.SetOutput(io.Discard)
		output := flags.String("output", "", "output Parquet path")
		compression := flags.String("compression", "zstd", "Parquet compression")
		if err := flags.Parse(args[1:]); err != nil {
			return err
		}
		if *output == "" {
			return errors.New("compact requires --output")
		}
		paths, err := decodePaths(stdin)
		if err != nil {
			return err
		}
		stats, err := l1parquet.CompactFiles(*output, paths, *compression)
		if err != nil {
			return err
		}
		return json.NewEncoder(stdout).Encode(stats)
	default:
		return fmt.Errorf("unknown command %q", args[0])
	}
}

func decodePaths(input io.Reader) ([]string, error) {
	var paths []string
	if err := json.NewDecoder(input).Decode(&paths); err != nil {
		return nil, fmt.Errorf("decode input paths: %w", err)
	}
	if len(paths) == 0 {
		return nil, errors.New("no input paths supplied")
	}
	return paths, nil
}
