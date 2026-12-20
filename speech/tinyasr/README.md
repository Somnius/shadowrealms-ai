# sr-tinyasr

A small command-line wrapper around [tinyasr](https://github.com/dkaraush/tinyasr) (pinned in `Cargo.toml`) that the speech service runs once per recording. It reads 16 kHz mono f32le audio on stdin and prints one JSON line with the text and the words.

GPL-3.0-or-later, like tinyasr itself (see `LICENSE`). It's a separate program: the speech service only starts it and reads its output.

Build: `cargo build --release` (or `native/build.sh --voice`, which also downloads the models).
