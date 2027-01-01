# Voice

Voice in the chat comes in phases (see [ROADMAP_VOICE.md](ROADMAP_VOICE.md)). Release 0.16 has the first one: **listening with your phone's own voices**; 0.17 adds **server voices** (a voice per character by gender, a narrator chosen per chronicle). Speaking and the language override follow.

## Listening (0.16)

- In a room, tap the **ear** in the header. New messages are read aloud as they arrive; the ear turns gold while it is on. On a phone this first tap is what allows speech at all.
- When you turn it on, a bar above the message box asks "Read the last 3 messages?". After that it shows who is speaking and how many messages wait, with pause, skip and stop.
- Your own messages are never read to you. System lines are skipped. A dice result is read as one sentence with the roller's name.
- At most 20 messages wait; if more arrive, the oldest are dropped and the bar says how many you missed.
- If you switch to another app or lock the phone, reading pauses. When you come back, tap play to go on (phones stop speech in the background).
- The voices are your phone's or browser's own (`speechSynthesis`). Nothing is sent anywhere. Greek text is read with a Greek voice when the device has one, English with an American or British voice as you choose.

## What is read

The Storyteller sets the defaults for the chronicle when creating it (and later in Chronicle settings → Voice): Storyteller, in character, out of character and dice results, all on unless changed.

Each player can override any of them in **Profile → Voice** (as the chronicle sets it / always / never), and actions too. There you also pick Phone voices or Off, the English accent, the speed (0.75–2×) and the volume.

## API

| Route | Who | What |
|---|---|---|
| `GET/PUT /api/voice/settings` | signed in | your own settings (`tts_source`, `en_accent`, `rate`, `volume`, `overrides`, …); an unknown key or bad value is a 400 |
| `GET /api/campaigns/<id>/voice-settings` | members, creator, admins | `{settings, can_edit, effective}`; `effective` is what is read for you |
| `PUT /api/campaigns/<id>/voice-settings` | creator, site admins | `{defaults: {storyteller, ic, ooc, dice}}` and the later keys |

Stored as JSON text in `users.voice_settings` and `campaigns.voice_settings` (`ensure_users_voice_settings_column`, `ensure_campaigns_voice_settings_column`); the rules are in `backend/services/voice_settings.py`. The CSP allows `media-src 'self' blob:` for the audio of the next phases.

## Server voices (0.17)

- In **Profile → Voice** pick **Server voices**. Listen (the ear) then plays each line made on this site's server instead of the phone's voice. The English accent (American / British), speed (0.75–2×) and volume apply as before.
- **Who sounds like what.** The Storyteller (AI, or the chronicle's Storyteller speaking as staff), actions and dice results use the chronicle's narrator voice. A player character speaks with the voice of its gender (Female / Male / Neutral); not set uses the neutral voice. Out-of-character lines use the neutral voice. Greek text gets a Greek voice, English text an English one in your accent.
- **Voice gender** is set in the Forge (Concept step in V5, next to Concept in Classic) and on the character sheet ("Voice"), where only the owner can change it, also on a locked sheet: it is not a rule. Unset shows a reminder to the owner. The PDF has a "Voice" line (V5 and V5 ghoul sheets).
- **Narrator voice**: in Create chronicle and Chronicle settings → Voice, one choice each for English (American), English (British) and Greek, with "Hear it". Left on Default, the catalog's narrator for that language is used. If the speech service is not running, the block says so and the default is kept.
- **Playback**: one `<audio playsinline>` per room. The app asks for Ogg/Opus where the browser can play it and for the AAC (m4a) copy otherwise (iOS Safari). While a line plays, the next one in the queue is already being made and fetched. If the server is busy or off, or the audio will not play, that line is read with the phone's voice and a notice says so (at most once a minute).
- Text sent to the speaker: markdown and emoji removed, an in-character or OOC line starts with the speaker's name, a dice result is its first line as one sentence with the roller's name, at most 600 characters (the service then cleans per language, see below).

### Server voices API

| Route | Who | What |
|---|---|---|
| `GET /api/voice/voices` | signed in | `{available, voices, defaults}`; `available: false` (200) when the speech service is off |
| `POST /api/voice/tts/jobs` `{message_id}` | whoever may read the message | `{job_id, state, key?, position?}`; `state` is `done` at once when the line is cached. 404 for a missing message and for one the viewer may not read (same checks as reading the room: chronicle access, closed rooms, hidden rolls); 400 `not_spoken` for markers and system lines; 503 when the service is busy or off |
| `GET /api/voice/tts/jobs/<job_id>` | signed in | `{state, position?, key?, error?}`; a service that went away reads as `failed` / `speech_unavailable` |
| `GET /api/voice/audio/<key>?fmt=ogg\|m4a` | whoever may read a message with that audio | the audio, `Cache-Control: private, max-age=86400`; 404 otherwise |
| `POST /api/voice/tts/preview` `{voice_id, lang}` | signed in | a fixed sample sentence in that voice (a job, as above) |
| `PUT /api/characters/<id>` `{gender}` | owner, staff | `female`, `male`, `neutral` or `null`; allowed on a locked sheet |

Rate limits: 60 jobs a minute (1,500 an hour), 240 status polls, 120 audio fetches, 10 previews a minute per user.

Stored: `characters.gender` and `npcs.gender` (`ensure_characters_gender_column`; `npcs.gender` is not used for voices yet: NPC lines are not in `messages`, so Listen does not read them), the chronicle's `narrator_voice_en` (American), `narrator_voice_en_gb` and `narrator_voice_el` in `campaigns.voice_settings`, and `voice_audio (message_id, audio_key, voice_id)` (`ensure_voice_audio_table`): which message used which cached file (NULL for previews). Deleting a message deletes its rows and asks the service to delete each file no other message still uses (`DELETE /audio/<key>`). The backend reaches the service at `127.0.0.1:${SPEECH_PORT}` with `SPEECH_SECRET` (both in the backend's compose environment).

