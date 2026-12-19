# Nightembers Growth 1.0.0-rc1-r1

Windows x64 source snapshot for reviewing the two custom DLLs and the Python helper. The DLLs are unchanged from 1.0.0-rc1. The r1 package expands the CPython standard library and two data catalogs, updates the catalog reader and changes the package identifier.

## Build both plugins

1. Use Windows x64 with Visual Studio 2022 Build Tools, Desktop development with C++, MSVC v143, MASM and a Windows SDK. Install Python 3.10 or newer for the build script and the Rust stable x86_64-pc-windows-msvc toolchain with Cargo. The reference environment used MSVC 14.44, Windows SDK 10.0.26100.0 and Rust 1.99.1.
2. Extract the source ZIP into a short local path. Open an x64 Native Tools Command Prompt for VS 2022 in that directory. The first Cargo build needs access to crates.io unless the locked dependencies are cached.
3. Run `python -B build_native.py`. The script builds the final staged C and MASM sources with cl and ml64 and runs `cargo build --locked --release --lib` in companion. No game installation, private patch tree or gameplay assets are required to compile the plugins.
4. Find both plugins in `out`. The C library links as nightembers_runtime_gate.dll and is copied to Nightembers.dll. The Rust library is NightembersRewards.dll. Build timestamps, tool versions and absolute compiler paths can affect binary hashes. SHA256SUMS.txt lists the distributed files, not expected hashes for a new compilation.

## Contents

- native contains the Growth runtime, game event listeners and helper startup. The main DLL launches the packaged local Python interpreter with the helper when the game runs.
- companion contains the Rust game event and settlement library. Its legacy crate name is mayhem-augments. Cargo.lock identifies the dependencies. The snapshot covers the release library target only.
- mod contains the helper scripts as distributed. These run from the player package with its configuration, game data, native plugins and interpreter. Export-Logs.cmd exports local diagnostics on request.
- The player ZIP supplies CPython 3.13.5 for Windows x64 and psutil 5.9.0. The library files under mod/runtime/python/Lib are expanded from the embedded CPython distribution. Third-party licenses are included with the runtime. Upstream sources are [CPython](https://github.com/python/cpython/tree/v3.13.5) and [psutil](https://github.com/giampaolo/psutil/tree/release-5.9.0).

The source ZIP excludes game assets, saves, logs and precompiled binaries. Use the separate player ZIP to install. This snapshot does not build the game data or the external Python distribution.
