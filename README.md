# MGA Encoder 4.0

MGA Encoder is a free Windows desktop application for Internet radio streaming. It can send audio to multiple Icecast and Shoutcast destinations, with independent encoding settings, audio sources, station profiles, DSP processing, VST2/VST3 support, metadata and status monitoring.

- **Platform:** Windows 10/11, 64-bit only (x64). 32-bit Windows is not supported.

## System requirements

**Minimum hardware requirements**
- Processor: 2 GHz, 2 cores.
- RAM: 1 GB available.
- Disk space: 1 GB available for installation.

**Supported operating systems**
- Windows 11, 64-bit.
- Windows 10, 64-bit.

Windows 7, Windows 8.1 and Windows Server editions are not listed as supported: the current application stack (including Qt 6/PySide6) does not provide a verified compatibility target for them. The RAM requirement above is the application's stated minimum; Windows itself may require additional memory, and multi-station streaming with VST processing needs more resources.
- **Language:** Portuguese (Brazil).
- **License:** GNU General Public License v3.0 only (GPL-3.0-only).
- **Source:** https://github.com/michelalmeida468-star/MGA-Encoder
- **Downloads:** https://github.com/michelalmeida468-star/MGA-Encoder/releases
- **Build:** GitHub Actions workflows in `.github/workflows/`; local build instructions are in [LEIA-ME.txt](LEIA-ME.txt).

## License

The original MGA Encoder source code is distributed under **GPL-3.0-only**. See [LICENSE](LICENSE) for the complete terms.

The installer also distributes third-party open-source components. Their copyright and license terms remain applicable and are documented in the application's About window and the project documentation. In particular, the project currently uses pedalboard (GPL-3.0) and an FFmpeg build configured with GPL components. PySide6/Qt, NumPy, sounddevice, PyInstaller and other dependencies retain their respective upstream licenses. The MGA Processador plugin is a separate project distributed under AGPL-3.0-only: https://github.com/michelalmeida468-star/MGA-Processador.

GPL-3.0-only is a copyleft license. If you redistribute MGA Encoder or a modified version, you must comply with the GPL, including providing the corresponding source code and preserving notices. This project is free of charge, but the GPL does not prohibit charging for copies or services.

## Code signing policy

See [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md). The Windows installer is currently unsigned. The project is preparing an application for the SignPath Foundation's free open-source code-signing program; acceptance is not guaranteed.

## Privacy

MGA Encoder does not operate telemetry or analytics services. It sends audio, metadata or notifications only to destinations and services that the operator explicitly configures (for example, the radio's Icecast/Shoutcast server, e-mail or Telegram alert settings). This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

## Project status

MGA Encoder is actively developed. Features and compatibility are described in [LEIA-ME.txt](LEIA-ME.txt). Please consult the release notes and workflow results for the exact status of each build; a workflow definition alone does not mean that a build has passed.
