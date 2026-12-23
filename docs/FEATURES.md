# Feature Documentation

**Last Updated**: 2026-10-17  
**Version**: 0.24.0

Feature notes for ShadowRealms AI that don't have their own document. The full list of changes per release is in [CHANGELOG.md](CHANGELOG.md); the plans are in [ROADMAP_v0.9.md](ROADMAP_v0.9.md) and [ROADMAP_v0.10.md](ROADMAP_v0.10.md).

---

## Table of Contents

1. [Downtime rounds (0.32)](#downtime-rounds-032)
1. [What's new in v0.14.0](#whats-new-in-v0140)
1. [What's new in v0.13.0](#whats-new-in-v0130)
1. [What's new in v0.12.0](#whats-new-in-v0120)
1. [What's new in v0.11.0](#whats-new-in-v0110)
1. [What's new in v0.9.2 to v0.10.0](#whats-new-in-v092-to-v0100)
1. [What's new in v0.9.0](#whats-new-in-v090)
2. [Admin user management, play suspension, discover/join](#admin-user-management-play-suspension-discoverjoin)
3. [Chronicle detach, join restrictions, per-campaign playing character](#chronicle-detach-join-restrictions-per-campaign-playing-character)
4. [Dice theatre and hidden rolls](#dice-theatre-and-hidden-rolls)
5. [Chat message actions and older history](#chat-message-actions-and-older-history)
6. [Gothic theme and design system](#gothic-theme-and-design-system)
7. [Character sheet PDF](#character-sheet-pdf)
8. [Invite Code System](#invite-code-system)

---

## Downtime rounds (0.32)

Open it from the hourglass button above the room list, or from the Downtime card in Chronicle settings.

**For players.** When the Storyteller opens a round, add a project for your playing character: a title, the goal, and if you like a parent project it belongs to. Then declare this round's phase: what your character does. When the Storyteller has set the difficulty, roll. You get one roll per phase, with no reroll. If the difficulty is hidden you see only your dice until the round is released. Once the Storyteller closes the round you can't change anything; when it is released, every result appears together: a scene (maybe in a room), a result, or feedback.

**For Storytellers.** Open a round and wait for the declarations. In the inbox, set each phase's difficulty (hide it if you like). When everyone has rolled, close the round to players, write each result with a private note, and move the project's indicators or the chronicle's variables if the result changes them. Phases with no roll can still be resolved or skipped. Release the round when you are done; then the next one can open. Players never see indicators, variables or your notes.

**Για τους παίκτες.** Όταν ο Storyteller ανοίξει γύρο, φτιάξε ένα σχέδιο για τον χαρακτήρα σου: τίτλο, στόχο και, αν θες, ένα μεγαλύτερο σχέδιο στο οποίο ανήκει. Μετά δήλωσε τη φάση του γύρου, δηλαδή τι κάνει ο χαρακτήρας σου. Μόλις ο Storyteller ορίσει τη δυσκολία, ρίξε τα ζάρια. Έχεις μία ρίψη ανά φάση, χωρίς επανάληψη. Αν η δυσκολία είναι κρυφή, βλέπεις μόνο τα ζάρια σου μέχρι να δημοσιευτεί ο γύρος. Όταν ο Storyteller κλείσει τις δηλώσεις, δεν αλλάζεις τίποτα. Με τη δημοσίευση βγαίνουν όλα τα αποτελέσματα μαζί: μια σκηνή (ίσως σε κάποιο δωμάτιο), ένα αποτέλεσμα ή ένα σχόλιο.

**Για τους Storytellers.** Άνοιξε γύρο και περίμενε τις δηλώσεις. Στα εισερχόμενα όρισε τη δυσκολία κάθε φάσης (και κρύψ' την αν θες). Όταν ρίξουν όλοι, κλείσε τις δηλώσεις, γράψε το αποτέλεσμα κάθε φάσης με μια ιδιωτική σημείωση και άλλαξε τους δείκτες του σχεδίου ή τις μεταβλητές του χρονικού, αν το αποτέλεσμα τις επηρεάζει. Φάσεις χωρίς ρίψη μπορείς να τις λύσεις ή να τις παραλείψεις. Όταν τελειώσεις, δημοσίευσε τον γύρο· μετά μπορεί να ανοίξει ο επόμενος. Οι παίκτες δεν βλέπουν ποτέ δείκτες, μεταβλητές ή τις σημειώσεις σου.

## What's new in v0.24.0

- **The chronicle so far.** Chronicle settings → The chronicle so far: the chat written up as a story night by night by the local model, with a time estimate, live progress (night, tokens, time left, Cancel), Markdown and PDF exports of the story and of the minutes (whole chronicle, last N nights or a date range in the Storyteller's timezone; the PDF in the character sheet's look or the horror look, A4 or Letter), "Session ended here" in the message menu for the Storyteller (players see a thin end-of-session line), the Storyteller's edit copy of the story, the whole story translated into the other language on request, the chronicle's language asked at creation, an archive of the minutes and transcript when a chronicle is deleted, and "Previously on…" for everyone in the chronicle: after 12 hours or more away from a room, a closable card (a bottom sheet on phones) with that room's recent nights and the story so far in short, built only from what players can read, with a jump to each night's first message and Read it with your own voices; a button in the room header shows it any time. Per chronicle (Storyteller and site admins): the night gap, table talk in exports by default, a nightly run at a quiet hour (off by default) and the writer model. Site admins see the writer's health in Admin → AI system and the archives of deleted chronicles in Admin → Archives; a Storyteller sees their own for 30 days. See [CHRONICLE.md](CHRONICLE.md).

## What's new in v0.22.0

- **Read along.** Listen starts after the first sentence, the message being read is highlighted and followed, "Read this" / "Read from here" in the message menu, a catch-up choice (last 3, last 10, from where you stopped, none), dice and rolls read in your language, and the Storyteller can delete a chronicle's recordings. See [VOICE.md](VOICE.md).

## What's new in v0.21.0

- **Transcript check.** Voice messages are checked after transcription: words the recogniser probably misheard are fixed using the line and the chronicle's names (split words joined, slang kept), shown as chips you can tap to undo. See [VOICE.md](VOICE.md).

## What's new in v0.20.0

- **Voice polish.** Pick a specific voice for your character on its sheet, hold Space to talk on a computer, and a voice health panel for admins; old unsent recordings and the voice cache clean themselves up. See [VOICE.md](VOICE.md).

## What's new in v0.19.0

- **Language override.** Read and hear the table in English or Greek whatever each player writes: lines are translated ahead of time, shown in your language with "Show original" under them, and spoken in your language. Speak Greek and send English (or the reverse); your own words stay under the line. See [VOICE.md](VOICE.md).

## What's new in v0.18.0

- **Voice messages.** The mic in the message box records up to 3 minutes, lets you listen back and fix the text before you send it; everyone sees a mic on voice lines and can replay the recording. Phone dictation is an option. See [VOICE.md](VOICE.md).

## What's new in v0.17.0

- **Server voices.** Listen can use voices made on the server: the chronicle's narrator for the Storyteller, actions and dice, a voice per character by gender (set in the Forge or on the sheet), a neutral voice for OOC. Falls back to the phone's voice when the server is busy. See [VOICE.md](VOICE.md).

## What's new in v0.16.0

- **Listen.** The ear in a room's header reads new messages aloud with the phone's own voices; the chronicle sets what is read by default and each player can change it in Profile → Voice. See [VOICE.md](VOICE.md).

## What's new in v0.14.0

- **Supplement books** in the V5 forge (loresheets, powers, rituals, ceremonies, formulae, Merits and Flaws, with descriptions and pages), and an **Allowed books** list per chronicle for the Storyteller. Forge v2 is complete.

## What's new in v0.13.0

- **Saved points and approvals.** Unspent Advantage dots and the free specialty are kept for later; the Storyteller approves spends (or a rule check does, in a chronicle with an AI Storyteller), with a log and a reverse. See [CHARACTER_SHEET_BLOCKS.md](CHARACTER_SHEET_BLOCKS.md) and [AI_SYSTEMS.md](AI_SYSTEMS.md).

## What's new in v0.12.0

- **Advantages, Flaws and loresheets from the catalog** in the V5 forge, with descriptions and book pages in English or Greek.
- **Guided mode** for new players: a few questions suggest a clan and a predator type and fill in the sheet's Attributes and Skills. The questions are in `docs/rules/v5/guided/questions.json` (format: its README).
- **Server-side creation check** with a Storyteller override (see [rules/V5.md](rules/V5.md) §4.1).
- **Sheet PDF Reference page** (see "Character sheet PDF" below).

## What's new in v0.11.0

- **Forge v2 (first half).** The V5 forge in the corebook's order, with a predator type preview and the predator's Flaws counted as extra. All 16 clans, powers, rituals and ceremonies picked from lists with a short description and the book page, in English or Greek. Storytellers set creation rules per chronicle. See [CHARACTER_SHEET_BLOCKS.md](CHARACTER_SHEET_BLOCKS.md) and [rules/V5.md](rules/V5.md).
- **Since 0.10.0:** `/ai explain`, the character sheet PDF, V5 room dice switches, characters without a chronicle, Classic degrees, rule books in the Storyteller's search (see the [changelog](CHANGELOG.md)).

## What's new in v0.9.2 to v0.10.0

- **Dice pools from the sheet.** The Storyteller asks for a roll with a tag like `[[roll: Dexterity + Stealth, difficulty 6]]`; the server works out the pool from the speaking character's sheet (specialties, Hunger, impairment, Classic or V5) and the chat shows a roll chip that fills in the dice dialog. See [dice-v5.md](dice-v5.md) and [dice-old-wod.md](dice-old-wod.md).
- **Chat message actions and older history.** Copy, reply and delete, with the rights described [below](#chat-message-actions-and-older-history).
- **Admin: Logins & lockouts.** Lift a lockout by username or one exact IP address; a paged, filterable login audit. See [SECURITY_MODEL.md](SECURITY_MODEL.md).
- **Admin: Laya.** Label player chat (in character or not, and the intent) and run an evaluation of the Laya classifier against those labels; reports are kept and can be re-run, also from the CLI. See [laya/HOWTO.md](laya/HOWTO.md) and [laya/EVALUATION.md](laya/EVALUATION.md).
- **Under the hood (0.10.0).** The frontend builds with Vite (react-router 7, motion, i18next 26, Jest 30, lint with no warnings), the backend runs on Python 3.12, and ChromaDB is pinned to 1.5.9. Access tokens last 30 minutes and log lines are escaped.

---

## What's new in v0.9.0

- **Rules editions.** Every chronicle is **Classic** (oWoD Revised: Vampire, Werewolf, Mage) or **V5** (Vampire: The Masquerade 5th edition only), chosen at creation and locked. Each edition has its own dice engine, character forge and sheet, and rule-book search. See [rules/CLASSIC_REVISED.md](rules/CLASSIC_REVISED.md), [rules/V5.md](rules/V5.md), [dice-old-wod.md](dice-old-wod.md), [dice-v5.md](dice-v5.md) and [CHARACTER_SHEET_BLOCKS.md](CHARACTER_SHEET_BLOCKS.md).
- **New app shell.** Real URLs: `/chronicles` (the hall), `/chronicles/new`, `/chronicles/:id` (chronicle settings), `/c/:id/:locationId` (play), `/profile`, `/profile/characters/new`, `/admin/:section`. Discord-style chat with grouped messages, unread counts, dice cards, slash command autocomplete and a **Speaking as** control; live updates over Server-Sent Events.
- **English and Greek.** The whole interface in both languages, saved per account; the Storyteller answers in the player's language.
- **AI.** Provider roles (llama-swap behind the local gate or LM Studio, Ollama while `OLLAMA_URL` is set, optional Anthropic / OpenAI keys), bge-m3 embeddings for English and Greek, the Laya classifier for OOC moderation. See [AI_SYSTEMS.md](AI_SYSTEMS.md).
- **Security.** Login hardening, server-side logout, rate limits, gunicorn and a production frontend build. See [SECURITY_MODEL.md](SECURITY_MODEL.md).

---

## Admin user management, play suspension, discover/join

**Status:** Shipped  
**Scope:** Admin panel (`/admin`), chronicle hall, chronicle settings

- **Suspend character play**: Staff can set a hold with reason templates and a player-visible message; the player cannot play that PC (post or roll as it, get Storyteller replies, pick it as the playing character) or open its chronicle until cleared. The chronicle's Storyteller and site staff can still open the chronicle, and lines in the player's own voice still go through.
- **Admin debug profile**: JSON aggregate of user, memberships, characters, downtime, and moderation slices.
- **Campaign membership override**: Admins can add or remove `campaign_players` rows by user and campaign ID.
- **All chronicles (v0.7.18+)**: Admin tab lists every campaign (`GET /api/admin/campaigns`) with creator metadata and opens any of them in the play view. Site **`admin`** may open any chronicle for support (messages, dice, read-state); not granted to helpers or players by default.
- **Preserve-chat account delete**: Removes a user while keeping location IC history; related rows reassigned per `docs/CHANGELOG.md` `[0.7.18]`.
- **Listed chronicles**: Storytellers mark a game **listed** and **accepting players** on the chronicle settings page; others see it in the chronicle hall and can self-join (subject to `max_players`).
- **Single locked sheet rule**: By default a player may only commit one locked character across chronicles; admins can grant `allow_multi_campaign_play` per account.

### Profile (`/profile`)

- **Account**: time zone, out-of-character portrait, password change, and **Sign out everywhere**. The interface language and the atmosphere (motion) setting are in the user menu.
- **Characters**: your characters with their portraits (change a portrait here), and **New character** (`/profile/characters/new`), which opens the forge for the chronicle's edition.
- **Downtime**: requests for changes to a locked sheet, reviewed by an admin.

---

## Chronicle detach, join restrictions, per-campaign playing character

**Status:** Shipped  
**Scope:** Campaign API, `users` / `campaign_players` columns, chronicle settings page

**Full reference:** [CAMPAIGN_MEMBERSHIP_AND_PLAYING_CHARACTER.md](CAMPAIGN_MEMBERSHIP_AND_PLAYING_CHARACTER.md)

- **Leave chronicle (`POST .../detach`)**: Removes `campaign_players` membership; does not delete characters. When the user leaves, or site staff remove them, sets `restrict_self_join_new_chronicles` on that user so **self-join to a new chronicle** requires a storyteller/staff add, or an existing sheet to **rejoin** the same campaign.
- **Per-campaign playing character**: `campaign_players.active_character_id`; IC messages use `effective_playing_character_id()`. The old global `users.active_character_id` is legacy and not used by the v0.9 interface. Switching to another PC **in the same chronicle** requires storyteller or admin/helper approval.
- **Storyteller tools**: the chronicle creator, a site admin or a helper can add a member by username and set a player's playing character on the chronicle settings page (`POST .../members`, `PUT .../players/<id>/playing-character`).

---

## Dice theatre and hidden rolls

**Status:** Shipped (v0.7.14, reworked in v0.9.0)  
**Scope:** Play view

- **Rolls** are made by the server (`POST /api/campaigns/:id/roll`), which also posts the result to chat, so nobody can post a result that wasn't rolled. The play view shows an animated roll before the result card appears.
- **Hidden rolls:** `/ai roll-hidden` (admins) and the **Hide this roll from players** option in the roll dialog (admin, helper, or chronicle owner) store results without showing them to other players.
- **V5:** Hunger dice, Willpower rerolls (which cost Willpower) and Rouse checks.
- **Details:** [dice-old-wod.md](dice-old-wod.md), [dice-v5.md](dice-v5.md).

---

## Chat message actions and older history

**Status:** v0.10 phase 3  
**Scope:** Play view (`frontend/src/features/chat/MessageActions.jsx` and `messageRules.js`, `backend/routes/messages.py`, `backend/services/message_actions.py`)

- **Actions on a message:** hover or keyboard focus shows a small toolbar (Copy, Reply, Delete). On touch screens each message has a **…** button, and a long press opens the toolbar too. Every button has a label for screen readers; Esc closes an open toolbar.
- **Copy** puts the message text on the clipboard (the Storyteller's roll tags are copied as their label).
- **Reply** (everyone): the composer shows "Replying to …" with a short excerpt and a cancel button (Esc cancels too). The sent line shows a compact quote above it; clicking the quote scrolls to the original and highlights it if it is loaded. The message is saved with `reply_to_id`, which must be a message in the same room that the poster can see; a deleted original leaves the reply without a quote (`ON DELETE SET NULL`).
- **Delete** (with a confirm dialog; the row disappears at once and comes back if the server refuses):
  - players delete **their own** messages; there is no editing;
  - the chronicle's owner (its Storyteller) and site admins delete **any** message;
  - players can't delete **dice rows** (roll results, Rouse lines) or **Storyteller (AI) messages**, even ones their action produced. Deleting a roll result also deletes its dice animation marker.
  - `DELETE /api/messages/<id>` returns `{"deleted_ids": [...]}`, or 403 with `code` `message_not_yours`, `dice_message_staff_only` or `ai_message_staff_only`. Other clients drop the row through the live stream (the room's reset counter). The message's AI memory embedding is removed too.
- **Older history:** the room opens with the newest 150 messages. Scrolling near the top, or the **Load older messages** button there, loads the 50 before them (`GET /api/campaigns/<c>/locations/<l>?before_id=<id>&limit=<n>`, n up to 100, answers `{"messages": [...], "has_more": bool}` in chronological order) without moving what you are reading. When there is nothing older, the list shows "The beginning of <room>". Hidden rolls are filtered in the query, so pages count only messages you can see.

---

## Gothic theme and design system

v0.9.0 replaced the old gothic theme with a design system: original SVG glyphs and clan sigils, motion, an atmosphere layer (fog, candle glow, blood effects on botches) with a Full / Subtle / Off setting, and accessible contrast.

- Reference: [frontend/src/design/README.md](../frontend/src/design/README.md).
- Guided theme preview: **`/showcase`**, and the component playground at **`/showcase/design`** (both open without signing in).
- The pre-0.9 theme description (`gothic-theme.css`, `GothicDecorations`, `SimpleApp.js`) is archived in [archive/GOTHIC_THEME_V06.md](archive/GOTHIC_THEME_V06.md).

---

## Character sheet PDF

**Export PDF** on the "Your character" card in the play panel (next to Character sheet and Portrait) and in the sheet window downloads the sheet as `<name>.pdf`, a fillable two-page form made for black-and-white printers. **Download print version** next to it gets `<name> (print).pdf`: the same pages with every value drawn as page text and no form fields, so it looks the same in every viewer. The UI says which to use: the print version to share or print, the fillable one to edit in a PDF app.

- **Endpoint:** `GET /api/characters/<id>/sheet.pdf`, `?flat=1` for the print version (no `/AcroForm`; V5, Classic, both ghoul sheets, the continued Background & Notes pages and the Reference pages), `?paper=letter` for US Letter (A4 otherwise; the button picks Letter for en-US/CA/MX/PH browsers). Allowed for the character's owner, the chronicle's Storyteller (its creator) and admins/helpers; anyone else gets 404. Rate limited to 20 a minute. Code: `backend/services/character_sheet_pdf.py`.
- **Editions:** V5 (identity, attributes, skills with specialties, disciplines with powers, advantages and flaws, health/willpower with superficial and aggravated rows, humanity, stains, hunger, blood potency, convictions and touchstones, chronicle tenets, background and notes) and Classic Revised for Vampire, Werewolf and Mage (attributes, abilities with custom rows, disciplines/backgrounds/virtues or gifts/spheres, humanity or path, willpower, blood pool by generation, health levels, merits and flaws, combat, description, possessions). `wod_meta.rituals` and `wod_meta.experience` (total, spent, unspent, log) print when the sheet has them.
- **Fillable:** every value is a form field pre-filled from the saved sheet: text fields for words, one checkbox per dot or tracker box. Entries that don't get a row of their own (a crowded V5 page 2, more than nine disciplines, long Classic lists of disciplines, backgrounds, custom abilities, merits or rituals) are listed under Notes, and long text shrinks to fit its box. Very long text is cut with "…" (500 characters in a one-line field, 20,000 in a box).
- **Look:** black ink on white only (no grey, so mono printers print it clean): hairline frames, ornamental rules, the sigil as line art. Headings and labels are Cinzel; everything a player wrote is EB Garamond, Greek included. Both fonts are SIL OFL and live in `backend/assets/fonts` with their licences.
- **Reference page (V5):** with the V5 catalog installed (`docs/rules/v5/catalog`, read by `services/v5_catalog.py`), page 3 on lists the sheet's clan with its bane and compulsion, its predator type, each Discipline power (under its Discipline, level as dots) and its rituals, ceremonies and formulae (`wod_meta.rituals`; a stated `kind` is looked up first). Each entry reads "Name — description (Book, p. N)": the name in English as in the books, the description in the downloader's `users.ui_language` (English when unset or when the entry has no Greek text yet). Matching goes by id, then name or alias, case and spaces ignored, then once more without a trailing "(…)" such as a level; names without a match are left out, and with no match at all there is no Reference page. Two columns; a section carried onto the next page repeats its heading, and the last page's columns are balanced. Page text only (no fields), black and white, Cinzel names and EB Garamond text. Classic sheets don't get it.
- **Greek in the fields:** the pre-filled values are drawn into each field with the embedded EB Garamond, so they show correctly everywhere. When a viewer redraws a field (after the player types into it), it uses the field's font, standard Helvetica: Acrobat Reader then shows Greek and Turkish with a substitute font. An embedded custom-encoded font made Acrobat show every letter as a dot.
- **Why there's a print version:** the pre-drawn field appearances are fine, but a viewer that redraws the fields (a copy re-saved with `NeedAppearances` true, some Windows viewers) uses the form font's one-byte encoding, and letters outside it vanish (a Storyteller on Windows 11 saw every field as dots; the cause there is not known). The form font's encoding now also holds Latin Extended letters (Turkish ğ Ğ ı İ ş Ş, Hungarian ő Ő ű Ű, č Č ł Ł ć Ć ś Ś ę Ę ą Ą ż Ż, and š ž ã õ å at their WinAnsi codes) next to Greek, in the free WinAnsi codes and the control codes 1–31. Tested with `NeedAppearances` forced true: poppler now redraws "Kapalıçarşı" and "Şehrin" whole (before: "Kapalçar", "ehrin"); PDFium (Chrome, Edge) still drops ı ğ ş İ Ş, since it encodes only WinAnsi letters with the field's font and takes other scripts from a system font, so for PDFium viewers the print version is the fix. Not tested: Acrobat, Windows viewers themselves.

---

## Invite Code System

### Overview

ShadowRealms AI uses an invite-only registration system to control access. Users must have a valid invite code to register.

### Invite Code Types

- **Admin**: Full administrative access to all campaigns and settings
- **Player**: Standard player access to join campaigns

### File Structure

#### `backend/invites.json` (gitignored, real codes)
This file contains your actual invite codes and is **NOT** committed to Git for security.

```json
{
  "invites": {
    "YOUR-ADMIN-CODE-HERE": {
      "type": "admin",
      "description": "Admin access",
      "max_uses": 1,
      "uses": 0,
      "created_at": "2025-01-01T00:00:00",
      "created_by": "system"
    }
  }
}
```

#### `backend/invites.template.json` (template, in git)
This is a template showing the structure. Copy this to `invites.json` and add your own codes.

### Initial Setup

1. Copy the template:
```bash
cp backend/invites.template.json backend/invites.json
```

2. Edit `backend/invites.json` with your custom invite codes
3. The `invites.json` file is automatically gitignored

The template only contains placeholder codes (`EXAMPLE-ADMIN-CODE-12345`, `EXAMPLE-PLAYER-CODE-67890`). Replace them with your own long, random codes before anyone registers.

### Invite Code Format

Each invite code entry has:
- `type`: "admin" or "player"
- `description`: Human-readable description
- `max_uses`: Maximum number of times the code can be used
- `uses`: Current number of uses (auto-incremented)
- `created_at`: ISO timestamp of creation
- `created_by`: Who created the invite

#### Adding New Invite Codes

Admins can list and create invite codes in the app under **Admin → Invite codes** (`/admin/invites`; `GET`/`POST /api/admin/invites`). You can also edit `backend/invites.json` by hand:

```json
{
  "invites": {
    "YOUR-CUSTOM-CODE-123": {
      "type": "player",
      "description": "For my friend John",
      "max_uses": 1,
      "uses": 0,
      "created_at": "2025-10-24T12:00:00",
      "created_by": "admin"
    }
  }
}
```

### Security Best Practices

1. **Never commit `invites.json`** to Git (already in `.gitignore`)
2. **Use strong, unique codes** (long, random strings)
3. **Limit max_uses** to prevent abuse
4. **Track who uses what** via the description field
5. **Rotate codes** regularly for sensitive roles

### Checking Invite Usage

The system automatically tracks:
- How many times each code has been used
- When codes reach their `max_uses` limit, they become invalid

Claims are atomic across threads and gunicorn workers, so two sign-ups can't use the same last slot of a code. Wrong invite codes count toward a lockout (see [SECURITY_MODEL.md](SECURITY_MODEL.md)), and if SMTP and `MAIL_ADMIN_ALERT_EMAIL` are set, invalid sign-up attempts send the admin an email.

### Possible later additions

- Expiration dates for codes
- Email-based invites

