# sr-tinyasr

A small command-line wrapper around [tinyasr](https://github.com/dkaraush/tinyasr) (pinned in `Cargo.toml`) that the speech service runs once per recording. It reads 16 kHz mono f32le audio on stdin and prints one JSON line with the text, the words and the language.

With more than one `--model` and a `--lid` file it listens for the language first. When it's sure the recording is in the other one, it transcribes in that one. The usage is at the top of `src/main.rs`.

Build: `cargo build --release --locked`, then `./fetch-models.sh DIR` for the models (about 80 MB, pinned and checked). `native/build.sh --voice` and the speech Docker image do both.

Licence: this wrapper is MIT, like the rest of the project. tinyasr and its models are Apache-2.0 since 2026-12-29 (`LICENSE-tinyasr`); the version used up to 0.35 was GPL-3.0.
