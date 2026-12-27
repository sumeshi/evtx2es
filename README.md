# evtx2es

[![MIT License](http://img.shields.io/badge/license-MIT-blue.svg?style=flat)](LICENSE)
[![PyPI Version](https://img.shields.io/pypi/v/evtx2es)](https://pypi.org/project/evtx2es/)

![evtx2es logo](https://gist.githubusercontent.com/sumeshi/c2f430d352ae763273faadf9616a29e5/raw/1bf24feb55571bf7f0c7d8d4cb04bd0a511120f2/evtx2es.svg)

A command-line tool and Python library for parsing Windows Event Logs and importing the results into Elasticsearch.

Life is too short to process **huge Windows Event Logs** using **pure Python**.  
**evtx2es** leverages the Rust-based parser [pyevtx-rs](https://github.com/omerbenamram/pyevtx-rs), making it significantly faster than traditional tools.
It can recover records from damaged `.evtx` files with a readable file header.


## Usage

**evtx2es** can be used as a standalone command-line tool or integrated directly into your Python scripts.

```bash
$ evtx2es /path/to/your/file.evtx
```

```python
from evtx2es import evtx2es

evtx2es('/path/to/your/file.evtx')
```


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
  Enable multiprocessing with up to 4 workers.

--no-multiprocess, -M:
  Disable multiprocessing (same as -j 1).

--workers N, -j N:
  Use up to N workers. Overrides -m.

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
  Shift @timestamp by the difference between the current time and the
  specified UTC date (MM/DD/YYYY.HH:MM:SS).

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
`--ca-certs /path/to/ca.pem`.


## Appendix

### evtx2json

**evtx2es** also includes `evtx2json`, a command-line tool for converting Windows Event Logs into JSON files. :sushi: :sushi: :sushi:

```bash
$ evtx2json /path/to/your/file.evtx -o /path/to/output/target.json
```

With the default chunk size (500), `evtx2json` automatically uses up to 4 workers
for files of at least 16 MiB.

Use `--format jsonl` (or `ndjson`) to write one record per line.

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


## Performance Evaluation

`evtx2es` indexed 62,031 events from one 30.1 MiB `.evtx` file in 7.28 seconds
(median of 5 runs, each with a new index).

- Debian 13, Python 3.13.5, AMD EPYC 9V74 (4-core CPU quota)
- Elasticsearch 9.0.2 in a local Docker container (2 CPUs, 2 GiB RAM)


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
