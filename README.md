# evtx2es

[![MIT License](http://img.shields.io/badge/license-MIT-blue.svg?style=flat)](LICENSE)
[![PyPI Version](https://img.shields.io/pypi/v/evtx2es)](https://pypi.org/project/evtx2es/)

![evtx2es logo](https://gist.githubusercontent.com/sumeshi/c2f430d352ae763273faadf9616a29e5/raw/1bf24feb55571bf7f0c7d8d4cb04bd0a511120f2/evtx2es.svg)

A command-line tool and Python library for parsing Windows Event Logs and importing the results into Elasticsearch.

Life is too short to process **huge Windows Event Logs** using **pure Python**.  
**evtx2es** leverages the Rust-based parser [pyevtx-rs](https://github.com/omerbenamram/pyevtx-rs), making it significantly faster than traditional tools.
It can recover readable records from damaged or partially overwritten `.evtx`
files that still have a readable EVTX file header. For raw disk images and
headerless chunks, carve or reconstruct an EVTX file first.


## Usage

**evtx2es** can be used as a standalone command-line tool or integrated directly into your Python scripts.

```bash
$ evtx2es /path/to/your/file.evtx
```

```python
from evtx2es import evtx2es

evtx2es('/path/to/your/file.evtx')
```

Elasticsearch dynamic mapping can cause type conflicts between events. Define the
destination index and mappings in advance when needed; evtx2es only sends bulk
requests and does not manage indices or mappings.

### Upgrading from evtx 0.13.1 to 0.17.0

Reimport existing evidence into a **fresh index**. The native parser now
retains 100 ns timestamp precision in `@timestamp` and `event.created`. For
example, a time previously shown as `01:47:07.509504Z` may now appear as
`01:47:07.5095046Z`. Some GUIDs also differ in case or surrounding braces.
Elasticsearch document IDs are hashes of the complete formatted records, so
reimporting the same files into an older index can create duplicates. Compare
record counts and check exact-match GUID queries before switching to the new
index.


### Arguments

**evtx2es** can process multiple files at once:

```bash
$ evtx2es file1.evtx file2.evtx file3.evtx
```

evtx2es can recursively process all `.evtx` files under a specified directory:

```bash
$ tree .
evtxfiles/
  ├── file1.evtx
  ├── file2.evtx
  ├── file3.evtx
  └── subdirectory/
    ├── file4.evtx
    └── subsubdirectory/
      ├── file5.evtx
      └── file6.evtx

$ evtx2es /evtxfiles/ # This recursively processes file1 through file6.
```

Input and extraction errors are reported to stderr while remaining inputs are
processed. Partial extraction exits 1, even with `--quiet`; output and
Elasticsearch errors stop processing.


### Options

```
--version, -v

--help, -h

--quiet, -q
  Suppress standard output
  (default: False)

--multiprocess, -m:
  Request multiprocessing even for small inputs (up to four workers).

--no-multiprocess:
  Disable worker processes, including automatic selection (same as -j 1).
  Cannot be combined with -m or a worker count above one.

--workers N, -j N:
  Set the maximum number of worker processes. Use 1 for serial processing.
  This takes precedence over -m and requires a positive integer.

--size:
  Number of records to process per chunk (default: 500)

--host:
  Elasticsearch host address (default: localhost)

--port:
  Elasticsearch port number (default: 9200)

--index:
  Destination index name (default: evtx2es)

--scheme:
  Protocol scheme to use (http or https) (default: http)

--pipeline:
  Elasticsearch ingest pipeline to use (default: )

--datasetdate:
  Shift timestamps based on the latest record's `TimeCreated` value
  (MM/DD/YYYY.HH:MM:SS, interpreted as UTC). If omitted, timestamps are not shifted.

--tags:
  Comma-separated tags to add to each record (default: no additional tags).

--login:
  Username for Elasticsearch authentication

--pwd:
  Password for Elasticsearch authentication

--no-verify-certs:
  Disable TLS certificate verification (default: False)

--ca-certs:
  Path to a CA certificate bundle for TLS verification (default: None)
```


### Examples

When using from the command line:

```bash
$ evtx2es /path/to/your/file.evtx --host=localhost --port=9200 --index=foobar --size=500
```

When using from a Python script:

```py
evtx2es("/path/to/your/file.evtx", host="localhost", port=9200, index="foobar", chunk_size=500)
```

With Elasticsearch authentication:

```bash
$ evtx2es /path/to/your/file.evtx --host=localhost --port=9200 --index=foobar --login=elastic --pwd=******
```

TLS verification is enabled by default. For a private CA, use
`--ca-certs /path/to/ca.pem` on the command line or
`ca_certs="/path/to/ca.pem"` in Python.

If a Bulk response rejects individual documents with status 429, only those
documents are retried, after 1, 2 and 4 seconds. A permanent error or exhausted
retries stop the import before the next chunk is sent, even within one input
batch. Documents already indexed remain in Elasticsearch.

### Choosing worker processes

`evtx2json` automatically uses up to four workers for
an EVTX file of at least 16 MiB at the default chunk size (500).
Other input sizes and custom chunk sizes run serially by default.
This applies to JSON, JSONL and NDJSON. The Python API keeps its existing
`multiprocess=False` default.

```bash
evtx2json Security.evtx -o events.json
evtx2json Security.evtx --no-multiprocess -o serial.json
evtx2json Security.evtx -j 4 -o parallel.json
```

`evtx2es` uses serial parsing by default. Pass `-m` or `-j N` to parallelize
parsing while keeping Elasticsearch requests in order. The worker count
is capped by available CPUs and platform limits. Larger pools may increase
memory use.

The automatic thresholds are performance heuristics. Use `--no-multiprocess`
or `-j 1` to bypass them when the environment cannot start worker processes.
These options control Python workers only. Native parsers may use threads.

Parallel results stay in input order. If a worker exits
unexpectedly, the command fails and preserves any previous JSON output.


## Appendix

### evtx2json

**evtx2es** also includes `evtx2json`, a command-line tool for converting Windows Event Logs into JSON files. :sushi: :sushi: :sushi:

```bash
$ evtx2json /path/to/your/file.evtx -o /path/to/output/target.json
```

Use `--format jsonl` (or `ndjson`) to write one record per line.
The default output extension is `.jsonl`:

```bash
$ evtx2json /path/to/your/file.evtx --format jsonl
```

You can also convert `.evtx` files directly into a Python `list[dict]`:

```python
from evtx2es import evtx2json

result: list[dict] = evtx2json('/path/to/your/file.evtx')
```

Python APIs raise `PartialExtractionError` on recovered partial results;
JSON APIs expose completed records in the exception's `records` attribute.

For a short file with a clean, valid header, the converter checks that the
declared final record and the used portion of each remaining chunk are present.
Missing unused space alone is harmless. If records are missing, `evtx2json`
exits 1 and writes the records it recovered. If it recovers none, it preserves
the previous output file.

`winlog.event_data.ProcessId` accepts integers, optionally signed ASCII decimal
strings, and hexadecimal strings prefixed with `0x` or `0X`. Whitespace,
digit separators and other types are invalid. An invalid PID becomes `null`.
The event is retained and a field diagnostic signals partial extraction.
Values outside the signed 64-bit range are clamped for indexing.
`winlog.event_data_original.ProcessId` keeps invalid and clamped strings
verbatim and stores other original values as JSON text.

## Output Format Example

The following example uses a sample `.evtx` file from [JPCERT/CC:LogonTracer](https://github.com/JPCERTCC/LogonTracer).

```json
[
  {
    "@timestamp": "2016-10-06T01:47:07.5095046Z",
    "event": {
      "action": "eventlog-security-1102",
      "category": [
        "host"
      ],
      "type": [
        "info"
      ],
      "kind": "event",
      "provider": "microsoft-windows-eventlog",
      "module": "windows",
      "dataset": "windows.eventlog",
      "code": 1102,
      "created": "2016-10-06T01:47:07.5095046Z"
    },
    "winlog": {
      "channel": "Security",
      "computer_name": "WIN-WFBHIBE5GXZ.example.co.jp",
      "event_id": 1102,
      "opcode": 0,
      "record_id": 227126,
      "task": 104,
      "version": 0,
      "provider": {
        "name": "Microsoft-Windows-Eventlog",
        "guid": "{fc65ddd8-d6ef-4962-83d5-6e5cfe9ce148}"
      }
    },
    "userdata": {
      "LogFileCleared": {
        "#attributes": {
          "xmlns:auto-ns3": "http://schemas.microsoft.com/win/2004/08/events",
          "xmlns": "http://manifests.microsoft.com/win/2004/08/windows/eventlog"
        },
        "SubjectUserSid": "S-1-5-21-1524084746-3249201829-3114449661-500",
        "SubjectUserName": "Administrator",
        "SubjectDomainName": "EXAMPLE",
        "SubjectLogonId": "0x32cfb"
      }
    },
    "process": {
      "pid": 960,
      "thread": {
        "id": 3020
      }
    },
    "log": {
      "file": {
        "path": "/path/to/your/Security.evtx"
      }
    },
    "tags": [
      "eventlog"
    ]
  },
  ...
]
```


## Performance Evaluation (v1.8.0)

Performance was evaluated using a sample `.evtx` file from [JPCERT/CC:LogonTracer](https://github.com/JPCERTCC/LogonTracer) (approx. 30MB of binary data).

```bash
$ time uv run evtx2es Security.evtx
Importing Security.evtx...
1it [00:08,  8.09s/it]
Bulk import completed: 1 batches processed
Successfully indexed: 62031 documents
Import completed successfully.

________________________________________________________
Executed in    8.60 secs    fish           external
   usr time    4.85 secs  481.00 micros    4.85 secs
   sys time    0.40 secs    0.00 micros    0.40 secs
```


### Running Environment

```
OS: Ubuntu 20.04 (Dev Container on WSL2)
CPU: Intel Core i5-12400F
RAM: DDR4 32GB
```

The tests were conducted within the provided development container, pushing data into a local [Elasticsearch 9.0.2 Docker container](https://hub.docker.com/_/elasticsearch).


## Installation

### From PyPI

```bash
$ pip install evtx2es
```

### With uv

```bash
$ uv add evtx2es
```

### From GitHub Releases

Standalone binaries are available from GitHub Releases for systems without a Python environment.

```bash
$ chmod +x ./evtx2es
$ ./evtx2es {{options...}}
```

```powershell
> evtx2es.exe {{options...}}
```

## Contributing

The source code for **evtx2es** is hosted on GitHub: https://github.com/sumeshi/evtx2es.
Please report issues and feature requests. :sushi: :sushi: :sushi:


## Included in

- [Tsurugi Linux [Lab]](https://tsurugi-linux.org/) — included in releases from 2022 to 2026
- [Drift Linux Fast/Fast XS](https://www.driftlinux.org/) — included in 2026 releases

Thank you for your interest in evtx2es!


## License

Released under the [MIT](LICENSE) License.


## Third-party licenses

Standalone releases are ZIP archives containing both commands and `LICENSES.txt`
with project, runtime dependency and Python license notices. Keep the notices
with the executables when redistributing them.

For the parser binding, which declares MIT but supplies no license file, the
archive includes the standard MIT text and upstream attribution. See
[.github/LICENSE-NOTES.md](.github/LICENSE-NOTES.md) for provenance.

The standalone binaries distributed via GitHub Releases may bundle the following third-party libraries.
These libraries remain under their original licenses.

### Apache-2.0

- [elasticsearch-py / elasticsearch](https://github.com/elastic/elasticsearch-py) — licensed under the Apache License 2.0.
  - Bundled version: `elasticsearch==9.6.2`
  - License text: https://github.com/elastic/elasticsearch-py/blob/main/LICENSE

### MIT

- [evtx / pyevtx-rs](https://github.com/omerbenamram/pyevtx-rs) — licensed under the MIT License.
  - Bundled version: `evtx==0.18.0`
  - License text: https://github.com/omerbenamram/pyevtx-rs/blob/master/pyproject.toml

- [urllib3](https://github.com/urllib3/urllib3) — licensed under the MIT License.
  - Bundled version: `urllib3==2.8.1`
  - License text: https://github.com/urllib3/urllib3/blob/main/LICENSE.txt

### BSD-3-Clause

- [msgspec](https://github.com/msgspec/msgspec) — licensed under the BSD 3-Clause License.
  - Bundled version: `msgspec==0.23.0`
  - License text: https://github.com/msgspec/msgspec/blob/0.23.0/LICENSE

### MIT and MPL-2.0

- [tqdm](https://github.com/tqdm/tqdm) — licensed under MIT, with MPL-2.0-covered files/components.
  - Bundled version: `tqdm==4.70.2`
  - License text: https://github.com/tqdm/tqdm/blob/master/LICENCE