## Speaking (0.18)

- **Record.** The mic in the message box opens the recorder in place of the box (the reply bar stays above it, Speaking as sits in its header: in character, out of character, or a quote by replying). The timer is 28 px with tabular digits; the 44-px mic ring is gold, then `--sr-warn-400` from 1:00, `--sr-blood-500` from 2:00 and `--sr-blood-300` from 2:45. It pulses every 5 s (every second in the last 15 s) by a class toggle; with reduced motion it only changes colour. At the chronicle's limit (3:00 by default) it stops by itself and goes to review. If the app goes to the background the recording pauses and shows "Tap to resume".
- **Review.** Play it back on the phone, seek (44-px touch box), one speed button stepping 0.75 → 1 → 1.25 → 1.5 → 1.75 → 2×, Record again, Discard, Transcribe. **Nothing leaves the phone until Transcribe.** Formats: WebM/Opus (Android, desktop) or MP4/AAC (iOS), whichever `MediaRecorder` offers.
- **Text.** Transcribe sends the clip (`POST /api/voice/clips`), the speech service keeps it as Ogg/Opus 16 kbps and transcribes it (Whisper on the GPU); the app polls and shows the place in the queue. The text (hesitations like "um", "εε" removed) is editable. Back / Discard / Send are one 44-px row; **Send is always a separate tap** and goes through the normal send: OOC warnings and the ban, the Storyteller's reply, reply-to, all exactly as typed text. If the GPU is busy (`gpu_busy`) or the service is down, the text step says so and offers the phone's dictation; the recording is still sent with the line.
- **Phone dictation** (Profile → Voice → "Voice messages are written by: My phone's dictation", if the chronicle allows it): the phone's own recogniser (`SpeechRecognition`, audio goes to Apple or Google) writes while you speak; no recording is kept, so the line gets the mic marker and no replay chip.
- **Marker and replay.** A line sent by voice has a 14-px mic after the speaker's name (and at the start of later rows of the same speaker), with a spoken name ("Sent by voice" / "Dictated on the phone"); everyone sees it. A recorded line has a one-line chip under it: play/pause, time, and a separate seek bar. One `<audio playsinline>` per room, so one clip plays at a time; Ogg/Opus where the browser plays it, the AAC copy (made on first request) on iOS.
- **Microphone blocked**: the mic button becomes `mic-off`; tapping it says to allow the microphone in the phone's Settings.
- **Chronicle settings → Voice**: longest recording (30 s to 3 min) and whether players may use phone dictation.
- **Kept** for the chronicle's lifetime; deleted with the message, and all of a chronicle's clips with the chronicle. A recording that was transcribed but never sent, or whose upload timed out, is removed after 24 hours (0.20).

### Speaking API

| Route | Who | What |
|---|---|---|
| `POST /api/voice/clips` (multipart `audio`, `campaign_id`, `location_id`, `lang` el/en) | chronicle members | ≤ 8 MB (nginx `client_max_body_size 8m` on this route only; Flask checks too); sent to the speech service `/stt`, which probes, transcodes and queues it. `{clip_id, job_id, state, position?}`; 404 not a member / not a room of the chronicle, 400 bad type or language, 413 too large, 507 `clips_disk_full`, 503 when the service is down or the queue is full |
| `GET /api/voice/stt/jobs/<job_id>` | the clip's owner | `{state, position?, text?, duration_ms?, error?}`; the raw transcript is stored on the clip |
| `GET /api/voice/clips/<clip_id>/audio?fmt=ogg\|m4a` | whoever may read the message; an unsent clip only its owner | the audio; 404 otherwise |
| `POST /api/campaigns/<cid>/locations/<lid>` + `clip_id`, `source` | the clip's owner, same room, not sent before | `source` `voice` or `phone-voice`; the message JSON carries `source`, `clip_id`, `clip_ms` |

Rate limits per user: 6 clips a minute (60 an hour), 120 job polls and 120 replays a minute. Disk cap: `VOICE_CLIPS_MAX_GB` (default 20, counted from the stored durations). Stored: `voice_clips (clip_id, campaign_id, location_id, user_id, message_id, duration_ms, lang, transcript_raw, created_at)` and `messages.source`, `messages.clip_id`, `messages.clip_ms`.

Not tried on real phones yet (step 0.5): iOS home-screen mic access, which format each phone records, 2× review playback on older iOS, and Opus replay on the iPhone.

## Language override (0.19)

