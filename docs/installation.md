# Installation

## Requirements

- Python 3.10 or newer
- ffmpeg for audio extraction, merging and local edits
- Internet access to yt-dlp supported sites

## Install from PyPI

```bash
pip install mediavault
```

## Optional extras

| Extra | Install | Adds |
| --- | --- | --- |
| `crypto` | `pip install "mediavault[crypto]"` | AES-GCM file and folder encryption (`encrypt`, `decrypt`) |
| `tray` | `pip install "mediavault[tray]"` | System tray icon (`pystray`, `Pillow`) |
| `cloud` | `pip install "mediavault[cloud]"` | Amazon S3 and S3-compatible backup (`boto3`) |
| `gui` | `pip install "mediavault[gui]"` | Drag and drop into the desktop window (`tkinterdnd2`) |
| `whisper` | `pip install "mediavault[whisper]"` | Speech to text (`faster-whisper`) |
| `dev` | `pip install "mediavault[dev]"` | Tests, lint and build tools |
| `all` | `pip install "mediavault[all]"` | All optional runtime packages above |

WebDAV, Dropbox and Google Drive backup use only the Python standard library. They do not
need an extra.

## Check the install

```bash
mediavault --version
mediavault doctor
mediavault health
```

`doctor` shows optional dependency status. `health` checks Python, yt-dlp and ffmpeg.

## ffmpeg

ffmpeg must be on `PATH`, or set `FFMPEG_BINARY`, or pass `ffmpeg_location`. You can install
a local build with `mediavault update --ffmpeg`.

## Shell completion

```bash
mediavault completion bash
mediavault completion zsh
mediavault completion fish
```

## Docker

See [Docker](docker.md).
