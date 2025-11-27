# CODEBUDDY.md This file provides guidance to CodeBuddy Code when working with code in this repository.

Common commands
- Create venv and install deps
  - python -m venv .venv
  - source .venv/bin/activate  (Windows: .venv\Scripts\activate)
  - pip install -r requirements.txt
- Sender (encode + display QR sequence)
  - python sender/sender.py <file_path> [--output <dir>] [--size 708] [--interval 1.5] [--redundancy 0.1] [--chunk-size <int>] [--debug]
- Receiver (decode from images/monitor/video)
  - Single image: python receiver/receiver.py image <image_path>
  - Monitor folder: python receiver/receiver.py monitor <folder>
  - Video/camera: python receiver/receiver.py video [--source 0]
  - Status: python receiver/receiver.py status [--id <file_id>]
  - Save reconstructed file: python receiver/receiver.py save <file_id>
  - Generate retransmit QR: python receiver/receiver.py retransmit <file_id> [--missing 1,2,3]
- Offline dependency bundling for Windows
  - python download_packages.py  (downloads wheels to ./packages; see README_VENV_WIN.md for usage in offline env)

Notes on tooling
- No project-level lint/test configuration files were found; this repo runs as Python scripts without a build step.
- On some platforms, pyzbar requires the zbar shared library; receiver/receiver.py:29-36 prints OS-specific install hints.

High-level architecture
- Protocol constants (version, chunk sizing, QR settings)
  - common/constants.py: PROTOCOL_VERSION=1, CHUNK_SIZE=800, QR_VERSION=None, QR_ERROR_CORRECTION=qrcode.constants.ERROR_CORRECT_H
- Sender pipeline (file → 7z → Base85 → chunk+metadata → QR images → fullscreen playback)
  - File size guard: sender/sender.py:61 (≤2MB) and MAX_CHUNK_SIZE=1212 sender/sender.py:21
  - Compression (7z/LZMA2): sender/sender.py:73-85 compress_file()
  - Base85 encoding (4-byte alignment): sender/sender.py:86-95 encode_to_base85()
  - Chunking with metadata and redundancy:
    - split_into_chunks(): sender/sender.py:97-200 builds chunks with metadata fields:
      - v (protocol), id (short UUID), t (total incl. redundancy), s (seq), h (SHA256 first 6 hex), r (redundant source index when present)
    - Size enforcement/truncation logic per-chunk and redundant chunks to stay ≤ MAX_CHUNK_SIZE
  - QR generation and optional export:
    - generate_qr_codes(): sender/sender.py:202-248 uses QR_VERSION/ERROR_CORRECTION from constants, adds progress overlay
  - Fullscreen playback with controls (space pause, up/down speed, ESC exit): sender/sender.py:269-331 display_qr_codes()
  - Orchestration: process()/run(): sender/sender.py:332-362
- Receiver pipeline (image/video → preprocessing → multi-engine decode → DB → reconstruction → save/extract)
  - Engines: pyzbar (primary), ZXing via pyzxing (optional), OpenCV QRCodeDetector; de-dup of results
    - Import + availability: receiver/receiver.py:25-47
    - Preprocess (grayscale, adaptive threshold, optional perspective correction): receiver/receiver.py:199-286
    - Decode and assemble unique results: receiver/receiver.py:288-359
  - Fragment storage and status tracking (SQLite, thread-safe)
    - QRDatabaseManager tables and methods:
      - Schema: receiver/receiver.py:70-85
      - insert_fragment(): receiver/receiver.py:87-112
      - get_file_status(): receiver/receiver.py:114-161 (computes total, received, missing)
      - get_all_fragments()/get_all_files(): receiver/receiver.py:163-197
  - Receiver orchestration (CLI subcommands)
    - Process image: receiver/receiver.py:382-454 (parse JSON metadata, verify PROTOCOL_VERSION and 6-hex SHA256 prefix, insert, auto-complete save)
    - Monitor folder: receiver/receiver.py:456-506 (watchdog)
    - Video: receiver/receiver.py:507-564 (FPS capped, temp frames processed)
    - Status/report: receiver/receiver.py:565-580
    - Retransmit request QR: receiver/receiver.py:581-618
    - Save reconstructed file:
      - Base85 decode of concatenated fragment data, write .7z, extract, and move final file when single: receiver/receiver.py:620-732
      - Includes redundancy-assisted recovery for missing seqs when possible

Interplay and data contract
- Metadata JSON precedes a '|' separator, followed by Base85 chunk data. Receiver enforces:
  - Version match: PROTOCOL_VERSION (common/constants.py:11)
  - Hash integrity: SHA256(chunk_data)[:6] equals metadata.h
- Redundancy: sender marks redundant blocks with metadata.r; receiver may use these to backfill missing seqs during save_file() when incomplete.

Windows offline environment
- See README_VENV_WIN.md for step-by-step venv creation and offline installation using pre-downloaded wheels, plus zbar/VC runtime notes. Use sender \ receiver commands above once venv is activated.