- **Hear in** (Profile → Voice → "Read and hear messages in": As written / English / Ελληνικά; default as written, each player opts in). Lines in the other language are translated **ahead of time**: right after a message is saved, the server checks which languages the chronicle's members hear in (their settings, cached 60 s) and queues a translation job on one background worker. Nothing is translated inside an audio request. A long message goes to the translator in pieces of up to 700 characters (cut at paragraph or sentence ends) and is stored only when every piece worked; over 16,000 characters it stays as written.
- **On screen** (typed lines too): the body shows your language; the other text sits under it as a 13-px italic caption (`--sr-text-2`, two lines with "more") with an **EL** / **EN** text chip, and a 44-px **Show original** button (`--sr-arcane-300`) swaps body and caption for that row (not saved). A line that is still being translated shows as written and swaps when its translation arrives (the room asks every 3 s while some are pending).
- **Listening**: server voices speak the translation in the voice of that language; while it is not ready the server answers `waiting_translation` and the app asks again (6 times, 1.5 s apart), then reads the original. Phone voices read the translation if it is there by the time the line's turn comes, else the original.
- **Write in** (Profile → Voice → "Voice messages are sent in": The language I speak / English / Ελληνικά): speak Greek and send English, or the other way round. The recorder's text step shows both: your words (editable) and the line that will be sent, labelled "English (sent)" (editable too; "Translate again" after you change your words). Phone dictation gets the same through `POST /api/voice/translate`. Your words are kept with the message: everyone, the Storyteller included, sees them as the caption with "Show original" ("Show your original" on your own lines), and when you hear in your language you hear your own words, not a translation back.
- **Translator**: the `translator` AI role (Admin → AI; default LM Studio `llama-krikri-8b-instruct`, temperature 0; falls back to LM Studio's loaded model, never to the small Ollama model). Names never reach the model: proper names (the chronicle's characters, NPCs and locations, plus capitalised words that read as names) become ⟦1⟧, ⟦2⟧… placeholders it copies, with a man/woman hint for the Greek article, and go back in exactly as written (if a placeholder gets lost the line is translated once more without them). The prompt keeps dice, *actions* and markdown, asks for the exact meaning, and carries a few examples (one is "misses by a hair" → «αστοχεί παρά τρίχα», which it once reversed) plus the lines of the game-term glossary (`backend/services/translation_glossary.txt`: Wits, Disciplines, clan names, Hunger… stay in English; Storyteller ↔ Αφηγητής) that appear in the line. Answers with notes or far longer than the line are dropped (no caption rather than a wrong one).
- Checked on the 20 phase 0 lines plus a few game lines (0.1–0.5 s a line on this GPU): meaning kept, glossary terms kept, Greek attribute names (Οξύνοια, Επίγνωση) come back as Wits, Awareness. Names now come through as written in all 28 test lines (before: Ελένη → Eleni, Μάρκος → Marcus, Eleni → Ελένη); lowercase "hunger" in narration stays Hunger; «η αίμα» and wrong articles before names are fixed after the model. A name that opens a sentence and is not in the chronicle is only caught by its grammar ("Eleni whispers", "Eleni,").

### Language override API

| Route | Who | What |
|---|---|---|
| `GET /api/voice/translations?campaign_id&location_id&ids=1,2&lang=el` | whoever may read the room | `{translations: {id: {lang: {text, kind}}}, pending: [ids]}`: the rows in `lang` and every `original`; a missing one is queued and listed as pending. At most 60 ids; dice, slash and system lines are skipped |
| `POST /api/voice/tts/jobs {message_id, original?}` | as before | in the listener's hear-in language; `{state: 'waiting_translation'}` while the translation is made; `original: true` reads the line as written |
| `GET /api/voice/stt/jobs/<id>` | the clip's owner | with a write-in language: `translated: {lang, text}` (or `translate_failed`) once done |
| `POST /api/voice/translate {text, from, to}` | signed in | one line for the recorder's text step; 503 `translation_failed` |
| `POST /api/campaigns/<cid>/locations/<lid>` + `original: {text, lang}` | the player, voice lines | the sent line is the translation; the original is stored as the `original` row |

Rate limits per user: translations 60 a minute, translate 20 a minute (200 an hour), TTS jobs 90 a minute. Stored: `message_translations (message_id, lang, text, kind 'ai'|'original', model, created_at)`, deleted with the message; `messages.lang` (language of the text, guessed from the letters) and `messages.orig_lang`.

## Ops and polish (0.20)

- **Your character's own voice.** On the character sheet («χαρτί του χαρακτήρα») the owner can pick one voice from the server's list (e.g. `el-kostas`) under "Specific voice". It reads that character's in-character lines («Εντός ρόλου») in its language instead of the voice chosen by gender; lines in the other language keep the gender voice; out-of-character lines («Εκτός ρόλου») keep the neutral voice. "Automatic (by gender)" clears it. The pick is checked against the speech service's catalog (`characters.voice_override`; 503 `speech_unavailable` if the service is down when you save).
- **Push-to-talk on a computer.** In a room, hold Space to record and let go to stop and review. It works only with focus on the page or the message list (not on a link, a button or an open dialog), so Space still scrolls and presses things elsewhere. It does nothing while you are typing in a box, with a modifier key held, or when the microphone is blocked.
- **Admin → AI system → Voice**: whether the speech service runs, Whisper loaded or idle, both queues, free GPU memory against what transcription needs, recordings on disk against the cap, the spoken-line cache against its cap, and minutes recorded per player today (UTC). `GET /api/voice/health`, site admins only (403 for everyone else).
- **Clean-up.** The spoken-line cache is capped at `VOICE_TTS_CACHE_GB` (default 5): the least recently played lines are removed first, checked at start and after every 20 new lines. Recordings transcribed but never sent are removed after 24 hours (rows and files), at backend start and then daily. Deleting a chronicle deletes all its recordings (since 0.18).

