// sr-tinyasr: transcribe one recording with tinyasr (https://github.com/dkaraush/tinyasr).
//
//   sr-tinyasr --vad silero_vad.onnx --lang el --model el=el.tzf [--model en=en-ru-uk.tzf --lid tinylid.bin]
//              [--threads 4] [--beam 4] [--phrases FILE]
//
// Reads 16 kHz mono f32le PCM on stdin (the speech service decodes with ffmpeg) and prints one JSON
// line: {"text": ..., "words": [[word, start, end], ...], "lang": "el", "heard": "el"|null,
// "heard_p": p, "speech_s": x, "load_ms": n, "lid_ms": n, "decode_ms": n, "audio_s": x}.
// --lang: the language the player picked. With --lid and a model for more than one language, the
// detector listens first, and a recording that is surely in the other language is transcribed in that
// one ("lang" says which was used).
// --phrases: a file with one phrase per line (the chronicle's names), used as a recognition bias.
// Errors go to stderr with exit code 2 (bad arguments) or 1 (load or decode failure).
use std::io::Read;
use std::process::exit;
use std::time::Instant;

const PHRASE_SCORE: f32 = 1.5;

/// When the detector overrules the language the player picked (measured in docs/VOICE.md): the one it
/// heard must leave the picked one far behind, and with little speech also be likely in itself (an
/// unsure answer spreads over languages nobody offered). Under MIN_SPEECH_S it is never asked.
const MIN_SPEECH_S: f32 = 1.0;
fn sure_enough(heard: f32, picked: f32, speech_s: f32) -> bool {
    heard >= if speech_s < 3.0 { 0.5 } else { 0.2 } && heard >= 0.9 * (heard + picked)
}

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

fn detector(lid: &str, vad: &str, threads: usize) -> Result<tinyasr::lid::Model, String> {
    let mut d = tinyasr::lid::Model::from_file(lid)?;
    d.set_vad(&std::fs::read(vad).map_err(|e| e.to_string())?)?;
    d.set_threads(threads);
    Ok(d)
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut models: Vec<(String, String)> = Vec::new();
    let (mut vad, mut lang, mut lid, mut phrases) = (None, None, None, None);
    let (mut threads, mut beam) = (4usize, 4usize);
    let mut i = 0;
    while i < args.len() {
        let v = args.get(i + 1).cloned().unwrap_or_else(|| fail(2, &format!("{} needs a value", args[i])));
        match args[i].as_str() {
            "--model" => match v.split_once('=') {
                Some((l, p)) => models.push((l.to_string(), p.to_string())),
                // a bare file is the model for --lang: how the service called version 0.1, and may still
                // call this one between an update's build and its restart
                None => models.push((String::new(), v)),
            },
            "--lid" => lid = Some(v),
            "--vad" => vad = Some(v),
            "--lang" => lang = Some(v),
            "--phrases" => phrases = Some(v),
            "--threads" => threads = v.parse().unwrap_or_else(|_| fail(2, "--threads: a number")),
            "--beam" => beam = v.parse().unwrap_or_else(|_| fail(2, "--beam: a number")),
            a => fail(2, &format!("unknown argument {a}")),
        }
        i += 2;
    }
    let (vad, mut lang) = match (vad, lang) {
        (Some(v), Some(l)) => (v, l),
        _ => fail(2, "--model, --vad and --lang are needed"),
    };
    for (l, _) in models.iter_mut().filter(|(l, _)| l.is_empty()) {
        *l = lang.clone();
    }
    if !models.iter().any(|(l, _)| *l == lang) {
        fail(2, "no --model for --lang");
    }
    let threads = threads.clamp(1, 32);
    let beam = beam.clamp(1, 8);

    let mut raw = Vec::new();
    if std::io::stdin().read_to_end(&mut raw).is_err() {
        fail(1, "could not read the audio");
    }
    let pcm: Vec<f32> = raw.chunks_exact(4).map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])).collect();

    // which language is spoken? A broken detector is not an error: the picked language stands.
    let tl = Instant::now();
    let (mut heard, mut heard_p, mut speech_s) = (None, 0f32, 0f32);
    if let (Some(lid), true) = (lid, models.len() > 1) {
        match detector(&lid, &vad, threads) {
            Ok(d) => {
                speech_s = d.speech_ranges(&pcm).unwrap_or_default().iter().map(|(a, b)| b - a).sum::<usize>() as f32 / 16000.0;
                if speech_s >= MIN_SPEECH_S {
                    let codes: Vec<&str> = models.iter().map(|(l, _)| l.as_str()).collect();
                    let speech = d.speech(&pcm).unwrap_or_default();
                    let probs = d.restrict(&d.predict_parallel(&speech, tinyasr::lid::Mode::Fast), &codes);
                    let p_of = |c: &str| d.languages().iter().position(|l| l == c).map_or(0.0, |i| probs[i]);
                    let best = codes.iter().max_by(|a, b| p_of(a).total_cmp(&p_of(b))).unwrap();
                    (heard, heard_p) = (Some(best.to_string()), p_of(best));
                    if *best != lang && sure_enough(heard_p, p_of(&lang), speech_s) {
                        lang = best.to_string();
                    }
                }
            }
            Err(e) => eprintln!("sr-tinyasr: language detector: {e}"),
        }
    }
    let t0 = Instant::now();
    let model = &models.iter().find(|(l, _)| *l == lang).unwrap_or_else(|| fail(1, "no model for the language")).1;
    let mut m = tinyasr::Models::load_file(model, &vad).unwrap_or_else(|e| fail(1, &format!("load: {e}")));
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
    let mut tr = tinyasr::Transcription::new(&m, &lang, beam).unwrap_or_else(|e| fail(1, &e));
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
        "{{\"text\":{},\"words\":[{}],\"lang\":{},\"heard\":{},\"heard_p\":{:.3},\"speech_s\":{:.2},\"load_ms\":{},\"lid_ms\":{},\"decode_ms\":{},\"audio_s\":{:.2}}}",
        json_str(&text),
        words.join(","),
        json_str(&lang),
        heard.map_or("null".to_string(), |h| json_str(&h)),
        heard_p,
        speech_s,
        (t1 - t0).as_millis(),
        (t0 - tl).as_millis(),
        (t2 - t1).as_millis(),
        pcm.len() as f32 / 16000.0
    );
}
