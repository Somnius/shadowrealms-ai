// sr-tinyasr: transcribe one recording with tinyasr (https://github.com/dkaraush/tinyasr).
//
//   sr-tinyasr --model M.tzf --vad silero_vad.onnx --lang el [--threads 4] [--beam 4] [--phrases FILE]
//
// Reads 16 kHz mono f32le PCM on stdin (the speech service decodes with ffmpeg) and prints one JSON
// line: {"text": ..., "words": [[word, start, end], ...], "load_ms": n, "decode_ms": n, "audio_s": x}.
// --phrases: a file with one phrase per line (the chronicle's names), used as a recognition bias.
// Errors go to stderr with exit code 2 (bad arguments) or 1 (load or decode failure).
//
// GPL-3.0-or-later, like the tinyasr library it links.
use std::io::Read;
use std::process::exit;
use std::time::Instant;

const PHRASE_SCORE: f32 = 1.5;

fn fail(code: i32, msg: &str) -> ! {
    eprintln!("sr-tinyasr: {msg}");
    exit(code)
}

fn json_str(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (mut model, mut vad, mut lang, mut phrases) = (None, None, None, None);
    let (mut threads, mut beam) = (4usize, 4usize);
    let mut i = 0;
    while i < args.len() {
        let v = args.get(i + 1).cloned().unwrap_or_else(|| fail(2, &format!("{} needs a value", args[i])));
        match args[i].as_str() {
            "--model" => model = Some(v),
            "--vad" => vad = Some(v),
            "--lang" => lang = Some(v),
            "--phrases" => phrases = Some(v),
            "--threads" => threads = v.parse().unwrap_or_else(|_| fail(2, "--threads: a number")),
            "--beam" => beam = v.parse().unwrap_or_else(|_| fail(2, "--beam: a number")),
            a => fail(2, &format!("unknown argument {a}")),
        }
        i += 2;
    }
    let (model, vad, lang) = match (model, vad, lang) {
        (Some(m), Some(v), Some(l)) => (m, v, l),
        _ => fail(2, "--model, --vad and --lang are needed"),
    };
    let threads = threads.clamp(1, 32);
    let beam = beam.clamp(1, 8);

    let mut raw = Vec::new();
    if std::io::stdin().read_to_end(&mut raw).is_err() {
        fail(1, "could not read the audio");
    }
    let pcm: Vec<f32> = raw.chunks_exact(4).map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])).collect();

    let t0 = Instant::now();
    let mut m = tinyasr::Models::load_file(&model, &vad).unwrap_or_else(|e| fail(1, &format!("load: {e}")));
    m.set_threads(threads);
    let t1 = Instant::now();

    let list: Vec<String> = match phrases {
        Some(p) => std::fs::read_to_string(&p)
            .unwrap_or_default()
            .lines()
            .map(|l| l.trim().to_string())
            .filter(|l| !l.is_empty())
            .take(200)
            .collect(),
        None => Vec::new(),
    };
    let mut tr = tinyasr::Transcription::new(&m, &[lang.as_str()], beam);
    if !list.is_empty() {
        let refs: Vec<&str> = list.iter().map(|s| s.as_str()).collect();
        tr.set_context_phrases(&refs, PHRASE_SCORE);
    }
    tr.push(&pcm);
    tr.finish();

    let mut text = String::new();
    let mut words = Vec::new();
    for ws in tr.by_ref() {
        for w in ws {
            if !w.join && !text.is_empty() {
                text.push(' ');
            }
            text.push_str(&w.text);
            words.push(format!("[{},{:.2},{:.2}]", json_str(&w.text), w.start, w.end));
        }
    }
    let t2 = Instant::now();
    println!(
        "{{\"text\":{},\"words\":[{}],\"load_ms\":{},\"decode_ms\":{},\"audio_s\":{:.2}}}",
        json_str(&text),
        words.join(","),
        (t1 - t0).as_millis(),
        (t2 - t1).as_millis(),
        pcm.len() as f32 / 16000.0
    );
}