## Transcript check (0.21)

When you tap Transcribe, the text is checked before you see it. Nothing is ever held up: if a step is missing, down or slow, you get the transcriber's text unchanged.

1. **Hint.** Whisper gets the chronicle's character, NPC and location names and a short World of Darkness glossary as its `initial_prompt` (≤ 400 characters). It only nudges spellings.
2. **Flags.** In the speech service, Laya-words scores Whisper's unsure words (word probability < 0.985, 3+ letters; least sure first, up to 12, within 2 s; about 0.12 s a word on 4 CPU threads): "is the word marked ⟦ ⟧ a recognition mistake?", asked with the 10 words each side. The input is built exactly as RecMeets builds it (laya.common.build_sequence).
3. **Fix.** The backend sends Krikri (`TRANSCRIPT_CHECK_MODEL`, default LM Studio `llama-krikri-8b-instruct`, temperature 0, one call of at most 3.5 s, 4.5 s in all; asked once per clip, on the first poll after Whisper is done, then stored) the whole line with only the flagged spans marked (Laya ≥ 0.7, but not a word Whisper was at least 0.95 sure of; words without a confidence, from tinyasr, all count; a neighbour Whisper was under 0.7 sure of joins the span, so «βλυχ άρα» is one span) and the names. It may join split words and writes slang and swearing as spoken. A fix that does not sound like the span (a synonym), a rewrite, or an accent-only change is dropped.
4. **Show.** Under the text, each fixed word is a 44-px chip ("heard: βλυχ άρα"); a tap puts Whisper's words back in the text, another tap re-applies the fix. The text stays editable.

`GET /api/voice/stt/jobs/<id>` adds `checked` (segments `[{t}, {t, raw}]`) and `text_raw` when something was fixed; `text` is then the checked text (and what a write-in translation uses). Stored: `voice_clips.transcript_raw` (Whisper, always) and `voice_clips.transcript_checked` (JSON segments, `[]` when nothing changed). `VOICE_TRANSCRIPT_CHECK=0` turns it off. The speech service's `/stt` takes `prompt` and `check=1` and returns `words`, `probs`, `suspects [{i, word, p_whisper, p_laya}]` and `check_ms`; `/health` has `check`.

**Model.** `data/voice/models/laya-words/` (`model.onnx`, `tokenizer.json`, `laya.json`; 378 MB) from [somniusx/recmeets-laya-words](https://huggingface.co/somniusx/recmeets-laya-words) at revision `8ae611d196aef03143b926a86bca67268d6b92b9` (SHA-256 of model.onnx `73e49fbc…a566`). Without it, the check is skipped. Laya is by [convaiinnovations](https://huggingface.co/convaiinnovations) (Apache 2.0); the fine-tune on Whisper's own mistakes in Greek and English is somniusx/recmeets-laya-words (Apache 2.0), from RecMeets.

**Measured** (2026-10-17, phase 0 samples and synthetic lines spoken by Pocket TTS kostas; Krikri 0.1–0.5 s; Laya 0.15–1.1 s a line):

| Clip | Whisper | After the check |
|---|---|---|
| synthetic text: Whisper's split as Lef saw it | Ο Νίκος του λέει είσαι μεγάλη βλυχ άρα ρε μαλάκα. | … μεγάλη **βλαχάρα** ρε μαλάκα. |
| synthetic text, same split | Άντε ρε βλυχ άρα, πάλι χάθηκες στο Elysium; | unchanged (Krikri offered «βρε άρη», dropped as not alike) |
| Pocket «Άντε ρε βλαχάρα, πάλι χάθηκες στο Elysium;» | no hint: Άντερε Βλαχάρα … Ελίσιουμ; with the hint: Άντερευλαχάρα, … Elysium. | unchanged (Laya 0.69, under 0.7) |
| Pocket «… είσαι μεγάλη βλαχάρα, φίλε μου.» | right | unchanged |
| Pocket «Γαμώτο, ο Πρίγκιπας μας έστησε, ρε μαλάκα.» | Αγαμώτο, … έστεισε, ρε Μαλάκα. | unchanged (Laya 0.13 and 0.23: not flagged) |
| Pocket athina 07 | … πυρώνεται … | unchanged (Laya 0.25) |
| Piper ryan 07 «Blood is a debt …» | Elud is a debt … | unchanged (Krikri offered Elysium, then Eld; dropped) |
| Pocket 03, Piper ryan 01 (right) | right; Laya flagged σιγανά, candles | unchanged (before the guards Krikri made σιγά-σιγά, ψιθυριστά, candle) |

So: it does what it should on a split word in a clear sentence, it does not damage right text in these cases, and it misses most mistakes Whisper was sure of (Laya scores them low). Real recordings from players are the next test.

## Read along (0.22)

- **Chunks.** What a line says (`spokenParts` in `frontend/src/features/voice/readout.js`, `spoken_parts` in `backend/services/voice_tts.py`; keep them in step) is a list of `{text, lang}` chunks: the text split at sentence ends (. ! ? ; · … and the Greek ;, closing quotes and brackets kept with their sentence), sentences under 60 characters joined, none over 220 (cut at a comma, else a space). A whole message may be up to 4000 characters. Each chunk is its own TTS job (`POST /api/voice/tts/jobs {message_id, chunk, lang}` → `{…job, chunk, chunks, text}`, 400 `no_such_chunk` past the end) and its own cached file, indexed in `voice_audio` like before. The app plays chunk N while N+1 and N+2 are made; if a chunk fails the rest goes to the phone voice. When chunk 0 falls back to the original (translation not ready) the rest of the line is asked as the original too.
- **Rolls in your language.** The listener's language is the hear-in language when set, else the app's language (sent as `lang`). A Storyteller line's `[[roll: …]]` tags become their label in the prose and, after it, one sentence per roll in the listener's language ("Roll: Wits plus Awareness, 5 dice, difficulty 6." / «Ρίψη: Wits συν Awareness, 5 ζάρια, δυσκολία 6.»). A dice line is read from its marker row: who, what, dice, successes and the outcome (critical win, messy critical, bestial failure, total failure, botch, success, failure / κρίσιμη επιτυχία, κρίσιμη επιτυχία με Πείνα, κτηνώδης αποτυχία, ολική αποτυχία, καταστροφική αποτυχία, επιτυχία, αποτυχία). Each chunk is spoken by the voice of its own language, so English text never goes to the Greek voice. Trait names stay English (game terms).
- **Highlight and follow.** The message being read gets `sr-msg--reading` (accent bar and a light tint from the theme; no transition with reduced motion). Exact sentence wrapping inside the rendered Markdown was left out: the sentence being said is shown in the speaking bar instead. Follow scrolls the message into view at each chunk; a wheel, finger scroll or scroll key in the list pauses it, "Follow" in the bar resumes.
- **Message menu.** "Read this" and "Read from here" (this and every later readable message of the room, in order) in the … menu and on long-press. A long-press that selected text, or a finger that moves, does not open the menu. With Listen off they play and stop ("Stop reading" in the bar).
- **Catch-up.** Turning Listen on asks "Read earlier messages?": Last 3 / Last 10 / From where I stopped / None. The choice is kept in `localStorage` (`sr_voice_catchup`) and shown first next time; "From where I stopped" reads the readable messages after the last one finished in that room (`sr_voice_last_read:<campaign>:<room>`).
- **NPC voices.** NPC lines in rooms are characters marked as NPCs; they speak with their sheet's gender like any character. The `npcs` table (with `gender` since 0.17) has no lines in rooms (`npc_messages` is AI context) and no editing screen.
- **Delete all recordings.** Chronicle settings → Voice → "Delete all recordings" (creator or admin, with a confirm): `DELETE /api/campaigns/<id>/voice-clips` deletes every clip row and file of the chronicle and clears `messages.clip_id`; the text and the mic mark stay. Answers `{deleted, pending}`: `pending` is how many files could not be deleted because the speech service was away. Those (also after a deleted message or chronicle) keep a bare row that nobody can play, and the daily clean-up retries them.
- **Roll-line captions.** Storyteller lines with roll chips get the caption and "Show original" like other lines; the translator gets the text with the tags replaced by their labels, and the chips always come from the original.

## Cloud voices (0.23)

Google Gemini text-to-speech, as an option next to the local voices. On the site's key it is off unless a site admin turns it on, for the site and then for each chronicle. A player can also use a key of their own for the lines they hear.

- **Admin → AI system → Cloud voices (Gemini):** Off / Free tier / Paid tier, and the model (default `gemini-3.8-flash-lite-tts`; also `gemini-3.8-flash-tts`, `gemini-3.1-flash-tts-preview`, `gemini-2.5-flash-preview-tts`, `gemini-2.5-pro-preview-tts`). Stored in `app_settings` (`cloud_voices_tier`, `cloud_voices_model`). The panel shows whether each key is set (yes/no only, never the key). `GET/PUT /api/voice/cloud-settings`, site admins only.
- **Keys** live in the speech container's environment, from `.env`: `GEMINI_API_KEY` (free tier) and `GEMINI_API_KEY_PAID` (paid tier). Free tier: no cost, but Google may use the text to improve its products. Paid tier (billing on for the key's Google project): Google does not use it, and use is billed to that project. Which tier applies depends on the key's project, not on any request parameter; the setting only picks which key is sent.
- **Chronicle settings → Voice** (and, for site admins, the new chronicle form): "Use cloud voices (Google Gemini)", shown only when they are on for the site (`voice_settings.site_cloud_voices`, default false). Only a site admin can switch it on, on either tier, because it spends the site's key; the chronicle's Storyteller can switch it off. The older `cloud_voices` flag, which a Storyteller could set, no longer counts, so an admin switches those chronicles on again. With it on, each narrator slot (EN US, EN UK, Greek) also lists the 30 Gemini prebuilt voices (they speak both languages); `GET /api/voice/voices` lists them (`cloud_voices`) only while the site setting is on. "Hear it" works for them too.
- **Which voice.** An explicit Gemini narrator pick wins; else narrator → Charon, female → Kore, male → Charon, neutral and OOC → Schedar (documented style "Even"). Google's docs give no genders: Kore (female) and Charon (male) were checked by ear in Greek and English, Schedar was not. An explicit local voice stays local in an opted-in chronicle: a narrator slot set to a Piper or Pocket TTS voice, or a character's own voice pick, is never replaced by Gemini; only lines with no voice set (the gender and role defaults) or a Gemini pick go to Gemini. If the chronicle turns cloud voices off again (or the admin does), a Gemini narrator pick is dropped and the local default speaks. "Hear it" on a Gemini voice uses the site's key only for site admins and the creators of chronicles where cloud voices are on; anyone else hears it on their own key, or the local voice.
- **Your own Gemini key (Profile → Account).** A player's own key speaks the lines that player listens to, in every chronicle, with `gemini-3.8-flash-lite-tts`. It comes before the site's key; the site's key covers players without one, where an admin switched it on. Admin → AI system → Cloud voices has "Use the site's key for everyone" (`app_settings.cloud_voices_override`, off by default), which puts the site's key first in the chronicles where it is on. Nobody else's lines change. The voice rules are the same: a local voice picked for the narrator or a character stays. Saving a key asks Google whether it works (a models list, free); a key Google refuses isn't kept. `GET/PUT/DELETE /api/voice/gemini-key` returns only whether a key is set and its last four characters. It is stored encrypted in `user_gemini_keys` (key derived from `FLASK_SECRET_KEY`), goes to the speech service as `cloud: {tier: "own", model, key}`, is never logged, and is deleted with the account. Its errors are not counted in the admin's numbers. If a player's key fails, that line is spoken by the local voice, not on the site's key. With the override on and the site's key for that tier missing, lines stay local (the admin panel warns about the missing key). The audio cache is shared, so a line one player's key made is reused for the next player who would hear it from Gemini too.
- **How a line goes.** The backend adds `cloud: {tier, model}` to the speech service's `POST /tts` body (same sentence chunks as 0.22). The speech service calls `POST https://generativelanguage.googleapis.com/v1beta/models/<model>:generateContent` with the `x-goog-api-key` header and `responseModalities: ["AUDIO"]` and the prebuilt voice; the answer is a 24 kHz WAV (raw L16 PCM is wrapped too), turned into Opus + AAC and cached like a local line. The cache key includes the provider and the model (`tts_key("gemini", "<model>/<voice>", text, bitrate)`), not the tier: a line made on the free tier is reused on the paid tier and the other way round. Turning cloud voices Off stops new Gemini lines, but Gemini lines already cached stay on disk (and are served if asked by key) until the cache's least-recently-used eviction removes them.
- **Fallback.** On any error, a timeout or a 429, that line is spoken by the local voice it would have had, the error is logged (code and model, never the key), and the job still finishes `done`. The job carries `fallback_key`, which the backend indexes in `voice_audio` with the cloud key, so either file is reachable and cleaned up with its message.
- **Health.** Admin → AI system → Voice shows the cloud tier, the errors today (UTC day) and the last error (code and time). The speech service's `GET /health` has `cloud: {keys, errors_today, lines_today, last_error}`.
- **Own lane, one deadline.** Cloud lines run on their own `cloud` lane in the speech service, so local lines never wait on Google; local engines are used under one lock by both lanes. Each cloud line has one total deadline (`VOICE_GEMINI_TIMEOUT_S`, 20 s, for all its parts together, not per socket read): when it passes, the parts left are not asked for and the whole line goes to the local voice. The request goes straight to Google (no environment proxy, redirects not followed, so the key header never goes anywhere else).

## Speech service (server side)

The `speech` container turns text into audio (TTS) and voice clips into text (transcription). Only the backend talks to it. It is a small FastAPI app in `speech/`.

### How it runs

- Host network like the backend, but it listens on `127.0.0.1:5055` only. It is never exposed through nginx.
- Every call needs the header `X-Speech-Secret: <SPEECH_SECRET>` (set in `.env`). With no secret set, every call is refused.
- It is opt-in: `docker compose --profile voice up -d speech`. A plain `docker compose up -d` does not start it.
- Limits: 8 CPUs (`cpus: 8`), the server runs under `nice -n 10`, ffmpeg uses 2 threads, Pocket TTS 1 thread.
- Models are mounted read-only from `data/voice/models` and are never downloaded at run time (`HF_HUB_OFFLINE=1`). Audio goes to `data/voice/cache` (`tts/` for spoken lines, `clips/` for transcoded clips).
- Image base: `python:3.12-slim`, with CPU-only torch for Pocket TTS. Everything runs on the CPU; Whisper on the GPU is an extra (below).

### Engines and voices

| lang / accent | female | male | neutral (unset gender, OOC) | narrator |
|---|---|---|---|---|
| en-US | Piper lessac | Piper ryan | Piper lessac | Piper ryan |
| en-GB | Piper jenny | Piper alan | Piper cori | Piper alan |
| el | Pocket TTS athina | Pocket TTS kostas | Pocket TTS eleni | Pocket TTS spyros |

If Pocket TTS fails to load, Greek falls back to Piper rapunzelina. Choices come from the Phase 0 measurements (Greek Piper voices were too hard to understand to be the default). Licences are listed by `GET /voices`; ryan is non-commercial, Pocket TTS Greek is CC BY 4.0 (needs attribution).

Before speaking, text is cleaned: markdown removed, links dropped, and for Greek, numbers become words and `?` becomes `;`. Long text is split into parts of at most 1,200 characters.

### Endpoints

| call | what it does |
|---|---|
| `GET /health` | which transcribers are installed, Whisper loaded or not, free VRAM, queue depths, Pocket TTS state |
| `GET /voices` | the catalog with licences and which role each voice is the default for |
| `POST /tts` | JSON `{text, lang, voice?, gender?, accent?, role?, cloud?}` (`cloud: {tier, model}` for Gemini, 0.23; tier `own` also carries the player's `key`) → a job. If the line is already cached the job comes back `done` at once |
| `POST /cloud/check` | JSON `{key}` → `{ok}` or `{ok: false, error}`: whether Google accepts a player's own Gemini key |
| `GET /tts/<job>` | job status: `queued` (with `position`), `running`, `done` (with `key`), `failed` (with `error`) |
| `GET /audio/<key>?fmt=ogg\|m4a` | the spoken line, Ogg/Opus or an AAC copy for phones that cannot play Opus |
| `POST /stt` | multipart `file` + `lang` (`el` or `en`), optional `clip` (the id to keep it under, 32 hex characters) → a job; the clip is checked and transcoded before it is queued |
| `GET /stt/<job>` | job status; `done` has `text`, `duration`, `clip`, `engine`, `lang` (what it was written in) and `picked` (the button) |
| `DELETE /audio/<key>` | removes a spoken line (the backend calls it when the last message using it is deleted) |
| `GET /clips/<clip>?fmt=ogg\|m4a` | the stored clip (the AAC copy is made on first request) |
| `DELETE /clips/<clip>` | removes a clip and its copy |

Errors come back as `{"error": code}`: `gpu_busy` and `queue_full` with HTTP 503, the rest (`too_large`, `too_long`, `bad_format`, `unsupported_lang`, `unknown_voice`, …) with 400.

TTS audio is cached by a hash of the engine version, voice, bitrate and cleaned text, so two listeners asking for the same line make one file.

### Clips

- Up to 8 MB and 3 minutes. The upload is checked with `ffprobe` before anything decodes it: one audio stream, no video, a known container and codec. Browser WebM often has no duration in its header; then the clip is cut at 3 minutes during the transcode and checked again.
- Stored as Ogg/Opus, mono, 16 kbps, `-application voip` (about 115 KB a minute). Phase 0 found no accuracy loss at 16 kbps.
- The raw upload is deleted as soon as the transcode finishes, whatever happens.

### Transcription: TinyASR, and Whisper as an extra

[TinyASR](https://github.com/dkaraush/tinyasr) is a small speech recogniser in Rust that runs on the CPU (INT4 models, about 40 MB per language file). It transcribes every recording by default, in both installs, and works while the chat model fills the GPU. One transcription at a time; at most 8 waiting (`queue_full` after that). TTS has its own queue and never waits for it.

Whisper (faster-whisper `large-v3-turbo`, `int8_float16`, CUDA) is optional. Admin → AI system → **Speech recognition** picks the engine for the next recording, with no restart:

| Engine | What happens |
|---|---|
| **Auto** (default) | TinyASR. If Whisper is installed, it steps in when TinyASR is missing, fails or hears nothing (that last one can be turned off). If Whisper can't run either (`gpu_busy`), TinyASR's answer stands. |
| tinyasr only | CPU only, never touches the GPU. |
| Whisper only | Every recording goes to Whisper. Can't be picked when Whisper isn't installed. |

The same panel sets TinyASR's CPU threads (1-8, default 4) and beam (1-8, default 4), and shows what is installed, how much GPU memory is free, and how many recordings each engine took since the speech service started.

**Which one is better?** Measured on 2027-01-01 with 200 random clips per language from the [FLEURS](https://huggingface.co/datasets/google/fleurs) test set (about 34 minutes each, CC BY 4.0), stored the way the app stores recordings (Opus, 16 kbps). "Noisy" has four other voices mixed in, 10 dB below the speaker. Word error rate, lower is better; the 95% range is in brackets:

| | TinyASR before (0.34, 0.35) | TinyASR now | Whisper |
|---|---|---|---|
| Greek | 12.2% (9.7-15.0) | **10.7%** (9.3-12.2) | 13.4% (11.8-15.0) |
| Greek, noisy | 18.6% (15.4-21.8) | **17.9%** (15.1-21.0) | 21.8% (19.0-25.3) |
| English | 11.4% (9.4-13.6) | 8.9% (7.7-10.1) | **5.9%** (4.9-6.7) |
| English, noisy | 19.0% (16.8-21.4) | 15.0% (13.5-16.6) | **8.6%** (7.5-10.1) |
| Clips with no text at all (of 800) | 16 | 1 | 0 |

So TinyASR is the better one in Greek, and Whisper in English, most of all with noise. If your table plays in English and the GPU has room, "Whisper only" is worth it. FLEURS is people reading sentences aloud, not a game table, and numbers written as digits count as errors for every engine.

One clip of 6-15 s takes TinyASR 0.3-0.6 s with 4 threads and 70-110 MB of memory, loading included (Ryzen 9 5950X); nothing stays in memory between clips.

**The language you speak.** The button on the recorder says which language to expect. TinyASR's language detector (4 MB, Greek or English only) listens first, and when it's sure the other one was spoken, the clip is transcribed in that language and the player is told. It's sure when the language it hears is at least nine times likelier than the picked one, and likely enough in itself (0.5 with under 3 s of speech, 0.2 above). Under 1 s the button always wins. The limits were set on 100 FLEURS clips per language and checked on 100 others, each cut to 2.5, 4 and 7 s, clean and noisy. With the right button it never switched (1,196 checks). With the wrong one, it put this many right:

| Speech in the clip | Greek spoken | English spoken |
|---|---|---|
| 1-2 s | 39 of 142 | 94 of 124 |
| 2-5 s | 157 of 264 | 262 of 288 |
| over 5 s | 153 of 193 | 185 of 185 |

So the button still matters, most of all for short Greek lines. English with a strong Greek accent wasn't measured.

**The transcript check with TinyASR.** TinyASR gives no confidence per word, so Laya can't pick the "unsure" words the way it does for Whisper. Instead it reads up to 12 of the longest words (names and rare words are long) with "Engine confidence: unknown". Those scores run higher on words that were right, so a TinyASR word only goes to Krikri when Laya is at least 0.9 sure it's wrong (Whisper's words: 0.7). On 38 TinyASR words that matched Whisper, 0.7 would have flagged 4 and 0.9 flagged none. The threshold is in the same admin panel (0.70-0.95).

**Install.**

- Native: `native/build.sh --voice` builds `speech/tinyasr` with `cargo`, or without `cargo` takes the program from the GitHub release of the same version, and downloads the models into `VOICE_MODELS_DIR/tinyasr/`.
- Docker: it's in the speech image, models included. The image needs no GPU.
- The models come from [TelegramMessenger/TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) at a pinned revision, checked by SHA-256 (`speech/tinyasr/fetch-models.sh`).

**Adding Whisper** (an NVIDIA GPU, about 3 GB of disk):

- Native: `native/build.sh --whisper`, then `./site.sh restart`. It downloads the model too. Later updates keep it.
- Docker: put `COMPOSE_FILE=docker-compose.yml:docker-compose.whisper.yml` in `.env`, build the speech container again, and have the model in `data/voice/models/faster-whisper` (the cache layout of `huggingface_hub`, from `mobiuslabsgmbh/faster-whisper-large-v3-turbo`). **If your Docker site already used Whisper, you need this line to keep it.**

Whisper loads on its first clip and unloads after 10 idle minutes (`VOICE_STT_IDLE_SECONDS`). Before loading it checks free VRAM with `nvidia-smi`. Below `VOICE_STT_VRAM_MB` (default 2150: the measured 1.6 GB plus headroom) the job fails with `gpu_busy`; with "Whisper only", the app then suggests the phone's own dictation. It never unloads anyone else's model.

**Licence.** TinyASR and its models are Apache-2.0 (GPL-3.0 before 2026-12-29). It runs as a separate program, once per recording, the way ffmpeg does; its licence is in `speech/tinyasr/`.

### Settings (`.env`)

`SPEECH_SECRET`, `SPEECH_PORT` (5055), `GEMINI_API_KEY` and `GEMINI_API_KEY_PAID` (cloud voices, empty = off), `VOICE_GEMINI_TIMEOUT_S` (20), `VOICE_STT_MODEL` (`large-v3-turbo`), `VOICE_STT_VRAM_MB` (2150), `VOICE_STT_IDLE_SECONDS` (600), `VOICE_TTS_CACHE_GB` (5), `VOICE_TINYASR_BIN` (`sr-tinyasr`), `VOICE_TINYASR_DIR` (`VOICE_MODELS_DIR/tinyasr`), `VOICE_STT_ENGINE` (`auto`, used when the backend sends none). Backend: `VOICE_CLIPS_MAX_GB` (20), `VOICE_TRANSCRIPT_CHECK` (1, `0` = off), `TRANSCRIPT_CHECK_MODEL` (`llama-krikri-8b-instruct`). Others with defaults in `speech/app/config.py`: text limit 5,000 characters, clip limits, bitrates (clips 16k, TTS 24k), queue sizes.

### Tests

`python -m pytest speech/tests` covers text cleaning, Greek numbers, splitting, cache keys, limits, the voice mapping (including neutral), the TTS cache eviction with a tiny cap, and the Gemini client with the HTTP call mocked (`tests/test_gemini.py`). They need no models.

## Device checklist

Fill in on the real phones after each voice release (✓ works, ✗ fails, note what happened). Results are left blank until someone runs it.

| Check | iPhone, Safari tab | iPhone, home-screen app | Android, Chrome |
|---|---|---|---|
| Listen with phone voices: first line plays after the ear tap | | | |
| Listen with server voices: Greek and English lines play | | | |
| Silent / mute switch on: does Listen still play? | | | |
| App in the background: Listen pauses, "Tap to resume" on return | | | |
| Screen locked during a narration | | | |
| Record 20 s, review at 2×, Transcribe, Send | | | |
| Record to the 3-minute auto-stop | | | |
| Recording when the app goes to the background (pauses or stops) | | | |
| Microphone denied: mic-off button and the Settings hint | | | |
| Microphone allowed again after denying | | | |
| Replay a recorded line (Ogg or the AAC copy) | | | |
| Phone dictation (Greek and English) | | | |
| GPU busy: the text step offers phone dictation | | | |
| Character's specific voice heard on its lines | | | |

Desktop (one browser is enough): Space push-to-talk starts and stops; Space while typing in the message box types a space.

Load check (server): 4 listeners in one room and one Storyteller narration, cold cache: first audio in under 3 s, CPU under the 80% cap. Result: 
